import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from assessment_cases import ARTIFACT, ARTIFACT_SHA256, CASE_ID, CASE_KIND, assessment_case, seed_assessment_case
from engine_factory import Factory, GateError, Store, SOURCE


class AssessmentCaseTests(unittest.TestCase):
    def setUp(self):
        examples = patch.dict("os.environ", {"FACTORY_EXAMPLES_ENABLED": "true"})
        examples.start()
        self.addCleanup(examples.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Mock()

    def app(self):
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "true", "FACTORY_PASSWORD": "test-only",
                                       "WEBSITE_SITE_NAME": ""}):
            app = create_app(self.store, self.azure)
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        return app

    def test_synthetic_example_never_claims_real_collection_or_native_stages(self):
        original = ARTIFACT.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), ARTIFACT_SHA256)
        source = json.loads(original)
        run = assessment_case()
        self.assertEqual(run["kind"], CASE_KIND)
        self.assertEqual(run["source"], "example-blocked")
        self.assertNotEqual(run["source"], SOURCE)
        self.assertEqual(run["instanceName"], "MSSQLSERVER")
        self.assertEqual(run["targetBuild"], "16.0.4325.4")
        self.assertEqual(set(run["stages"]), {"assess"})
        assess = run["stages"]["assess"]
        self.assertEqual(assess["status"], "blocked")
        self.assertEqual(assess["checks"], source["checks"])
        self.assertEqual(assess["details"], source["details"])
        self.assertEqual(sum(row["status"] == "pass" for row in assess["checks"]), 0)
        self.assertEqual([row["id"] for row in assess["checks"] if row["status"] == "fail"],
                         ["tde-certificate-recoverability"])
        self.assertEqual(assess["details"]["observed"]["version"], "15.0.4455.2")
        self.assertIsNone(run["assessmentCase"]["capturedAt"])
        self.assertEqual(run["assessmentCase"]["retrieval"], source["retrieval"])
        self.assertIsNone(run["assessmentCase"]["policyRevision"])
        self.assertEqual(run["assessmentCase"]["policySha256"], source["policySha256"])
        self.assertIsNone(run["assessmentCase"]["rawFactsBytes"])
        self.assertTrue(run["synthetic"])
        self.assertIn("SYNTHETIC", run["previewSnapshot"]["notice"])
        self.assertEqual(run["assessmentCase"]["rawFactsSha256"], source["rawFactsSha256"])
        self.assertNotIn("baseline", run)
        self.assertNotIn("checkpoint", run)
        self.assertNotIn("jobs", run)
        self.assertNotIn("arcCommand", assess["details"]["observed"])

    def test_seed_once_preserves_existing_records_jobs_and_local_archive(self):
        pilot = self.store.create()
        before = self.store.get(pilot["id"])
        self.assertTrue(seed_assessment_case(self.store))
        first = self.store.get(CASE_ID)
        self.assertFalse(seed_assessment_case(self.store))
        self.assertEqual(self.store.get(CASE_ID), first)
        self.assertEqual(self.store.get(pilot["id"]), before)
        self.assertEqual(self.store.jobs(CASE_ID), [])
        self.assertEqual(self.store.jobs(pilot["id"]), [])
        self.assertIn(CASE_ID, [row["id"] for row in self.store.list()])
        self.store.archive(CASE_ID, True)
        archived = self.store.get(CASE_ID)
        self.assertFalse(seed_assessment_case(self.store))
        self.assertEqual(self.store.get(CASE_ID), archived)

    def test_seed_defers_without_journal_writes_for_running_or_uncertain_work(self):
        pilot = self.store.create()
        job = self.store.claim(pilot["id"], "upgrade")
        for status in ("running", "uncertain"):
            with self.store.connect() as db:
                db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job))
            before_run = self.store.get(pilot["id"])
            before_jobs = self.store.jobs(pilot["id"])
            self.assertFalse(seed_assessment_case(self.store))
            self.assertEqual(self.store.get(pilot["id"]), before_run)
            self.assertEqual(self.store.jobs(pilot["id"]), before_jobs)
            self.assertNotIn(CASE_ID, [row["id"] for row in self.store.list()])

    def test_digest_mismatch_and_id_collision_fail_without_overwrite(self):
        changed = Path(self.temp.name) / "changed.json"
        changed.write_bytes(b'{"fabricated":true}')
        with patch("assessment_cases.ARTIFACT", changed):
            with self.assertRaises(RuntimeError):
                seed_assessment_case(self.store)
        self.assertEqual(self.store.list(), [])
        with self.store.connect() as db:
            db.execute("INSERT INTO runs VALUES(?,?,?)",
                       (CASE_ID, "now", json.dumps({"id": CASE_ID, "kind": "other", "source": "other"})))
        with self.assertRaises(RuntimeError):
            seed_assessment_case(self.store)
        self.assertEqual(self.store.get(CASE_ID)["source"], "other")

    def test_readonly_startup_can_append_case_with_uncertain_work_without_mutating_it(self):
        pilot = self.store.create()
        job = self.store.claim(pilot["id"], "upgrade")
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='uncertain' WHERE id=?", (job,))
        before_run = self.store.get(pilot["id"])
        before_jobs = self.store.jobs(pilot["id"])
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "true", "FACTORY_PASSWORD": "test-only"}):
            enabled = create_app(self.store, self.azure)
        enabled.extensions["factory"].pool.shutdown()
        self.assertNotIn(CASE_ID, [row["id"] for row in self.store.list()])
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "false", "FACTORY_PASSWORD": "test-only"}):
            readonly = create_app(self.store, self.azure)
        self.addCleanup(readonly.extensions["factory"].pool.shutdown)
        self.assertIn(CASE_ID, [row["id"] for row in self.store.list()])
        self.assertEqual(self.store.get(pilot["id"]), before_run)
        self.assertEqual(self.store.jobs(pilot["id"]), before_jobs)
        self.assertEqual(self.store.jobs(CASE_ID), [])
        self.store.archive(CASE_ID, True)
        archived = self.store.get(CASE_ID)
        self.assertFalse(seed_assessment_case(self.store, allow_uncertain=True))
        self.assertEqual(self.store.get(CASE_ID), archived)
        self.assertEqual(self.azure.mock_calls, [])

    def test_readonly_startup_still_defers_running_jobs(self):
        pilot = self.store.create()
        self.store.claim(pilot["id"], "upgrade")
        before_run = self.store.get(pilot["id"])
        before_jobs = self.store.jobs(pilot["id"])
        self.assertFalse(seed_assessment_case(self.store, allow_uncertain=True))
        with patch.dict("os.environ", {"FACTORY_EXECUTION_ENABLED": "false", "FACTORY_PASSWORD": "test-only"}):
            app = create_app(self.store, self.azure)
        self.addCleanup(app.extensions["factory"].pool.shutdown)
        self.assertNotIn(CASE_ID, [row["id"] for row in self.store.list()])
        self.assertEqual(self.store.get(pilot["id"]), before_run)
        self.assertEqual(self.store.jobs(pilot["id"]), before_jobs)
        self.assertEqual(self.azure.mock_calls, [])

    def test_native_guards_reject_all_actions_even_without_snapshot_marker(self):
        seed_assessment_case(self.store)
        factory = Factory(self.store, self.azure)
        self.addCleanup(factory.pool.shutdown)
        for action in ("discover", "assess", "plan", "prepare", "upgrade", "validate", "signoff", "recover"):
            with self.subTest(action=action):
                with self.assertRaises(GateError):
                    factory.submit(CASE_ID, action, approved=True)
        changed = self.store.get(CASE_ID)
        changed.pop("previewSnapshot")
        self.store.save(changed)
        with self.assertRaises(GateError):
            factory.submit(CASE_ID, "upgrade", approved=True)
        self.assertEqual(self.azure.mock_calls, [])
        self.assertEqual(self.store.jobs(CASE_ID), [])

    def test_selector_api_lifecycle_intake_binding_and_native_rejections(self):
        app = self.app()
        client = app.test_client()
        auth = ("operator", "test-only")
        client.get("/", auth=auth)
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf"]}
        route = f"/api/runs/{CASE_ID}"
        listed = client.get("/api/runs", auth=auth).json
        self.assertEqual(sum(run["id"] == CASE_ID for run in listed), 1)
        case = client.get(route, auth=auth).json
        self.assertEqual(case["jobs"], [])
        self.assertEqual(case["stages"]["assess"]["status"], "blocked")
        self.assertEqual(client.delete(route, headers=headers, auth=auth).status_code, 409)
        for action in ("prepare", "upgrade", "discover", "recover", "explain"):
            self.assertEqual(client.post(route + "/actions/" + action, json={"approved": True, "stage": "assess"},
                                         headers=headers, auth=auth).status_code, 409)
        intake = client.get(route + "/upgrade-assessment", auth=auth).json
        self.assertTrue(intake["uploadAllowed"])
        self.assertEqual(intake["knownScope"]["targets"],
                         [{"source": "example-blocked", "instance": "MSSQLSERVER"}])
        self.assertEqual(intake["knownScope"]["sourceBuild"], "15.0.4455.2")
        self.assertEqual(intake["knownScope"]["targetBuild"], "16.0.4325.4")
        self.assertFalse(client.get(route + "/bpa", auth=auth).json["collectionAllowed"])
        self.assertFalse(client.get(route + "/connectivity", auth=auth).json["captureAllowed"])
        self.assertEqual(client.post(route + "/connectivity/capture", json={},
                                     headers=headers, auth=auth).status_code, 409)
        self.assertEqual(client.post(route + "/bpa", json={"resourceId": "not-an-arc-id"},
                                     headers=headers, auth=auth).status_code, 409)
        self.assertEqual(client.post(route + "/archive", json={"archived": True},
                                     headers=headers, auth=auth).status_code, 200)
        self.assertFalse(client.get(route + "/upgrade-assessment", auth=auth).json["uploadAllowed"])
        self.assertNotIn(CASE_ID, [run["id"] for run in client.get("/api/runs", auth=auth).json])
        self.assertIn(CASE_ID, [run["id"] for run in client.get(
            "/api/runs?includeArchived=true", auth=auth).json])
        self.assertEqual(client.post(route + "/archive", json={"archived": False},
                                     headers=headers, auth=auth).status_code, 200)
        restored = client.get(route, auth=auth).json
        self.assertEqual(restored["stages"], case["stages"])
        self.assertEqual(restored["assessmentCase"], case["assessmentCase"])
        self.assertEqual(restored["jobs"], [])
        self.assertTrue(client.get(route + "/upgrade-assessment", auth=auth).json["uploadAllowed"])
        self.assertEqual(self.azure.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
