import json
import hashlib
import tempfile
import unittest
import requests
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

from app import create_app
from factory import Azure, GateError, advisory_schema, knowledge_pack
from engine_factory import Factory, SOURCE, STAGES, Store, TARGET_BUILD, UncertainExecution


class FakeAzure:
    def __init__(self):
        self.calls = []


class AzureReadTests(unittest.TestCase):
    def test_arm_retries_transient_reads_but_never_mutations(self):
        azure = Azure()
        azure.credential = Mock()
        azure.credential.get_token.return_value.token = "unit-test-token"
        azure.http = Mock()
        failure = requests.Response()
        failure.status_code = 503
        failure.raw = Mock()
        success = Mock(content=b"{}")
        success.json.return_value = {"statuses": []}
        azure.http.request.side_effect = [failure, requests.Timeout(), success]
        with patch("factory.time.sleep"):
            self.assertEqual(azure.arm("GET", "/test"), {"statuses": []})
        self.assertEqual(azure.http.request.call_count, 3)
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            azure.http.request.reset_mock(side_effect=True)
            azure.http.request.return_value = failure
            with self.assertRaises(requests.HTTPError):
                azure.arm(method, "/test", {})
            azure.http.request.assert_called_once()

    def test_arm_read_exhaustion_and_permanent_failures_remain_errors(self):
        azure = Azure()
        azure.credential = Mock()
        azure.http = Mock()
        for status, attempts in ((503, 4), (403, 1), (404, 1)):
            failure = requests.Response()
            failure.status_code = status
            failure.raw = Mock()
            azure.http.request.reset_mock(side_effect=True)
            azure.http.request.return_value = failure
            with patch("factory.time.sleep"), self.assertRaises(requests.HTTPError):
                azure.arm("GET", "/test")
            self.assertEqual(azure.http.request.call_count, attempts)


