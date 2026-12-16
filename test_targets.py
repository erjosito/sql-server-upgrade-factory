import copy
import hashlib
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from configuration import Configuration, render_guest
from engine_factory import Azure, Factory, GateError, Store, TARGET_BUILD, recovery_ready
from targets import TARGET_KIND, assignment, target_runs
from test_engine_factory import Lab


def inventory():
    rows, machines = [], []
    for subscription in ("11111111-1111-4111-8111-111111111111", "33333333-3333-4333-8333-333333333333"):
        root = f"/subscriptions/{subscription}/resourceGroups/selected"
        machine = root + "/providers/Microsoft.HybridCompute/machines/same-host"
        rows.append({"id": root + "/providers/Microsoft.AzureArcData/sqlServerInstances/same-host",
                     "machineResourceId": machine, "host": "same-host", "instanceName": "MSSQLSERVER",
                     "serviceType": "Engine"})
        machines.append({"id": machine, "name": "same-host"})
    return {"instances": rows, "machines": machines, "services": [], "paginationComplete": True,
            "scope": {"type": "managementGroup", "id": "test"}, "collectedAt": "2026-12-09T10:00:00Z"}


class SelectedLab(Lab):
    def __init__(self):
        super().__init__()
        self.fixture["serverName"] = "same-host"
        self.fixture["fixture"] = []

    def execution_lock(self, run_id, target=None):
        self.lock_target = target
        return nullcontext()

    def target_inventory(self, run):
        from targets import scoped_inventory
        return scoped_inventory(inventory(), assignment(run))

    def components(self, run):
        result = super().components(run)
        result["scope"]["sourceHost"] = run["source"]
        return result

    def owned(self):
        raise AssertionError("Selected execution must not access the pilot VM.")

    def checkpoint(self, run, persist):
        raise AssertionError("Selected execution must not checkpoint a VM.")


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.lab = SelectedLab()
        self.runs = self.store.create_targets(inventory(), [row["id"] for row in inventory()["instances"]], TARGET_BUILD)
        self.factory = Factory(self.store, self.lab)
        self.addCleanup(self.factory.pool.shutdown)

    def do(self, action, approved=False):
        self.factory.submit(self.runs[1]["id"], action, approved)
        self.factory.pool.submit(lambda: None).result(timeout=10)
        return self.store.get(self.runs[1]["id"])

    def test_batch_is_atomic_and_immutable_with_full_cross_subscription_ids(self):
        self.assertEqual(len(self.runs), 2)
        self.assertNotEqual(self.runs[0]["targets"], self.runs[1]["targets"])
        self.assertEqual({row["kind"] for row in self.runs}, {TARGET_KIND})
        ids = [row["id"] for row in inventory()["instances"]]
        for selected in ([ids[0], ids[1] + "missing"], ids * 2, ["same-host"], []):
            with self.assertRaises(GateError):
                self.store.create_targets(inventory(), selected, TARGET_BUILD)
            self.assertEqual(len(self.store.list()), 2)
        for field in ("targets", "source", "kind", "selection", "targetBuild"):
            altered = copy.deepcopy(self.runs[0])
            altered[field] = None
            with self.assertRaisesRegex(GateError, "immutable"):
                self.store.save(altered)

    def test_named_missing_partial_and_remapped_targets_never_fallback(self):
        for field, value in (("instanceName", "NAMED"), ("machineResourceId", None), ("host", "bad';host")):
            snapshot = inventory()
            snapshot["instances"][0][field] = value
            with self.assertRaises(GateError):
                target_runs(snapshot, [snapshot["instances"][0]["id"]], TARGET_BUILD)
        snapshot = inventory()
        snapshot["paginationComplete"] = False
        with self.assertRaises(GateError):
            target_runs(snapshot, [snapshot["instances"][0]["id"]], TARGET_BUILD)
        azure = Azure()
        azure.discover = Mock(return_value=inventory())
        azure.arm = Mock()
        captured = azure.target_inventory(self.runs[1])
        self.assertEqual([row["id"] for row in captured["instances"]], [self.runs[1]["targets"][0]["resourceId"]])
        snapshot = inventory()
        snapshot["instances"][1]["machineResourceId"] = snapshot["machines"][0]["id"]
        azure.discover.return_value = snapshot
        with self.assertRaises(GateError):
            azure.execution_target(self.runs[1])
        azure.arm.assert_not_called()

    @patch.dict(os.environ, {"AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111",
                            "FACTORY_STORAGE_ACCOUNT": "exampleevidence", "FACTORY_EXECUTION_ENABLED": "true"}, clear=True)
    def test_selected_pipeline_without_compute_configuration_or_capabilities_requires_bound_recovery(self):
        config = Configuration.load()
        self.assertEqual((config.compute_group, config.owner, config.location, config.source), ("", "", "", ""))
        for operation in ("owned", "checkpoint", "recover", "compute_action", "power_state", "disk_wait"):
            self.assertFalse(hasattr(Azure, operation), operation + " must not be a controller capability")
        for action in ("discover", "assess", "plan"):
            result = self.do(action)
            self.assertEqual(result["stages"][action]["status"], "passed")
        with self.assertRaisesRegex(GateError, "approval"):
            self.do("prepare")
        result = self.do("prepare", True)
        self.assertEqual(result["stages"]["prepare"]["status"], "passed")
        self.assertNotIn("checkpoint", result)
        with self.assertRaisesRegex(GateError, "recovery readiness"):
            self.do("upgrade", True)
        body = {"approved": True, **{key: "DBA reference" for key in
                                    ("backupEvidence", "restoreTestEvidence", "keyRecoveryEvidence", "recoveryPlan")}}
        approved = self.store.approve_recovery(result["id"], body)
        self.assertTrue(recovery_ready(approved))
        with self.assertRaises(GateError):
            self.store.approve_recovery(result["id"], body)
        changed = copy.deepcopy(approved)
        changed["baseline"]["version"] = "15.0.other"
        self.assertFalse(recovery_ready(changed))
        result = self.do("upgrade", True)
        self.assertEqual(result["stages"]["upgrade"]["status"], "passed", result["stages"]["upgrade"])
        self.assertEqual(self.lab.lock_target, result["targets"][0])
        self.assertEqual(self.lab.calls.count("upgrade"), 1)
        validation = self.do("validate")["stages"]["validate"]
        self.assertEqual(validation["status"], "passed")
        check_ids = {check["id"] for check in validation["checks"]}
        self.assertIn("local-metadata-transaction", check_ids)
        self.assertNotIn("fixture-preserved", check_ids)
        self.assertNotIn("smoke-transaction", check_ids)
        self.assertEqual(self.do("signoff", True)["stages"]["signoff"]["status"], "passed")
        with self.assertRaisesRegex(GateError, "manual"):
            self.do("recover", True)
        self.assertEqual(self.store.get(self.runs[0]["id"])["stages"], {})

    def test_operator_protection_is_exact_target_immutable_and_not_sql_restore_acceptance(self):
        run = self.runs[1]
        body = {"approved": True, "target": run["targets"][0], "actor": "Test operator",
                "changeReference": "TEST-22", "capturedAt": "2026-01-01T00:00:00Z",
                "verifiedAt": "2026-01-01T00:01:00Z", "protectedScope": "OS disk only",
                "evidenceReference": "private/evidence.json", "evidenceSha256": "a" * 64,
                "limitations": "Supplementary cold capture, no SQL restore/off-host/failback qualification",
                "recoveryProcedure": "Customer infrastructure procedure with a separate DBA restore plan"}
        for changed in ({"target": self.runs[0]["targets"][0]}, {"approved": False},
                        {"evidenceSha256": "bad"}, {"verifiedAt": "2026-01-01"},
                        {"capturedAt": "2026-02-01T00:00:00Z"}, {"extra": True}):
            with self.subTest(changed=changed), self.assertRaises(GateError):
                self.store.record_protection(run["id"], {**body, **changed})
        job = self.store.claim(run["id"], "assess")
        with self.assertRaises(GateError):
            self.store.record_protection(run["id"], body)
        self.store.finish(job)
        saved = self.store.record_protection(run["id"], body)
        self.assertFalse(recovery_ready(saved))
        self.assertEqual(saved["infrastructureProtection"]["target"], run["targets"][0])
        self.assertIn("not independently verified", saved["infrastructureProtection"]["verification"])
        self.store.save(run)
        self.assertEqual(self.store.get(run["id"])["infrastructureProtection"], saved["infrastructureProtection"])
        with self.assertRaises(GateError):
            self.store.record_protection(run["id"], body)
        with patch.dict(os.environ, {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, Mock())
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        client = app.test_client()
        route = f"/api/runs/{self.runs[0]['id']}/infrastructure-protection"
        request = {**body, "target": self.runs[0]["targets"][0]}
        auth = ("operator", "test-only")
        self.assertEqual(client.post(route, json=request).status_code, 401)
        self.assertEqual(client.post(route, json=request, auth=auth).status_code, 403)
        client.get("/", auth=auth)
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf"]}
        response = client.post(route, json=request, auth=auth, headers=headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["infrastructureProtection"]["target"], request["target"])
        self.assertNotIn("recoveryReadiness", response.json)

    def test_legacy_prepared_and_partial_runs_keep_evidence_and_never_dispatch(self):
        legacy = self.store.create()
        legacy.update(checkpoint={"state": "ready", "snapshot": "/historical"},
                      stages={"prepare": {"status": "passed"},
                              "upgrade": {"status": "uncertain", "engineSetup": {"setupExit": 3010}}})
        self.store.save(legacy)
        for action in ("discover", "assess", "prepare", "upgrade", "validate", "signoff", "recover"):
            with self.subTest(action=action), self.assertRaisesRegex(GateError, "Legacy pilot"):
                self.factory.submit(legacy["id"], action, True)
        with self.assertRaisesRegex(GateError, "Legacy pilot"):
            self.factory.execution_audit.continuation_source(legacy)
        from diagnostics import Diagnostics
        from connectivity import Connectivity
        for service in (Diagnostics(self.store, self.lab), Connectivity(self.store, self.lab)):
            with self.assertRaisesRegex(GateError, "Legacy pilot"):
                service.capture(legacy["id"])
        self.assertEqual(self.store.get(legacy["id"]), legacy)
        self.assertEqual(self.store.jobs(legacy["id"]), [])
        self.assertEqual(self.lab.calls, [])

    def test_exact_live_resource_binding_is_revalidated_without_compute_access(self):
        run = self.runs[1]
        target = assignment(run)
        azure = Azure()
        azure.discover = Mock(return_value=inventory())
        engine = {"id": target["resourceId"], "properties": {
            "containerResourceId": target["serverResourceId"], "instanceName": "MSSQLSERVER"}}
        machine = {"id": target["serverResourceId"], "location": "westus2", "properties": {"status": "Connected"}}
        azure.arm = Mock(side_effect=[engine, machine])
        self.assertEqual(azure.execution_target(run), (target, machine))
        azure.arm.assert_any_call(
            "GET", "https://management.azure.com" + target["resourceId"] + "?api-version=2024-01-01")
        for call in azure.arm.call_args_list:
            self.assertTrue(call.args[1].startswith("https://management.azure.com/subscriptions/33333333-"))
            self.assertNotIn("Microsoft.Compute", call.args[1])
        for resource, value in (("engine", copy.deepcopy(engine)), ("machine", copy.deepcopy(machine))):
            if resource == "engine":
                value["properties"]["instanceName"] = "OTHER"
                azure.arm.side_effect = [value]
            else:
                value["id"] = inventory()["machines"][0]["id"]
                azure.arm.side_effect = [engine, value]
            with self.assertRaises(GateError):
                azure.execution_target(run)

    def test_machine_leases_isolate_identical_short_names_and_retain_uncertainty(self):
        from engine_factory import UncertainExecution
        azure = Azure()
        storage = Mock()
        container = storage.return_value.get_container_client.return_value
        blob = container.get_blob_client.return_value
        with patch.dict(os.environ, {"FACTORY_STORAGE_ACCOUNT": "exampleevidence"}), \
                patch("engine_factory.BlobServiceClient", storage):
            names = []
            for run in self.runs:
                with azure.execution_lock(run["id"], assignment(run)):
                    names.append(container.get_blob_client.call_args.args[0])
            self.assertNotEqual(*names)
            blob.acquire_lease.return_value.release.reset_mock()
            with self.assertRaises(UncertainExecution) as raised:
                with azure.execution_lock(self.runs[1]["id"], assignment(self.runs[1])):
                    raise UncertainExecution("Lost remote state: https://example.invalid/evidence?sig=private")
            self.assertIn("Lost remote state", str(raised.exception))
            self.assertNotIn("sig=private", str(raised.exception))
            blob.acquire_lease.return_value.release.assert_not_called()

    def test_active_remote_command_blocks_before_any_mutation_or_storage(self):
        run = self.runs[1]
        azure = Azure()
        azure.execution_target = Mock(return_value=(assignment(run), {"location": "westus2"}))
        azure.arm = Mock(return_value={"value": [{"properties": {"instanceView": {"executionState": "Running"}}}]})
        with patch("engine_factory.BlobServiceClient") as storage:
            with self.assertRaisesRegex(GateError, "active or unknown"):
                azure._guest("upgrade", run, {})
        storage.assert_not_called()
        self.assertEqual([call.args[0] for call in azure.arm.call_args_list], ["GET"])

    def test_api_batch_and_single_creation_preserve_auth_csrf_execution_toggle(self):
        azure = Mock()
        azure.discover.return_value = inventory()
        with patch.dict(os.environ, {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, azure)
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        client = app.test_client()
        ids = [item["id"] for item in inventory()["instances"]]
        self.assertEqual(client.post("/api/runs", json={"resourceIds": ids}).status_code, 401)
        auth = ("operator", "test-only")
        client.get("/", auth=auth)
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf"]}
        self.assertEqual(client.post("/api/runs", json={"resourceIds": ids}, auth=auth).status_code, 403)
        response = client.post("/api/runs", json={"resourceIds": ids}, auth=auth, headers=headers)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["kind"], "instance-upgrade-batch-v1")
        self.assertEqual(len(response.json["runs"]), 2)
        selected_rtm = client.post("/api/runs", json={"resourceIds": ids, "targetBuild": "16.0.1000.6"},
                                   auth=auth, headers=headers)
        self.assertEqual(selected_rtm.status_code, 201)
        self.assertTrue(all(row["targetBuild"] == "16.0.1000.6" for row in selected_rtm.json["runs"]))
        for build in ("17.0.1000.7", "16.0.9999.1", None, {}):
            with self.subTest(build=build), patch.object(azure, "discover", side_effect=AssertionError("Reject first")):
                rejected = client.post("/api/runs", json={"resourceIds": ids, "targetBuild": build},
                                       auth=auth, headers=headers)
                self.assertEqual(rejected.status_code, 409)
        single = client.post("/api/runs", json={"resourceIds": ids[:1]}, auth=auth, headers=headers).json
        self.assertEqual(single["kind"], TARGET_KIND)
        result = client.post(f"/api/runs/{single['id']}/actions/discover", json={}, auth=auth, headers=headers)
        self.assertEqual(result.status_code, 409)
        self.assertIn("disabled", result.json["error"])
        azure.guest.assert_not_called()

    def test_guest_script_and_evidence_bind_exact_target_not_pilot(self):
        run = self.runs[1]
        target = assignment(run)
        azure = Azure()
        azure.execution_target = Mock(return_value=(target, {"location": "westus2"}))
        azure.owned = Mock(side_effect=AssertionError("pilot fallback"))
        azure.remove_guest_command = Mock()
        payload = json.dumps({"target": target, "runId": run["id"], "major": 15}).encode()
        storage = Mock()
        container = storage.return_value.get_container_client.return_value
        container.get_blob_client.return_value.download_blob.return_value.readall.return_value = payload
        view = {"executionState": "Succeeded", "exitCode": 0,
                "output": 'FACTORY_JSON:' + json.dumps({"artifactSha256": hashlib.sha256(payload).hexdigest()})}
        azure.arm = Mock(side_effect=[{"value": []}, {}, {"properties": {"instanceView": view}}, {}])
        settings = {"AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111",
                    "FACTORY_STORAGE_ACCOUNT": "exampleevidence", "FACTORY_LAB_ENABLED": "false",
                    "FACTORY_EXECUTION_ENABLED": "true"}
        with patch.dict(os.environ, settings, clear=True), patch("engine_factory.BlobServiceClient", storage), \
                patch("engine_factory.generate_blob_sas", return_value="synthetic"), patch("engine_factory.time.sleep"):
            result = azure._guest("assess", run, {})
        self.assertEqual(result["target"], target)
        put = next(call for call in azure.arm.call_args_list if call.args[0] == "PUT")
        self.assertTrue(put.args[1].startswith("https://management.azure.com" + target["serverResourceId"] + "/runCommands/"))
        self.assertEqual(put.args[2]["location"], "westus2")
        azure.remove_guest_command.assert_called_once_with(put.args[1])
        script = put.args[2]["properties"]["source"]["script"]
        import base64
        import gzip
        self.assertLessEqual(len(script.encode("utf-8")), 28 * 1024)
        payload = script.split("FromBase64String('", 1)[1].split("')", 1)[0]
        script = gzip.decompress(base64.b64decode(payload)).decode("utf-8")
        self.assertIn(target["resourceId"], script)
        self.assertIn(target["serverResourceId"], script)
        self.assertIn("$selectedTarget = 'true'", script)
        self.assertIn("metadata.compute.resourceId", script)
        self.assertIn(run["id"], result["artifact"])
        self.assertEqual(result["host"], "same-host")
        azure.owned.assert_not_called()
        wrong = copy.deepcopy(target)
        wrong["serverResourceId"] = self.runs[0]["targets"][0]["serverResourceId"]
        payload = json.dumps({"target": wrong, "runId": run["id"]}).encode()
        container.get_blob_client.return_value.download_blob.return_value.readall.return_value = payload
        view["output"] = "FACTORY_JSON:" + json.dumps({"artifactSha256": hashlib.sha256(payload).hexdigest()})
        azure.arm.side_effect = [{"value": []}, {}, {"properties": {"instanceView": view}}, {}]
        with patch.dict(os.environ, settings, clear=True), patch("engine_factory.BlobServiceClient", storage), \
                patch("engine_factory.generate_blob_sas", return_value="synthetic"), patch("engine_factory.time.sleep"):
            with self.assertRaisesRegex(GateError, "evidence does not match"):
                azure._guest("assess", run, {})


if __name__ == "__main__":
    unittest.main()
