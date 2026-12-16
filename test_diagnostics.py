import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from azure.core.exceptions import AzureError
from flask import Flask

import diagnostics
from engine_factory import Store


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / "factory.db")
        from test_engine_factory import selected_run
        self.run = selected_run(self.store)
        self.azure = SimpleNamespace(credential=object(), guest=Mock())
        self.name = self.run["id"] + "/factory-engine-" + "a" * 20 + ".json.execution.json"
        self.payload = json.dumps({"command": "factory-engine-" + "a" * 20, "instanceView": {
            "executionState": "TimedOut", "exitCode": 4,
            "output": "Setup result is in a separate log; this is the wrapper."}}).encode()
        self.blobs = {self.name: self.payload}
        self.container = Mock()
        self.container.list_blobs.side_effect = lambda **kwargs: [
            SimpleNamespace(name=name, size=len(payload), last_modified="2026-12-08")
            for name, payload in self.blobs.items()]
        self.container.get_blob_client.side_effect = self.blob_client
        self.storage = Mock()
        self.storage.__enter__ = Mock(return_value=self.storage)
        self.storage.__exit__ = Mock(return_value=False)
        self.storage.get_container_client.return_value = self.container
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"FACTORY_STORAGE_ACCOUNT": "privateaccount"}).start()
        self.factory = patch("diagnostics.BlobServiceClient", return_value=self.storage).start()
        self.service = diagnostics.Diagnostics(self.store, self.azure)

    def blob_client(self, name):
        client = Mock()
        client.download_blob.return_value.readall.return_value = self.blobs[name]
        return client

    def test_retained_wrapper_and_real_setup_are_separate_and_read_only(self):
        setup_name = self.run["id"] + "/diagnostics/factory-outcome-observe-real.json"
        self.blobs[setup_name] = json.dumps({
            "summary": {"redactedHeader": ["Final result: Passed but reboot required", "Exit code: 3010"]},
            "sql": {"version": "16.0.1000.6"}}).encode()
        before = self.store.get(self.run["id"])
        result = self.service.get(self.run["id"])
        self.assertEqual(result["status"], "available")
        self.assertEqual(len(result["artifacts"]), 2)
        self.assertEqual({item["kind"] for item in result["artifacts"]},
                         {"run_command", "sql_setup_diagnostic"})
        self.assertIn('"exitCode": 4', result["artifacts"][0]["text"])
        self.assertIn("3010", result["artifacts"][1]["text"])
        self.assertEqual(self.store.get(self.run["id"]), before)
        self.assertEqual(self.store.jobs(self.run["id"]), [])
        self.azure.guest.assert_not_called()
        self.assertEqual(result["artifacts"][0]["originalSha256"],
                         hashlib.sha256(self.payload).hexdigest())

    def test_credentials_and_sas_redacted_in_artifact_and_controller_error(self):
        secret = {"Password": "hidden-password", "token": "hidden-generic", "apiKey": "hidden-api",
                  "protectedParameters": [{"value": "hidden-protected"}],
                  "message": "GET https://private/blob?sv=1&sig=hidden-sas "
                             "SQLSVCPASSWORD='hidden-sql' Password=hidden-pwd; Authorization: Bearer hidden-token"}
        self.blobs[self.name] = json.dumps(secret).encode()
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started,error) VALUES(?,?,?,?,?,?)",
                       ("job", self.run["id"], "upgrade", "uncertain", "2026-12-08",
                        "GET https://private/blob?sig=hidden-journal"))
        result = self.service.get(self.run["id"])
        output = json.dumps(result)
        for value in ("hidden-password", "hidden-protected", "hidden-sas", "hidden-sql",
                      "hidden-pwd", "hidden-token", "hidden-journal", "hidden-generic", "hidden-api"):
            self.assertNotIn(value, output)
        self.assertTrue(result["artifacts"][0]["redacted"])
        self.assertNotEqual(result["artifacts"][0]["sha256"], result["artifacts"][0]["originalSha256"])

    def test_scope_and_size_bounds_do_not_read_arbitrary_or_large_artifacts(self):
        large = self.run["id"] + "/diagnostics/large.json"
        self.blobs[large] = b"x" * (diagnostics.MAX_ARTIFACT_BYTES + 1)
        self.blobs[self.run["id"] + "/baseline.json"] = b"private baseline"
        self.blobs["other-run/diagnostics/secret.json"] = b"other run"
        result = self.service.get(self.run["id"])
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["truncated"])
        self.assertEqual([item["name"] for item in result["artifacts"]], [self.name])
        self.assertEqual([call.args[0] for call in self.container.get_blob_client.call_args_list], [self.name])

    def test_storage_failure_is_explicit_and_never_looks_like_clean_logs(self):
        self.container.list_blobs.side_effect = AzureError("private internal details")
        with self.assertLogs("diagnostics", level="ERROR"):
            result = self.service.get(self.run["id"])
        self.assertEqual(result["status"], "unavailable")
        self.assertTrue(result["errors"])
        self.assertNotIn("private internal details", json.dumps(result))

    def test_imported_case_never_reads_cloud(self):
        run = self.store.get(self.run["id"])
        run.update(kind="read-only-assessment-case", source="example-blocked")
        with self.store.connect() as db:
            db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(run), run["id"]))
        self.assertEqual(self.service.get(run["id"])["status"], "not_applicable")
        self.factory.assert_not_called()

    def test_download_is_redacted_attachment_and_cannot_cross_run(self):
        self.blobs[self.name] = b'{"error":"https://private/blob?sig=hidden"}'
        app = Flask(__name__)
        app.register_error_handler(diagnostics.GateError, lambda error: (json.dumps({"error": str(error)}), 409))
        diagnostics.register_diagnostics(app, self.store, self.azure)
        client = app.test_client()
        artifact = self.service.get(self.run["id"])["artifacts"][0]
        response = client.get(artifact["downloadUrl"])
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"hidden", response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("attachment;", response.headers["Content-Disposition"])
        other = self.store.create()
        cross_run = artifact["downloadUrl"].replace(self.run["id"], other["id"])
        self.assertEqual(client.get(cross_run).status_code, 409)
        with self.assertRaises(diagnostics.GateError):
            app.extensions["diagnostics"].store.get("unknown")
        self.assertFalse(diagnostics._permitted_name(other["id"], self.name))

    def test_explicit_capture_allows_uncertain_without_changing_original_run_job_or_lease(self):
        run = self.store.get(self.run["id"])
        run["stages"]["upgrade"] = {"status": "uncertain", "error": "Original wrapper timed out."}
        self.store.save(run)
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started,error) VALUES(?,?,?,?,?,?)",
                       ("original", run["id"], "upgrade", "uncertain", "2026-12-08", "Original evidence"))
        self.azure.collect_postmortem = Mock(return_value={
            "artifact": run["id"] + "/diagnostics/factory-postmortem-actual.json",
            "host": diagnostics.SOURCE, "sha256": "a" * 64, "arcCommand": "factory-postmortem-actual"})
        result, status = self.service.capture(run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(self.store.get(run["id"]), run)
        jobs = {job["id"]: job for job in self.store.jobs(run["id"])}
        self.assertEqual(jobs["original"]["status"], "uncertain")
        self.assertEqual(jobs["original"]["error"], "Original evidence")
        self.assertEqual([job["status"] for job in jobs.values() if job["action"] == "postmortem"], ["completed"])
        self.azure.collect_postmortem.assert_called_once_with(run)
        self.azure.guest.assert_not_called()
        self.assertTrue(result["captureAllowed"])

    def test_capture_blocks_other_running_work_before_guest_and_retains_failure(self):
        run = self.store.get(self.run["id"])
        run["stages"]["upgrade"] = {"status": "failed"}
        self.store.save(run)
        self.azure.collect_postmortem = Mock()
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       ("active", run["id"], "validate", "running", "2026-12-08"))
        with self.assertRaises(diagnostics.GateError):
            self.service.capture(run["id"])
        self.azure.collect_postmortem.assert_not_called()
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='completed' WHERE id='active'")
        self.azure.collect_postmortem.side_effect = diagnostics.UncertainExecution("remote unknown")
        with self.assertLogs("diagnostics", level="ERROR"):
            result, status = self.service.capture(run["id"])
        self.assertEqual(status, 502)
        self.assertTrue(result["errors"])
        self.assertEqual(self.store.get(run["id"])["stages"]["upgrade"]["status"], "failed")
        self.assertEqual([job["status"] for job in self.store.jobs(run["id"])
                          if job["action"] == "postmortem"], ["uncertain"])

    def test_malformed_json_is_explicitly_omitted_instead_of_exposing_unparsed_secrets(self):
        self.blobs[self.name] = b'{"Password":"hidden-unparsed"'
        result = self.service.get(self.run["id"])
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["artifacts"], [])
        self.assertTrue(result["errors"])
        self.assertNotIn("hidden-unparsed", json.dumps(result))

    def test_incomplete_collector_result_cannot_be_recorded_as_success(self):
        run = self.store.get(self.run["id"])
        run["stages"]["upgrade"] = {"status": "uncertain"}
        self.store.save(run)
        self.azure.collect_postmortem = Mock(return_value=None)
        with self.assertLogs("diagnostics", level="ERROR"):
            result, status = self.service.capture(run["id"])
        self.assertEqual(status, 502)
        self.assertTrue(result["errors"])
        self.assertEqual(self.store.jobs(run["id"])[0]["status"], "failed")

    def test_real_app_auth_csrf_and_readonly_execution_setting(self):
        from app import create_app
        run = self.store.get(self.run["id"])
        run["stages"]["upgrade"] = {"status": "uncertain"}
        self.store.save(run)
        self.azure.collect_postmortem = Mock(return_value={
            "artifact": run["id"] + "/diagnostics/factory-postmortem-http.json",
            "host": diagnostics.SOURCE, "sha256": "b" * 64, "arcCommand": "factory-postmortem-http"})
        with patch.dict(os.environ, {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, self.azure)
            self.addCleanup(app.extensions["factory"].pool.shutdown)
            client = app.test_client()
            path = "/api/runs/" + run["id"] + "/diagnostics"
            auth = ("operator", "test-only")
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.get(path + "/" + "a" * 64 + "/download").status_code, 401)
            self.assertEqual(client.post(path + "/capture", json={}).status_code, 401)
            self.assertEqual(client.post(path + "/capture", json={}, auth=auth).status_code, 403)
            client.get("/", auth=auth)
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            self.assertEqual(client.get(path, auth=auth).status_code, 200)
            self.azure.collect_postmortem.assert_not_called()
            self.assertEqual(client.post(path + "/capture", json={"script": "not allowed"},
                                         auth=auth, headers=headers).status_code, 409)
            self.assertEqual(client.post(path + "/capture", json={}, auth=auth, headers=headers).status_code, 200)
            self.azure.collect_postmortem.assert_called_once()


if __name__ == "__main__":
    unittest.main()
