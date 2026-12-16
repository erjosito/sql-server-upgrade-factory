import copy
import json
import os
import shutil
import threading
import unittest
import uuid
import requests
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from configuration import render_guest
from dbatools_assessment import PINS, SIGNER, validate_installation, validate_result
from engine_factory import Store, TARGET_BUILD, UncertainExecution
from execution_audit import report, retain_control
from factory import GateError
from test_targets import inventory


def observation(run):
    return {"runId": run["id"], "target": run["targets"][0], "operation": "dbatools-assessment",
            "status": "observed", "sha256": "a" * 64,
            "artifact": run["id"] + "/factory-engine-" + "a" * 20 + ".json",
            "sql": {"serverName": run["source"], "machineName": run["source"], "instanceName": None,
                    "version": "15.0.2000.5", "edition": "Developer Edition"},
            "runtime": {"sid": "S-1-5-18", "psVersion": "5.1", "is64Bit": True},
            "modules": [{"name": name, "version": version, "signatureStatus": "Valid", "sourceSha256": "b" * 64,
                         "manifest": rf"C:\Program Files\WindowsPowerShell\Modules\{name}\{version}\{name}.psd1",
                         "loadedPath": rf"C:\Program Files\WindowsPowerShell\Modules\{name}\{version}\{name}.psm1",
                         "loadedVersion": version, "signedFileCount": 2, "signerThumbprint": SIGNER}
                        for name, version in (("dbatools.library", "2025.8.5"), ("dbatools", "2.5.5"))]}


def installation(run):
    return {"runId": run["id"], "target": run["targets"][0], "sha256": "a" * 64,
            "artifact": run["id"] + "/factory-engine-" + "a" * 20 + ".json",
            "installation": {"schemaVersion": 1, "status": "installed", "SQLExecuted": False,
                "context": {"account": "LocalSystem", "architecture": "x64", "edition": "Desktop",
                            "runtimeVersion": "5.1.20348.1"},
                "importCheck": {"status": "passed", "dbatoolsVersion": "2.5.5",
                                "libraryVersion": "2025.8.5", "SQLExecuted": False},
                "modules": [{"name": name, "version": version,
                             "path": rf"C:\Program Files\WindowsPowerShell\Modules\{name}\{version}\{name}.psd1",
                             "sha256": "c" * 64, "packageSha256": package_hash,
                             "signature": {"status": "Valid", "thumbprint": SIGNER}}
                            for name, version, package_hash in PINS]}}


@patch.dict(os.environ, {"FACTORY_EXECUTION_ENABLED": "true", "FACTORY_PASSWORD": "test-only",
                         "FACTORY_EXAMPLES_ENABLED": "false"})
class DbatoolsTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(".test-dbatools-" + uuid.uuid4().hex)
        self.directory.mkdir()
        self.addCleanup(shutil.rmtree, self.directory)
        self.store = Store(self.directory / "factory.db")
        self.run = self.store.create_targets(inventory(), [inventory()["instances"][0]["id"]], TARGET_BUILD)[0]
        self.azure = Mock()

        @contextmanager
        def lock(run_id, target):
            self.assertEqual(target, self.run["targets"][0])
            retain_control("test-machine.lock", "private-test-lease")
            yield

        self.azure.execution_lock.side_effect = lock
        self.azure.guest.return_value = observation(self.run)
        self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.service = self.app.extensions["dbatools_assessment"]
        self.client = self.app.test_client()
        self.client.environ_base["HTTP_AUTHORIZATION"] = "Basic b3BlcmF0b3I6dGVzdC1vbmx5"
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}
        self.route = f"/api/runs/{self.run['id']}/dbatools-assessment"

    def post(self, body=None):
        response = self.client.post(self.route, json={"approved": True} if body is None else body, headers=self.headers)
        if response.status_code == 202:
            self.app.extensions["factory"].pool.submit(lambda: None).result(timeout=10)
            return self.client.get(self.route)
        return response

    def test_explicit_csrf_approval_only_and_saved_get_never_dispatches(self):
        self.assertEqual(self.client.get(self.route).json["status"], "not_collected")
        self.assertEqual(self.client.get("/api/runs/" + self.run["id"]).status_code, 200)
        self.azure.guest.assert_not_called()
        self.assertEqual(self.client.post(self.route, json={"approved": True}).status_code, 403)
        for body in ({}, {"approved": False}, {"approved": 1}, {"approved": True, "query": "SELECT 1"}):
            self.assertEqual(self.post(body).status_code, 409)
        self.azure.guest.assert_not_called()
        result = self.post()
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(result.json["status"], "observed")
        self.azure.guest.assert_called_once_with("dbatools-assessment", self.run)
        self.assertEqual(self.store.get(self.run["id"])["stages"], {})
        self.assertEqual(self.post().status_code, 409)
        self.client.get(self.route)
        self.assertEqual(self.azure.guest.call_count, 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM execution_controls").fetchone()[0], 1)
        self.store.archive(self.run["id"], True)
        saved = self.client.get(self.route).json
        self.assertFalse(saved["captureAllowed"])
        self.assertEqual(saved["observations"], result.json["observations"])
        self.assertEqual(self.client.get("/api/runs/" + self.run["id"] + "/evidence").json[
            "dbatoolsAssessment"]["observations"], result.json["observations"])
        restarted = Store(self.store.path)
        self.assertEqual(restarted.jobs(self.run["id"])[0]["status"], "completed")

    def test_original_historical_and_uncertain_records_are_ineligible(self):
        for changes in ({"archived": True}, {"previewSnapshot": {}}, {"closeout": {"reason": "done"}},
                        {"recovery": {"status": "completed"}}, {"stages": {"assess": {"status": "uncertain"}}}):
            with self.store.connect() as db:
                db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps({**self.run, **changes}), self.run["id"]))
            self.assertEqual(self.post().status_code, 409, changes)
        with self.store.connect() as db:
            db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps({**self.run, "kind": "instance-upgrade-v1"}), self.run["id"]))
        self.assertEqual(self.post().status_code, 409)
        self.azure.guest.assert_not_called()

    def test_unknown_cleanup_is_uncertain_and_retains_original_job(self):
        self.azure.guest.side_effect = UncertainExecution("cleanup is unconfirmed")
        result = self.post()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["status"], "uncertain")
        self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "uncertain")
        self.assertEqual(self.post().status_code, 409)

    def test_read_only_preflight_http_failure_never_acquires_or_retains_a_guest_lease(self):
        response = requests.Response()
        response.status_code = 400
        self.azure.execution_target.side_effect = requests.HTTPError(
            "Read-only SQL resource preflight rejected", response=response)
        result = self.post()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["status"], "failed")
        self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "failed")
        self.azure.execution_lock.assert_not_called()
        self.azure.guest.assert_not_called()
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM execution_controls").fetchone()[0], 0)

    def test_failed_import_or_sql_never_passes_assess_and_remains_saved(self):
        for status in ("import_failed", "sql_failed", "identity_failed", "runtime_failed"):
            result = observation(self.run)
            result["status"] = status
            validate_result(result, self.run)
        self.azure.guest.return_value = {**observation(self.run), "status": "import_failed"}
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["observations"][0]["evidence"]["status"], "import_failed")
        self.assertEqual(self.store.get(self.run["id"])["stages"], {})

    def test_wrong_sql_identity_or_module_version_is_rejected(self):
        valid = observation(self.run)
        for key, value in (("serverName", "another"), ("machineName", "another"), ("instanceName", "NAMED"),
                           ("version", "unknown")):
            result = copy.deepcopy(valid)
            result["sql"][key] = value
            with self.assertRaises(GateError):
                validate_result(result, self.run)
        result = copy.deepcopy(valid)
        result["modules"][1]["version"] = "2.5.6"
        with self.assertRaises(GateError):
            validate_result(result, self.run)

    def test_machine_uncertainty_is_scoped_but_running_job_is_global(self):
        other = self.store.create_targets(inventory(), [inventory()["instances"][1]["id"]], TARGET_BUILD)[0]
        job = self.store.claim(other["id"], "assess")
        self.assertFalse(self.service.get(self.run["id"])["captureAllowed"])
        self.store.finish(job, "uncertain", uncertain=True)
        self.assertTrue(self.service.get(self.run["id"])["captureAllowed"])
        same = self.store.create_targets(inventory(), [inventory()["instances"][0]["id"]], TARGET_BUILD)[0]
        job2 = self.store.claim(same["id"], "assess")
        self.store.finish(job2, "uncertain", uncertain=True)
        self.assertFalse(self.service.get(self.run["id"])["captureAllowed"])
        self.assertEqual(self.post().status_code, 409)

    def test_guest_script_fixed_imports_read_only_query_and_no_servicing_or_policy(self):
        script = Path("scripts\\dbatools-assessment.ps1").read_text(encoding="utf-8")
        rendered = render_guest(script, self.run["id"], "dbatools-assessment",
                                target=self.run["targets"][0], target_build=TARGET_BUILD)
        self.assertNotIn("__RUN_ID__", rendered)
        for required in ("2025.8.5", "2.5.5", "Get-AuthenticodeSignature", "Import-Module -Name $manifest",
                         "Invoke-DbaQuery -SqlInstance $connection", "-EnableException", "SERVERPROPERTY",
                         "-EncryptConnection -TrustServerCertificate", "S-1-5-18", "np:\\\\.\\pipe\\sql\\query",
                         "'If-None-Match'='*'"):
            self.assertIn(required, script)
        for forbidden in ("Install-Module", "Set-ExecutionPolicy", "Set-DbatoolsConfig", "Get-DbaBuild",
                          "ServicePointManager", "Update-Module", "Invoke-Expression", "BACKUP DATABASE"):
            self.assertNotIn(forbidden, script)

    def test_installation_has_separate_approval_evidence_and_does_not_run_consumer(self):
        route = f"/api/runs/{self.run['id']}/dbatools/install"
        self.assertEqual(self.client.get(route).json["status"], "not_collected")
        self.azure.guest.assert_not_called()
        self.assertEqual(self.client.post(route, json={"approved": True}).status_code, 403)
        for body in ({}, {"approved": True, "url": "https://example.invalid"}, {"approved": True, "version": "latest"}):
            self.assertEqual(self.client.post(route, json=body, headers=self.headers).status_code, 409)
        self.azure.guest.return_value = installation(self.run)
        response = self.client.post(route, json={"approved": True}, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.json)
        self.app.extensions["factory"].pool.submit(lambda: None).result(timeout=10)
        response = self.client.get(route)
        self.assertEqual(response.json["status"], "installed")
        self.azure.guest.assert_called_once_with("dbatools-install", self.run)
        self.assertEqual(self.client.get(self.route).json["status"], "not_collected")
        self.assertEqual(self.store.get(self.run["id"])["stages"], {})
        self.assertEqual(self.client.post(route, json={"approved": True}, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.get(route).json["observations"], response.json["observations"])

    def test_failed_installation_and_wrong_pin_cannot_be_success(self):
        valid = installation(self.run)
        for change in ({"SQLExecuted": True}, {"schemaVersion": 2}, {"status": "success"}):
            result = copy.deepcopy(valid)
            result["installation"].update(change)
            with self.assertRaises(GateError):
                validate_installation(result, self.run)
        result = copy.deepcopy(valid)
        result["installation"]["modules"][0]["packageSha256"] = "b" * 64
        with self.assertRaises(GateError):
            validate_installation(result, self.run)
        self.azure.guest.return_value = {**valid, "installation": {
            "schemaVersion": 1, "SQLExecuted": False, "status": "failed", "failurePhase": "import"}}
        response = self.client.post(f"/api/runs/{self.run['id']}/dbatools/install",
                                    json={"approved": True}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        self.app.extensions["factory"].pool.submit(lambda: None).result(timeout=10)
        response = self.client.get(f"/api/runs/{self.run['id']}/dbatools/install")
        self.assertEqual(response.json["status"], "failed")

    def test_post_returns_durable_job_before_remote_completion_and_get_never_replays(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def delayed(*args):
            release.wait(timeout=10)
            return observation(self.run)

        self.azure.guest.side_effect = delayed
        response = self.client.post(self.route, json={"approved": True}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json["jobId"])
        self.assertEqual(self.client.get(self.route).json["status"], "running")
        self.assertEqual(self.post().status_code, 409)
        release.set()
        self.app.extensions["factory"].pool.submit(lambda: None).result(timeout=10)
        self.assertEqual(self.client.get(self.route).json["status"], "observed")
        self.assertEqual(self.azure.guest.call_count, 1)
