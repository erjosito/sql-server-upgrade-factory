import copy
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

from flask import Flask

from connectivity import Connectivity, register_connectivity
from engine_factory import GateError, SOURCE, Store, UncertainExecution


def snapshot(rows=None):
    rows = rows or []
    return {
        "schemaVersion": 1, "status": "captured" if rows else "empty_snapshot",
        "capturedAtUtc": "2026-12-08T15:00:00Z", "completedAtUtc": "2026-12-08T15:00:01Z",
        "source": "sys.dm_exec_connections + sys.dm_exec_sessions", "limit": 200, "truncated": False,
        "requiredPermission": "VIEW SERVER STATE", "rows": copy.deepcopy(rows),
    }


def row(address="192.0.2.1", kind="tcp_ip", transport="TCP", number=1):
    return {
        "sessionId": number + 50, "connectionId": f"00000000-0000-0000-0000-{number:012d}",
        "transport": transport, "clientAddress": address, "clientPort": 50000 if kind == "tcp_ip" else None,
        "addressKind": kind, "hostName": "<img onerror=alert(1)>", "programName": "SSMS",
        "databaseName": "Example",
    }


class ConnectivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "factory.db")
        from test_engine_factory import selected_run
        self.run = selected_run(self.store)
        self.azure = Mock()
        self.azure.guest.return_value = {"host": SOURCE, "callerSnapshot": snapshot(), "arcCommand": "actual-command"}
        self.service = Connectivity(self.store, self.azure)

        @contextmanager
        def lock(_run_id, target):
            self.assertEqual(target, self.run["targets"][0])
            yield
        self.azure.execution_lock.side_effect = lock

    def tearDown(self):
        self.temp.cleanup()

    def test_get_old_run_never_collects_or_updates_facts(self):
        before = self.store.get(self.run["id"])
        data = self.service.get(self.run["id"])
        self.assertIsNone(data["latest"])
        self.assertTrue(data["captureAllowed"])
        self.azure.guest.assert_not_called()
        self.assertEqual(self.store.get(self.run["id"]), before)

    def test_explicit_capture_is_sidecar_not_baseline_and_keeps_real_timing(self):
        self.run["baseline"] = {"queryStoreEvidence": {"status": "disabled"}}
        self.run["stages"]["upgrade"] = {
            "status": "passed", "started": "2026-12-08T13:00:00Z", "finished": "2026-12-08T14:00:00Z"
        }
        self.store.save(self.run)
        self.azure.guest.return_value["callerSnapshot"] = snapshot([row()])
        before = self.store.get(self.run["id"])
        data, status = self.service.capture(self.run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data["latest"]["relationToUpgrade"], "post_upgrade")
        self.assertEqual(data["latest"]["callerSnapshot"]["capturedAtUtc"], "2026-12-08T15:00:00Z")
        self.assertEqual(data["latest"]["callerSnapshot"]["rows"][0]["clientAddress"], "192.0.2.1")
        self.assertEqual(data["latest"]["provenance"]["arcCommand"], "actual-command")
        self.assertEqual(self.store.get(self.run["id"]), before)
        self.azure.guest.assert_called_once_with("caller-snapshot", before)
        self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "completed")

    def test_empty_and_non_ip_local_and_tcp_are_not_conflated(self):
        first, _ = self.service.capture(self.run["id"])
        self.assertEqual(first["latest"]["callerSnapshot"]["status"], "empty_snapshot")
        self.assertEqual(first["latest"]["relationToUpgrade"], "unknown")
        observed = [
            row(number=1), row("127.0.0.1", "local", "TCP", 2),
            row("<local machine>", "non_ip_transport", "Shared memory", 3)
        ]
        self.azure.guest.return_value["callerSnapshot"] = snapshot(observed)
        data, _ = self.service.capture(self.run["id"])
        self.assertEqual(data["latest"]["callerSnapshot"]["rows"], observed)
        self.assertEqual(len(data["latest"]["callerSnapshot"]["rows"]), 3)

    def test_busy_or_uncertain_native_job_prevents_guest(self):
        job = self.store.claim(self.run["id"], "upgrade")
        self.assertFalse(self.service.get(self.run["id"])["captureAllowed"])
        with self.assertRaises(GateError):
            self.service.capture(self.run["id"])
        self.store.finish(job, "Inspect before retry", uncertain=True)
        with self.assertRaises(GateError):
            self.service.capture(self.run["id"])
        self.azure.guest.assert_not_called()

    def test_uncertain_stage_without_job_also_blocks_globally(self):
        other = self.store.create()
        other["stages"]["upgrade"] = {"status": "uncertain"}
        self.store.save(other)
        with self.assertRaises(GateError):
            self.service.capture(self.run["id"])
        self.azure.guest.assert_not_called()

    def test_target_readonly_archive_and_recovery_guards(self):
        changes = [
            {"source": "example-blocked"},
            {"targets": [{"server": "example-blocked", "instance": "MSSQLSERVER"}]},
            {"targets": [None]}, {"kind": "read-only-assessment-case"},
            {"previewSnapshot": {}}, {"archived": True}, {"readOnly": True},
            {"recovery": {"status": "completed"}},
        ]
        for change in changes:
            with self.subTest(change=change):
                run = copy.deepcopy(self.run)
                run.update(change)
                with self.store.connect() as db:
                    db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(run), run["id"]))
                self.assertFalse(self.service.get(run["id"])["captureAllowed"])
                with self.assertRaises(GateError):
                    self.service.capture(run["id"])
        self.azure.guest.assert_not_called()
        self.assertEqual(self.store.jobs(self.run["id"]), [])

    def test_same_global_claim_blocks_native_and_archive_while_collecting(self):
        def collect(_operation, run):
            with self.assertRaises(GateError):
                self.store.claim(run["id"], "upgrade")
            with self.assertRaises(GateError):
                self.store.archive(run["id"], True)
            with self.assertRaises(GateError):
                self.store.delete_draft(run["id"])
            return {"host": SOURCE, "callerSnapshot": snapshot()}
        self.azure.guest.side_effect = collect
        self.service.capture(self.run["id"])

    def test_failures_persist_sanitized_sidecar_and_uncertain_blocks_retry(self):
        self.azure.guest.side_effect = UncertainExecution("https://private?sig=SECRET")
        with self.assertLogs("connectivity", level="ERROR") as log:
            data, status = self.service.capture(self.run["id"])
        self.assertEqual(status, 502)
        self.assertEqual(data["latest"]["status"], "uncertain")
        self.assertFalse(data["captureAllowed"])
        self.assertNotIn("SECRET", json.dumps(data))
        self.assertNotIn("SECRET", str(log.output))
        self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "uncertain")
        self.assertNotIn("baseline", self.store.get(self.run["id"]))

    def test_controller_restart_exposes_interrupted_capture_as_uncertain_without_get_writes(self):
        job = self.store.claim(self.run["id"], "connectivity-snapshot")
        observation = {"id": "interrupted", "jobId": job, "status": "running", "callerSnapshot": None}
        with self.store.connect() as db:
            db.execute("INSERT INTO connectivity_observations VALUES(?,?,?,?)",
                       ("interrupted", self.run["id"], "2026-12-08T15:00:00Z", json.dumps(observation)))
        restarted_store = Store(self.store.path)
        restarted = Connectivity(restarted_store, self.azure)
        data = restarted.get(self.run["id"])
        self.assertEqual(data["latest"]["status"], "uncertain")
        self.assertFalse(data["captureAllowed"])
        with self.store.connect() as db:
            stored = json.loads(db.execute("SELECT data FROM connectivity_observations").fetchone()["data"])
        self.assertEqual(stored, observation)
        self.azure.guest.assert_not_called()

    def test_invalid_or_duplicate_or_oversized_guest_data_is_explicit_failure(self):
        cases = []
        over = snapshot([row(number=n) for n in range(1, 202)])
        cases.append({"host": SOURCE, "callerSnapshot": over})
        duplicate = snapshot([row(), row()])
        cases.append({"host": SOURCE, "callerSnapshot": duplicate})
        cases.append({"host": "example-blocked", "callerSnapshot": snapshot()})
        invalid = snapshot()
        del invalid["completedAtUtc"]
        cases.append({"host": SOURCE, "callerSnapshot": invalid})
        for result in cases:
            with self.subTest(result=result), self.assertLogs("connectivity", level="ERROR"):
                self.azure.guest.return_value = result
                data, status = self.service.capture(self.run["id"])
                self.assertEqual(status, 502)
                self.assertEqual(data["latest"]["status"], "failed")
                self.assertIsNone(data["latest"]["callerSnapshot"])

    def test_permission_denial_is_retained_not_success_shaped_zero(self):
        self.azure.guest.return_value["callerSnapshot"].update(status="permission_denied")
        data, status = self.service.capture(self.run["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data["latest"]["status"], "unavailable")
        self.assertEqual(data["latest"]["callerSnapshot"]["status"], "permission_denied")

    def test_routes_get_does_not_collect_post_requires_empty_explicit_body(self):
        app = Flask(__name__)
        register_connectivity(app, self.store, self.azure)

        @app.errorhandler(GateError)
        def gate(error):
            return {"error": str(error)}, 409
        client = app.test_client()
        self.assertEqual(client.get(f"/api/runs/{self.run['id']}/connectivity").status_code, 200)
        self.azure.guest.assert_not_called()
        url = f"/api/runs/{self.run['id']}/connectivity/capture"
        self.assertEqual(client.post(url, json={"source": "other"}).status_code, 409)
        self.azure.guest.assert_not_called()
        response = client.post(url, json={})
        self.assertEqual(response.status_code, 200)
        self.assertIn("latest", response.json)
        self.azure.guest.assert_called_once()
