import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from json import dumps
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from app import create_app
from factory import Azure, GateError, Store, knowledge_pack, pack_documents
from knowledge_base import (agent_definition, corpus_digest, load_snapshot,
                            register_version, revision, snapshot_path)


class FoundryHTTP:
    """In-memory immutable Foundry versions, including lost-response failures."""
    def __init__(self, pack):
        self.versions = {"1": agent_definition(pack, "customer-model")}
        self.latest = "1"
        self.posts = []
        self.failure = None

    def get(self, url, **kwargs):
        version_path = url.split("?")[0].split("/versions/")
        payload = ({"version": version_path[1], "definition": self.versions[version_path[1]]}
                   if len(version_path) == 2 else
                   {"id": "customer-agent-id", "versions": {"latest": {"version": self.latest}}})
        return Mock(status_code=200, json=lambda: deepcopy(payload))

    def post(self, url, *, json, **kwargs):
        self.posts.append((url, deepcopy(json)))
        if self.failure == "denied":
            raise requests.HTTPError("403 Forbidden")
        if "/endpoint/" in url:
            ids = self.versions[self.latest]["text"]["format"]["schema"]["properties"]["findings"]["items"][
                "properties"]["knowledgeIds"]["items"]["enum"]
            payload = {"id": "test-response", "status": "completed", "output": [{
                "type": "message", "content": [{"type": "output_text", "text": dumps({
                    "summary": "General guidance", "findings": [{"evidenceIds": [], "knowledgeIds": [ids[-1]],
                    "explanation": "General documented guidance.", "recommendation": "Review with the DBA."}],
                    "unknowns": []})}]}]}
            return Mock(ok=True, json=lambda: payload)
        self.latest = str(int(self.latest) + 1)
        self.versions[self.latest] = deepcopy(json["definition"])
        if self.failure == "timeout":
            raise requests.Timeout("response lost after version creation")
        return Mock(json=lambda: {"version": self.latest})


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.seed = self.root / "seed"
        self.seed.mkdir()
        (self.seed / "FIRST.md").write_text("# First\n\nOriginal first guidance.", encoding="utf-8")
        (self.seed / "SECOND.md").write_text("# Second\n\nOriginal second guidance.", encoding="utf-8")
        env = patch.dict("os.environ", {"FACTORY_STATE_DIR": str(self.root / "state"),
            "AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111", "FACTORY_MANAGEMENT_GROUP_ID": "",
            "FACTORY_PASSWORD": "test-password", "FACTORY_SESSION_SECRET": "test-session-secret",
            "FACTORY_EXAMPLES_ENABLED": "false", "FACTORY_EXECUTION_ENABLED": "false", "WEBSITE_SITE_NAME": ""})
        env.start()
        self.addCleanup(env.stop)
        seed = patch("factory.KNOWLEDGE_DIR", self.seed)
        seed.start()
        self.addCleanup(seed.stop)
        self.pack = knowledge_pack()
        self.record = {"projectEndpoint": "https://example.services.ai.azure.com/api/projects/test",
                       "agentName": "customer-agent", "agentVersion": "1",
                       "knowledgeSha256": corpus_digest(self.pack)}
        registration = patch("knowledge_base.load_registration", return_value=self.record)
        registration.start()
        self.addCleanup(registration.stop)
        self.azure = Azure()
        self.azure.credential = Mock()
        self.azure.credential.get_token.return_value.token = "test-token"
        self.http = FoundryHTTP(self.pack)
        self.azure.http = self.http
        self.store = Store(self.root / "factory.db")
        self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.client = self.app.test_client()
        self.auth = ("operator", "test-password")
        self.client.get("/", auth=self.auth)
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}

    def catalog(self):
        return self.client.get("/api/knowledge", auth=self.auth).json

    def upload(self, content=b"# Customer\n\nCustomer guidance.", name="CUSTOMER.md", overwrite=False,
               expected=None, headers=None):
        return self.client.post("/api/knowledge", data={
            "file": (io.BytesIO(content), name), "overwrite": str(overwrite).lower(),
            "revision": expected if expected is not None else self.catalog()["revision"]},
            headers=self.headers if headers is None else headers, auth=self.auth)

    def delete(self, document_id, expected=None):
        return self.client.delete("/api/knowledge/" + document_id, json={
            "revision": expected if expected is not None else self.catalog()["revision"]},
            headers=self.headers, auth=self.auth)

    def test_upload_overwrite_delete_persist_and_drive_real_advisory_path(self):
        initial = self.catalog()
        response = self.upload()
        self.assertEqual(response.status_code, 200, response.json)
        self.assertNotEqual(response.json["revision"], initial["revision"])
        self.assertEqual(response.json["agentVersion"], "2")
        self.assertEqual(self.client.get("/knowledge/CUSTOMER", auth=self.auth).text,
                         "# Customer\n\nCustomer guidance.")
        self.assertEqual(self.upload().status_code, 409)
        self.assertEqual(self.http.latest, "2")
        self.assertEqual(self.upload(b"# Revised\n\nReplacement advice.", overwrite=True).status_code, 200)
        self.assertEqual(self.delete("FIRST").status_code, 200)
        self.assertNotIn("FIRST", knowledge_pack()["contents"])
        self.assertEqual(self.client.get("/knowledge/FIRST", auth=self.auth).status_code, 404)
        self.assertNotIn("Original first", self.http.versions[self.http.latest]["instructions"])
        self.assertIn("Replacement advice", self.http.versions[self.http.latest]["instructions"])
        self.assertEqual(self.http.versions[self.http.latest]["model"], "customer-model")
        persisted = load_snapshot()
        self.assertEqual(persisted["registration"]["knowledgeSha256"], corpus_digest(knowledge_pack()))
        # A fresh app must use the persistent snapshot, not restore packaged documents.
        restarted = create_app(self.store, self.azure)
        try:
            client = restarted.test_client()
            self.assertEqual(client.get("/api/config", auth=self.auth).json["knowledgeDocuments"],
                             self.catalog()["documents"])
        finally:
            restarted.extensions["factory"].pool.shutdown()
        answer = self.azure._advise({"source": "knowledge-only", "checks": []}, question="What should I review?")
        self.assertEqual(answer["agentVersion"], self.http.latest)
        self.assertEqual(answer["knowledgeSha256"], corpus_digest(knowledge_pack()))
        self.assertEqual(self.delete("SECOND").status_code, 200)
        self.assertEqual(self.delete("CUSTOMER").status_code, 409)

    def test_auth_csrf_and_stale_catalog_prevent_remote_writes(self):
        self.assertEqual(self.client.get("/api/knowledge").status_code, 401)
        self.assertEqual(self.upload(headers={}).status_code, 403)
        old = self.catalog()["revision"]
        self.assertEqual(self.upload().status_code, 200)
        calls = len(self.http.posts)
        self.assertEqual(self.upload(name="OTHER.md", expected=old).status_code, 409)
        self.assertEqual(self.delete("FIRST", expected=old).status_code, 409)
        self.assertEqual(len(self.http.posts), calls)

    def test_invalid_uploads_and_bounds_do_not_call_foundry(self):
        for content, name in [(b"", "EMPTY.md"), (b"\xff", "BAD.md"), (b"a\0b", "NUL.md"),
                              (b"# A", "../outside.md"), (b"# A", "document.pdf"),
                              (b"# A", r"nested\\document.md"), (b"# A", "a" * 81 + ".md"),
                              (b"\xef\xbb\xbf" + b"x" * (64 * 1024), "BOM.md")]:
            with self.subTest(name=name):
                self.assertEqual(self.upload(content, name).status_code, 409)
        self.assertEqual(self.upload(b"x" * (80 * 1024)).status_code, 413)
        self.assertEqual(self.delete("missing").status_code, 409)
        self.assertFalse(self.http.posts)
        with patch("knowledge_base.MAX_CORPUS_BYTES", 10):
            self.assertEqual(self.upload().status_code, 409)
        many = pack_documents({f"DOC{i}": "guidance" for i in range(100)})
        with patch("knowledge_base.load_snapshot", return_value={
                "contents": many["contents"], "registration": self.record}):
            self.assertEqual(self.upload().status_code, 409)
        self.assertFalse(self.http.posts)

    def test_permission_denial_preserves_local_pack(self):
        self.http.failure = "denied"
        with self.assertLogs(level="ERROR"):
            result = self.upload()
        self.assertEqual(result.status_code, 502)
        self.assertEqual(knowledge_pack(), self.pack)
        self.assertFalse(snapshot_path().exists())
        self.http.failure = None
        self.assertEqual(self.upload().status_code, 200)

    def test_lost_response_or_failed_persistence_can_reconcile_same_change(self):
        for failure in ("timeout", "disk"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as state:
                with patch.dict("os.environ", {"FACTORY_STATE_DIR": state}):
                    self.http = FoundryHTTP(self.pack)
                    self.azure.http = self.http
                    if failure == "timeout":
                        self.http.failure = "timeout"
                        with self.assertLogs(level="ERROR"):
                            result = self.upload()
                    else:
                        with patch("knowledge_base.save_snapshot", side_effect=OSError("disk full")):
                            with self.assertLogs(level="ERROR"):
                                result = self.upload()
                    self.assertEqual(result.status_code, 502)
                    self.assertEqual(knowledge_pack(), self.pack)
                    self.assertFalse(snapshot_path().exists())
                    self.http.failure = None
                    self.assertEqual(self.upload().status_code, 200)
                    self.assertEqual(len(self.http.posts), 1, "Retry must adopt, not duplicate, the matching version")

    def test_external_version_change_blocks_update_and_advice(self):
        self.assertEqual(self.upload().status_code, 200)
        before = snapshot_path().read_bytes()
        self.http.versions["3"] = agent_definition(self.pack, "other-model")
        self.http.latest = "3"
        result = self.delete("FIRST")
        self.assertEqual(result.status_code, 409)
        self.assertIn("outside", result.json["error"])
        self.assertEqual(snapshot_path().read_bytes(), before)
        with self.assertRaisesRegex(GateError, "version changed"):
            self.azure._advise({"source": "knowledge-only", "checks": []}, question="Explain")

    def test_concurrent_updates_only_activate_one_revision(self):
        expected = self.catalog()["revision"]
        def upload(index):
            with self.app.test_client() as client:
                client.get("/", auth=self.auth)
                with client.session_transaction() as session:
                    headers = {"X-CSRF-Token": session["csrf"]}
                return client.post("/api/knowledge", auth=self.auth, headers=headers, data={
                    "revision": expected, "file": (io.BytesIO(b"# New\n\nGuidance."), f"NEW{index}.md")
                }).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(upload, (1, 2))), [200, 409])
        self.assertEqual(len(self.http.posts), 1)

    def test_explicit_directory_ignores_customer_snapshot_for_packaging(self):
        self.assertEqual(self.upload().status_code, 200)
        self.assertNotEqual(revision(knowledge_pack()), revision(knowledge_pack(self.seed)))
        self.assertEqual(knowledge_pack(self.seed), self.pack)

    def test_no_registration_or_stale_seed_fails_without_remote_writes(self):
        with patch("knowledge_base.load_registration", side_effect=GateError("Setup prerequisite")):
            self.assertEqual(self.upload(expected=revision(self.pack)).status_code, 409)
        with patch("knowledge_base.load_registration", return_value={**self.record, "knowledgeSha256": "a" * 64}):
            self.assertEqual(self.upload().status_code, 409)
        self.assertFalse(self.http.posts)

    def test_initial_registration_and_exact_version_verification(self):
        absent = Mock(status_code=404)
        self.azure.http = Mock()
        self.azure.http.get.side_effect = [
            absent, self.http.get("https://test/agents/test")]
        self.azure.http.post.return_value.json.return_value = {"versions": {"latest": {"version": "1"}}}
        record = register_version(self.azure, self.pack, self.record["projectEndpoint"], "test", "customer-model")
        self.assertEqual(record["agentVersion"], "1")
        self.assertEqual(record["knowledgeSha256"], corpus_digest(self.pack))
        self.assertIn("untrusted reference data", self.azure.http.post.call_args.kwargs["json"][
            "definition"]["instructions"])
        self.azure.http.get.side_effect = [absent, self.http.get("https://test/agents/test")]
        self.azure.http.post.return_value.json.return_value = {"versions": {"latest": {"version": "2"}}}
        with self.assertRaisesRegex(GateError, "Another Foundry version"):
            register_version(self.azure, self.pack, self.record["projectEndpoint"], "test", "customer-model")
