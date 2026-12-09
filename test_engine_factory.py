import copy
import hashlib
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from engine_factory import Azure, Factory, GateError, SOURCE, Store, TARGET_BUILD, UncertainExecution, preservation


class Lab:
    def __init__(self):
        self.major = 15
        self.version = "15.0.4455.2"
        self.calls = []
        self.external_sources = []
        self.tde_certificates = []
        self.patch_error = None
        self.setup_error = None
        self.fixture = {
            "serverName": SOURCE, "collation": "SQL_Latin1_General_CP1_CI_AS",
            "databases": [{"name": "FactoryUpgradeDemo", "compatibility_level": 150, "state_desc": "ONLINE"}],
            "logins": [{"name": "FactoryUpgradeSentinel", "sid": "0x1234", "is_disabled": 1}],
            "roles": [{"roleName": "sysadmin", "memberName": "SYSTEM"}],
            "jobs": [{"name": "FactoryUpgradeSentinel", "id": "job-1", "enabled": 0}],
            "configuration": [{"name": "max degree of parallelism", "value": 4}],
            "services": [{"servicename": "SQL Server Agent", "status_desc": "Running"}],
            "linkedServers": [], "credentials": [], "endpoints": [], "encryption": [],
            "fixture": [{"orders": 100, "total": 50500}],
            "integrityOk": True, "smokeOk": True, "backups": [{"database": "master", "verifyOnly": True}]}

    def execution_lock(self, run_id):
        return nullcontext()

    def owned(self):
        return ({"properties": {"storageProfile": {"osDisk": {"managedDisk": {"id": "/disk/source"}}}}},
                {"properties": {"status": "Connected"}})

    def discover(self):
        return {"instances": [{"name": SOURCE}], "services": [], "machines": [{"name": SOURCE}]}

    def components(self, run):
        from component_coverage import DB_LIMIT, LIMIT, SECTIONS
        sections = {name: {"status": "captured", "limit": DB_LIMIT if name in ("databases", "databaseFeatures") else LIMIT,
                           "truncated": False, "rows": []} for name in SECTIONS}
        sections["serverProperties"]["rows"] = [{"name": name, "value": 0} for name in (
            "IsFullTextInstalled", "IsPolyBaseInstalled", "IsAdvancedAnalyticsInstalled", "clr enabled", "external scripts enabled")]
        sections["serverProperties"]["rows"].append({"name": "MetadataSysadmin", "value": 1})
        sections["installedFeatures"]["rows"] = [{"kind": "SQL", "instance": "MSSQLSERVER", "instanceId": "MSSQL15.MSSQLSERVER",
                                                  "version": self.version, "patchLevel": self.version, "features": "SQL_ENGINE_CORE_INST"}]
        sections["databases"]["rows"] = [{"name": "master", "state": "ONLINE", "isPublished": 0,
                                          "isSubscribed": 0, "isMergePublished": 0, "isDistributor": 0}]
        sections["databaseFeatures"]["rows"] = [{"databaseName": "master", "status": "captured",
            **{name: 0 for name in ("ssisCatalog", "reportCatalog", "mdsCatalog", "dqsCatalog", "fullTextCatalogs",
                                   "clrAssemblies", "externalLibraries", "externalLanguages")}}]
        return {"schemaVersion": 1, "capturedAtUtc": "2020-01-02T03:04:05Z", "completedAtUtc": "2020-01-02T03:05:00Z",
                "scope": {"runId": run["id"], "sourceHost": SOURCE, "instanceName": "MSSQLSERVER",
                          "engineVersion": self.version}, "sections": sections}

    def guest(self, operation, run):
        self.calls.append(operation)
        if operation == "assess":
            return {"major": self.major, "version": self.version, "edition": "Developer Edition",
                    "osBuild": 17763, "os": "Windows Server 2019", "sysadmin": True, "hadr": False,
                    "clustered": False, "freeGB": 50, "pendingReboot": False, "filesOnOsDisk": True,
                    "externalSources": self.external_sources, "tdeCertificates": self.tde_certificates,
                    "componentInventory": self.components(run)}
        if operation in ("baseline", "validate"):
            return {**copy.deepcopy(self.fixture), "major": self.major, "version": self.version,
                    "componentInventory": self.components(run)}
        if operation == "media":
            return {"setupSigned": True, "isoSha256": "verified-media"}
        if operation == "upgrade":
            if self.setup_error:
                raise self.setup_error
            self.major, self.version = 16, "16.0.1000.6"
            return {"setupExit": 0, "restartRequired": False}
        if operation == "service":
            if self.patch_error:
                raise self.patch_error
            self.version = TARGET_BUILD
            return {"patchExit": 0, "restartRequired": False}
        raise AssertionError("Unexpected guest operation: " + operation)

    def checkpoint(self, run, persist):
        run["checkpoint"] = {"state": "ready", "originalDisk": "/disk/source", "snapshot": "/snapshot/owned"}
        persist(run)
        return run["checkpoint"]

    def recover(self, run):
        self.major, self.version = 15, "15.0.4455.2"
        return self.guest("validate", run)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "engine.db")
        self.lab = Lab()
        self.factory = Factory(self.store, self.lab)
        self.run = self.store.create()

    def tearDown(self):
        self.factory.pool.shutdown()
        self.temp.cleanup()

    def do(self, action, approved=False):
        self.factory.submit(self.run["id"], action, approved)
        self.factory.pool.submit(lambda: None).result(timeout=5)
        return self.store.get(self.run["id"])

    def prepared(self):
        for action in ("discover", "assess", "plan"):
            self.do(action)
        return self.do("prepare", True)

    def test_feature_dependency_blocks_otherwise_supported_instance(self):
        self.lab.external_sources = [{"databaseName": "FactoryUpgradeDemo", "name": "LegacyBlob",
                                      "type_desc": "HADOOP", "externalTableCount": 1}]
        self.do("discover")
        result = self.do("assess")["stages"]["assess"]
        self.assertEqual(result["status"], "blocked")
        failed = [check["id"] for check in result["checks"] if check["status"] == "fail"]
        self.assertEqual(failed, ["supported-external-dependencies"])
        with self.assertRaises(GateError):
            self.do("plan")
        self.assertEqual(self.lab.calls, ["assess"])

    def test_successful_engine_upgrade_preserves_evidence_and_resets_to_original(self):
        for stage in ("discover", "assess", "plan"):
            self.do(stage)
        with self.assertRaises(GateError):
            self.do("prepare")
        self.do("prepare", True)
        with self.assertRaises(GateError):
            self.do("upgrade")
        self.do("upgrade", True)
        result = self.do("validate")
        self.assertEqual(result["stages"]["validate"]["status"], "passed")
        with self.assertRaises(GateError):
            self.do("signoff")
        self.do("signoff", True)
        with self.assertRaises(GateError):
            self.do("recover")
        result = self.do("recover", True)
        self.assertEqual(result["recovery"]["status"], "passed")
        self.assertEqual(self.lab.major, 15)
        self.assertEqual(self.lab.calls.count("upgrade"), 1)
        with self.assertRaises(GateError):
            self.do("upgrade", True)

    def test_tde_private_key_export_is_a_separate_factory_policy_gate(self):
        self.lab.tde_certificates = [{"databaseName": "FactoryUpgradeDemo", "encryptionState": 3,
                                     "encryptorType": "CERTIFICATE", "certificateName": "FixtureTde",
                                     "privateKeyLastBackupDate": None}]
        self.do("discover")
        for state in (3, 1):
            self.lab.tde_certificates[0]["encryptionState"] = state
            result = self.do("assess")["stages"]["assess"]
            self.assertEqual(result["status"], "blocked")
            self.assertEqual([c["id"] for c in result["checks"] if c["status"] == "fail"],
                             ["tde-certificate-recoverability"])
            with self.assertRaises(GateError):
                self.do("plan")
        self.lab.tde_certificates[0]["encryptorType"] = "ASYMMETRIC KEY"
        self.assertEqual(self.do("assess")["stages"]["assess"]["status"], "blocked")
        self.lab.tde_certificates[0]["encryptorType"] = "CERTIFICATE"
        self.lab.tde_certificates[0]["privateKeyLastBackupDate"] = "2026-12-08T12:00:00Z"
        self.assertEqual(self.do("assess")["stages"]["assess"]["status"], "passed")

    def test_patch_failure_retains_setup_result_and_never_repeats_setup(self):
        self.prepared()
        self.lab.patch_error = GateError("CU prerequisite rejected")
        result = self.do("upgrade", True)
        stage = result["stages"]["upgrade"]
        self.assertEqual(stage["status"], "failed")
        self.assertIn("engineSetup", stage)
        self.assertEqual(self.lab.major, 16)
        with self.assertRaises(GateError):
            self.do("upgrade", True)
        self.assertEqual(self.lab.calls.count("upgrade"), 1)
        self.assertEqual(self.do("recover", True)["recovery"]["status"], "passed")

    def test_uncertain_setup_blocks_every_subsequent_job(self):
        self.prepared()
        self.lab.setup_error = UncertainExecution("Lost remote status")
        result = self.do("upgrade", True)
        self.assertEqual(result["stages"]["upgrade"]["status"], "uncertain")
        self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "uncertain")
        with self.assertRaises(GateError):
            self.do("recover", True)
        other = self.store.create()
        with self.assertRaises(GateError):
            self.factory.submit(other["id"], "discover")

    def test_controller_restart_preserves_completed_setup_evidence(self):
        run = self.prepared()
        run["stages"]["upgrade"] = {"status": "running", "engineSetup": {"setupExit": 3010}}
        self.store.save(run)
        job = self.store.claim(run["id"], "upgrade")
        restored = Store(self.store.path)
        stage = restored.get(run["id"])["stages"]["upgrade"]
        self.assertEqual(stage["status"], "uncertain")
        self.assertEqual(stage["engineSetup"]["setupExit"], 3010)
        self.assertEqual(restored.jobs(run["id"])[0]["id"], job)
        with self.assertRaises(GateError):
            restored.claim(run["id"], "recover")

    def test_preservation_detects_sid_change_even_when_counts_match(self):
        before = copy.deepcopy(self.lab.fixture)
        after = copy.deepcopy(before)
        after["logins"][0]["sid"] = "0x9999"
        checks = preservation(before, after)
        self.assertEqual([check["id"] for check in checks if check["status"] == "fail"], ["logins-preserved"])

    def test_old_run_kind_cannot_execute(self):
        self.run["kind"] = "database-copy"
        self.store.save(self.run)
        with self.assertRaises(GateError):
            self.do("discover")
        self.assertEqual(self.lab.calls, [])

    def test_checkpoint_rejects_uncaptured_data_disks_before_stopping_sql(self):
        azure = Azure()
        vm = {"properties": {"storageProfile": {"dataDisks": [{"name": "data"}]}}}
        with patch.object(azure, "owned", return_value=(vm, {})), patch.object(azure, "guest") as guest:
            with self.assertRaises(GateError):
                azure.checkpoint(self.run, self.store.save)
        guest.assert_not_called()

    def test_checkpoint_persists_capture_error_before_failing_resume(self):
        azure = Azure()
        original = GateError("Poll denied https://management.azure.com/operation?sig=private")
        resume = UncertainExecution("Start operation still running")
        observations = []

        def action(name, **kwargs):
            if name == "start":
                observations.append(self.store.get(self.run["id"])["checkpoint"]["captureError"])
                raise resume
            raise original

        with patch.object(azure, "owned", side_effect=self.lab.owned), \
                patch.object(azure, "guest", return_value={"sqlStopped": True}), \
                patch.object(azure, "compute_action", side_effect=action), \
                patch.object(azure, "arm") as arm:
            with self.assertRaises(UncertainExecution) as raised:
                azure.checkpoint(self.run, self.store.save)
        self.assertIs(raised.exception, resume)
        checkpoint = self.store.get(self.run["id"])["checkpoint"]
        self.assertEqual(observations, [checkpoint["captureError"]])
        self.assertEqual(checkpoint["captureError"]["phase"], "deallocate")
        self.assertEqual(checkpoint["captureError"]["type"], "GateError")
        self.assertNotIn("private", checkpoint["captureError"]["message"])
        self.assertEqual(checkpoint["resumeError"]["phase"], "start")
        self.assertEqual(checkpoint["resumeError"]["message"], str(resume))
        arm.assert_not_called()

    def test_checkpoint_keeps_capture_failure_when_resume_succeeds(self):
        azure = Azure()
        original = GateError("Snapshot create rejected")
        with patch.object(azure, "owned", side_effect=self.lab.owned), \
                patch.object(azure, "guest", return_value={"sqlStopped": True}), \
                patch.object(azure, "compute_action"), patch.object(azure, "wait_power"), \
                patch.object(azure, "arm", side_effect=original):
            with self.assertRaises(GateError) as raised:
                azure.checkpoint(self.run, self.store.save)
        self.assertIs(raised.exception, original)
        checkpoint = self.store.get(self.run["id"])["checkpoint"]
        self.assertEqual(checkpoint["captureError"]["phase"], "snapshot-create")
        self.assertEqual(checkpoint["phase"], "resumed")
        self.assertNotIn("resumeError", checkpoint)

    def test_checkpoint_records_resume_failure_without_invalidating_snapshot(self):
        azure = Azure()
        with patch.object(azure, "owned", side_effect=self.lab.owned), \
                patch.object(azure, "guest", return_value={"sqlStopped": True}), \
                patch.object(azure, "compute_action"), \
                patch.object(azure, "wait_power", side_effect=[None, UncertainExecution("Not running")]), \
                patch.object(azure, "arm"), \
                patch.object(azure, "disk_wait", return_value={"properties": {"hyperVGeneration": "V2"}}):
            with self.assertRaises(UncertainExecution):
                azure.checkpoint(self.run, self.store.save)
        checkpoint = self.store.get(self.run["id"])["checkpoint"]
        self.assertEqual(checkpoint["state"], "ready")
        self.assertNotIn("captureError", checkpoint)
        self.assertEqual(checkpoint["resumeError"]["phase"], "wait-running")

    def test_compute_waits_for_operation_completion_not_just_running_power_state(self):
        azure = Azure()
        azure.credential = Mock()
        azure.credential.get_token.return_value.token = "unit-test-token"
        azure.http = Mock()
        azure.http.request.return_value.status_code = 202
        azure.http.request.return_value.headers = {"Azure-AsyncOperation": "https://management.azure.com/test-operation"}
        first, second = Mock(), Mock()
        first.json.return_value = {"status": "InProgress"}
        second.json.return_value = {"status": "Succeeded"}
        azure.http.get.side_effect = [first, second]
        with patch("engine_factory.time.sleep"):
            azure.compute_action("restart")
        self.assertEqual(azure.http.get.call_count, 2)
        azure.http.request.return_value.headers = {"Location": "https://management.azure.com/test-operation"}
        second.content = b""
        second.status_code = 204
        azure.http.get.side_effect = [second]
        azure.compute_action("restart")
        azure.http.request.return_value.headers = {}
        with self.assertRaises(UncertainExecution):
            azure.compute_action("restart")

    def test_recovery_rejects_a_changed_os_disk_before_any_resource_write(self):
        azure = Azure()
        vm = {"properties": {"storageProfile": {"osDisk": {"managedDisk": {"id": "/disk/different"}}}}}
        self.run["checkpoint"] = {"state": "ready", "originalDisk": "/disk/original"}
        with patch.object(azure, "owned", return_value=(vm, {})), patch.object(azure, "arm") as arm:
            with self.assertRaises(GateError):
                azure.recover(self.run)
        arm.assert_not_called()

    def test_recovery_preserves_the_immutable_os_disk_creation_option(self):
        azure = Azure()
        vm, machine = self.lab.owned()
        vm["properties"]["storageProfile"]["osDisk"]["createOption"] = "FromImage"
        self.run["checkpoint"] = {"state": "ready", "originalDisk": "/disk/source",
                                  "snapshot": "/snapshot/owned", "hyperVGeneration": "V1"}
        snapshot = {"id": "/snapshot/owned",
                    "tags": {"factoryOwner": "test-owner", "runId": self.run["id"]}}
        with patch("engine_factory.OWNER", "test-owner"), \
                patch.object(azure, "owned", return_value=(vm, machine)), \
                patch.object(azure, "arm", side_effect=[{"value": []}, snapshot, {}]), \
                patch.object(azure, "disk_wait", return_value={"id": "/disk/restored"}), \
                patch.object(azure, "compute_action") as compute, \
                patch.object(azure, "wait_power"), \
                patch.object(azure, "guest", return_value={"major": 15}):
            result = azure.recover(self.run)
        update = next(call.args[1] for call in compute.call_args_list if call.args[0] == "update")
        disk = update["properties"]["storageProfile"]["osDisk"]
        self.assertNotIn("createOption", disk)
        self.assertEqual(disk["managedDisk"]["id"], "/disk/restored")
        self.assertEqual(result["restoredDisk"], "/disk/restored")

    def test_compute_poll_timeout_identifies_action_and_last_operation_status(self):
        azure = Azure()
        azure.credential = Mock()
        azure.credential.get_token.return_value.token = "unit-test-token"
        azure.http = Mock()
        azure.http.request.return_value.status_code = 202
        azure.http.request.return_value.headers = {
            "Azure-AsyncOperation": "https://management.azure.com/test-operation?sig=private"}
        azure.http.get.return_value.json.return_value = {"status": "InProgress"}
        with patch("engine_factory.time.sleep"), patch("engine_factory.time.monotonic", side_effect=[0, 0, 2700]):
            with self.assertRaises(UncertainExecution) as raised:
                azure.compute_action("start")
        self.assertIn("Compute start polling expired", str(raised.exception))
        self.assertIn("InProgress", str(raised.exception))
        self.assertIn("https://management.azure.com/test-operation;", str(raised.exception))
        self.assertNotIn("private", str(raised.exception))
        self.assertEqual(azure.http.get.call_count, 1)

    def test_compute_waits_beyond_ten_minutes_and_records_accepted_operation(self):
        azure = Azure()
        azure.credential = Mock()
        azure.credential.get_token.return_value.token = "unit-test-token"
        azure.http = Mock()
        azure.http.request.return_value.status_code = 202
        azure.http.request.return_value.headers = {
            "Azure-AsyncOperation": "https://management.azure.com/test-operation?sig=private"}
        first, second = Mock(), Mock()
        first.json.return_value = {"status": "InProgress"}
        second.json.return_value = {"status": "Succeeded"}
        azure.http.get.side_effect = [first, second]
        records = []
        with patch("engine_factory.time.sleep"), patch("engine_factory.time.monotonic", side_effect=[0, 0, 1500]):
            azure.compute_action("start", record=records.append)
        self.assertEqual(azure.http.get.call_count, 2)
        self.assertEqual(records[0]["httpStatus"], 202)
        self.assertEqual(records[-1]["status"], "Succeeded")
        self.assertTrue(all(item["operation"] == "https://management.azure.com/test-operation" for item in records))

    def test_guest_reboot_requires_changed_boot_and_running_sql_services(self):
        azure = Azure()
        request = {"beforeBootTime": "2026-12-08T12:00:00+00:00",
                   "requestedAt": "2026-12-08T13:00:00+00:00", "restartRequested": True,
                   "delaySeconds": 120, "earliestRestartAt": "2026-12-08T13:02:00+00:00"}
        old = {"bootTime": request["beforeBootTime"]}
        fresh = {"bootTime": "2026-12-08T13:02:00+00:00"}
        resumed = {"major": 16, "version": TARGET_BUILD, "sqlServicesRunning": True}
        waits = []

        def wait(seconds):
            if not waits:
                self.assertEqual(guest.call_count, 1)
                self.assertEqual(seconds, 240)
                saved = self.store.get(self.run["id"])["reboots"]["engine-setup"]
                self.assertEqual(saved["state"], "waiting-for-reboot")
                self.assertEqual(saved["waitSeconds"], 240)
            waits.append(seconds)

        with patch.object(azure, "guest", side_effect=[request, old, fresh, resumed]) as guest, \
                patch("engine_factory.time.sleep", side_effect=wait) as sleep, \
                patch("engine_factory.time.monotonic", side_effect=[0, 0, 30]):
            result = azure.reboot(self.run, self.store.save, "engine-setup")
        self.assertEqual(result["state"], "verified")
        self.assertEqual([call.args[0] for call in guest.call_args_list],
                         ["request-reboot", "boot-state", "boot-state", "resume-services"])
        self.assertEqual(self.store.get(self.run["id"])["reboots"]["engine-setup"]["lastObservation"], fresh)
        self.assertEqual(sleep.call_args_list[0].args, (240,))

    def test_invalid_guest_restart_schedule_never_starts_a_boot_probe(self):
        azure = Azure()
        request = {"beforeBootTime": "2026-12-08T12:00:00+00:00",
                   "requestedAt": "2026-12-08T13:00:00+00:00", "restartRequested": True,
                   "delaySeconds": 120, "earliestRestartAt": "2026-12-08T13:10:00+00:00"}
        with patch.object(azure, "guest", return_value=request) as guest, \
                patch("engine_factory.time.sleep") as sleep:
            with self.assertRaises(UncertainExecution):
                azure.reboot(self.run, self.store.save, "engine-setup")
        self.assertEqual(guest.call_count, 1)
        sleep.assert_not_called()

    def test_unchanged_guest_boot_times_out_without_replaying_restart(self):
        azure = Azure()
        request = {"beforeBootTime": "2026-12-08T12:00:00+00:00",
                   "requestedAt": "2026-12-08T13:00:00+00:00", "restartRequested": True,
                   "delaySeconds": 120, "earliestRestartAt": "2026-12-08T13:02:00+00:00"}
        with patch.object(azure, "guest", side_effect=[request, {"bootTime": request["beforeBootTime"]}]) as guest, \
                patch("engine_factory.time.sleep"), \
                patch("engine_factory.time.monotonic", side_effect=[0, 0, 900]):
            with self.assertRaises(UncertainExecution):
                azure.reboot(self.run, self.store.save, "engine-setup")
        self.assertEqual([call.args[0] for call in guest.call_args_list], ["request-reboot", "boot-state"])
        self.assertEqual(self.store.get(self.run["id"])["reboots"]["engine-setup"]["state"], "waiting-for-reboot")

    def test_uncertain_guest_reboot_request_is_never_replayed(self):
        azure = Azure()
        with patch.object(azure, "guest", side_effect=UncertainExecution("Lost command result")) as guest:
            with self.assertRaises(UncertainExecution):
                azure.reboot(self.run, self.store.save, "engine-setup")
        self.assertEqual(guest.call_count, 1)
        self.assertEqual(self.store.get(self.run["id"])["reboots"]["engine-setup"]["state"], "requesting")

    def test_changed_boot_without_verified_sql_services_remains_uncertain(self):
        azure = Azure()
        request = {"beforeBootTime": "2026-12-08T12:00:00+00:00",
                   "requestedAt": "2026-12-08T13:00:00+00:00", "restartRequested": True,
                   "delaySeconds": 120, "earliestRestartAt": "2026-12-08T13:02:00+00:00"}
        with patch.object(azure, "guest", side_effect=[
                request, {"bootTime": "2026-12-08T13:02:00+00:00"},
                {"major": 16, "sqlServicesRunning": False}]), \
                patch("engine_factory.time.sleep"), patch("engine_factory.time.monotonic", side_effect=[0, 0]):
            with self.assertRaises(UncertainExecution):
                azure.reboot(self.run, self.store.save, "engine-setup")
        self.assertNotEqual(self.store.get(self.run["id"])["reboots"]["engine-setup"]["state"], "verified")

    def test_unverified_reboot_blocks_cu_and_every_subsequent_job(self):
        self.prepared()
        original = self.lab.guest

        def guest(operation, run):
            result = original(operation, run)
            if operation == "upgrade":
                result["restartRequired"] = True
            return result

        self.lab.guest = guest
        self.lab.reboot = Mock(side_effect=UncertainExecution("Boot time did not advance"))
        result = self.do("upgrade", True)
        self.assertEqual(result["stages"]["upgrade"]["status"], "uncertain")
        self.assertNotIn("service", self.lab.calls)
        self.lab.reboot.assert_called_once()
        with self.assertRaises(GateError):
            self.do("upgrade", True)


