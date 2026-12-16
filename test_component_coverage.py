"""Synthetic component metadata only. No guest or cloud commands are executed."""
import copy
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from component_coverage import (
    ComponentCoverage, PHASE_FIELDS, component_context, coverage_view, normalize_inventory, validation_resolved,
)
from engine_factory import Azure, Factory, GateError, SOURCE, Store, TARGET_BUILD
from test_engine_factory import Lab


def fixture_run():
    record = {"id": "a" * 32, "kind": "instance-upgrade-v1", "source": SOURCE, "targetBuild": TARGET_BUILD,
              "targets": [{"server": SOURCE, "instance": "MSSQLSERVER"}], "stages": {}, "analysis": {}}
    lab = Lab()
    record["baseline"] = {"version": lab.version, "componentInventory": lab.components(record)}
    return record


def phase_record(view, key, phase):
    record = {"componentId": key, "phase": phase, "inventoryDigest": view["inventoryDigest"],
              "targetBuild": view["targetBuild"], "owner": "Synthetic DBA",
              "decision": "tested" if phase == "validation" else "reviewed",
              "evidence": {name: "Synthetic evidence reference " + name for name in PHASE_FIELDS[phase]}}
    if phase == "validation":
        record["postInventoryDigest"] = view["postInventoryDigest"]
    return record


def ssis(record):
    record["baseline"]["componentInventory"]["sections"]["agentSteps"]["rows"] = [
        {"jobId": "1" * 36, "jobName": "Synthetic package job", "jobEnabled": 0,
         "stepId": 1, "subsystem": "SSIS", "databaseName": "master"}]
    return record


def post_inventory(record):
    lab = Lab()
    lab.major, lab.version = 16, TARGET_BUILD
    data = copy.deepcopy(record["baseline"]["componentInventory"])
    data["scope"]["engineVersion"] = TARGET_BUILD
    data["capturedAtUtc"], data["completedAtUtc"] = "2020-01-03T03:04:05Z", "2020-01-03T03:05:00Z"
    native_ids = ["live-target-build", "database-integrity", "smoke-transaction", "instance-identity", "component-post-inventory-scope"]
    record["stages"]["validate"] = {"status": "blocked", "details": {"version": TARGET_BUILD, "componentInventory": data,
        "componentValidationGate": {"schemaVersion": 1, "nativeChecksPassed": True, "nativeCheckIds": native_ids}},
        "checks": [*[{"id": name, "status": "pass"} for name in native_ids],
                   {"id": "component-test-acceptance", "status": "fail"}]}
    return record