class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = FakeAzure()
        self.factory = Factory(self.store, self.azure)
        self.run = self.store.create()

    def tearDown(self):
        self.factory.pool.shutdown()
        self.temp.cleanup()

    def test_current_connectivity_http_auth_csrf_busy_case_and_full_failure_dto(self):
        from test_engine_factory import selected_run
        self.run = selected_run(self.store)
        azure = Mock()
        azure.execution_lock.side_effect = lambda _, target: nullcontext()
        azure.guest.side_effect = UncertainExecution("private-transport-error")
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false",
                                      "FACTORY_EXAMPLES_ENABLED": "true"}):
            app = create_app(self.store, azure)
        try:
            client = app.test_client()
            auth = ("operator", "test-only")
            path = f"/api/runs/{self.run['id']}/connectivity"
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.post(path + "/capture", json={}, auth=auth).status_code, 403)
            client.get("/", auth=auth)
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            self.assertTrue(client.get(path, auth=auth).json["captureAllowed"])
            self.assertEqual(client.post(path + "/capture", json={"unexpected": True},
                                         auth=auth, headers=headers).status_code, 409)
            case = next(row for row in self.store.list() if row["kind"] == "read-only-assessment-case")
            self.assertEqual(client.post(f"/api/runs/{case['id']}/connectivity/capture",
                                         json={}, auth=auth, headers=headers).status_code, 409)
            job = self.store.claim(self.run["id"], "upgrade")
            self.assertFalse(client.get(path, auth=auth).json["captureAllowed"])
            self.assertEqual(client.post(path + "/capture", json={}, auth=auth, headers=headers).status_code, 409)
            azure.guest.assert_not_called()
            with self.store.connect() as db:
                db.execute("UPDATE jobs SET status='failed' WHERE id=?", (job,))
            before = self.store.get(self.run["id"])
            response = client.post(path + "/capture", json={}, auth=auth, headers=headers)
            self.assertEqual(response.status_code, 502)
            self.assertEqual(response.json["latest"]["status"], "uncertain")
            self.assertIsNone(response.json["latest"]["callerSnapshot"])
            self.assertFalse(response.json["captureAllowed"])
            self.assertNotIn("private-transport-error", response.get_data(as_text=True))
            self.assertEqual(self.store.get(self.run["id"]), before)
            azure.guest.assert_called_once()
            self.assertEqual(azure.guest.call_args.args[0], "caller-snapshot")
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_authentication_failures_are_rate_limited(self):
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only-password"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            with patch("app.time.monotonic", return_value=100):
                for _ in range(10):
                    self.assertEqual(client.get("/api/runs").status_code, 401)
                self.assertEqual(client.get("/api/runs").status_code, 429)
            with patch("app.time.monotonic", return_value=161):
                self.assertEqual(client.get("/api/runs", auth=("operator", "test-only-password")).status_code, 200)
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_diagnostics_http_auth_readonly_capture_guards_failure_dto_and_protected_download(self):
        from test_engine_factory import selected_run
        self.run = selected_run(self.store)
        azure = Mock()
        azure.collect_postmortem.side_effect = UncertainExecution("private-collector-transport")
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false",
                                      "FACTORY_STORAGE_ACCOUNT": "", "FACTORY_EXAMPLES_ENABLED": "true"}):
            app = create_app(self.store, azure)
            try:
                client = app.test_client()
                auth = ("operator", "test-only")
                path = f"/api/runs/{self.run['id']}/diagnostics"
                download = path + "/" + "a" * 64 + "/download"
                self.assertEqual(client.get(path).status_code, 401)
                self.assertEqual(client.get(download).status_code, 401)
                self.assertEqual(client.post(path + "/capture", json={}, auth=auth).status_code, 403)
                client.get("/", auth=auth)
                with client.session_transaction() as session:
                    headers = {"X-CSRF-Token": session["csrf"]}
                case = next(row for row in self.store.list() if row["kind"] == "read-only-assessment-case")
                case_path = f"/api/runs/{case['id']}/diagnostics"
                self.assertEqual(client.get(case_path, auth=auth).json["status"], "not_applicable")
                self.assertEqual(client.post(case_path + "/capture", json={}, auth=auth,
                                             headers=headers).status_code, 409)
                self.run["stages"]["upgrade"] = {"status": "uncertain"}
                self.store.save(self.run)
                with self.store.connect() as db:
                    db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                               ("original-upgrade", self.run["id"], "upgrade", "uncertain", "2026-12-08T13:00:00Z"))
                self.assertTrue(client.get(path, auth=auth).json["captureAllowed"])
                self.assertEqual(client.post(path + "/capture", json={"command": "not permitted"},
                                             auth=auth, headers=headers).status_code, 409)
                with self.store.connect() as db:
                    db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                               ("running-guard", self.run["id"], "validate", "running", "2026-12-08T14:00:00Z"))
                self.assertFalse(client.get(path, auth=auth).json["captureAllowed"])
                self.assertEqual(client.post(path + "/capture", json={}, auth=auth,
                                             headers=headers).status_code, 409)
                azure.collect_postmortem.assert_not_called()
                with self.store.connect() as db:
                    db.execute("UPDATE jobs SET status='completed' WHERE id='running-guard'")
                before = self.store.get(self.run["id"])
                with self.assertLogs("diagnostics", level="ERROR"):
                    response = client.post(path + "/capture", json={}, auth=auth, headers=headers)
                self.assertEqual(response.status_code, 502)
                self.assertTrue(response.json["errors"])
                self.assertIn("artifacts", response.json)
                self.assertIn("jobs", response.json)
                self.assertNotIn("private-collector-transport", response.get_data(as_text=True))
                self.assertEqual(self.store.get(self.run["id"]), before)
                jobs = {job["id"]: job for job in self.store.jobs(self.run["id"])}
                self.assertEqual(jobs["original-upgrade"]["status"], "uncertain")
                self.assertEqual([job["status"] for job in jobs.values() if job["action"] == "postmortem"],
                                 ["uncertain"])
                azure.collect_postmortem.assert_called_once()
                azure.guest.assert_not_called()
                azure.execution_lock.assert_not_called()
                with patch.object(app.extensions["diagnostics"], "get",
                                  return_value={"artifacts": [{"id": "a" * 64, "text": "[REDACTED]"}]}):
                    saved = client.get(download, auth=auth)
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(saved.data, b"[REDACTED]")
                self.assertEqual(saved.mimetype, "text/plain")
                self.assertEqual(saved.headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(saved.headers["Cache-Control"], "no-store")
                self.assertIn("attachment;", saved.headers["Content-Disposition"])
            finally:
                app.extensions["factory"].pool.shutdown()

    def test_restart_blocks_jobs_until_uncertain_execution_is_inspected(self):
        self.store.claim(self.run["id"], "assess")
        data = self.store.get(self.run["id"])
        data["stages"]["assess"] = {"status": "running", "completedSubstep": {"artifact": "captured-proof"}}
        self.store.save(data)
        restarted = Store(self.store.path)
        self.assertEqual(restarted.jobs(self.run["id"])[0]["status"], "uncertain")
        self.assertEqual(restarted.get(self.run["id"])["stages"]["assess"]["status"], "uncertain")
        self.assertEqual(restarted.get(self.run["id"])["stages"]["assess"]["completedSubstep"]["artifact"], "captured-proof")
        with self.assertRaises(GateError):
            restarted.claim(self.run["id"], "assess")

    def test_api_csrf_and_approval_types(self):
        app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            self.assertEqual(client.post("/api/runs", json={}).status_code, 403)
            client.get("/")
            with client.session_transaction() as session:
                token = session["csrf"]
            headers = {"X-CSRF-Token": token}
            response = client.post("/api/runs", json={}, headers=headers)
            self.assertEqual(response.status_code, 201)
            run_id = response.json["id"]
            response = client.post(f"/api/runs/{run_id}/actions/discover",
                                   json={"approved": "false"}, headers=headers)
            self.assertEqual(response.status_code, 409)
            response = client.post(f"/api/runs/{run_id}/actions/rehearse",
                                   json={"approved": True}, headers=headers)
            self.assertEqual(response.status_code, 409)
            self.assertIn("disabled", response.json["error"])
            self.assertEqual(self.azure.calls, [])
            self.assertEqual(client.get("/health").json, {"status": "ok"})
            self.assertEqual(client.get("/knowledge/TOOLING").status_code, 200)
            self.assertEqual(client.get("/knowledge/unknown").status_code, 404)
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_run_creation_restricts_explicit_configuration_to_single_pilot(self):
        app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            client.get("/")
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            supported = {"targets": [{"server": SOURCE, "instance": "MSSQLSERVER"}], "targetBuild": TARGET_BUILD}
            response = client.post("/api/runs", json=supported, headers=headers)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json["source"], SOURCE)
            rtm = client.post("/api/runs", json={"targetBuild": "16.0.1000.6"}, headers=headers)
            self.assertEqual(rtm.status_code, 201)
            self.assertEqual(rtm.json["targetBuild"], "16.0.1000.6")
            catalog = client.get("/api/config").json["upgradeTargets"]
            self.assertEqual({item["targetBuild"] for item in catalog}, {TARGET_BUILD, "16.0.1000.6"})
            self.assertEqual(client.post("/api/runs", headers=headers).status_code, 201)
            for invalid in ([], None, {"extra": "value"}, {"targets": []},
                            {"targets": [{"server": "other", "instance": "MSSQLSERVER"}]},
                            {"targets": supported["targets"] * 2},
                            {"targets": [{"server": SOURCE, "instance": "OTHER"}]},
                            {"targetBuild": "unsupported"}, {"targets": "pilot"}):
                with self.subTest(invalid=invalid), patch.object(
                        self.store, "create", side_effect=AssertionError("Must not create unsupported run")):
                    response = client.post("/api/runs", data=json.dumps(invalid),
                                           content_type="application/json", headers=headers)
                    self.assertEqual(response.status_code, 409, response.json)
                    if isinstance(invalid, dict) and ("targets" in invalid or "targetBuild" in invalid):
                        self.assertIn("Unsupported target" if invalid.get("targetBuild") == "unsupported" else
                                      "Demo restriction", response.json["error"])
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_dynamic_knowledge_registry_lists_and_serves_new_document(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            content = ("# Technical upgrade details\n\nKnowledge ID: NEW-DOC\nReviewed: today\nScope: test\n\n"
                       "## Details\n\n```sql\nSELECT 1;\n```\n\nFirst factual paragraph.\nContinued prose.\n\nSecond paragraph.")
            (root / "NEW-DOC.md").write_text(content, encoding="utf-8")
            with patch("factory.KNOWLEDGE_DIR", root):
                pack = knowledge_pack()
                self.assertEqual(pack["documents"], [{"id": "NEW-DOC", "title": "Technical upgrade details",
                                                      "summary": "First factual paragraph. Continued prose."}])
                self.assertEqual(pack["corpus"], content)
                schema = advisory_schema(["NEW-DOC"])
                self.assertEqual(schema["properties"]["findings"]["items"]["properties"]["knowledgeIds"]["items"]["enum"],
                                 ["NEW-DOC"])
                app = create_app(self.store, self.azure)
                try:
                    client = app.test_client()
                    self.assertEqual(client.get("/api/config").json["knowledgeDocuments"], pack["documents"])
                    self.assertEqual(client.get("/knowledge/NEW-DOC").text, content)
                    self.assertEqual(client.get("/knowledge/unknown").status_code, 404)
                    # Reload on each request so newly added documents do not require hardcoded updates.
                    (root / "ANOTHER.md").write_text("# Another title\n\nAnother summary.", encoding="utf-8")
                    self.assertEqual(client.get("/knowledge/ANOTHER").status_code, 200)
                    self.assertEqual([doc["id"] for doc in knowledge_pack()["documents"]], ["ANOTHER", "NEW-DOC"])
                    self.assertEqual(knowledge_pack()["corpus"], "# Another title\n\nAnother summary.\n\n" + content)
                finally:
                    app.extensions["factory"].pool.shutdown()

    def test_wave_plans_persist_real_inventory_without_native_work_or_run_mutation(self):
        inventory = {"collectedAt": "inventory-time", "instances": [
            {"id": "/actual/engine-one", "host": "shared-arc-host", "reportedVersion": "15.0.4405.4"},
            {"id": "/actual/engine-two", "host": SOURCE, "reportedVersion": "16.0.1000.6"}]}
        self.azure.discover = Mock(return_value=inventory)
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "false"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            client.get("/")
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            body = {"name": "Estate rollout", "targetBuild": TARGET_BUILD, "waves": [
                {"name": "Pilot", "resourceIds": ["/actual/engine-one"]},
                {"name": "Next", "resourceIds": ["/actual/engine-two"]}]}
            self.assertEqual(client.post("/api/wave-plans", json=body).status_code, 403)
            self.assertEqual(client.get("/api/wave-plans").json, {"plans": []})
            self.store.claim(self.run["id"], "upgrade")
            with patch.object(self.store, "save", side_effect=AssertionError("No run mutation")), patch.object(
                    self.store, "claim", side_effect=AssertionError("No native claims")):
                response = client.post("/api/wave-plans", json=body, headers=headers)
            self.assertEqual(response.status_code, 201, response.json)
            plan = response.json
            self.assertEqual(plan["status"], "planning-only")
            self.assertEqual(plan["inventoryCollectedAt"], "inventory-time")
            self.assertEqual(plan["waves"][0]["targets"], [inventory["instances"][0]])
            self.assertEqual(client.get("/api/wave-plans").json["plans"], [plan])
            self.assertEqual(self.store.get(self.run["id"]), self.run)
            self.assertEqual(self.store.jobs(self.run["id"])[0]["status"], "running")
            self.assertEqual(self.azure.calls, [])
            with self.store.connect() as db:
                stored = json.loads(db.execute("SELECT data FROM wave_plans WHERE id=?", (plan["id"],)).fetchone()["data"])
            self.assertEqual(stored, plan)
            self.azure.discover.assert_called_once()
            rtm = client.post("/api/wave-plans", json={**body, "targetBuild": "16.0.1000.6"}, headers=headers)
            self.assertEqual(rtm.status_code, 201)
            self.assertEqual(rtm.json["targetBuild"], "16.0.1000.6")
            for invalid in (
                    {**body, "waves": [{"name": "Unknown", "resourceIds": ["/invented"]}]},
                    {**body, "waves": [{"name": "Repeated", "resourceIds": ["/actual/engine-one", "/ACTUAL/ENGINE-ONE"]}]},
                    {**body, "waves": [{"name": "One", "resourceIds": ["/actual/engine-one"]},
                                     {"name": "Two", "resourceIds": ["/actual/engine-one"]}]},
                    {**body, "waves": []}, {**body, "targetBuild": "unsupported"}, {**body, "name": ""},
                    {**body, "waves": [{"name": "Empty", "resourceIds": []}]}):
                with self.subTest(invalid=invalid):
                    response = client.post("/api/wave-plans", json=invalid, headers=headers)
                    self.assertEqual(response.status_code, 409, response.json)
            for newer in ({"reportedVersion": "17.0.1000.7"}, {"reportedPatch": "17.0"},
                          {"version": "SQL Server 2025"}, {"version": "17"}):
                self.azure.discover.return_value = {"collectedAt": "fresh-time", "instances": [
                    {"id": "/actual/engine-one", **newer}, inventory["instances"][1]]}
                response = client.post("/api/wave-plans", json=body, headers=headers)
                self.assertEqual(response.status_code, 409)
                self.assertIn("Downgrade", response.json["error"])
            self.azure.discover.return_value = {"collectedAt": "fresh-time", "instances": [
                {"id": "/actual/engine-one", "reportedPatch": TARGET_BUILD}, inventory["instances"][1]]}
            response = client.post("/api/wave-plans", json={**body, "targetBuild": "16.0.1000.6"}, headers=headers)
            self.assertEqual(response.status_code, 409)
            self.assertIn("Downgrade", response.json["error"])
            self.assertEqual({row["id"] for row in client.get("/api/wave-plans").json["plans"]}, {plan["id"], rtm.json["id"]})
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_run_names_preserve_evidence_jobs_and_survive_stale_worker_saves(self):
        original = self.store.get(self.run["id"])
        original.update(stages={"upgrade": {"status": "uncertain", "checks": ["retained"]}},
                        baseline={"proof": "retain"}, media={"hash": "retain"})
        self.store.save(original)
        stale = self.store.get(original["id"])
        job = self.store.claim(original["id"], "upgrade")
        for uncertain in (False, True):
            if uncertain:
                self.store.finish(job, "Inspect interrupted work", uncertain=True)
            jobs = self.store.jobs(original["id"])
            renamed = self.store.rename(original["id"], "  Pilot 日本語 <tag>  ")
            self.assertEqual(renamed.pop("displayName"), "Pilot 日本語 <tag>")
            self.assertTrue(renamed.pop("displayNameUpdatedAt"))
            self.assertEqual(renamed, original)
            self.store.save(stale)
            current = self.store.get(original["id"])
            self.assertEqual(current["displayName"], "Pilot 日本語 <tag>")
            self.assertEqual(self.store.jobs(original["id"]), jobs)
        self.store.rename(original["id"], " ")
        self.store.save(current)
        cleared = self.store.get(original["id"])
        self.assertNotIn("displayName", cleared)
        self.assertTrue(cleared.pop("displayNameUpdatedAt"))
        self.assertEqual(cleared, original)
        self.assertEqual(self.azure.calls, [])

    def test_run_names_reject_invalid_values_without_mutation(self):
        for value in (None, False, 12, {}, [], "x" * 121, "line\nbreak", "tab\tname", "a\x00b", "a\u2028b"):
            with self.subTest(value=value), self.assertRaises(GateError):
                self.store.rename(self.run["id"], value)
            self.assertEqual(self.store.get(self.run["id"]), self.run)
        with self.assertRaises(GateError):
            self.store.rename("unknown-run", "Pilot")

    def test_run_rename_api_requires_auth_csrf_and_only_changes_display_metadata(self):
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "false", "FACTORY_PASSWORD": "test-only",
                                      "FACTORY_EXAMPLES_ENABLED": "true"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            auth = ("operator", "test-only")
            path = f"/api/runs/{self.run['id']}/rename"
            self.assertEqual(client.post(path, json={"displayName": "Pilot"}).status_code, 401)
            self.assertEqual(client.post(path, json={"displayName": "Pilot"}, auth=auth).status_code, 403)
            client.get("/", auth=auth)
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            for body in ({}, [], {"name": "Pilot"}, {"displayName": "Pilot", "targetBuild": "other"},
                         {"displayName": None}, {"displayName": "x" * 121}):
                with self.subTest(body=body):
                    self.assertEqual(client.post(path, json=body, auth=auth, headers=headers).status_code, 409)
            response = client.post(path, json={"displayName": "<script>Pilot</script>"}, auth=auth, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["displayName"], "<script>Pilot</script>")
            rows = client.get("/api/runs", auth=auth).json
            self.assertEqual(next(row for row in rows if row["id"] == self.run["id"])["displayName"],
                             "<script>Pilot</script>")
            retained = dict(response.json)
            retained.pop("displayName")
            retained.pop("displayNameUpdatedAt")
            self.assertEqual(retained, self.run)
            self.assertEqual(self.store.jobs(self.run["id"]), [])
            self.assertEqual(self.azure.calls, [])
            response = client.post(path, json={"displayName": ""}, auth=auth, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("displayName", response.json)
            case = next(row for row in rows if row["kind"] == "read-only-assessment-case")
            case_path = f"/api/runs/{case['id']}/rename"
            self.assertEqual(client.post(case_path, json={"displayName": "Recorded blocker"},
                                         auth=auth, headers=headers).status_code, 200)
            self.assertEqual(self.store.get(case["id"])["kind"], case["kind"])
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_draft_delete_guards_all_evidence_and_native_job_history(self):
        for field in ("stages", "analysis", "baseline", "media", "checkpoint", "recovery"):
            run = self.store.create()
            run[field] = {"proof": "retain"}
            self.store.save(run)
            with self.subTest(field=field), self.assertRaises(GateError):
                self.store.delete_draft(run["id"])
            self.assertEqual(self.store.get(run["id"]), run)
        job = self.store.claim(self.run["id"], "discover")
        self.store.finish(job)
        with self.assertRaises(GateError):
            self.store.delete_draft(self.run["id"])
        self.assertEqual(len(self.store.jobs(self.run["id"])), 1)
        draft = self.store.create()
        self.store.rename(draft["id"], "Disposable named draft")
        self.store.delete_draft(draft["id"])
        with self.assertRaises(GateError):
            self.store.claim(draft["id"], "discover")
        self.assertEqual(self.store.jobs(draft["id"]), [])

    def test_archive_preserves_evidence_and_rejects_live_uncertain_work(self):
        run = self.store.get(self.run["id"])
        run.update(stages={"assess": {"status": "passed", "checks": ["recorded"]}},
                   baseline={"proof": "retain"}, media={"hash": "retain"})
        self.store.save(run)
        job = self.store.claim(run["id"], "upgrade")
        for uncertain in (False, True):
            if uncertain:
                self.store.finish(job, "Inspect interrupted work", uncertain=True)
            with self.assertRaises(GateError):
                self.store.archive(run["id"], True)
            self.assertEqual(self.store.get(run["id"]), run)
        run["previewSnapshot"] = {"notice": "Recorded snapshot, not live controller state."}
        self.store.save(run)
        jobs = self.store.jobs(run["id"])
        archived = self.store.archive(run["id"], True)
        self.assertTrue(archived.pop("archived"))
        self.assertTrue(archived.pop("archivedAt"))
        self.assertEqual(archived, run)
        self.assertEqual(self.store.jobs(run["id"]), jobs)
        self.assertFalse(self.store.archive(run["id"], False)["archived"])
        with self.assertRaises(GateError):
            self.store.claim(run["id"], "discover")
        with self.assertRaises(GateError):
            self.store.archive(run["id"], "true")

    def test_atomic_lifecycle_guards_win_against_stale_execution_reads(self):
        for operation in ("delete", "archive"):
            run = self.store.create()
            barrier = Barrier(2)
            def attempt(kind):
                barrier.wait(timeout=5)
                try:
                    if kind == "claim":
                        return kind, self.store.claim(run["id"], "discover")
                    if kind == "delete":
                        self.store.delete_draft(run["id"])
                    else:
                        self.store.archive(run["id"], True)
                    return kind, "ok"
                except GateError:
                    return kind, None
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(attempt, kind) for kind in ("claim", operation)]
                results = dict(future.result(timeout=10) for future in futures)
            self.assertEqual(sum(value is not None for value in results.values()), 1)
            if results["claim"] is not None:
                self.assertEqual(len(self.store.jobs(run["id"])), 1)
                self.assertFalse(self.store.get(run["id"]).get("archived", False))
                self.store.finish(results["claim"])
            else:
                self.assertEqual(self.store.jobs(run["id"]), [])
                if operation == "archive":
                    self.assertTrue(self.store.get(run["id"])["archived"])
                with self.assertRaises(GateError):
                    self.store.claim(run["id"], "discover")

    def test_lifecycle_api_auth_csrf_filtering_and_imported_execution_guard(self):
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "true", "FACTORY_PASSWORD": "test-only"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            auth = ("operator", "test-only")
            path = f"/api/runs/{self.run['id']}"
            self.assertEqual(client.delete(path).status_code, 401)
            client.get("/", auth=auth)
            with client.session_transaction() as session:
                headers = {"X-CSRF-Token": session["csrf"]}
            self.assertEqual(client.delete(path, auth=auth).status_code, 403)
            self.assertEqual(client.post(path + "/archive", json={"archived": True}, auth=auth).status_code, 403)
            response = client.post(path + "/archive", json={"archived": True}, headers=headers, auth=auth)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json["archived"])
            self.assertNotIn(self.run["id"], [row["id"] for row in client.get("/api/runs", auth=auth).json])
            self.assertEqual(sum(row["id"] == self.run["id"] for row in
                                 client.get("/api/runs?includeArchived=true", auth=auth).json), 1)
            self.assertEqual(client.post(path + "/archive", json={"archived": "false"},
                                         headers=headers, auth=auth).status_code, 409)
            self.assertEqual(client.post(path + "/archive", json={"archived": False},
                                         headers=headers, auth=auth).status_code, 200)
            run = self.store.get(self.run["id"])
            run["previewSnapshot"] = {"notice": "Historical preview"}
            self.store.save(run)
            with patch.object(app.extensions["factory"], "submit", side_effect=AssertionError("No imported execution")):
                response = client.post(path + "/actions/discover", json={}, headers=headers, auth=auth)
            self.assertEqual(response.status_code, 409)
            self.assertIn("preview snapshots", response.json["error"])
            response = client.delete(path, headers=headers, auth=auth)
            self.assertEqual(response.json, {"deleted": self.run["id"]})
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_plan_options_are_read_only_capabilities_not_native_eligibility(self):
        run = self.store.get(self.run["id"])
        run["stages"]["assess"] = {"status": "blocked", "checks": [
            {"id": "source-build", "status": "fail", "observed": "15.0", "expected": "Supported build"}]}
        self.store.save(run)
        app = create_app(self.store, self.azure)
        try:
            with patch.object(self.store, "save", side_effect=AssertionError("No plan writes")), patch.object(
                    self.store, "claim", side_effect=AssertionError("No jobs")):
                response = app.test_client().get(f"/api/runs/{run['id']}/plan-options")
            self.assertEqual(response.status_code, 200)
            data = response.json
            selected = next(c for c in data["candidates"] if c["id"] == data["selectedCandidateId"])
            self.assertEqual(selected["targetBuild"], TARGET_BUILD)
            self.assertFalse(selected["executionAvailable"], "Historical pilot capabilities must not authorize execution")
            self.assertEqual(selected["eligibility"]["customAssessment"], "blocked")
            self.assertEqual(selected["eligibility"]["nativeSetupRules"], "unknown")
            self.assertEqual(selected["eligibility"]["ssmsUpgradeAssessment"], "unknown")
            self.assertIn("not readiness or permission", data["notice"])
            allowed = {d["id"] for d in knowledge_pack()["documents"]}
            for candidate in data["candidates"]:
                self.assertLessEqual(set(candidate["knowledgeIds"]), allowed)
                if candidate["id"] != data["selectedCandidateId"]:
                    self.assertEqual(candidate["eligibility"]["targetSpecificAssessment"], "required")
                    if candidate.get("targetBuild") == "16.0.1000.6":
                        self.assertFalse(candidate["executionAvailable"])
                        self.assertFalse(candidate["requiresPatch"])
                        self.assertTrue(candidate["warning"])
                    else:
                        self.assertFalse(candidate["executionAvailable"])
                        self.assertNotIn("targetBuild", candidate)
            self.assertEqual(self.store.get(run["id"]), run)
            self.assertEqual(self.azure.calls, [])
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_non_ascii_invalid_credentials_and_csrf_fail_cleanly(self):
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only-password"}):
            app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            self.assertEqual(client.get("/", auth=("operator", "\u00e9")).status_code, 401)
            client.get("/", auth=("operator", "test-only-password"))
            response = client.post("/api/runs", json={}, auth=("operator", "test-only-password"),
                                   headers={"X-CSRF-Token": "\u00e9"})
            self.assertEqual(response.status_code, 403)
        finally:
            app.extensions["factory"].pool.shutdown()

    def test_discovery_separates_engines_services_and_inventory_versions(self):
        machine_id = "/subscriptions/test/resourceGroups/lab/providers/Microsoft.HybridCompute/machines/sql-host"
        common = {"containerResourceId": machine_id.upper(), "instanceName": "MSSQLSERVER",
                  "currentVersion": "13.0.5026.0", "patchLevel": "13.2.5893.48",
                  "lastInventoryUploadTime": "2026-12-08T09:35:49Z", "status": "Connected"}
        inventory = [
            {"id": "/sql/engine", "name": "sql-host", "properties": {**common, "serviceType": "Engine"}},
            {"id": "/sql/ssas", "name": "sql-host-ssas", "properties": {**common, "serviceType": "SSAS"}}]
        location = {"name": "DC-1", "city": "Madrid", "district": "Madrid", "countryOrRegion": "ES"}
        machines = {"data": [{"id": machine_id, "name": "sql-host", "location": "westeurope",
                               "properties": {"status": "Connected", "osName": "Windows",
                                              "locationData": location}}]}
        with patch.object(Azure, "inventory", return_value=inventory), patch.object(Azure, "arm", return_value=machines):
            result = Azure().discover()
        self.assertEqual(len(result["instances"]), 1)
        self.assertEqual(len(result["services"]), 1)
        engine = result["instances"][0]
        self.assertEqual(engine["host"], "sql-host")
        self.assertEqual(engine["hostStatus"], "Connected")
        self.assertEqual(engine["reportedVersion"], "13.0.5026.0")
        self.assertEqual(engine["reportedPatch"], "13.2.5893.48")
        self.assertEqual(engine["inventoryUploadedAt"], common["lastInventoryUploadTime"])
        self.assertEqual(engine["locationData"], location)
        self.assertEqual(result["machines"][0]["locationData"], location)
        self.assertEqual(result["services"][0]["locationData"], location)
        machines["data"][0]["properties"].pop("locationData")
        with patch.object(Azure, "inventory", return_value=inventory), patch.object(Azure, "arm", return_value=machines):
            self.assertIsNone(Azure().discover()["instances"][0]["locationData"])

    def test_discovery_rejects_partial_inventory(self):
        with patch.object(Azure, "arm", return_value={"resultTruncated": "true", "data": []}):
            with self.assertRaises(GateError):
                Azure().inventory()
        with patch.object(Azure, "inventory", return_value=[]), patch.object(
                Azure, "arm", return_value={"value": [], "nextLink": "https://example.invalid/page2"}):
            with self.assertRaises(GateError):
                Azure().discover()

    def test_discovery_api_surfaces_failures_and_never_executes_sql(self):
        self.azure.discover = lambda: {"instances": [], "services": [], "collectedAt": "test"}
        app = create_app(self.store, self.azure)
        try:
            client = app.test_client()
            self.assertEqual(client.get("/api/discovery").json["instances"], [])
            with patch.object(self.azure, "discover", side_effect=GateError("Inventory collection incomplete")):
                response = client.get("/api/discovery")
            self.assertEqual(response.status_code, 409)
            self.assertIn("incomplete", response.json["error"])
            self.assertEqual(self.azure.calls, [])
        finally:
            app.extensions["factory"].pool.shutdown()


