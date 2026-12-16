import copy
import json
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from arc_features import ArcFeatures
from azure_reads import ARM, AzureReads
from factory import GateError
from engine_factory import Factory, Store
from machine_configuration import API, NAME, REASON, VERSION, observation
import test_arc_features
from test_monitoring import MACHINE, response

ASSIGNMENT = MACHINE + "/providers/Microsoft.GuestConfiguration/guestConfigurationAssignments/" + NAME
REPORT = ASSIGNMENT + "/reports/33333333-3333-4333-8333-333333333333"


class MachineConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.clock = datetime.now(timezone.utc)
        self.payload = {"schemaVersion": "1", "packageVersion": VERSION, "complete": True,
            "roots": ["ProgramFiles-WindowsPowerShell", "ProgramFiles-PowerShell"],
            "runtimeVersion": "7.1.3", "architecture": "x64", "account": "LocalSystem",
            "versions": ["2.1.0", "2.5.0"], "approvedVersions": ["2.5.0"],
            "dependencyVersions": ["2025.1.1"]}
        self.assignment = {"name": NAME, "id": ASSIGNMENT, "properties": {
            "guestConfiguration": {"name": NAME, "version": VERSION, "assignmentType": "Audit"},
            "provisioningState": "Succeeded", "complianceStatus": "Compliant", "latestReportId": REPORT}}
        self.report = {"id": REPORT, "properties": {
            "assignment": {"name": NAME, "configuration": {"name": NAME, "version": VERSION}},
            "vm": {"id": MACHINE}, "endTime": self.clock.isoformat(), "complianceStatus": "Compliant",
            "details": {"complianceStatus": "Compliant", "resources": []}}}
        self.errors = []
        self.read = Mock(side_effect=lambda path: self.report)

    def collect(self, assignments=None, status="Connected"):
        self.report["properties"]["details"]["resources"] = [{
            "reasons": [{"code": REASON, "phrase": json.dumps(self.payload)}]}]
        return observation(MACHINE, assignments if assignments is not None else [self.assignment],
                           {"status": status}, self.read, self.errors, self.clock)

    def noncompliant(self):
        self.assignment["properties"]["complianceStatus"] = "NonCompliant"
        self.report["properties"]["complianceStatus"] = "NonCompliant"
        self.report["properties"]["details"]["complianceStatus"] = "NonCompliant"

    def test_real_report_shape_multiple_versions_and_execution_context(self):
        result = self.collect()
        self.assertEqual(result["state"], "present")
        self.assertEqual(result["facts"]["versions"], ["2.1.0", "2.5.0"])
        self.assertEqual(result["facts"]["account"], "LocalSystem")
        self.assertEqual(result["facts"]["reportResourceId"], REPORT)
        self.read.assert_called_once_with(REPORT + "?api-version=" + API)
        self.assertIn("not the executor", result["limitations"])
        self.payload["account"] = "other"
        self.assertEqual(self.collect()["facts"]["account"], "other")
        del self.assignment["properties"]["guestConfiguration"]["version"]
        del self.report["properties"]["assignment"]["configuration"]["version"]
        self.assertEqual(self.collect()["state"], "present", "Azure custom content version is not authoritative.")
        self.assignment["properties"]["guestConfiguration"]["assignmentType"] = None
        self.assertEqual(self.collect()["state"], "pending")

    def test_absent_version_dependency_and_failed_are_distinct(self):
        self.noncompliant()
        for change, state in (({"versions": []}, "not-found-in-scope"),
                              ({"versions": ["1.0.0"]}, "version-not-qualified"),
                              ({"versions": ["2.5.0"], "dependencyVersions": []}, "dependencies-not-qualified"),
                              ({"complete": False}, "failed-assessment")):
            with self.subTest(state=state):
                self.payload.update(change)
                self.assertEqual(self.collect()["state"], state)

    def test_supported_policy_generator_suffix_retains_exact_assignment_report_binding(self):
        name = NAME + "$pidik33pnud5dqp6"
        assignment_id = ASSIGNMENT.rsplit("/", 1)[0] + "/" + name
        report_id = assignment_id + "/reports/33333333-3333-4333-8333-333333333333"
        self.assignment.update(name=name, id=assignment_id)
        self.assignment["properties"]["latestReportId"] = report_id
        self.report["id"] = report_id
        self.report["properties"]["assignment"]["name"] = name
        result = self.collect()
        self.assertEqual(result["state"], "present")
        self.assertEqual(result["facts"]["assignmentResourceId"], assignment_id)
        self.read.assert_called_once_with(report_id + "?api-version=" + API)
        self.report["properties"]["assignment"]["name"] = NAME
        self.assertEqual(self.collect()["state"], "unknown")
        self.report["properties"]["assignment"]["name"] = name
        self.assignment["properties"]["latestReportId"] = REPORT
        self.read.reset_mock()
        self.assertEqual(self.collect()["state"], "unknown")
        self.read.assert_not_called()

    def test_multiple_or_unrecognized_package_assignments_are_not_silently_unassigned(self):
        self.assertEqual(self.collect([self.assignment, copy.deepcopy(self.assignment)])["state"], "unknown")
        for name in (NAME + "$pidshort", NAME + "/reports/other", NAME + "$pid" + "a" * 14):
            with self.subTest(name=name):
                self.assignment["name"] = name
                self.assertEqual(self.collect()["state"], "unknown")
        self.read.assert_not_called()

    def test_arc_composite_report_id_is_bound_to_the_exact_assignment_name(self):
        for name in (NAME, NAME + "$pidik33pnud5dqp6"):
            with self.subTest(name=name):
                assignment_id = ASSIGNMENT.rsplit("/", 1)[0] + "/" + name
                report_prefix = assignment_id + "/reports/33333333-3333-4333-8333-333333333333_"
                report_id = report_prefix + name.lower()
                self.assignment.update(name=name, id=assignment_id)
                self.assignment["properties"]["latestReportId"] = report_id
                self.report["id"] = report_id
                self.report["properties"]["assignment"]["name"] = name
                self.read.reset_mock()
                self.assertEqual(self.collect()["state"], "present")
                self.read.assert_called_once_with(report_id + "?api-version=" + API)
                for suffix in ("other-assignment", name + "-other", name + "/extra", name + "?api-version=other"):
                    self.assignment["properties"]["latestReportId"] = report_prefix + suffix
                    self.read.reset_mock()
                    self.assertEqual(self.collect()["state"], "unknown")
                    self.read.assert_not_called()

    def test_missing_pending_failure_exemption_and_disconnected_do_not_prove_absence(self):
        self.assertEqual(self.collect([])["state"], "not-assigned")
        for change, state in (({"latestReportId": None, "complianceStatus": "Pending"}, "pending"),
                              ({"provisioningState": "Failed"}, "failed-assessment"),
                              ({"provisioningState": "Succeeded", "complianceStatus": "Exempt"}, "unknown")):
            with self.subTest(state=state):
                self.assignment["properties"].update(change)
                self.assertEqual(self.collect()["state"], state)
        self.assignment["properties"].update(complianceStatus="Compliant", latestReportId=REPORT)
        self.assertEqual(self.collect(status="Disconnected")["state"], "agent-unavailable")
        self.read.assert_not_called()
        errors = []
        self.assertEqual(observation(MACHINE, None, {}, self.read, errors)["state"], "unknown")
        self.assertTrue(errors)

    def test_age_comes_from_report_not_inventory_refresh(self):
        self.report["properties"]["endTime"] = (self.clock - timedelta(hours=25)).isoformat()
        result = self.collect()
        self.assertEqual(result["state"], "stale")
        self.assertEqual(result["facts"]["lastReportedOutcome"], "present")
        self.assertEqual(result["facts"]["ageSeconds"], 90000)
        for value in (None, "not-time", self.clock.replace(tzinfo=None).isoformat(),
                      (self.clock + timedelta(hours=1)).isoformat()):
            self.report["properties"]["endTime"] = value
            self.assertEqual(self.collect()["state"], "unknown")

    def test_cross_host_package_and_report_identity_are_rejected_before_read(self):
        for value in (REPORT.replace(MACHINE, MACHINE + "-other"), REPORT + "?token=secret",
                      "https://management.azure.com" + REPORT, REPORT + "/extra"):
            self.assignment["properties"]["latestReportId"] = value
            self.assertEqual(self.collect()["state"], "unknown")
        self.read.assert_not_called()
        self.assignment["properties"]["latestReportId"] = REPORT
        self.assignment["properties"]["guestConfiguration"]["assignmentType"] = "ApplyAndMonitor"
        self.assertEqual(self.collect()["state"], "unknown")
        self.read.assert_not_called()

    def test_generic_compliance_no_versions_and_malformed_reasons_stay_unknown(self):
        self.collect()
        for resources in ([], [{"reasons": [{"code": "DSC::RESOURCE::SUCCESS", "phrase": "Success"}]}],
                          [{"reasons": [{"code": REASON, "phrase": "{bad"}]}]):
            self.report["properties"]["details"]["resources"] = resources
            result = observation(MACHINE, [self.assignment], {}, self.read, self.errors, self.clock)
            self.assertEqual(result["state"], "unknown")
            self.assertNotIn("versions", result["facts"])
        for update in ({"schemaVersion": "2"}, {"versions": ["<script>"]}, {"versions": ["2.5.0"] * 33},
                       {"complete": "true"}, {"roots": ["all-users"]}):
            original = copy.deepcopy(self.payload)
            self.payload.update(update)
            self.assertEqual(self.collect()["state"], "unknown")
            self.payload = original
        self.noncompliant()
        self.assertEqual(self.collect()["state"], "unknown", "Compliance alone cannot override detailed observation.")

    def test_report_binding_and_read_error_are_explicit(self):
        self.report["properties"]["vm"]["id"] = MACHINE + "-different"
        self.assertEqual(self.collect()["state"], "unknown")
        self.assertIn("binding mismatch", self.errors[-1]["message"])
        self.report["properties"]["vm"]["id"] = MACHINE
        self.read.side_effect = None
        self.read.return_value = None
        self.assertEqual(self.collect()["state"], "unknown")
        self.assertIn("unavailable", self.errors[-1]["message"])

    def test_arc_host_projection_cached_across_engines_and_historical_copy(self):
        baseline = test_arc_features.ArcFeaturesTests()
        baseline.setUp()
        snapshot = copy.deepcopy(baseline.snapshot)
        snapshot["instances"].append(dict(snapshot["instances"][0], id=snapshot["instances"][0]["id"] + "-second"))
        self.collect()

        def upstream(method, url, **kwargs):
            if url.split("?")[0] == ARM + snapshot["instances"][1]["id"]:
                return response({"id": snapshot["instances"][1]["id"], "properties": baseline.properties})
            if url.split("?")[0] == ARM + ASSIGNMENT.rsplit("/", 1)[0]:
                return response({"value": [self.assignment]})
            if url.split("?")[0] == ARM + REPORT:
                return response(self.report)
            return baseline.upstream(method, url, **kwargs)

        baseline.azure.http.request.side_effect = upstream
        report = ArcFeatures(baseline.azure).inventory(snapshot)
        first, second = report["instances"]
        self.assertEqual(first["dbatoolsAudit"], second["dbatoolsAudit"])
        self.assertEqual(first["dbatoolsAudit"]["state"], "present")
        self.assertEqual(sum(call.args[1].split("?")[0] == ARM + REPORT
                             for call in baseline.azure.http.request.call_args_list), 1)
        retained = copy.deepcopy(report)
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "factory.db")
            selection = copy.deepcopy(snapshot)
            selection.update(collectedAt=self.clock.isoformat(), scope={"subscriptions": [MACHINE.split("/")[2]]})
            selection["instances"][0]["host"] = selection["machines"][0]["name"]
            run = store.create_targets(selection, [selection["instances"][0]["id"]], "16.0.1000.6")[0]
            baseline.azure.target_inventory.return_value = snapshot
            baseline.azure.execution_lock.return_value = nullcontext()
            factory = Factory(store, baseline.azure)
            self.addCleanup(factory.pool.shutdown)
            factory.monitoring = Mock()
            job = store.claim(run["id"], "discover")
            factory._work(run["id"], "discover", job, False, None)
            saved = store.get(run["id"])["stages"]["discover"]
            self.assertEqual(saved["status"], "passed")
            self.assertEqual(saved["details"]["instances"][0]["dbatoolsAudit"]["state"], "present")
            self.payload["versions"] = []
            self.noncompliant()
            self.collect()
            ArcFeatures(baseline.azure).inventory(snapshot)
            self.assertEqual(store.get(run["id"])["stages"]["discover"], saved,
                             "Live refresh must not rewrite persisted Discover evidence.")
        self.payload["versions"] = []
        self.noncompliant()
        self.collect()
        newer = ArcFeatures(baseline.azure).inventory(snapshot)
        self.assertEqual(newer["instances"][0]["dbatoolsAudit"]["state"], "not-found-in-scope")
        self.assertEqual(retained["instances"][0]["dbatoolsAudit"]["state"], "present")
        self.assertNotIn("dbatoolsAudit", snapshot["instances"][0])
        baseline.azure.guest.assert_not_called()

    def test_assignment_pagination_and_throttling_preserve_unknown(self):
        baseline = test_arc_features.ArcFeaturesTests()
        baseline.setUp()
        assignment_list = ARM + ASSIGNMENT.rsplit("/", 1)[0] + "?api-version=" + API
        self.collect()

        def upstream(method, url, **kwargs):
            if url == assignment_list:
                return response({"value": [], "nextLink": assignment_list + "&page=2"})
            if url == assignment_list + "&page=2":
                return response({"value": [self.assignment]})
            if url.split("?")[0] == ARM + REPORT:
                return response(self.report)
            return baseline.upstream(method, url, **kwargs)

        baseline.azure.http.request.side_effect = upstream
        report = ArcFeatures(baseline.azure).inventory(baseline.snapshot)
        self.assertEqual(report["instances"][0]["dbatoolsAudit"]["state"], "present")
        baseline.azure.http.request.side_effect = lambda *args, **kwargs: response({}, 429)
        reader = AzureReads(baseline.azure, float("inf"))
        with self.assertRaisesRegex(GateError, "throttled.*429"):
            reader.list(ASSIGNMENT.rsplit("/", 1)[0] + "?api-version=" + API)

    def test_duplicate_names_on_different_hosts_never_join(self):
        baseline = test_arc_features.ArcFeaturesTests()
        baseline.setUp()
        baseline.snapshot["instances"][0]["machineResourceId"] = MACHINE + "-other"
        report = ArcFeatures(baseline.azure).inventory(baseline.snapshot)
        self.assertEqual(report["instances"][0]["dbatoolsAudit"]["state"], "unknown")
        self.assertNotIn("machineResourceId", report["instances"][0]["dbatoolsAudit"]["facts"])


if __name__ == "__main__":
    unittest.main()
