import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from arc_features import ArcFeatures
from azure_reads import ARM
from engine_factory import Factory, Store
from factory import knowledge_pack
from test_monitoring import ENGINE, MACHINE, RULE, WORKSPACE, response

PLAN = "/subscriptions/" + ENGINE.split("/")[2] + "/providers/Microsoft.Security/pricings/SqlServerVirtualMachines"


class ArcFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.azure = Mock()
        self.azure.credential.get_token.return_value.token = "not-a-real-token"
        self.azure.http.request.side_effect = self.upstream
        self.snapshot = {"instances": [{"id": ENGINE, "name": "source", "machineResourceId": MACHINE,
            "instanceName": "MSSQLSERVER", "os": "Windows"}],
            "machines": [{"id": MACHINE, "name": "source"}], "services": [], "paginationComplete": True}
        self.properties = {"serviceType": "Engine", "containerResourceId": MACHINE, "instanceName": "MSSQLSERVER",
            "licenseType": "Paid", "edition": "Standard", "bestPracticesAssessment": {
                "enabled": True, "schedule": {"enabled": True, "cronTrigger": {"expression": "0 0 * * 0"}}},
            "backupPolicy": {"retentionPeriodDays": 7, "fullBackupDays": 7,
                             "differentialBackupHours": 24, "transactionLogBackupMinutes": 5},
            "monitoring": {"enabled": True}, "clientConnection": {"enabled": False},
            "migration": {"assessment": {"enabled": True}}, "azureDefenderStatus": "Unknown"}
        self.extensions = [
            {"properties": {"publisher": "Microsoft.AzureData", "type": "WindowsAgent.SqlServer",
                            "provisioningState": "Succeeded", "settings": {
                                "LicenseType": "LicenseOnly", "protectedValue": "must-not-retain",
                                "AssessmentSettings": {"WorkspaceResourceId": WORKSPACE}}}},
            {"properties": {"publisher": "Microsoft.Azure.Monitor", "type": "AzureMonitorWindowsAgent",
                            "provisioningState": "Succeeded"}}]

    def upstream(self, method, url, **kwargs):
        self.assertEqual(method, "GET")
        self.assertTrue(url.startswith(ARM + "/"))
        self.assertFalse(kwargs["allow_redirects"])
        path = url.removeprefix(ARM).split("?")[0]
        if path == ENGINE:
            return response({"id": ENGINE, "properties": self.properties})
        if path == MACHINE:
            return response({"id": MACHINE, "properties": {"agentUpgrade": {"enableAutomaticUpgrade": False},
                "osProfile": {"windowsConfiguration": {"patchSettings": {"assessmentMode": "AutomaticByPlatform"}}}}})
        if path == MACHINE + "/extensions":
            return response({"value": self.extensions})
        if path.endswith("/dataCollectionRuleAssociations"):
            return response({"value": [{"properties": {"dataCollectionRuleId": RULE}}]})
        if path == RULE:
            return response({"id": RULE, "properties": {"provisioningState": "Succeeded",
                "dataSources": {}, "dataFlows": [{"streams": ["Microsoft-OtelPerfMetrics"]}],
                "destinations": {"monitoringAccounts": [{"name": "metrics"}]}}})
        if path.endswith("/guestConfigurationAssignments"):
            return response({"value": [{"name": "MachineInventoryFeature", "properties": {"complianceStatus": "Compliant"}}]})
        if path == PLAN:
            return response({"id": PLAN, "properties": {"pricingTier": "Standard", "resourcesCoverageStatus": "FullyCovered"}})
        raise AssertionError("Unexpected read: " + url)

    def collect(self):
        return ArcFeatures(self.azure).inventory(self.snapshot)

    def rows(self, result, kind="instances"):
        return {row["id"]: row for row in result[kind][0]["arcFeatures"]["features"]}

    def test_inventory_reports_bpa_backup_and_distinct_features_without_changing_input(self):
        before = copy.deepcopy(self.snapshot)
        report = self.collect()
        rows = self.rows(report)
        self.assertEqual(rows["bpa"]["state"], "enabled")
        self.assertTrue(rows["bpa"]["facts"]["scheduleEnabled"])
        self.assertEqual(rows["backup"]["state"], "enabled")
        self.assertEqual(rows["backup"]["facts"]["retentionPeriodDays"], 7)
        self.assertEqual(rows["connections"]["state"], "disabled")
        self.assertEqual(rows["migration"]["state"], "enabled")
        self.assertEqual(rows["sql-defender"]["state"], "unknown")
        host = self.rows(report, "machines")
        self.assertEqual(host["ama"]["state"], "provisioned")
        self.assertEqual(host["cti"]["state"], "not-observed")
        self.assertEqual(host["patching"]["state"], "enabled")
        self.assertEqual(host["agent-upgrade"]["state"], "disabled")
        self.assertEqual(host["guest-configuration"]["facts"]["nativeMachineInventory"][0]["complianceStatus"], "Compliant")
        self.assertTrue(host["data-collection"]["facts"]["rules"][0]["azureMonitorWorkspaceDestination"])
        self.assertIn("not verified protection", host["defender-plan"]["limitations"])
        self.assertNotIn("must-not-retain", json.dumps(report))
        self.assertEqual(self.snapshot, before)
        self.azure.guest.assert_not_called()
        self.azure.arm.assert_not_called()

    def test_missing_null_disabled_and_ineligible_are_not_conflated(self):
        del self.properties["bestPracticesAssessment"]
        self.properties["backupPolicy"] = None
        self.properties.update(licenseType="Free", edition="Developer")
        rows = self.rows(self.collect())
        self.assertEqual(rows["bpa"]["state"], "not-returned")
        self.assertEqual(rows["backup"]["state"], "not-reported")
        self.assertEqual(rows["bpa"]["eligibility"]["state"], "ineligible")
        self.assertEqual(rows["sql-monitoring"]["state"], "enabled")
        self.assertEqual(rows["sql-monitoring"]["eligibility"]["state"], "ineligible")
        self.properties.update(bestPracticesAssessment={"enabled": False}, backupPolicy={"retentionPeriodDays": 0})
        rows = self.rows(self.collect())
        self.assertEqual(rows["bpa"]["state"], "disabled")
        self.assertEqual(rows["backup"]["state"], "disabled")
        self.assertIn("other backups", rows["backup"]["limitations"])
        for invalid in (True, "7", -1, 36):
            self.properties["backupPolicy"] = {"retentionPeriodDays": invalid}
            self.assertEqual(self.rows(self.collect())["backup"]["state"], "unknown")

    def test_migration_or_host_workspace_never_implies_bpa_is_enabled(self):
        self.properties["bestPracticesAssessment"] = None
        report = self.collect()
        self.assertEqual(self.rows(report)["bpa"]["state"], "not-reported")
        self.assertTrue(self.rows(report, "machines")["sql-extension"]["facts"]["assessmentWorkspaceObserved"])
        self.assertEqual(self.rows(report)["migration"]["state"], "enabled")

    def test_forbidden_reads_and_mismatched_target_preserve_inventory_with_unknowns(self):
        self.azure.http.request.side_effect = lambda *a, **k: response({}, 403)
        report = self.collect()
        self.assertEqual(report["instances"][0]["id"], ENGINE)
        self.assertEqual(self.rows(report)["bpa"]["state"], "unknown")
        self.assertEqual(report["arcFeatureCollection"]["status"], "incomplete")
        self.assertIn("HTTP 403", json.dumps(report["arcFeatureCollection"]["errors"]))
        self.azure.http.request.side_effect = self.upstream
        self.properties["containerResourceId"] = MACHINE + "-other"
        report = self.collect()
        self.assertEqual(self.rows(report)["backup"]["state"], "unknown")
        self.assertIn("binding differs", str(report["arcFeatureCollection"]["errors"]))

    def test_resource_and_time_caps_keep_remaining_rows_explicitly_unknown(self):
        service = ArcFeatures(self.azure)
        service.reader.deadline = time.monotonic() - 1
        report = service.inventory(self.snapshot)
        self.azure.http.request.assert_not_called()
        self.assertEqual(report["arcFeatureCollection"]["status"], "incomplete")
        self.assertIn("limit", report["instances"][0]["arcFeatures"]["errors"][0])
        service = ArcFeatures(self.azure)
        service.reads = 80
        report = service.inventory(self.snapshot)
        self.assertEqual(self.rows(report)["backup"]["state"], "unknown")
        self.azure.http.request.assert_not_called()

    def test_duplicate_machine_scope_and_subscription_plan_reads_are_cached(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["machines"].append(copy.deepcopy(snapshot["machines"][0]))
        report = ArcFeatures(self.azure).inventory(snapshot)
        self.assertEqual(len(report["machines"]), 2)
        paths = [call.args[1] for call in self.azure.http.request.call_args_list]
        self.assertEqual(sum(PLAN in path for path in paths), 1)
        self.assertEqual(sum("/extensions?" in path for path in paths), 1)

    def test_real_discover_worker_and_api_expose_report_but_do_not_create_native_work(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "factory.db")
            self.azure.discover.return_value = self.snapshot
            self.azure.target_inventory.return_value = self.snapshot
            factory = Factory(store, self.azure)
            self.addCleanup(factory.pool.shutdown)
            checks, details = factory.execute_stage("discover", {"kind": "target-instance-upgrade-v1"})
            self.assertEqual(checks[0]["status"], "pass")
            self.assertEqual(self.rows(details)["backup"]["state"], "enabled")
            with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
                app = create_app(store, self.azure)
            self.addCleanup(app.extensions["factory"].pool.shutdown)
            client = app.test_client()
            self.assertEqual(client.get("/api/discovery").status_code, 401)
            result = client.get("/api/discovery", auth=("operator", "test-only"))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(self.rows(result.json)["bpa"]["state"], "enabled")
            self.assertEqual(client.get("/help/machine-configuration-dbatools").status_code, 401)
            guide = client.get("/help/machine-configuration-dbatools", auth=("operator", "test-only"))
            self.assertEqual(guide.status_code, 200)
            self.assertEqual(guide.mimetype, "text/plain")
            self.assertIn(b"not a qualified/deployable package", guide.data)
            self.assertNotIn("machine-configuration-dbatools", knowledge_pack()["contents"])
            self.assertEqual(store.list(), [])
            self.azure.guest.assert_not_called()
            self.azure.execution_lock.assert_not_called()