class AgentReleaseTests(unittest.TestCase):
    def test_shipped_knowledge_matches_registered_deployment(self):
        if not (Path(__file__).parent / "agents" / "deployment.json").exists():
            self.skipTest("Customer setup prerequisite: register the reviewed corpus; expert is unavailable.")
        configuration = json.loads(
            (Path(__file__).parent / "agents" / "deployment.json").read_text(encoding="utf-8"))
        digest = hashlib.sha256(knowledge_pack()["corpus"].encode()).hexdigest()
        self.assertEqual(
            configuration["knowledgeSha256"], digest,
            "The shipped knowledge differs from the registered agent. Run "
            "provision_expert.py --register-only with your project and model, then package the registration and corpus together.")


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.azure = Azure()
        self.azure.credential = Mock()
        self.azure.credential.get_token.return_value.token = "unit-test-token"
        self.azure.http = Mock()
        config_path = Path(__file__).parent / "agents" / "deployment.json"
        config = {"projectEndpoint": "https://example.services.ai.azure.com/api/projects/test",
                  "agentName": "synthetic-test-agent", "agentVersion": "unit-test-version"}
        pack = knowledge_pack()
        config["knowledgeSha256"] = hashlib.sha256(pack["corpus"].encode()).hexdigest()
        original_read = Path.read_text
        def fixture_configuration(path, *args, **kwargs):
            return json.dumps(config) if path == config_path else original_read(path, *args, **kwargs)
        configuration_patch = patch.object(Path, "read_text", fixture_configuration)
        configuration_patch.start()
        self.addCleanup(configuration_patch.stop)
        original_exists = Path.exists
        exists_patch = patch.object(Path, "exists", lambda path: True if path == config_path else original_exists(path))
        exists_patch.start()
        self.addCleanup(exists_patch.stop)
        corpus_patch = patch("factory.knowledge_pack", return_value=pack)
        corpus_patch.start()
        self.addCleanup(corpus_patch.stop)
        self.azure.http.get.return_value.json.return_value = {"versions": {"latest": {"version": config["agentVersion"]}}}
        self.azure.http.post.return_value.ok = True
        self.run = {"stages": {"assess": {"status": "blocked", "checks": [
            {"id": "external-dependency", "status": "fail", "observed": "HADOOP", "expected": "Supported connector"}],
            "details": {"private": "do-not-send-raw-details"}}}}
        self.result = {"summary": "Dependency needs remediation", "findings": [{
            "evidenceIds": ["external-dependency"], "knowledgeIds": ["PATH-2022"],
            "explanation": "Unsupported external dependency", "recommendation": "Recreate with a supported connector"}],
            "unknowns": ["Application query behavior"]}
        self.reply()

    def reply(self, status="completed"):
        self.azure.http.post.return_value.json.return_value = {
            "status": status, "id": "response-test", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.result)}]}]}

    def test_analysis_uses_registered_agent_and_only_bounded_checks(self):
        result = self.azure.explain(self.run, "assess")
        self.assertTrue(result["advisoryOnly"])
        self.assertEqual(result["responseId"], "response-test")
        request = self.azure.http.post.call_args.kwargs["json"]
        self.assertNotIn("do-not-send-raw-details", json.dumps(request))
        self.assertNotIn("text", request)

    def test_invented_or_missing_citations_are_rejected(self):
        for ids in ([], ["invented-evidence"]):
            with self.subTest(ids=ids):
                self.result["findings"][0]["evidenceIds"] = ids
                self.reply()
                with self.assertRaises(GateError):
                    self.azure.explain(self.run, "assess")
        self.result["findings"] = []
        self.reply()
        with self.assertRaises(GateError):
            self.azure.explain(self.run, "assess")

    def test_incomplete_or_changed_agent_response_is_rejected(self):
        self.reply(status="incomplete")
        with self.assertRaises(GateError):
            self.azure.explain(self.run, "assess")
        self.azure.http.get.return_value.json.return_value = {"versions": {"latest": {"version": "unexpected"}}}
        self.azure.http.post.reset_mock()
        with self.assertRaises(GateError):
            self.azure.explain(self.run, "assess")
        self.azure.http.post.assert_not_called()

    def test_source_test_design_requires_catalog_cases_and_real_source_citations(self):
        from application_validation import CATALOG
        context = {"source": "bundled-example-source", "checks": [{"id": "source-chunk", "status": "source-only"}],
                   "testCatalog": CATALOG}
        self.result["findings"][0]["evidenceIds"] = ["source-chunk"]
        self.result["tests"] = [{"caseId": "list-contract", "rationale": "Check the read contract.", "evidenceIds": ["source-chunk"]}]
        self.reply()
        self.assertEqual(self.azure._advise(context, intent="test-design")["result"]["tests"][0]["caseId"], "list-contract")
        request = self.azure.http.post.call_args
        self.assertTrue(request.args[0].endswith("/openai/v1/responses"))
        body = request.kwargs["json"]
        self.assertEqual(body["agent_reference"], {
            "type": "agent_reference", "name": "synthetic-test-agent", "version": "unit-test-version"})
        self.assertEqual(body["tool_choice"], "none")
        output_format = body["text"]["format"]
        self.assertIs(output_format["strict"], True)
        self.assertIn("tests", output_format["schema"]["required"])
        self.assertEqual(output_format["schema"]["properties"]["tests"]["items"]["properties"]["evidenceIds"]["items"]["enum"],
                         ["source-chunk"])
        for changes in ({"caseId": "execute-python"}, {"evidenceIds": ["invented-line"]}, {"code": "arbitrary program"}):
            with self.subTest(changes=changes):
                self.result["tests"] = [{"caseId": "list-contract", "rationale": "Check the read contract.",
                                         "evidenceIds": ["source-chunk"], **changes}]
                self.reply()
                with self.assertRaises(GateError):
                    self.azure._advise(context, intent="test-design")
        self.result["tests"] = [{"caseId": "list-contract", "rationale": "Check the read contract.", "evidenceIds": ["source-chunk"]}] * 2
        self.reply()
        with self.assertRaisesRegex(GateError, "duplicate proposed cases"):
            self.azure._advise(context, intent="test-design")

    def test_observed_question_allows_cited_guidance_but_explain_requires_real_evidence(self):
        self.result["findings"][0]["evidenceIds"] = []
        self.reply()
        before = json.dumps(self.run)
        answer = self.azure.ask_expert("What is documented?", "assess", self.run)
        self.assertEqual(answer["intent"], "question")
        self.assertTrue(answer["context"]["evidenceAvailable"])
        self.assertEqual(answer["result"]["findings"][0]["evidenceIds"], [])
        self.assertIn("Hadoop is only one", answer["context"]["notice"])
        self.azure.http.post.reset_mock()
        with self.assertLogs(level="WARNING") as logs, self.assertRaises(GateError):
            self.azure.ask_expert("Explain actual evidence.", "assess", self.run, intent="explain")
        self.assertEqual(self.azure.http.post.call_count, 2)
        self.assertIn('"missingEvidenceForExplain": true', " ".join(logs.output))
        self.assertEqual(json.dumps(self.run), before)
        self.result["findings"].append({
            "evidenceIds": ["external-dependency"], "knowledgeIds": ["PATH-2022"],
            "explanation": "An actual recorded dependency", "recommendation": "Review this observed dependency"})
        self.reply()
        self.azure.http.post.reset_mock()
        answer = self.azure.ask_expert("Explain actual evidence.", "assess", self.run, intent="explain")
        self.assertEqual(len(answer["result"]["findings"]), 2)
        self.assertEqual(self.azure.http.post.call_count, 1)

    def test_citation_regeneration_is_once_and_never_repairs_unknown_ids(self):
        def response_for(ids):
            result = json.loads(json.dumps(self.result))
            result["findings"][0]["evidenceIds"] = ids
            response = Mock(ok=True)
            response.json.return_value = {"id": "test-regeneration", "status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(result)}]}]}
            return response
        self.azure.http.post.side_effect = [response_for(["invented"]), response_for(["external-dependency"])]
        with self.assertLogs(level="WARNING"):
            answer = self.azure.ask_expert("Explain.", "assess", self.run, intent="explain")
        self.assertEqual(answer["result"]["findings"][0]["evidenceIds"], ["external-dependency"])
        self.assertEqual(self.azure.http.post.call_count, 2)
        retry_prompt = self.azure.http.post.call_args.kwargs["json"]["input"][0]["content"]
        self.assertIn('"invalidEvidenceIds": ["invented"]', retry_prompt)
        self.azure.http.post.reset_mock()
        self.azure.http.post.side_effect = [response_for(["invented"]), response_for(["still-invented"])]
        with self.assertLogs(level="WARNING"), self.assertRaisesRegex(GateError, "class=invented-evidence"):
            self.azure.ask_expert("Explain.", "assess", self.run, intent="explain")
        self.assertEqual(self.azure.http.post.call_count, 2)
        self.azure.http.post.reset_mock()
        self.azure.http.post.side_effect = [Mock(ok=False, status_code=429, text="rate limit")]
        with self.assertRaisesRegex(GateError, "429"):
            self.azure.ask_expert("Question.", "assess", self.run)
        self.assertEqual(self.azure.http.post.call_count, 1)

    def test_imported_bpa_observations_are_citable_without_mutating_native_evidence(self):
        supplemental = {
            "checks": [{"id": "bpa-real-report-report", "status": "unknown",
                        "observed": {"status": "no-report", "source": "Azure Arc SQL BPA report API",
                                     "completeness": {"rows": 0}, "usableExecution": False},
                        "expected": "No report is not a passing assessment."}],
            "reports": [{"id": "real-report", "status": "no-report"}],
            "limits": {"reports": 1, "findings": 20, "truncated": False},
            "notice": "Supplemental BPA, not a complete upgrade assessment."}
        before, sidecar_before = json.dumps(self.run), json.dumps(supplemental)
        self.result["findings"][0]["evidenceIds"] = ["bpa-real-report-report"]
        self.result["findings"][0]["knowledgeIds"] = ["TOOLING"]
        self.reply()
        answer = self.azure.ask_expert("Was BPA available?", "assess", self.run, bpa_context=supplemental)
        self.assertIn("bpa-real-report-report", {check["id"] for check in answer["checks"]})
        self.assertEqual(answer["checks"][-1]["status"], "unknown")
        self.assertEqual(answer["checks"][-1]["observed"]["status"], "no-report")
        metadata = answer["context"]["supplementalBpa"]
        self.assertEqual(metadata["retrievalRecords"], supplemental["reports"])
        self.assertNotIn("reports", metadata)
        self.assertFalse(metadata["assessmentReportAvailable"])
        self.assertEqual(metadata["actualAssessmentReportCount"], 0)
        sent = self.azure.http.post.call_args.kwargs["json"]["input"][0]["content"]
        self.assertIn("no actual BPA assessment report is included", sent)
        self.assertIn('"assessmentReportAvailable": false', sent)
        self.assertIn("zero rows is not a pass", answer["context"]["notice"])
        self.assertEqual(json.dumps(self.run), before)
        self.assertEqual(json.dumps(supplemental), sidecar_before)
        empty_run = {"id": "same-run", "stages": {}}
        answer = self.azure.ask_expert("What does retrieval show?", "plan", empty_run, bpa_context=supplemental)
        self.assertEqual(answer["context"]["source"], "recorded-bpa")
        self.assertFalse(answer["context"]["stageEvidenceAvailable"])
        self.assertTrue(answer["context"]["evidenceAvailable"])
        self.assertEqual(answer["context"]["evidenceStages"], ["bpa"])

    def test_bpa_report_availability_requires_identified_complete_assessment(self):
        complete = {"status": "available", "reportId": "actual-report",
                    "assessmentTime": "2026-12-08T10:00:00Z", "completeness": {"complete": True}}
        cases = [
            ({**complete, "status": "no-report"}, False),
            ({**complete, "reportId": None}, False),
            ({**complete, "assessmentTime": None}, False),
            ({**complete, "completeness": {"complete": False}}, False),
            (complete, True),
        ]
        before = json.dumps(self.run)
        for record, available in cases:
            with self.subTest(record=record):
                supplemental = {"checks": [], "reports": [record], "limits": {"truncated": True}}
                original = json.dumps(supplemental)
                self.reply()
                answer = self.azure.ask_expert("Is a report included?", "assess", self.run,
                                               bpa_context=supplemental)
                metadata = answer["context"]["supplementalBpa"]
                self.assertEqual(metadata["assessmentReportAvailable"], available)
                self.assertEqual(metadata["actualAssessmentReportCount"], int(available))
                self.assertIn("omitted history was not evaluated", metadata["availabilityScope"])
                self.assertEqual(json.dumps(supplemental), original)
                self.assertEqual(json.dumps(self.run), before)

    def test_live_expert_uses_actual_discovery_and_returns_supplied_context(self):
        inventory = {"collectedAt": "2026-12-08T10:00:00Z", "instances": [
            {"host": "sql-one", "name": "sql-one", "instanceName": "MSSQLSERVER",
             "reportedVersion": "15.0", "reportedPatch": "15.0.4405.4", "status": "Connected",
             "hostStatus": "Connected", "inventoryUploadedAt": "2026-12-07T10:00:00Z"}],
            "services": [], "machines": [{"status": "Connected"}]}
        self.result["findings"][0]["evidenceIds"] = ["estate-counts"]
        self.reply()
        with patch.object(self.azure, "discover", return_value=inventory), patch.object(
                self.azure, "execute", side_effect=AssertionError("Must not execute SQL")):
            answer = self.azure.ask_expert("How many SQL engines?", "discover")
        self.assertEqual(answer["status"], "completed")
        self.assertEqual(answer["context"]["source"], "live-azure-discovery")
        self.assertEqual(answer["context"]["collectedAt"], inventory["collectedAt"])
        self.assertEqual(answer["checks"][0]["observed"]["engineInstances"], 1)
        sent = self.azure.http.post.call_args.kwargs["json"]["input"][0]["content"]
        supplied = json.loads(sent.split("\n", 1)[1])
        self.assertEqual(supplied["context"], answer["context"])
        self.assertEqual(supplied["question"], "How many SQL engines?")
        self.assertIn("15.0.4405.4", sent)
        self.assertEqual(answer["checks"], answer["context"]["checks"])

    def test_estate_aggregation_is_complete_but_membership_is_bounded(self):
        inventory = {"collectedAt": "test", "instances": [
            {"host": f"host-{i}", "reportedVersion": "15.0" if i < 400 else "16.0",
             "inventoryUploadedAt": "test", "status": "Connected"} for i in range(405)],
            "services": [], "machines": []}
        with patch.object(self.azure, "discover", return_value=inventory):
            context = self.azure._discovery_context()
        self.assertEqual(context["checks"][0]["observed"]["engineInstances"], 405)
        self.assertEqual(context["checks"][1]["observed"]["reportedVersion"], {"15.0": 400, "16.0": 5})
        self.assertEqual(context["limits"]["includedMembers"], 400)
        self.assertEqual(context["limits"]["omittedMembers"], 5)
        self.assertLess(len(json.dumps(context)), 100000)

    def test_recorded_question_excludes_raw_details_and_rejects_missing_stage(self):
        before = json.dumps(self.run)
        with patch.object(self.azure, "discover", side_effect=AssertionError("No live discovery")):
            answer = self.azure.ask_expert("Why is assessment blocked?", "assess", self.run)
        self.assertEqual(answer["context"]["source"], "recorded-stage")
        self.assertEqual(json.dumps(self.run), before)
        self.assertNotIn("do-not-send-raw-details", json.dumps(answer))
        with self.assertRaises(GateError):
            self.azure.ask_expert("Why?", "plan", self.run)

    def test_general_guidance_on_every_unexecuted_stage_uses_knowledge_only(self):
        self.result["findings"][0]["evidenceIds"] = []
        self.reply()
        empty_run = {"id": "recorded", "source": SOURCE, "targetBuild": TARGET_BUILD, "stages": {}}
        before = json.dumps(empty_run)
        with patch.object(self.azure, "discover", side_effect=AssertionError("No estate/native assessment collection")):
            for stage in STAGES:
                with self.subTest(stage=stage):
                    answer = self.azure.ask_expert("Explain the documented requirements.", stage, empty_run)
                    context = answer["context"]
                    self.assertEqual(context["source"], "knowledge-only")
                    self.assertFalse(context["evidenceAvailable"])
                    self.assertFalse(context["stageEvidenceAvailable"])
                    self.assertEqual(context["checks"], [])
                    self.assertEqual(answer["checks"], [])
                    self.assertIsNone(context["collectedAt"])
                    self.assertEqual(context["runId"], "recorded")
                    self.assertEqual(context["targetBuild"], TARGET_BUILD)
                    self.assertIn("general documented guidance only", context["notice"])
                    if stage != "discover":
                        standalone = self.azure.ask_expert("What is recommended?", stage, target_build=TARGET_BUILD)
                        self.assertEqual(standalone["context"]["source"], "knowledge-only")
                        self.assertNotIn("runId", standalone["context"])
            self.result["findings"][0]["evidenceIds"] = ["invented-observation"]
            self.reply()
            with self.assertRaises(GateError):
                self.azure.ask_expert("What is supported?", "assess", empty_run)
            self.result["findings"][0]["evidenceIds"] = []
            self.result["findings"][0]["knowledgeIds"] = []
            self.reply()
            with self.assertRaises(GateError):
                self.azure.ask_expert("What is supported?", "assess", empty_run)
        self.assertEqual(json.dumps(empty_run), before)

    def test_plan_context_combines_real_namespaced_checks_and_whitelisted_facts(self):
        self.run.update(id="recorded", source=SOURCE, targetBuild=TARGET_BUILD)
        self.run["stages"]["assess"]["details"]["observed"] = {
            "version": "15.0.4405.4", "edition": "Developer", "os": "Windows Server 2022",
            "freeGB": 30, "pendingReboot": False, "credential": "never-send-credential",
            "rawLogs": "never-send-logs"}
        self.run["stages"]["plan"] = {"status": "passed", "checks": [
            {"id": "external-dependency", "status": "pass", "observed": TARGET_BUILD, "expected": TARGET_BUILD}],
            "details": {"method": "In-place engine upgrade", "instance": "MSSQLSERVER",
                        "compatibility": "Preserve", "outage": "Planned",
                        "acceptance": {"engine": "Required", "application": "Separate owner", "private": "never-send-private"}}}
        before = json.dumps(self.run)
        self.result["findings"][0]["evidenceIds"] = ["assess-external-dependency", "plan-external-dependency"]
        self.reply()
        answer = self.azure.ask_expert("Recommend documented targets.", "plan", self.run)
        context = answer["context"]
        self.assertEqual(context["evidenceStages"], ["assess", "plan"])
        self.assertEqual(context["assessmentTargetBuild"], TARGET_BUILD)
        self.assertEqual(context["sourceFacts"]["version"], "15.0.4405.4")
        self.assertEqual(context["planIntent"]["instance"], "MSSQLSERVER")
        self.assertTrue(context["planExecuted"])
        sent = json.dumps(self.azure.http.post.call_args.kwargs["json"])
        for secret in ("never-send-credential", "never-send-logs", "never-send-private", "do-not-send-raw-details"):
            self.assertNotIn(secret, sent)
        self.assertEqual(json.dumps(self.run), before)
        self.run["stages"].pop("plan")
        self.result["findings"][0]["evidenceIds"] = ["assess-external-dependency"]
        self.reply()
        answer = self.azure.ask_expert("What should be planned?", "plan", self.run)
        self.assertFalse(answer["context"]["planExecuted"])
        self.assertFalse(answer["context"]["stageEvidenceAvailable"])
        self.assertTrue(answer["context"]["evidenceAvailable"])
        self.assertEqual(answer["context"]["evidenceStages"], ["assess"])
        self.assertEqual(answer["context"]["status"], "not-collected")
        self.result["findings"][0]["evidenceIds"] = ["plan-invented"]
        self.reply()
        with self.assertRaises(GateError):
            self.azure.ask_expert("What next?", "plan", self.run)
        self.run["stages"].pop("assess")
        self.run["stages"]["plan"] = {"status": "passed", "checks": [
            {"id": "target-build", "status": "pass", "observed": TARGET_BUILD, "expected": TARGET_BUILD}]}
        self.result["findings"][0]["evidenceIds"] = []
        self.reply()
        answer = self.azure.ask_expert("Can this source upgrade?", "plan", self.run)
        self.assertEqual(answer["context"]["source"], "knowledge-only")
        self.assertTrue(answer["context"]["planExecuted"])
        self.assertFalse(answer["context"]["evidenceAvailable"])
        self.assertIn("No collected Assess evidence", answer["context"]["notice"])

    def test_general_guidance_api_without_run_or_collected_stage_never_claims_or_saves(self):
        self.result["findings"][0]["evidenceIds"] = []
        self.reply()
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "factory.db")
            run = store.create()
            app = create_app(store, self.azure)
            try:
                client = app.test_client()
                client.get("/")
                with client.session_transaction() as session:
                    headers = {"X-CSRF-Token": session["csrf"]}
                store.claim(run["id"], "upgrade")
                with patch.object(store, "save", side_effect=AssertionError("No run writes")), patch.object(
                        store, "claim", side_effect=AssertionError("No claims")), patch.object(
                        self.azure, "discover", side_effect=AssertionError("No collection")):
                    for body in ({"question": "What is TDE?", "stage": "assess"},
                                 {"question": "What does validation require?", "stage": "validate", "runId": run["id"]}):
                        response = client.post("/api/expert", json=body, headers=headers)
                        self.assertEqual(response.status_code, 200, response.json)
                        self.assertEqual(response.json["context"]["source"], "knowledge-only")
                        self.assertEqual(response.json["checks"], [])
                self.assertEqual(store.get(run["id"]), run)
                self.assertEqual(store.jobs(run["id"])[0]["status"], "running")
            finally:
                app.extensions["factory"].pool.shutdown()

    def test_recorded_discovery_uses_snapshot_not_current_estate(self):
        run = {"id": "recorded", "source": SOURCE, "stages": {"discover": {
            "status": "passed", "finished": "previous-stage-time",
            "checks": [{"id": "arc-connected", "status": "pass", "observed": "Connected", "expected": "Connected"}],
            "details": {"collectedAt": "previous-inventory-time", "instances": [],
                        "machines": [], "services": [], "rawLogs": "never-send-this"}}}}
        self.result["findings"][0]["evidenceIds"] = ["estate-counts"]
        self.reply()
        with patch.object(self.azure, "discover", side_effect=AssertionError("Must use snapshot")):
            answer = self.azure.ask_expert("What was discovered?", "discover", run)
        self.assertEqual(answer["context"]["source"], "recorded-stage")
        self.assertEqual(answer["context"]["inventory"]["source"], "recorded-azure-discovery")
        self.assertEqual(answer["context"]["inventory"]["collectedAt"], "previous-inventory-time")
        self.assertEqual(len(answer["checks"]), 5)
        self.assertEqual(answer["context"]["limits"]["omittedChecks"], 0)
        self.assertNotIn("never-send-this", json.dumps(answer))

    def test_recorded_discovery_defaults_to_immutable_targets_and_estate_is_snapshot(self):
        inventory = {"collectedAt": "snapshot-time",
                     "instances": [{"host": SOURCE.upper(), "reportedVersion": "15.0"},
                                   {"host": "other-server", "reportedVersion": "16.0"}],
                     "services": [{"host": SOURCE, "name": "ssas"}, {"host": "other-server", "name": "ssas-other"}],
                     "machines": [{"name": SOURCE, "status": "Connected"}, {"name": "other-server", "status": "Connected"}]}
        run = {"id": "recorded", "source": "not-the-selection",
               "targets": [{"server": SOURCE, "instance": "MSSQLSERVER"}],
               "stages": {"discover": {"status": "passed",
                          "checks": [{"id": "arc-connected", "status": "pass", "observed": "Connected", "expected": "Connected"}],
                          "details": inventory}}}
        before = json.dumps(run)
        self.result["findings"][0]["evidenceIds"] = ["estate-counts"]
        self.reply()
        with patch.object(self.azure, "discover", side_effect=AssertionError("No recollection")):
            scoped = self.azure.ask_expert("How many?", "discover", run)
            estate = self.azure.ask_expert("How many?", "discover", run, "estate")
        self.assertEqual(scoped["context"]["discoveryScope"], "run")
        self.assertEqual(scoped["context"]["selectedServers"], [SOURCE])
        self.assertNotIn("other-server", json.dumps(scoped))
        counts = next(item for item in scoped["checks"] if item["id"] == "estate-counts")
        self.assertEqual(counts["observed"], {"engineInstances": 1, "otherSqlServices": 1, "arcMachines": 1})
        counts = next(item for item in estate["checks"] if item["id"] == "estate-counts")
        self.assertEqual(counts["observed"], {"engineInstances": 2, "otherSqlServices": 2, "arcMachines": 2})
        self.assertEqual(estate["context"]["discoveryScope"], "estate")
        self.assertEqual(estate["context"]["inventory"]["collectedAt"], "snapshot-time")
        self.assertEqual(json.dumps(run), before)
        run.pop("targets")
        run["source"] = SOURCE
        legacy = self.azure._stage_context(run, "discover")
        self.assertEqual(legacy["selectedServers"], [SOURCE])
        run["targets"] = [{"server": SOURCE}, {"server": "other-server"}]
        grouped = self.azure._stage_context(run, "discover")
        self.assertEqual(grouped["selectedServers"], [SOURCE, "other-server"])
        self.assertEqual(next(item for item in grouped["checks"] if item["id"] == "estate-counts")["observed"]["engineInstances"], 2)

    def test_expert_api_works_read_only_during_native_job_without_run_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "factory.db")
            run = store.create()
            run["stages"] = self.run["stages"]
            store.save(run)
            with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "false", "FACTORY_PASSWORD": "test-only"}):
                app = create_app(store, self.azure)
            try:
                # Claim after app setup: Store startup intentionally marks interrupted jobs.
                store.claim(run["id"], "upgrade")
                client = app.test_client()
                auth = ("operator", "test-only")
                self.assertEqual(client.post("/api/expert", json={}).status_code, 401)
                client.get("/", auth=auth)
                with client.session_transaction() as session:
                    headers = {"X-CSRF-Token": session["csrf"]}
                body = {"question": "Why blocked?", "stage": "assess", "runId": run["id"]}
                self.assertEqual(client.post("/api/expert", json=body, auth=auth).status_code, 403)
                with patch.object(store, "save", side_effect=AssertionError("No run writes")), patch.object(
                        store, "claim", side_effect=AssertionError("No job claims")), patch.object(
                        self.azure, "execute", side_effect=AssertionError("No SQL")):
                    response = client.post("/api/expert", json=body, headers=headers, auth=auth)
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual(response.json["status"], "completed")
                self.assertEqual(store.get(run["id"]), run)
                self.assertEqual(store.jobs(run["id"])[0]["status"], "running")
                self.result["findings"][0]["evidenceIds"] = ["estate-counts"]
                self.reply()
                with patch.object(self.azure, "discover", return_value={
                        "instances": [], "machines": [], "services": [], "collectedAt": "live-time"}), patch.object(
                        store, "save", side_effect=AssertionError("No run writes")), patch.object(
                        store, "claim", side_effect=AssertionError("No job claims")), patch.object(
                        self.azure, "arm", side_effect=AssertionError("No guest/native ARM work")):
                    response = client.post("/api/expert", json={"question": "How many?", "stage": "discover"},
                                           headers=headers, auth=auth)
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual(response.json["context"]["source"], "live-azure-discovery")
                for invalid in ([], None, {"question": 7, "stage": "discover"},
                                {"question": " ", "stage": "discover"},
                                {"question": "x" * 2001, "stage": "discover"},
                                {"question": "why", "stage": []},
                                {"question": "why", "stage": "discover", "runId": None},
                                {"question": "why", "stage": "discover", "runId": []},
                                {"question": "why", "stage": "discover", "discoveryScope": "run"},
                                {"question": "why", "stage": "discover", "discoveryScope": []},
                                {"question": "why", "stage": "discover", "discoveryScope": None},
                                {"question": "why", "stage": "discover", "discoveryScope": "unknown"},
                                {"question": "why", "stage": "assess", "intent": "unknown"},
                                {"question": "why", "stage": "assess", "intent": []},
                                {**body, "discoveryScope": "estate"},
                                {"question": "why", "stage": "discover", "context": {}}):
                    with self.subTest(invalid=invalid):
                        response = client.post("/api/expert", data=json.dumps(invalid),
                                               content_type="application/json", headers=headers, auth=auth)
                        self.assertEqual(response.status_code, 409, response.json)
                self.result["findings"][0]["evidenceIds"] = ["invented"]
                self.reply()
                response = client.post("/api/expert", json=body, headers=headers, auth=auth)
                self.assertEqual(response.status_code, 409)
            finally:
                app.extensions["factory"].pool.shutdown()

    def test_invalid_model_structure_and_empty_knowledge_are_rejected(self):
        self.result["findings"][0]["knowledgeIds"] = []
        self.reply()
        with self.assertRaises(GateError):
            self.azure.ask_expert("Why?", "assess", self.run)
        self.azure.http.post.return_value.json.return_value["output"][0]["content"][0]["text"] = '{"summary": 3}'
        with self.assertRaises(GateError):
            self.azure.ask_expert("Why?", "assess", self.run)

    def test_new_registry_id_is_accepted_only_when_registered_corpus_matches(self):
        config_path = Path(__file__).parent / "agents" / "deployment.json"
        original_read = Path.read_text
        config = json.loads(original_read(config_path, encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "NEW-TECHNICAL.md").write_text("# New technical guidance\n\nA factual paragraph.", encoding="utf-8")
            config["knowledgeSha256"] = hashlib.sha256(knowledge_pack(root)["corpus"].encode()).hexdigest()
            def read_with_test_configuration(path, *args, **kwargs):
                if path == config_path:
                    return json.dumps(config)
                return original_read(path, *args, **kwargs)
            self.result["findings"][0]["knowledgeIds"] = ["NEW-TECHNICAL"]
            self.reply()
            with patch("factory.knowledge_pack", side_effect=lambda: knowledge_pack(root)), patch.object(
                    Path, "read_text", read_with_test_configuration):
                result = self.azure.ask_expert("What does this imply?", "assess", self.run)
                self.assertEqual(result["result"]["findings"][0]["knowledgeIds"], ["NEW-TECHNICAL"])
                self.result["findings"][0]["knowledgeIds"] = ["INVENTED-DOC"]
                self.reply()
                with self.assertRaises(GateError):
                    self.azure.ask_expert("Why?", "assess", self.run)
                (root / "NEW-TECHNICAL.md").write_text("# Changed guidance\n\nMust register first.", encoding="utf-8")
                self.azure.http.post.reset_mock()
                with self.assertRaises(GateError):
                    self.azure.ask_expert("Why?", "assess", self.run)
                self.azure.http.post.assert_not_called()

    def test_recorded_context_exposes_check_and_value_omissions(self):
        checks = [{"id": f"check-{i}", "status": "pass", "observed": "x" * 7000,
                   "expected": "y" * 1100} for i in range(101)]
        context = self.azure._stage_context({"stages": {"assess": {"status": "passed", "checks": checks}}}, "assess")
        self.assertEqual(len(context["checks"]), 100)
        self.assertEqual(context["limits"]["omittedChecks"], 1)
        self.assertEqual(len(context["limits"]["truncatedFields"]), 200)
        self.assertTrue(context["checks"][0]["observed"]["truncated"])


if __name__ == "__main__":
    unittest.main()