class ComponentModelTests(unittest.TestCase):
    def test_feature_family_signals_and_external_agent_steps_are_conservative(self):
        examples = [
            ("ssas", "services", {"name": "MSOLAP$SYNTHETIC"}),
            ("ssrs", "services", {"name": "SQLServerReportingServices"}),
            ("ml", "serverProperties", {"name": "IsAdvancedAnalyticsInstalled", "value": 1}),
            ("fulltext", "serverProperties", {"name": "IsFullTextInstalled", "value": 1}),
            ("clr", "assemblies", {"databaseName": "master", "name": "SyntheticAssembly", "permissionSet": "UNSAFE_ACCESS"}),
            ("providers", "odbcDrivers", {"name": "Synthetic driver", "platform": "x64", "versionStatus": "not_collected"}),
            ("thirdparty", "loadedModules", {"name": "synthetic.dll", "company": "Synthetic vendor", "fileVersion": "1.0", "productVersion": "1.0"}),
            ("replication", "databases", {"name": "replication-fixture", "state": "ONLINE", "isPublished": 1}),
        ]
        for key, section, row in examples:
            with self.subTest(component=key):
                record = fixture_run()
                record["baseline"]["componentInventory"]["sections"][section]["rows"].append(row)
                item = next(item for item in coverage_view(record)["components"] if item["id"] == key)
                self.assertEqual(item["detection"], "detected")
                self.assertEqual(item["assessment"], "review_required")
        for subsystem in ("SSIS", "CmdExec", "PowerShell", "ANALYSISCOMMAND"):
            record = fixture_run()
            record["baseline"]["componentInventory"]["sections"]["agentSteps"]["rows"] = [
                {"jobId": "synthetic-job", "subsystem": subsystem, "stepId": 1}]
            view = coverage_view(record)
            self.assertEqual(next(item for item in view["components"] if item["id"] == "agent-integrations")["detection"], "detected")
            self.assertFalse(view["upgradeAllowed"])

    def test_missing_is_unknown_and_detection_is_not_compatibility(self):
        record = fixture_run()
        del record["baseline"]["componentInventory"]
        missing = coverage_view(record)
        self.assertFalse(missing["upgradeAllowed"])
        self.assertTrue(all(item["detection"] == "unknown" for item in missing["components"]))
        view = coverage_view(ssis(fixture_run()))
        self.assertTrue(view["scopeComplete"])
        self.assertFalse(view["upgradeAllowed"])
        self.assertEqual(next(row for row in view["components"] if row["id"] == "ssis")["assessment"], "review_required")

    def test_dqs_mds_block_only_2025_and_hadoop_blocks_2022(self):
        record = fixture_run()
        row = record["baseline"]["componentInventory"]["sections"]["databaseFeatures"]["rows"][0]
        row.update(dqsCatalog=1, mdsCatalog=1)
        view = coverage_view(record)
        self.assertEqual(view["knownBlockers"], [])
        records = [phase_record(view, key, phase) for key in ("dqs", "mds") for phase in ("plan", "recovery")]
        self.assertTrue(coverage_view(record, records)["upgradeAllowed"])
        record["targetBuild"] = "17.0.1000.1"
        view = coverage_view(record)
        self.assertEqual({rule["id"] for rule in view["knownBlockers"]}, {"dqs-removed-sql2025", "mds-removed-sql2025"})
        self.assertFalse(coverage_view(record, [phase_record(view, key, phase) for key in ("dqs", "mds")
                                              for phase in ("plan", "recovery")])["upgradeAllowed"])
        record = fixture_run()
        record["baseline"]["componentInventory"]["sections"]["externalSources"]["rows"] = [
            {"databaseName": "master", "name": "Synthetic Hadoop", "type": "HADOOP", "externalTableCount": 1}]
        self.assertEqual(coverage_view(record)["knownBlockers"][0]["id"], "hadoop-removed-sql2022")

    def test_partial_permission_truncation_and_missing_database_coverage_cannot_be_waived(self):
        for change in ("permission", "truncated", "offline", "missing-properties", "missing-db", "empty-dbs", "limited-visibility"):
            with self.subTest(change=change):
                record = ssis(fixture_run())
                sections = record["baseline"]["componentInventory"]["sections"]
                if change == "permission":
                    sections["services"]["status"] = "permission_denied"
                elif change == "truncated":
                    sections["agentSteps"]["truncated"] = True
                elif change == "offline":
                    sections["databaseFeatures"]["rows"][0]["status"] = "unavailable"
                elif change == "missing-properties":
                    sections["serverProperties"]["rows"] = []
                elif change == "missing-db":
                    sections["databaseFeatures"]["rows"] = []
                elif change == "limited-visibility":
                    next(row for row in sections["serverProperties"]["rows"] if row["name"] == "MetadataSysadmin")["value"] = 0
                else:
                    sections["databases"]["rows"] = sections["databaseFeatures"]["rows"] = []
                view = coverage_view(record)
                reviews = [phase_record(view, key, phase) for key in ("ssis", "agent-integrations")
                           for phase in ("plan", "recovery")]
                self.assertFalse(coverage_view(record, reviews)["upgradeAllowed"])
                self.assertFalse(view["scopeComplete"])

    def test_ssis_metadata_versions_are_compared_beyond_the_display_cap_without_contents(self):
        record = fixture_run()
        sections = record["baseline"]["componentInventory"]["sections"]
        sections["databases"]["rows"].append({**sections["databases"]["rows"][0], "name": "SSISDB"})
        sections["databaseFeatures"]["rows"].append({**sections["databaseFeatures"]["rows"][0],
                                                    "databaseName": "SSISDB", "ssisCatalog": 1})
        sections["ssisPackages"]["rows"] = [
            {"databaseName": "SSISDB", "projectFolder": "SyntheticFolder", "projectName": "SyntheticProject",
             "packageName": f"SyntheticPackage{index}", "projectFormatVersion": 8, "packageFormatVersion": 8,
             "versionMajor": 1, "versionMinor": 0, "versionBuild": 0, "package_data": "never-published"}
            for index in range(40)]
        post_inventory(record)
        record["stages"]["validate"]["details"]["componentInventory"]["sections"]["ssisPackages"]["rows"][-1]["versionBuild"] = 1
        view = coverage_view(record)
        item = next(row for row in view["components"] if row["id"] == "ssis")
        self.assertTrue(view["scopeComplete"])
        self.assertEqual(item["comparison"], "metadata_changed")
        self.assertEqual((item["differentPreRows"], item["differentPostRows"]), (1, 1))
        self.assertTrue(item["signalDisplayTruncated"])
        self.assertEqual(len(item["signals"]), 30)
        self.assertNotIn("never-published", json.dumps(view))
        self.assertFalse(view["validationAccepted"])

    def test_exact_inventory_pair_and_target_binding_preserves_historical_validate(self):
        record = post_inventory(ssis(fixture_run()))
        before = copy.deepcopy(record)
        view = coverage_view(record)
        reviews = [phase_record(view, key, phase) for key in ("ssis", "agent-integrations")
                   for phase in PHASE_FIELDS]
        accepted = coverage_view(record, reviews)
        self.assertTrue(accepted["upgradeAllowed"])
        self.assertTrue(accepted["validationAccepted"])
        self.assertTrue(validation_resolved(record, accepted))
        record["stages"]["validate"]["checks"].insert(0, {"id": "native-integrity", "status": "fail"})
        self.assertFalse(validation_resolved(record, coverage_view(record, reviews)))
        record = copy.deepcopy(before)
        record["stages"]["validate"]["details"]["componentInventory"]["completedAtUtc"] = "2020-01-03T03:06:00Z"
        self.assertFalse(coverage_view(record, reviews)["validationAccepted"])
        self.assertEqual(before["stages"]["validate"]["status"], "blocked")

    def test_new_post_detection_needs_explicit_tests_and_later_blocked_record_wins(self):
        record = post_inventory(fixture_run())
        record["stages"]["validate"]["details"]["componentInventory"]["sections"]["databaseFeatures"]["rows"][0]["reportCatalog"] = 1
        view = coverage_view(record)
        self.assertFalse(view["validationAccepted"])
        accepted = phase_record(view, "ssrs", "validation")
        self.assertTrue(coverage_view(record, [accepted])["validationAccepted"])
        self.assertFalse(coverage_view(record, [accepted, {**accepted, "decision": "blocked"}])["validationAccepted"])

    def test_normalization_strips_unapproved_fields_and_rejects_bad_bindings_and_shapes(self):
        record = fixture_run()
        raw = record["baseline"]["componentInventory"]
        raw["secretField"] = "never-published"
        raw["sections"]["agentSteps"]["rows"] = [{"jobId": "1", "subsystem": "CmdExec", "command": "never-published"}]
        safe = normalize_inventory(raw, record, record["baseline"]["version"])
        self.assertNotIn("never-published", json.dumps(safe))
        for change in ("host", "run", "instance", "version", "date", "status", "limit", "missing-section", "row"):
            with self.subTest(change=change):
                bad = copy.deepcopy(raw)
                if change in ("host", "run", "instance", "version"):
                    bad["scope"][{"host": "sourceHost", "run": "runId", "instance": "instanceName", "version": "engineVersion"}[change]] = "other"
                elif change == "date":
                    bad["completedAtUtc"] = "2019-01-01T00:00:00Z"
                elif change == "status":
                    bad["sections"]["services"]["status"] = []
                elif change == "limit":
                    bad["sections"]["services"]["limit"] = 1000
                elif change == "missing-section":
                    del bad["sections"]["assemblies"]
                else:
                    bad["sections"]["services"]["rows"] = [{}]
                with self.assertRaises(GateError):
                    normalize_inventory(bad, record, record["baseline"]["version"])

    def test_ai_context_is_bounded_and_excludes_references_and_owner(self):
        record = ssis(fixture_run())
        view = coverage_view(record)
        review = {**phase_record(view, "ssis", "plan"), "owner": "Never supplied owner"}
        context = component_context(coverage_view(record, [review]))
        self.assertNotIn("Never supplied owner", json.dumps(context))
        self.assertNotIn("Synthetic evidence reference", json.dumps(context))
        self.assertIn("operatorAttestations", json.dumps(context))
        azure = Azure.__new__(Azure)
        record["stages"]["assess"] = {"status": "passed", "checks": [{"id": "native", "status": "pass"}]}
        result = azure._stage_context({**record, "componentCoverage": coverage_view(record, [review])}, "assess")
        self.assertTrue(any(check["id"] == "component-ssis" for check in result["checks"]))
        self.assertLessEqual(len(result["checks"]), 100)


class ComponentReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "components.db")
        from test_engine_factory import selected_run
        draft = selected_run(self.store)
        self.record = ssis(fixture_run())
        self.record.update({key: draft[key] for key in ("id", "created", "kind", "source", "targets", "selection")})
        self.record["baseline"]["componentInventory"]["scope"]["runId"] = draft["id"]
        self.store.save(self.record)
        self.service = ComponentCoverage(self.store)

    def test_append_only_sidecar_does_not_mutate_run_and_stale_review_cannot_unlock(self):
        before = self.store.get(self.record["id"])
        view = self.service.get(self.record["id"])
        self.service.review(self.record["id"], phase_record(view, "ssis", "plan"), "authenticated-operator")
        after = self.service.get(self.record["id"])
        self.assertEqual(after["reviewHistoryCount"], 1)
        self.assertEqual(after["reviewHistory"][0]["recordType"], "operator-attestation")
        self.assertEqual(self.store.get(self.record["id"]), before)
        self.assertEqual(self.store.jobs(self.record["id"]), [])
        self.record["baseline"]["componentInventory"]["completedAtUtc"] = "2020-01-02T03:06:00Z"
        self.store.save(self.record)
        with self.assertRaises(GateError):
            self.service.review(self.record["id"], phase_record(view, "ssis", "recovery"), "operator")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store.connect() as db:
                db.execute("DELETE FROM runs WHERE id=?", (self.record["id"],))

    def test_strict_specific_review_no_blanket_override_secrets_or_running_job(self):
        view = self.service.get(self.record["id"])
        body = phase_record(view, "ssis", "plan")
        for change in ({"componentId": "all"}, {"phase": "all"}, {"decision": "approve"},
                       {"targetBuild": "17.0.1.1"}, {"inventoryDigest": "0" * 64},
                       {"evidence": {}}, {"owner": ""}, {"extra": True},
                       {"evidence": {**body["evidence"], "planRef": "password=not-a-credential-reference"}}):
            with self.subTest(change=change), self.assertRaises(GateError):
                self.service.review(self.record["id"], {**body, **change}, "operator")
        with self.assertRaises(GateError):
            self.service.review(self.record["id"], phase_record(view, "ssis", "validation"), "operator")
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       ("job", self.record["id"], "upgrade", "running", "2020-01-02T00:00:00Z"))
        with self.assertRaises(GateError):
            self.service.review(self.record["id"], body, "operator")
        self.assertEqual(self.service.get(self.record["id"])["reviewHistoryCount"], 0)

    def test_readonly_and_uncertain_run_records_keep_native_journal_unchanged(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       ("job", self.record["id"], "upgrade", "uncertain", "2020-01-02T00:00:00Z"))
        before_jobs = self.store.jobs(self.record["id"])
        view = self.service.get(self.record["id"])
        self.service.review(self.record["id"], phase_record(view, "ssis", "plan"), "operator")
        self.assertEqual(self.store.jobs(self.record["id"]), before_jobs)
        self.record["archived"] = True
        self.store.save(self.record)
        self.assertFalse(self.service.get(self.record["id"])["reviewAllowed"])
        with self.assertRaises(GateError):
            self.service.review(self.record["id"], phase_record(view, "ssis", "recovery"), "operator")

    def test_upgrade_is_blocked_before_guest_then_allowed_only_with_specific_records(self):
        lab = Lab()
        factory = Factory(self.store, lab)
        self.addCleanup(factory.pool.shutdown)
        self.record["stages"]["prepare"] = {"status": "passed"}
        self.store.save(self.record)
        with self.assertRaisesRegex(GateError, "Component upgrade gate"):
            factory.submit(self.record["id"], "upgrade", approved=True)
        self.assertEqual(lab.calls, [])
        with self.assertRaisesRegex(GateError, "Component upgrade gate"):
            factory.execute_stage("upgrade", self.record)
        view = self.service.get(self.record["id"])
        for key in ("ssis", "agent-integrations"):
            for phase in ("plan", "recovery"):
                self.service.review(self.record["id"], phase_record(view, key, phase), "operator")
        self.assertTrue(self.service.get(self.record["id"])["upgradeAllowed"])
        self.assertEqual(lab.calls, [], "Owner metadata records must never execute guest work")

    def test_signoff_resolves_only_attested_component_item_without_rewriting_validate_or_guest_calls(self):
        post_inventory(self.record)
        self.record["checkpoint"] = {"snapshot": "/snapshot/synthetic-lab-only"}
        self.store.save(self.record)
        before = copy.deepcopy(self.record["stages"]["validate"])
        view = self.service.get(self.record["id"])
        lab = Lab()
        factory = Factory(self.store, lab)
        self.addCleanup(factory.pool.shutdown)
        with self.assertRaises(GateError):
            factory.submit(self.record["id"], "signoff", approved=True)
        for key in ("ssis", "agent-integrations"):
            for phase in PHASE_FIELDS:
                self.service.review(self.record["id"], phase_record(view, key, phase), "operator")
        factory.submit(self.record["id"], "signoff", approved=True)
        factory.pool.submit(lambda: None).result(timeout=5)
        saved = self.store.get(self.record["id"])
        self.assertEqual(saved["stages"]["signoff"]["status"], "passed")
        self.assertEqual(saved["stages"]["validate"], before)
        self.assertEqual(lab.calls, [])
        self.assertTrue(saved["stages"]["signoff"]["details"]["componentAcceptance"]["components"][0]["operatorRecordIds"]["validation"])

    def test_http_auth_csrf_readonly_execution_and_no_cloud_calls(self):
        from app import create_app
        azure = Mock()
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "WEBSITE_SITE_NAME": "",
                                      "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, azure)
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        client = app.test_client()
        url = f"/api/runs/{self.record['id']}/components"
        self.assertEqual(client.get(url).status_code, 401)
        auth = ("operator", "test-only")
        client.get("/", auth=auth)
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf"]}
        view = client.get(url, auth=auth).json
        body = phase_record(view, "ssis", "plan")
        self.assertEqual(client.post(url + "/reviews", json=body, auth=auth).status_code, 403)
        response = client.post(url + "/reviews", json=body, auth=auth, headers=headers)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["reviewHistoryCount"], 1)
        self.assertEqual(azure.mock_calls, [])
        projected = client.get(f"/api/runs/{self.record['id']}", auth=auth).json
        self.assertIn("componentCoverage", projected)
        self.assertIn("queryLatencyComparison", projected)
        self.assertEqual(self.store.get(self.record["id"]), self.record)


class ComponentCollectorTests(unittest.TestCase):
    def test_windows_powershell_mock_collector_obeys_python_contract(self):
        executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not executable.exists():
            self.skipTest("Windows PowerShell collector contract requires Windows.")
        script = Path(__file__).parent / "scripts" / "test-component-evidence.ps1"
        completed = subprocess.run([str(executable), "-NoProfile", "-NonInteractive", "-File", str(script),
                                    "-Json", "-SourceHost", SOURCE],
                                   check=True, capture_output=True, text=True, timeout=30)
        raw = json.loads(completed.stdout)
        record = fixture_run()
        normalized = normalize_inventory(raw, record, record["baseline"]["version"])
        record["baseline"]["componentInventory"] = normalized
        view = coverage_view(record)
        self.assertTrue(view["scopeComplete"])
        detected = {item["id"] for item in view["components"] if item["detection"] == "detected"}
        self.assertTrue({"ssis", "agent-integrations", "providers"}.issubset(detected))
        source = (script.parent / "component-evidence.ps1").read_text()
        self.assertNotIn("Win32_Product", source)
        self.assertNotIn("UninstallString", source)
        self.assertNotIn("sys.sql_modules", source)


if __name__ == "__main__":
    unittest.main()
