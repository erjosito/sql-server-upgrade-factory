import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from engine_factory import Factory, Store
from factory import GateError
from monitoring import ARM, MAX_ROWS, Monitoring, targets, window

PREFIX = "/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/example"
ENGINE = PREFIX + "/providers/Microsoft.AzureArcData/sqlServerInstances/source"
MACHINE = PREFIX + "/providers/Microsoft.HybridCompute/machines/source"
RULE = PREFIX + "/providers/Microsoft.Insights/dataCollectionRules/host"
WORKSPACE = PREFIX + "/providers/Microsoft.OperationalInsights/workspaces/logs"
WORKSPACE_ID = "33333333-3333-4333-8333-333333333333"
STAMP = "2026-01-02T12:00:00+00:00"


def response(data, status=200):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.status_code = status
    result.iter_content.return_value = [json.dumps(data).encode()]
    return result


def table(columns=("Samples", "LastSeenUtc"), rows=None):
    return {"tables": [{"columns": [{"name": value} for value in columns],
                        "rows": [[4, STAMP]] if rows is None else rows}]}


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.run = {"id": "a" * 32, "kind": "target-instance-upgrade-v1", "source": "source",
                    "targetBuild": "16.0.4325.4", "created": STAMP, "analysis": {},
                    "targets": [{"resourceId": ENGINE, "serverResourceId": MACHINE,
                                 "server": "source", "instance": "MSSQLSERVER"}],
                    "stages": {"assess": {"status": "passed", "started": STAMP, "finished": STAMP}}}
        with self.store.connect() as db:
            db.execute("INSERT INTO runs VALUES(?,?,?)", (self.run["id"], STAMP, json.dumps(self.run)))
        self.azure = Mock()
        self.azure.credential.get_token.return_value.token = "not-a-real-token"
        self.monitoring = Monitoring(self.store, self.azure)
        self.extensions = {"value": [{"name": "AzureMonitorWindowsAgent", "properties": {
            "publisher": "Microsoft.Azure.Monitor", "type": "AzureMonitorWindowsAgent",
            "provisioningState": "Succeeded", "typeHandlerVersion": "1.0"}}]}
        self.associations = {"value": [{"properties": {"dataCollectionRuleId": RULE}}]}
        self.rule = {"id": RULE, "properties": {"provisioningState": "Succeeded",
            "dataSources": {"performanceCounters": [{"streams": ["Microsoft-Perf"]}],
                            "windowsEventLogs": [{"streams": ["Microsoft-Event"]}]},
            "destinations": {"logAnalytics": [{"name": "logs", "workspaceResourceId": WORKSPACE}]},
            "dataFlows": [{"streams": ["Microsoft-Perf", "Microsoft-Event"], "destinations": ["logs"]}]}}
        self.query_responses = {}
        self.azure.http.request.side_effect = self.upstream

    def upstream(self, method, url, **kwargs):
        if "/query" in url:
            self.assertEqual(method, "POST")
            query = kwargs["json"]["query"]
            self.assertIn(f'_ResourceId =~ "{MACHINE}"', query)
            self.assertNotIn("RenderedDescription", query)
            self.assertNotIn("SyslogMessage", query)
            name = query.split(" ", 1)[0]
            return self.query_responses.get(name, response(table()))
        self.assertEqual(method, "GET")
        path = url.removeprefix(ARM).split("?", 1)[0]
        if path == ENGINE:
            return response({"id": ENGINE, "properties": {"containerResourceId": MACHINE, "instanceName": "MSSQLSERVER"}})
        if path == MACHINE + "/extensions":
            return response(self.extensions)
        if path == MACHINE + "/providers/Microsoft.Insights/dataCollectionRuleAssociations":
            return response(self.associations)
        if path == RULE:
            return response(self.rule)
        if path == WORKSPACE:
            return response({"id": WORKSPACE, "properties": {"customerId": WORKSPACE_ID}})
        raise AssertionError("Unexpected upstream URL: " + url)

    def collect(self, stage="assess"):
        return self.monitoring.collect(self.run["id"], stage, ENGINE)

    def test_scoped_capture_is_append_only_and_reads_never_query_azure(self):
        before = self.store.get(self.run["id"])
        first, second = self.collect(), self.collect()
        self.assertEqual(first["status"], "captured")
        self.assertEqual(first["configuration"]["status"], "configured")
        self.assertTrue(first["configuration"]["ingestionVerifiedForWindow"])
        self.assertEqual({query["table"] for query in first["workspaces"][0]["queries"]}, {"Heartbeat", "Perf", "Event"})
        self.assertNotEqual(first["id"], second["id"])
        self.assertFalse(first["usableExecution"])
        self.assertEqual(self.store.get(self.run["id"]), before)
        self.assertEqual(self.store.jobs(self.run["id"]), [])
        self.azure.http.request.reset_mock()
        self.assertEqual(len(self.monitoring.read(self.run["id"], "assess")["records"]), 2)
        self.azure.http.request.assert_not_called()
        with self.assertRaises(sqlite3.IntegrityError), self.store.connect() as db:
            db.execute("DELETE FROM runs WHERE id=?", (self.run["id"],))

    def test_missing_agent_rule_or_flows_is_not_configured_and_does_not_query_logs(self):
        for missing in ("agent", "rules", "flow"):
            with self.subTest(missing=missing):
                original = copy.deepcopy((self.extensions, self.associations, self.rule))
                if missing == "agent":
                    self.extensions = {"value": []}
                elif missing == "rules":
                    self.associations = {"value": []}
                else:
                    self.rule["properties"]["dataFlows"] = []
                self.azure.http.request.reset_mock()
                record = self.collect()
                self.assertEqual(record["status"], "not-configured")
                self.assertFalse(any("/query" in call.args[1] for call in self.azure.http.request.call_args_list))
                self.extensions, self.associations, self.rule = original

    def test_no_data_denied_partial_table_and_truncation_are_not_success(self):
        for data, expected in ((response(table(rows=[])), "no-data"),
                               (response({}, 403), "incomplete"),
                               (response({"error": {"code": "PartialError"}, **table()}), "incomplete"),
                               (response(table(("Samples",), [[1]] * (MAX_ROWS + 1))), "incomplete")):
            with self.subTest(expected=expected):
                self.query_responses["Perf"] = data
                self.assertEqual(self.collect()["status"], expected)

    def test_zero_heartbeat_is_not_ingestion_and_transforms_are_explicit(self):
        self.query_responses["Heartbeat"] = response(table(rows=[[0, None]]))
        record = self.collect()
        self.assertEqual(record["status"], "no-data")
        self.assertFalse(record["configuration"]["ingestionVerifiedForWindow"])
        self.rule["properties"]["dataFlows"][0]["transformKql"] = "source | where false"
        record = self.collect()
        self.assertEqual(record["status"], "not-configured")
        self.assertTrue(record["configuration"]["rules"][0]["unsupportedFlows"])

    def test_linux_streams_map_to_syslog_and_insights_metrics(self):
        self.extensions["value"][0]["properties"]["type"] = "AzureMonitorLinuxAgent"
        self.rule["properties"]["dataSources"] = {"syslog": [{"streams": ["Microsoft-Syslog"]}],
            "performanceCounters": [{"streams": ["Microsoft-InsightsMetrics"]}]}
        self.rule["properties"]["dataFlows"][0]["streams"] = ["Microsoft-Syslog", "Microsoft-InsightsMetrics"]
        record = self.collect()
        self.assertEqual({query["table"] for query in record["workspaces"][0]["queries"]},
                         {"Heartbeat", "InsightsMetrics", "Syslog"})

    def test_otel_monitor_workspace_is_unsupported_not_missing_monitoring(self):
        properties = self.rule["properties"]
        properties["dataSources"] = {}
        properties["dataFlows"] = [{"streams": ["Microsoft-OtelPerfMetrics"], "destinations": ["metrics"]}]
        properties["destinations"] = {"monitoringAccounts": [{"name": "metrics"}]}
        record = self.collect()
        self.assertEqual(record["status"], "unsupported")
        self.assertEqual(record["configuration"]["status"], "unsupported")
        rule = record["configuration"]["rules"][0]
        self.assertTrue(rule["unsupportedFlows"])
        self.assertTrue(rule["azureMonitorWorkspaceDestination"])
        self.assertIn("ingestion and health have not been checked", rule["unsupportedReasons"][0])
        self.assertFalse(record["configuration"]["ingestionVerifiedForWindow"])
        self.assertEqual(record["workspaces"], [])
        self.assertFalse(any("/query" in call.args[1] for call in self.azure.http.request.call_args_list))

    def test_declared_flow_without_observed_source_does_not_infer_coverage(self):
        self.rule["properties"]["dataSources"] = {}
        record = self.collect()
        self.assertEqual(record["status"], "not-configured")
        self.assertTrue(record["configuration"]["rules"][0]["unsupportedFlows"])
        self.assertEqual(record["workspaces"], [])

    def test_cross_resource_targets_and_ambiguous_legacy_scope_are_rejected_before_io(self):
        with self.assertRaises(GateError):
            self.monitoring.collect(self.run["id"], "assess", ENGINE + "-other")
        self.azure.http.request.assert_not_called()
        run = copy.deepcopy(self.run)
        run["targets"] = [{"server": "source", "instance": "MSSQLSERVER"}]
        item = {"id": ENGINE, "machineResourceId": MACHINE, "host": "source", "instanceName": "MSSQLSERVER"}
        run["stages"]["discover"] = {"details": {"instances": [item, {**item, "id": ENGINE + "-other"}]}}
        self.assertEqual(targets(run), [])
        run["stages"]["discover"]["details"]["instances"] = [item]
        self.assertEqual(targets(run)[0]["resourceId"], ENGINE)

    def test_configuration_scope_mismatch_denial_and_malicious_pagination_fail_closed(self):
        for kind in ("identity", "denied", "pagination"):
            with self.subTest(kind=kind):
                def upstream(method, url, **kwargs):
                    if kind == "identity" and url.startswith(ARM + ENGINE + "?"):
                        return response({"id": ENGINE, "properties": {"containerResourceId": MACHINE + "-other"}})
                    if kind == "denied":
                        return response({}, 403)
                    if kind == "pagination" and "/extensions?" in url:
                        return response({"value": [], "nextLink": "https://attacker.invalid/"})
                    return self.upstream(method, url, **kwargs)
                self.azure.http.request.side_effect = upstream
                record = self.collect()
                self.assertEqual(record["status"], "unavailable")
                self.assertIn("error", record)
                self.assertFalse(any("attacker" in call.args[1] for call in self.azure.http.request.call_args_list))

    def test_sensitive_unexpected_or_nonfinite_query_columns_are_not_retained(self):
        for result in (table(("Message",), [["private"]]), table(("Source",), [["password=private"]]),
                       table(("Average",), [[float("nan")]])):
            self.query_responses["Event"] = response(result)
            record = self.collect()
            self.assertEqual(record["status"], "incomplete")
            self.assertNotIn("private", json.dumps(record))

    def test_windows_bind_to_stage_and_are_bounded_without_reconstructing_missing_stages(self):
        baseline = window(self.run, "assess")
        self.assertEqual(baseline["endUtc"], STAMP)
        self.assertEqual(baseline["startUtc"], "2026-01-01T12:00:00+00:00")
        run = copy.deepcopy(self.run)
        run["stages"].update(upgrade={"status": "passed", "finished": "2026-01-01T10:00:00Z"},
                             validate={"status": "passed", "started": STAMP, "finished": STAMP})
        observed = window(run, "validate")
        self.assertTrue(observed["capped"])
        self.assertEqual(observed["startUtc"], baseline["startUtc"])
        with self.assertRaises(GateError):
            window(self.run, "validate")
        run["stages"]["assess"]["finished"] = "2026-01-01"
        with self.assertRaises(GateError):
            window(run, "assess")

    def test_archived_reset_and_changed_midflight_records_cannot_attach(self):
        self.store.save({**self.run, "archived": True})
        with self.assertRaises(GateError):
            self.collect()
        self.azure.http.request.assert_not_called()
        self.store.save(self.run)
        original = self.upstream
        def mutate(method, url, **kwargs):
            if "/query" in url:
                self.store.save({**self.run, "archived": True})
            return original(method, url, **kwargs)
        self.azure.http.request.side_effect = mutate
        with self.assertRaises(GateError):
            self.collect()
        self.assertEqual(self.monitoring.read(self.run["id"], "assess")["records"], [])

    def test_stage_worker_adds_monitoring_after_native_result_without_changing_gates(self):
        factory = Factory(self.store, self.azure)
        self.addCleanup(factory.pool.shutdown)
        self.azure.execution_lock.return_value = nullcontext()
        factory.execute_stage = Mock(return_value=([{"id": "real-check", "status": "pass"}], {"actual": True}))
        job = self.store.claim(self.run["id"], "assess")
        factory._work(self.run["id"], "assess", job, False, None)
        run = self.store.get(self.run["id"])
        self.assertEqual(run["stages"]["assess"]["status"], "passed")
        self.assertEqual(run["stages"]["assess"]["details"], {"actual": True})
        self.assertEqual(len(self.monitoring.read(self.run["id"], "assess")["records"]), 1)
        self.assertNotEqual(self.store.jobs(self.run["id"])[0]["status"], "uncertain")

    def test_api_auth_csrf_exact_body_and_offline_get(self):
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, self.azure)
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        client = app.test_client()
        auth = ("operator", "test-only")
        path = f"/api/runs/{self.run['id']}/monitoring/assess"
        self.assertEqual(client.post(path, json={"resourceId": ENGINE}).status_code, 401)
        self.assertEqual(client.post(path, json={"resourceId": ENGINE}, auth=auth).status_code, 403)
        client.get("/", auth=auth)
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf"]}
        self.assertEqual(client.get(path, auth=auth).status_code, 200)
        self.azure.http.request.assert_not_called()
        self.assertEqual(client.post(path, json={"resourceId": ENGINE, "query": "anything"},
                                     auth=auth, headers=headers).status_code, 409)
        self.assertEqual(client.post(path, json={"resourceId": ENGINE}, auth=auth, headers=headers).status_code, 201)
        self.assertEqual(client.get(path, auth=auth).json["records"][0]["status"], "captured")

    def test_tampered_sidecar_and_repeated_pages_are_not_trusted(self):
        record = self.collect()
        with self.store.connect() as db:
            db.execute("UPDATE monitoring_evidence SET data=? WHERE id=?",
                       (json.dumps({**record, "status": "modified"}), record["id"]))
        with self.assertRaisesRegex(GateError, "integrity"):
            self.monitoring.read(self.run["id"], "assess")
        self.extensions["nextLink"] = ARM + MACHINE + "/extensions?api-version=2024-07-10"
        result = self.collect()
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("pagination repeated", result["error"])

    def test_byte_and_time_budgets_retain_explicit_incomplete_outcomes(self):
        with patch("monitoring.MAX_BYTES", 1):
            self.assertEqual(self.collect()["status"], "unavailable")
        with patch("monitoring.MAX_RECORD_BYTES", 1):
            record = self.collect()
            self.assertEqual(record["status"], "incomplete")
            self.assertTrue(all(not query["rows"] for query in record["workspaces"][0]["queries"]))
        with patch("monitoring.time.monotonic", side_effect=[0, 100]):
            record = self.collect()
            self.assertEqual(record["status"], "unavailable")
            self.assertIn("time budget", record["error"])