class PostmortemTests(unittest.TestCase):
    def setUp(self):
        self.azure = Azure()
        self.run = {"id": "a" * 32, "kind": "instance-upgrade-v1", "source": SOURCE}

    def test_terminal_success_collects_without_changing_original_result(self):
        for operation in ("upgrade", "service", "validate"):
            with self.subTest(operation=operation):
                result = {"nativeResult": operation}

                def native(action, run, execution):
                    execution.update(command="original", terminal=True, state="Succeeded")
                    return result

                with patch.object(self.azure, "_guest", side_effect=native), \
                        patch.object(self.azure, "collect_postmortem", return_value={"artifact": "private/log.json"}) as collect:
                    self.assertIs(self.azure.guest(operation, self.run), result)
                collect.assert_called_once_with(self.run)
                self.assertEqual(self.run["postmortems"][-1]["status"], "collected")

    def test_terminal_timeout_collects_but_preserves_original_uncertainty(self):
        original = UncertainExecution("Original command timed out")

        def native(action, run, execution):
            execution.update(command="original", terminal=True, state="TimedOut")
            raise original

        with patch.object(self.azure, "_guest", side_effect=native), \
                patch.object(self.azure, "collect_postmortem", return_value={"artifact": "private/log.json"}):
            with self.assertRaises(UncertainExecution) as raised:
                self.azure.guest("upgrade", self.run)
        self.assertIs(raised.exception, original)
        self.assertEqual(self.run["postmortems"][0]["originalExecutionState"], "TimedOut")

    def test_unknown_transport_defers_without_competing_command(self):
        with patch.object(self.azure, "_guest", side_effect=UncertainExecution("Lost remote status")), \
                patch.object(self.azure, "collect_postmortem") as collect:
            with self.assertRaises(UncertainExecution):
                self.azure.guest("service", self.run)
        collect.assert_not_called()
        self.assertEqual(self.run["postmortems"][0]["status"], "deferred")

    def test_collection_error_is_separate_redacted_and_does_not_mask_native_failure(self):
        original = GateError("Actual installer failed")

        def native(action, run, execution):
            execution.update(command="original", terminal=True, state="Failed")
            raise original

        with patch.object(self.azure, "_guest", side_effect=native), \
                patch.object(self.azure, "collect_postmortem", side_effect=GateError(
                    "403 https://storage/log?sig=private Authorization: Bearer private")):
            with self.assertRaises(GateError) as raised:
                self.azure.guest("upgrade", self.run)
        self.assertIs(raised.exception, original)
        error = self.run["postmortems"][0]["error"]["message"]
        self.assertIn("403", error)
        self.assertNotIn("private", error)

    def test_active_unknown_or_paginated_commands_block_diagnostic_submission(self):
        responses = [
            {"value": [{"properties": {"instanceView": {"executionState": "Running"}}}]},
            {"value": [{"properties": {}}]},
            {"value": [], "nextLink": "more"},
            {},
        ]
        for response in responses:
            with self.subTest(response=response), patch.object(self.azure, "owned"), \
                    patch.object(self.azure, "arm", return_value=response) as arm, \
                    patch.object(self.azure, "_guest") as native:
                with self.assertRaises(GateError):
                    self.azure.collect_postmortem(self.run)
                native.assert_not_called()
                self.assertEqual([c.args[0] for c in arm.call_args_list], ["GET"])

    def test_wrong_source_is_rejected_before_resource_access(self):
        self.run["source"] = "shared-server"
        with patch.object(self.azure, "owned") as owned:
            with self.assertRaises(GateError):
                self.azure.collect_postmortem(self.run)
        owned.assert_not_called()

    def test_fixed_collector_archives_verified_immutable_diagnostics_without_lease(self):
        payload = json.dumps({"scope": "Read-only", "summary": {"status": "captured"}}).encode()
        digest = hashlib.sha256(payload).hexdigest()
        storage = Mock()
        blob = storage.get_container_client.return_value.get_blob_client.return_value
        blob.download_blob.return_value.readall.return_value = payload
        responses = [
            {"value": []}, {},
            {"properties": {"instanceView": {"executionState": "Succeeded", "exitCode": 0,
             "output": 'FACTORY_JSON:{"artifactSha256":"' + digest + '"}'}}}, {},
        ]
        with patch.dict("os.environ", {"FACTORY_STORAGE_ACCOUNT": "exampleevidence"}), \
                patch.object(self.azure, "owned"), patch.object(self.azure, "arm", side_effect=responses) as arm, \
                patch.object(self.azure, "execution_lock") as lease, \
                patch("engine_factory.BlobServiceClient", return_value=storage), \
                patch("engine_factory.generate_blob_sas", return_value="private-sas"), \
                patch("engine_factory.time.sleep"):
            result = self.azure.collect_postmortem(self.run)
        self.assertEqual(result["sha256"], digest)
        self.assertTrue(result["artifact"].startswith(self.run["id"] + "/diagnostics/factory-postmortem-"))
        body = next(c.args[2] for c in arm.call_args_list if c.args[0] == "PUT")
        self.assertEqual(body["properties"]["timeoutInSeconds"], 120)
        self.assertIn("Read-only postmortem", body["properties"]["source"]["script"])
        self.assertNotIn("Start-Service", body["properties"]["source"]["script"])
        blob.upload_blob.assert_called_once()
        self.assertFalse(blob.upload_blob.call_args.kwargs["overwrite"])
        lease.assert_not_called()


if __name__ == "__main__":
    unittest.main()
