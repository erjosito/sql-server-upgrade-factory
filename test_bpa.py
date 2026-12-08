import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask

from bpa import Bpa, GateError, MAX_BYTES, MAX_ROWS, register_bpa
from factory import Store


RID = ("/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/demo/"
       "providers/Microsoft.AzureArcData/SqlServerInstances/source")
REPORT = "44444444-4444-4444-8444-444444444444"


def table(columns=(), rows=()):
    return {"tables": [{"columns": [{"name": name} for name in columns], "rows": list(rows)}]}


def response(data=None, status=200):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.status_code = status
    result.iter_content.return_value = [json.dumps(data).encode()]
    return result


class BpaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "test.db")
        self.instance = {"id": RID, "name": "source", "host": "source", "instanceName": "MSSQLSERVER",
                         "serviceType": "Engine"}
        self.run = {"id": "run1", "targets": [{"server": "source", "instance": "MSSQLSERVER"}],
                    "stages": {"assess": {"status": "passed", "checks": [{"id": "actual"}],
                                         "details": {"observed": {"version": "15.0"}}},
                               "discover": {"details": {"instances": [self.instance]}}}}
        with self.store.connect() as db:
            db.execute("INSERT INTO runs VALUES(?,?,?)", ("run1", "now", json.dumps(self.run)))
        self.azure = Mock()
        self.azure.discover.return_value = {"collectedAt": "now", "instances": [self.instance]}
        self.azure.credential.get_token.return_value.token = "secret-token"
        self.azure.arm.return_value = {"properties": {
            "containerResourceId": "/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/demo/"
                                   "providers/Microsoft.HybridCompute/machines/source",
            "instanceName": "MSSQLSERVER"}}
        self.bpa = Bpa(self.store, self.azure)
        self.configure_workspace()

    def collect(self, *responses, report_id=None):
        self.azure.http.request.side_effect = responses
        return self.bpa.collect("run1", RID, report_id)

    def summary(self, count=1):
        return table(("reportId", "totalRows", "assessmentTime", "lastIngest"),
                     [[REPORT, count, "2026-12-08T13:22:39Z", "2026-12-08T13:23:00Z"]])

    def findings(self, count=1, message="Review backups"):
        return table(("ruleId", "message", "severity"), [["backup", message, "2"] for _ in range(count)])

    def test_completed_report_is_sidecar_and_never_mutates_run_or_jobs(self):
        with self.store.connect() as db:
            before = db.execute("SELECT data FROM runs WHERE id='run1'").fetchone()["data"]
        dto = self.collect(response(self.summary()), response(self.findings()))
        self.assertEqual(dto["status"], "incomplete")
        self.assertTrue(dto["completeness"]["queryComplete"])
        self.assertFalse(dto["completeness"]["complete"])
        self.assertEqual(dto["reportId"], REPORT)
        self.assertEqual(dto["findings"][0]["ruleId"], "backup")
        self.assertFalse(dto["usableExecution"])
        with self.store.connect() as db:
            self.assertEqual(before, db.execute("SELECT data FROM runs WHERE id='run1'").fetchone()["data"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(self.bpa.read("run1")["reports"], [dto])
        self.assertFalse(self.azure.http.request.call_args.kwargs["allow_redirects"])

    def test_no_report_does_not_infer_zero_findings_pass(self):
        dto = self.collect(response(table()))
        self.assertEqual(dto["status"], "no-report")
        self.assertFalse(dto["completeness"]["complete"])
        self.assertIsNone(dto["assessmentTime"])

    def test_missing_workspace_is_not_configured_without_querying_another_source(self):
        self.azure.arm.side_effect = None
        dto = self.collect()
        self.assertEqual(dto["status"], "not-configured")
        self.assertEqual(dto["error"]["code"], "WorkspaceNotConfigured")
        self.azure.http.request.assert_not_called()

    def test_upstream_outcomes(self):
        for code, status in ((401, "access-denied"), (403, "access-denied"), (404, "unavailable"), (500, "unavailable")):
            with self.subTest(code=code):
                dto = self.collect(response(status=code))
                self.assertEqual(dto["status"], status)
                self.assertFalse(dto["completeness"]["complete"])

    def test_scope_and_recorded_assess_gates_before_azure(self):
        for change in ({"archived": True}, {"previewSnapshot": {}}, {"stages": {}}, {"targets": []},
                       {"kind": "read-only-assessment-case"}):
            with self.subTest(change=change):
                self.store.save({**self.run, **change})
                with self.assertRaises(GateError):
                    self.bpa.collect("run1", RID)
        self.azure.discover.assert_not_called()
        self.store.save(self.run)
        self.azure.discover.return_value["instances"] = [{**self.instance, "host": "another-host"}]
        with self.assertRaises(GateError):
            self.bpa.collect("run1", RID)
        self.azure.http.request.assert_not_called()

    def test_read_is_persisted_only_with_resolved_targets(self):
        result = self.bpa.read("run1")
        self.assertEqual(result["targets"][0]["resourceId"], RID)
        self.assertTrue(result["collectionAllowed"])
        self.azure.discover.assert_not_called()
        self.azure.http.request.assert_not_called()

    def test_row_limit_never_claims_complete_query(self):
        dto = self.collect(response(self.summary(MAX_ROWS + 1)), response(self.findings(MAX_ROWS + 1)))
        self.assertTrue(dto["completeness"]["truncated"])
        self.assertFalse(dto["completeness"]["complete"])
        self.assertFalse(dto["completeness"]["queryComplete"])
        self.assertEqual(len(dto["findings"]), MAX_ROWS)

    def test_oversized_response_is_incomplete(self):
        oversized = response()
        oversized.iter_content.return_value = [b"x" * (MAX_BYTES + 1)]
        dto = self.collect(oversized)
        self.assertTrue(dto["completeness"]["truncated"])
        self.assertFalse(dto["completeness"]["complete"])

    def test_findings_schema_and_secrets_not_persisted_as_complete(self):
        dto = self.collect(response(self.summary()), response(self.findings(message="Password=secret;Server=db")))
        self.assertEqual(dto["findings"][0]["message"], "[Sensitive content omitted]")
        self.assertNotIn("secret", json.dumps(dto))

    def test_invalid_summary_cannot_be_complete(self):
        for values in (["not-a-guid", 1], [REPORT, -1]):
            dto = self.collect(response(table(("reportId", "totalRows"), [values])))
            self.assertEqual(dto["status"], "incomplete")
            self.assertFalse(dto["completeness"]["complete"])

    def test_registration_routes_retrieval_only(self):
        app = Flask(__name__)
        register_bpa(app, self.store, self.azure)
        client = app.test_client()
        self.assertEqual(client.get("/api/runs/run1/bpa").status_code, 200)
        self.azure.http.request.return_value = response(table())
        result = client.post("/api/runs/run1/bpa", json={"resourceId": RID})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["status"], "no-report")

    def test_expert_context_persisted_only_bounded_and_stable_ids(self):
        dto = self.collect(response(self.summary(25)), response(self.findings(25)))
        self.azure.reset_mock()
        context = self.bpa.expert_context("run1")
        self.assertEqual(len(context["checks"]), 21)
        self.assertTrue(context["limits"]["truncated"])
        self.assertEqual(context["checks"][0]["id"], "bpa-" + dto["id"] + "-report")
        self.assertEqual(context["checks"][1]["id"], "bpa-" + dto["id"] + "-finding-1")
        self.assertTrue(all(check["status"] == "unknown" for check in context["checks"]))
        self.azure.discover.assert_not_called()
        self.azure.http.request.assert_not_called()

    def test_app_routes_preserve_auth_csrf_and_execution_disabled(self):
        from app import create_app
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "bpa-test-password", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, self.azure)
        client = app.test_client()
        route = "/api/runs/run1/bpa"
        self.assertEqual(client.get(route).status_code, 401)
        headers = {"Authorization": "Basic b3BlcmF0b3I6YnBhLXRlc3QtcGFzc3dvcmQ="}
        self.assertEqual(client.get(route, headers=headers).status_code, 200)
        self.assertEqual(client.post(route, json={"resourceId": RID}, headers=headers).status_code, 403)
        with client.session_transaction() as session:
            session["csrf"] = "bpa-test-csrf"
        headers["X-CSRF-Token"] = "bpa-test-csrf"
        self.azure.http.request.return_value = response(table())
        result = client.post(route, json={"resourceId": RID}, headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["status"], "no-report")

    def configure_workspace(self):
        source = self.azure.arm.return_value
        workspace = ("/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/demo/"
                     "providers/Microsoft.OperationalInsights/workspaces/bpa")
        def arm(method, url):
            if "/extensions/" in url:
                return {"properties": {"settings": {"AssessmentSettings": {"WorkspaceResourceId": workspace}}}}
            if "/workspaces/" in url:
                return {"properties": {"customerId": "55555555-5555-4555-8555-555555555555"}}
            return source
        self.azure.arm.side_effect = arm

    def test_workspace_is_primary_without_arc_report_call_or_completed_assessment_claim(self):
        self.configure_workspace()
        summary = {"tables": [{"columns": [{"name": "reportId"}, {"name": "totalRows"},
                                            {"name": "assessmentTime"}, {"name": "lastIngest"}],
                               "rows": [[REPORT, 1, "2026-12-08T13:22:39Z", "2026-12-08T13:23:00Z"]]}]}
        findings = {"tables": [{"columns": [{"name": "ruleId"}, {"name": "message"}, {"name": "severity"},
                                             {"name": "rawRecordHash"}],
                                "rows": [["Backup", "Review database backups, including \"quoted\" targets", "2", "a" * 64]]}]}
        before = self.store.get("run1")
        dto = self.collect(response(summary), response(findings))
        self.assertEqual(dto["source"], "Azure Log Analytics BPA CSV records")
        self.assertEqual(dto["reportId"], REPORT)
        self.assertEqual(dto["status"], "incomplete")
        self.assertTrue(dto["completeness"]["queryComplete"])
        self.assertFalse(dto["completeness"]["complete"])
        self.assertFalse(dto["provenance"]["assessmentCompletionVerified"])
        self.assertEqual(dto["findings"][0]["severity"], "2")
        self.assertIn('"quoted"', dto["findings"][0]["message"])
        self.assertEqual(dto["provenance"]["rawArtifactHash"]["records"], 1)
        self.assertEqual(len(dto["provenance"]["rawArtifactHash"]["value"]), 64)
        self.assertEqual(self.store.get("run1"), before)
        self.assertEqual(dto["provenance"]["retrievalMethod"], "configured-log-analytics-workspace")
        self.assertNotIn("nativeReportApiStatus", dto["provenance"])
        self.assertEqual(self.azure.http.request.call_count, 2)
        self.assertTrue(all(call.args[0] == "GET" and "getBestPracticesAssessment" not in call.args[1]
                            for call in self.azure.arm.call_args_list))
        for call in self.azure.http.request.call_args_list:
            self.assertTrue(call.args[1].startswith("https://api.loganalytics.azure.com/v1/workspaces/"))
            self.assertNotIn("getBestPracticesAssessment", call.args[1])
            query = call.kwargs["json"]["query"]
            self.assertIn('tostring(f[11]) =~ "MSSQLSERVER"', query)
            self.assertIn('tostring(f[7]) =~ "source"', query)
            self.assertIn('startswith "source:"', query)
            self.assertIn("ago(7d)", query)
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_csv_workspace_access_denied_is_not_no_report(self):
        self.configure_workspace()
        dto = self.collect(response(status=403))
        self.assertEqual(dto["status"], "access-denied")
        self.assertEqual(dto["error"]["code"], "LogAnalyticsHTTP403")
        self.assertEqual(dto["error"]["requiredAction"], "Microsoft.OperationalInsights/workspaces/query/read")
        self.assertIn("workspaces/bpa", dto["error"]["requiredScope"])

    def test_csv_partial_query_response_is_not_complete(self):
        self.configure_workspace()
        dto = self.collect(response({"error": {"code": "PartialError"}, "tables": []}))
        self.assertEqual(dto["status"], "incomplete")
        self.assertFalse(dto["completeness"]["complete"])

    def test_csv_counts_must_match_to_claim_complete_query(self):
        self.configure_workspace()
        summary = {"tables": [{"columns": [{"name": "reportId"}, {"name": "totalRows"}],
                               "rows": [[REPORT, 2]]}]}
        findings = {"tables": [{"columns": [{"name": "ruleId"}], "rows": [["Backup"]]}]}
        dto = self.collect(response(summary), response(findings))
        self.assertFalse(dto["completeness"]["queryComplete"])
        self.assertFalse(dto["completeness"]["complete"])
        self.assertEqual(dto["completeness"]["totalRows"], 2)

    def test_csv_workspace_cannot_escape_validated_subscription(self):
        source = self.azure.arm.return_value
        self.azure.arm.side_effect = [source, {"properties": {"settings": {"AssessmentSettings": {
            "WorkspaceResourceId": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/demo/"
                                   "providers/Microsoft.OperationalInsights/workspaces/other"}}}}]
        dto = self.collect()
        self.assertEqual(dto["status"], "incomplete")
        self.azure.http.request.assert_not_called()

    def test_explicit_report_id_is_scoped_in_both_workspace_queries(self):
        dto = self.collect(response(self.summary()), response(self.findings()), report_id=REPORT)
        self.assertEqual(dto["reportId"], REPORT)
        for call in self.azure.http.request.call_args_list:
            self.assertIn(f'where reportId == "{REPORT}"', call.kwargs["json"]["query"])

    def test_api_rejects_live_collection_for_read_only_assessment_case(self):
        from app import create_app
        self.store.save({**self.run, "kind": "read-only-assessment-case"})
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "", "WEBSITE_SITE_NAME": ""}):
            app = create_app(self.store, self.azure)
        client = app.test_client()
        with client.session_transaction() as session:
            session["csrf"] = "case-test"
        route = "/api/runs/run1/bpa"
        self.assertFalse(client.get(route).json["collectionAllowed"])
        result = client.post(route, json={"resourceId": RID}, headers={"X-CSRF-Token": "case-test"})
        self.assertEqual(result.status_code, 409)
        self.assertIn("Read-only assessment cases", result.json["error"])
        self.azure.discover.assert_not_called()
        self.azure.http.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
