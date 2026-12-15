import copy
import hashlib
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from engine_factory import Azure, Factory, GateError, SOURCE, Store, UncertainExecution
from execution_audit import report, retain_control, unsettled_jobs, upgrade_resolved
from test_engine_factory import Lab


class ExecutionAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Lab()
        self.factory = Factory(self.store, self.azure)
        self.audit = self.factory.execution_audit
        self.run = self.store.create("16.0.1000.6")
        self.run["checkpoint"] = {"originalDisk": "/disk/source"}

    def tearDown(self):
        self.factory.pool.shutdown()
        self.temp.cleanup()

    def uncertain(self, servicing=False, setup_exit=0):
        if servicing:
            self.run = self.store.create()
        job = self.store.claim(self.run["id"], "upgrade")
        with self.audit.observe(self.run["id"], job, "upgrade"):
            retain_control("_control/example.lock", "private-lease-capability")
            report("evidence-verified", "upgrade", command="factory-engine-" + "a" * 20,
                   artifact=self.run["id"] + "/setup.json", sha256="a" * 64,
                   evidence={"setupExit": setup_exit, "restartRequired": False})
        self.run["stages"] = {"prepare": {"status": "passed"}, "upgrade": {
            "status": "uncertain", "error": "Original cleanup interruption", "started": "2020-01-01T00:00:00+00:00",
            "finished": "2020-01-01T00:05:00+00:00"}}
        self.store.save(self.run)
        self.store.finish(job, "Original cleanup interruption", uncertain=True)
        return job

    @staticmethod
    def approval():
        return {"approved": True, "actor": "Test operator", "changeReference": "TEST-1",
                "reason": "Verify retained completion without repeating privileged work"}

    def test_guest_result_is_durable_before_cleanup_failure_and_survives_restart(self):
        azure = Azure()
        payload = json.dumps({"setupExit": 3010, "restartRequired": True}).encode()
        digest = hashlib.sha256(payload).hexdigest()
        storage = Mock()
        blob = storage.get_container_client.return_value.get_blob_client.return_value
        blob.download_blob.return_value.readall.return_value = payload
        result = {"properties": {"instanceView": {"executionState": "Succeeded", "exitCode": 0,
                  "output": 'FACTORY_JSON:{"artifactSha256":"' + digest + '"}'}}}
        job = self.store.claim(self.run["id"], "upgrade")
        self.run["stages"]["upgrade"] = {"status": "running"}
        self.store.save(self.run)
        with patch.object(azure, "owned"), patch.object(azure, "arm", side_effect=[{}, result]), \
                patch("engine_factory.BlobServiceClient", return_value=storage), \
                patch("engine_factory.generate_blob_sas", return_value="never-journal-this-sas"), \
                patch("engine_factory.time.sleep"), \
                patch.object(azure, "remove_guest_command", side_effect=UncertainExecution("Deletion pending")), \
                patch.object(azure, "collect_postmortem") as diagnostics:
            with self.audit.observe(self.run["id"], job, "upgrade"), self.assertRaises(UncertainExecution):
                azure.guest("upgrade", self.run)
        diagnostics.assert_not_called()
        restarted = Store(self.store.path)
        self.assertEqual(restarted.jobs(self.run["id"])[0]["status"], "uncertain")
        events = self.audit.events(self.run["id"], full=True)
        proof = next(item for item in events if item["phase"] == "evidence-verified")
        self.assertEqual(proof["evidence"]["setupExit"], 3010)
        self.assertEqual(proof["sha256"], digest)
        self.assertEqual(events[-1]["phase"], "cleanup-pending")
        public = json.dumps(self.audit.events(self.run["id"]))
        self.assertNotIn('"evidence":', public)
        self.assertNotIn("never-journal-this-sas", public)

    def test_continuation_preserves_original_history_and_unblocks_only_exact_verified_job(self):
        original_job = self.uncertain()
        before = copy.deepcopy(self.store.get(self.run["id"])["stages"]["upgrade"])
        self.azure.continuation_lock = Mock(return_value=nullcontext())
        self.azure.verify_continuation = Mock(return_value={"observed": {"version": self.run["targetBuild"]}})
        job = self.factory.continue_upgrade(self.run["id"], self.approval())
        self.factory.pool.submit(lambda: None).result(timeout=5)
        continued = self.store.get(self.run["id"])
        self.assertEqual(continued["stages"]["upgrade"], before)
        self.assertTrue(upgrade_resolved(continued))
        jobs = {item["id"]: item for item in self.store.jobs(self.run["id"])}
        self.assertEqual(jobs[original_job]["status"], "uncertain")
        self.assertEqual(jobs[job]["status"], "completed")
        self.assertEqual(continued["upgradeContinuation"]["originalJobId"], original_job)
        self.assertEqual(self.azure.calls, [])
        validation = self.store.claim(self.run["id"], "validate")
        self.store.finish(validation)
        with self.store.connect() as db:
            self.assertFalse(unsettled_jobs(db))
        other = self.store.claim(self.run["id"], "assess")
        self.store.finish(other, "Another unresolved command", uncertain=True)
        with self.assertRaisesRegex(GateError, "running or uncertain"):
            self.store.claim(self.run["id"], "validate")
        with self.assertRaisesRegex(GateError, "already continued"):
            self.factory.continue_upgrade(self.run["id"], self.approval())

    def test_missing_cu_or_lease_and_nonterminal_history_cannot_continue(self):
        self.uncertain(servicing=True)
        with self.assertRaisesRegex(GateError, "every selected installer"):
            self.audit.continuation_source(self.store.get(self.run["id"]))
        with self.store.connect() as db:
            db.execute("DELETE FROM jobs")
        self.run = self.store.create("16.0.1000.6")
        self.uncertain()
        with self.store.connect() as db:
            db.execute("DELETE FROM execution_controls WHERE run_id=?", (self.run["id"],))
        with self.assertRaisesRegex(GateError, "lease identity"):
            self.audit.continuation_source(self.store.get(self.run["id"]))
        run = self.store.get(self.run["id"])
        run["stages"]["upgrade"]["status"] = "passed"
        with self.assertRaisesRegex(GateError, "uncertain Upgrade"):
            self.audit.continuation_source(run)

    def test_native_reboot_exit_cannot_be_treated_as_no_restart(self):
        self.uncertain(setup_exit=3010)
        with self.assertRaisesRegex(GateError, "explicit restart decision"):
            self.audit.continuation_source(self.store.get(self.run["id"]))

    def test_failed_continuation_retains_uncertainty_and_never_grants_resume_authority(self):
        self.uncertain()
        self.azure.continuation_lock = Mock(return_value=nullcontext())
        self.azure.verify_continuation = Mock(side_effect=GateError("Installer absence not proven private-lease-capability"))
        job = self.factory.continue_upgrade(self.run["id"], self.approval())
        self.factory.pool.submit(lambda: None).result(timeout=5)
        self.assertFalse(upgrade_resolved(self.store.get(self.run["id"])))
        self.assertNotIn("private-lease-capability", json.dumps(self.audit.interventions(self.run["id"])))
        self.assertEqual(next(item for item in self.store.jobs(self.run["id"]) if item["id"] == job)["status"], "uncertain")
        with self.assertRaisesRegex(GateError, "no other running or uncertain"):
            self.factory.continue_upgrade(self.run["id"], self.approval())

    def test_lease_is_never_broken_or_released_when_owner_or_verification_fails(self):
        original = self.uncertain()
        _, _, control = self.audit.continuation_source(self.store.get(self.run["id"]))
        azure, storage, lease = Azure(), Mock(), Mock()
        blob = storage.get_blob_client.return_value
        blob.download_blob.return_value.readall.return_value = json.dumps({"run": self.run["id"], "job": original}).encode()
        with patch("engine_factory.BlobServiceClient", return_value=storage), \
                patch("engine_factory.BlobLeaseClient", return_value=lease):
            with self.assertRaisesRegex(GateError, "Missing proof"):
                with azure.continuation_lock(self.run, control):
                    raise GateError("Missing proof")
            lease.renew.assert_called_once()
            lease.release.assert_not_called()
            blob.break_lease.assert_not_called()
            blob.download_blob.return_value.readall.return_value = b'{"run":"another-run","job":"another-job"}'
            with self.assertRaisesRegex(GateError, "exact original"):
                with azure.continuation_lock(self.run, control):
                    self.fail("Wrong owner entered the verification scope")
            self.assertEqual(lease.renew.call_count, 1)

    def test_verification_never_replays_installer_restart_or_service_start(self):
        azure = Azure()
        observed = {"installerProbe": {"status": "observed", "count": 0}, "bootProbe": {"status": "observed"},
                    "sql": {"status": "observed", "version": self.run["targetBuild"], "edition": "Developer Edition"},
                    "services": [{"name": "MSSQLSERVER", "status": "Running"}, {"name": "SQLSERVERAGENT", "status": "Running"}]}
        fresh = {"version": self.run["targetBuild"], "major": 16, "edition": "Developer Edition", "pendingReboot": False}
        installers = {"upgrade": {"sequence": 1, "evidence": {"restartRequired": False},
                                 "command": "original", "artifact": "private/setup.json", "sha256": "a" * 64}}
        with patch.object(azure, "_postmortem_guard", return_value="/machine"), \
                patch.object(azure, "owned", side_effect=self.azure.owned), \
                patch.object(azure, "arm", return_value={"value": []}), \
                patch.object(azure, "guest", side_effect=[observed, fresh]) as guest:
            result = azure.verify_continuation(self.run, installers, [])
        self.assertEqual([call.args[0] for call in guest.call_args_list], ["postmortem", "assess"])
        self.assertEqual(result["observed"]["version"], self.run["targetBuild"])
        for count in (1, None, "0", False):
            bad = copy.deepcopy(observed)
            bad["installerProbe"]["count"] = count
            with self.subTest(count=count), patch.object(azure, "_postmortem_guard", return_value="/machine"), \
                    patch.object(azure, "owned", side_effect=self.azure.owned), \
                    patch.object(azure, "arm", return_value={"value": []}), patch.object(azure, "guest", return_value=bad) as guest:
                with self.assertRaisesRegex(GateError, "installer absence"):
                    azure.verify_continuation(self.run, installers, [])
                self.assertEqual(guest.call_count, 1)

    def test_foreign_or_unproven_commands_cannot_be_deleted_during_continuation(self):
        azure = Azure()
        for state in ("Running", "TimedOut", "Failed", "Succeeded", None):
            queue = {"value": [{"name": "foreign-command", "properties": {"instanceView": {"executionState": state}}}]}
            with self.subTest(state=state), patch.object(azure, "_postmortem_guard", return_value="/machine"), \
                    patch.object(azure, "owned", side_effect=self.azure.owned), \
                    patch.object(azure, "arm", return_value=queue), \
                    patch.object(azure, "remove_guest_command") as remove, patch.object(azure, "guest") as guest:
                with self.assertRaises(GateError):
                    azure.verify_continuation(self.run, {}, [])
                remove.assert_not_called()
                guest.assert_not_called()

    def test_changed_pilot_disk_and_unproven_reboot_cannot_continue(self):
        azure = Azure()
        with patch.object(azure, "owned", return_value=(
                {"properties": {"storageProfile": {"osDisk": {"managedDisk": {"id": "/disk/other"}}}}}, {})), \
                patch.object(azure, "_postmortem_guard") as guard:
            with self.assertRaisesRegex(GateError, "OS disk changed"):
                azure.verify_continuation(self.run, {}, [])
            guard.assert_not_called()
        self.run["reboots"] = {"engine-setup": {"request": {
            "restartRequested": True, "beforeBootTime": "2020-01-01T00:00:00Z", "requestedAt": "2020-01-01T01:00:00Z"}}}
        observed = {"installerProbe": {"status": "observed", "count": 0}, "bootProbe": {"status": "observed"},
                    "bootTime": "2020-01-01T00:00:00Z",
                    "sql": {"status": "observed", "version": self.run["targetBuild"], "edition": "Developer Edition"},
                    "services": [{"name": "MSSQLSERVER", "status": "Running"}, {"name": "SQLSERVERAGENT", "status": "Running"}]}
        with patch.object(azure, "owned", side_effect=self.azure.owned), \
                patch.object(azure, "_postmortem_guard", return_value="/machine"), \
                patch.object(azure, "arm", return_value={"value": []}), patch.object(azure, "guest", return_value=observed) as guest:
            with self.assertRaisesRegex(GateError, "required installer restart"):
                azure.verify_continuation(self.run, {"upgrade": {"sequence": 1, "evidence": {"restartRequired": True}}}, [])
            self.assertEqual([call.args[0] for call in guest.call_args_list], ["postmortem"])

    def test_closeout_is_immutable_and_native_guards_survive_unarchive_and_stale_save(self):
        self.run["stages"]["prepare"] = {"status": "passed"}
        self.store.save(self.run)
        stale = copy.deepcopy(self.run)
        body = {**self.approval(), "restorationMethod": "Original disk restored",
                "restorationEvidence": "private/restoration.json", "restorationSha256": "a" * 64,
                "assetsEvidence": "private/retired-assets.json", "assetsSha256": "b" * 64}
        self.audit.closeout(self.run["id"], body)
        self.store.save(stale)
        closed = self.store.archive(self.run["id"], False)
        self.assertEqual(closed["closeout"]["restorationSha256"], "a" * 64)
        self.assertIn("not independently verified", closed["closeout"]["verification"])
        with self.assertRaisesRegex(GateError, "closed-out"):
            self.store.claim(self.run["id"], "upgrade")
        with self.assertRaisesRegex(GateError, "immutable closeout"):
            self.audit.closeout(self.run["id"], body)

    def test_http_export_retains_jobs_proofs_and_interventions_but_never_lease_capabilities(self):
        self.uncertain()
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            auth = ("operator", "test-only")
            path = f"/api/runs/{self.run['id']}"
            self.assertEqual(client.get(path + "/evidence").status_code, 401)
            self.assertEqual(client.post(path + "/upgrade-continuation", json=self.approval(), auth=auth).status_code, 403)
            client.get("/", auth=auth)
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            self.assertEqual(client.post(path + "/upgrade-continuation", json=self.approval(),
                                         auth=auth, headers=headers).status_code, 409)
            result = client.get(path + "/evidence", auth=auth)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(len(result.json["jobs"]), 1)
            self.assertEqual(result.json["executionEvents"][0]["evidence"]["setupExit"], 0)
            self.assertNotIn("private-lease-capability", result.text)
            self.assertIn("Not a controller-state backup", result.text)
        finally:
            app.extensions["factory"].pool.shutdown()


if __name__ == "__main__":
    unittest.main()
