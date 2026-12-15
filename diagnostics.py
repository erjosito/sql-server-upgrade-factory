"""Authenticated views of retained diagnostics. Reading never submits guest work."""
import hashlib
import json
import logging
import os
import re
import time
import uuid

import requests
from azure.core.exceptions import AzureError
from azure.storage.blob import BlobServiceClient
from flask import Response, jsonify, request

from engine_factory import KIND, SOURCE, UncertainExecution
from factory import GateError, now

LOG = logging.getLogger(__name__)
MAX_ARTIFACT_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MAX_ARTIFACTS = 20
MAX_SCANNED = 200
NOTICE = (
    "Saved controller journal, Run Command output and collected SQL Setup excerpts. "
    "A wrapper timeout or exit code is not SQL Setup's exit code. Missing logs do not prove success "
    "or absence of errors. Opening this view never submits Run Commands, queries SQL, retries an "
    "upgrade or changes its status. Downloads are redacted copies; originals remain private. "
    "SHA256 identifies retrieved artifact bytes, not an entire source log when only excerpts were collected."
)
_SECRET_KEY = re.compile(
    r"(?i)(?:password|pwd|sas|sig|authorization|(?:access.?)?token|(?:client.?)?secret|"
    r"account.?key|api.?key|storage.?key|"
    r"connection.?string|protectedparameters)$"
)
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:[a-z_]*password|pwd|sig|token|secret|access_token|client_secret|api_key|accountkey|"
    r"sharedaccesssignature)\s*[=:]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s;,&]+)"
)
_BEARER = re.compile(r"(?i)(\bauthorization\s*[:=]\s*|\bbearer\s+)[^\r\n,;]+")


def redact_text(value):
    value = _URL.sub(lambda match: match.group(0).split("?", 1)[0].split("#", 1)[0]
                     + ("?[REDACTED]" if "?" in match.group(0) else ""), value)
    return _BEARER.sub(r"\1[REDACTED]", _ASSIGNMENT.sub(r"\1[REDACTED]", value))


def _redact(value, depth=0):
    if depth > 32:
        raise ValueError("Diagnostic structure exceeds its depth bound.")
    if isinstance(value, dict):
        return {redact_text(key): "[REDACTED]" if _SECRET_KEY.search(key) else _redact(item, depth + 1)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, depth + 1) for item in value]
    return redact_text(value) if isinstance(value, str) else value


def _permitted_name(run_id, name):
    return bool(re.fullmatch(
        re.escape(run_id) + r"/(?:factory-engine-[a-f0-9]{20}\.json\.execution\.json|"
        r"diagnostics/[A-Za-z0-9][A-Za-z0-9._-]{0,159}\.json)", name))


def _artifact(run_id, name, payload):
    original_digest = hashlib.sha256(payload).hexdigest()
    decoded = payload.decode("utf-8-sig")
    parsed = json.loads(decoded)
    safe = _redact(parsed)
    text = json.dumps(safe, indent=2, ensure_ascii=True)
    redacted = safe != parsed
    artifact_id = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return {
        "id": artifact_id, "name": name,
        "kind": "run_command" if name.endswith(".execution.json") else "sql_setup_diagnostic",
        "text": text, "bytes": len(payload), "originalSha256": original_digest,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "redacted": redacted,
        "downloadUrl": f"/api/runs/{run_id}/diagnostics/{artifact_id}/download",
    }


class Diagnostics:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure

    def _capture_reason(self, run, db):
        if (run.get("kind") != KIND or run.get("source") != SOURCE
                or run.get("targets") != [{"server": SOURCE, "instance": "MSSQLSERVER"}]):
            return "Post-mortem collection is restricted to the fixed, ownership-checked pilot."
        if run.get("archived") or run.get("closeout") or "previewSnapshot" in run or run.get("readOnly") or run.get("recovery"):
            return "Archived, imported or reset records can only display previously retained diagnostics."
        if run.get("stages", {}).get("upgrade", {}).get("status") not in ("passed", "failed", "uncertain"):
            return "A terminal or uncertain Upgrade attempt is required before collecting its post-mortem."
        if not callable(getattr(self.azure, "collect_postmortem", None)):
            return "The bounded post-mortem collector is not available in this controller release."
        if db.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone() or db.execute("""
            SELECT 1 FROM runs r, json_each(r.data,'$.stages') s
            WHERE json_extract(s.value,'$.status')='running'
            UNION ALL
            SELECT 1 FROM runs r WHERE json_extract(r.data,'$.recovery.status')='running'
            LIMIT 1""").fetchone():
            return "A controller operation is running. Wait for its command boundary before collecting logs."
        return None

    def get(self, run_id):
        run = self.store.get(run_id)
        result = {"status": "empty", "notice": NOTICE, "jobs": [], "artifacts": [],
                  "errors": [], "truncated": False, "captureAllowed": False,
                  "unavailableReason": None}
        from targets import TARGET_KIND, assignment
        selected = run.get("kind") == TARGET_KIND
        if selected:
            assignment(run)
        if ((not selected and (run.get("kind") != KIND or run.get("source") != SOURCE))
                or not re.fullmatch(r"[a-f0-9]{32}", run_id)):
            result["status"] = "not_applicable"
            result["unavailableReason"] = "This record has no executable owned-pilot upgrade."
            return result
        with self.store.connect() as db:
            result["unavailableReason"] = self._capture_reason(run, db)
            result["captureAllowed"] = result["unavailableReason"] is None
            result["jobs"] = [_redact(dict(row)) for row in db.execute(
                "SELECT id,action,status,started,finished,error FROM jobs "
                "WHERE run_id=? ORDER BY started DESC LIMIT 100", (run_id,))]
        account = os.environ.get("FACTORY_STORAGE_ACCOUNT")
        if not account:
            result["errors"].append("Private diagnostic storage is not configured.")
        else:
            try:
                self._read_artifacts(run_id, account, result)
            except AzureError as error:
                LOG.error("Diagnostic storage retrieval failed for %s (%s).", run_id, type(error).__name__)
                result["errors"].append(
                    "Private diagnostic storage could not be read. Inspect controller storage access; "
                    "no guest command was submitted.")
        if result["errors"] or result["truncated"]:
            result["status"] = "partial" if result["jobs"] or result["artifacts"] else "unavailable"
        elif result["jobs"] or result["artifacts"]:
            result["status"] = "available"
        return result

    def capture(self, run_id):
        job_id = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            reason = self._capture_reason(run, db)
            if reason:
                raise GateError(reason)
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       (job_id, run_id, "postmortem", "running", now()))
        error_message, job_status, http_status = None, "completed", 200
        try:
            collected = self.azure.collect_postmortem(run)
            if (not isinstance(collected, dict) or collected.get("host") != SOURCE
                    or not isinstance(collected.get("artifact"), str)
                    or not collected["artifact"].startswith(run_id + "/diagnostics/")
                    or not _permitted_name(run_id, collected["artifact"])
                    or not isinstance(collected.get("sha256"), str)
                    or not re.fullmatch(r"[a-f0-9]{64}", collected["sha256"])
                    or not isinstance(collected.get("arcCommand"), str)
                    or not re.fullmatch(r"[A-Za-z0-9-]{1,100}", collected["arcCommand"])):
                raise GateError("The collector did not return a scoped, fingerprinted retained artifact.")
        except Exception as error:
            uncertain = isinstance(error, (UncertainExecution, requests.RequestException))
            job_status, http_status = ("uncertain" if uncertain else "failed"), 502
            error_message = (
                "Read-only post-mortem execution is uncertain. Inspect its remote command; do not retry automatically."
                if uncertain else "Read-only post-mortem collection failed. No successful collection was recorded.")
            if isinstance(error, GateError) and not uncertain:
                error_message += " " + redact_text(str(error))[:1600]
            LOG.error("Post-mortem job %s failed (%s).", job_id, type(error).__name__)
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status=?,finished=?,error=? WHERE id=?",
                       (job_status, now(), error_message, job_id))
        result = self.get(run_id)
        if error_message:
            result["errors"].insert(0, error_message)
            result["status"] = "partial" if result["jobs"] or result["artifacts"] else "unavailable"
        return result, http_status

    def _read_artifacts(self, run_id, account, result):
        deadline = time.monotonic() + 40
        with BlobServiceClient(
                f"https://{account}.blob.core.windows.net", credential=self.azure.credential,
                connection_timeout=5, read_timeout=10, retry_total=0) as storage:
            container = storage.get_container_client("factory-evidence")
            candidates = []
            for index, blob in enumerate(container.list_blobs(
                    name_starts_with=run_id + "/", results_per_page=50)):
                if index >= MAX_SCANNED or time.monotonic() >= deadline:
                    result["truncated"] = True
                    break
                if _permitted_name(run_id, blob.name):
                    candidates.append(blob)
            candidates.sort(key=lambda blob: str(blob.last_modified or ""), reverse=True)
            if len(candidates) > MAX_ARTIFACTS:
                result["truncated"] = True
            total = 0
            for blob in candidates[:MAX_ARTIFACTS]:
                if time.monotonic() >= deadline:
                    result["truncated"] = True
                    break
                if blob.size > MAX_ARTIFACT_BYTES or total + blob.size > MAX_TOTAL_BYTES:
                    result["errors"].append(f"Artifact omitted by the diagnostic size limit: {blob.name}")
                    result["truncated"] = True
                    continue
                payload = container.get_blob_client(blob.name).download_blob(
                    offset=0, length=MAX_ARTIFACT_BYTES + 1).readall()
                if len(payload) > MAX_ARTIFACT_BYTES or total + len(payload) > MAX_TOTAL_BYTES:
                    result["errors"].append(f"Artifact exceeded the diagnostic size limit: {blob.name}")
                    result["truncated"] = True
                    continue
                total += len(payload)
                try:
                    result["artifacts"].append(_artifact(run_id, blob.name, payload))
                except (UnicodeError, ValueError, RecursionError):
                    result["errors"].append(f"Artifact is not a supported UTF-8 JSON diagnostic payload: {blob.name}")


def register_diagnostics(app, store, azure):
    service = Diagnostics(store, azure)
    app.extensions["diagnostics"] = service

    @app.get("/api/runs/<run_id>/diagnostics")
    def diagnostics(run_id):
        response = jsonify(service.get(run_id))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/runs/<run_id>/diagnostics/capture")
    def capture_diagnostics(run_id):
        if request.get_json() != {}:
            raise GateError("Supply an empty JSON object for an explicit read-only post-mortem collection.")
        data, status = service.capture(run_id)
        response = jsonify(data)
        response.headers["Cache-Control"] = "no-store"
        return response, status

    @app.get("/api/runs/<run_id>/diagnostics/<artifact_id>/download")
    def diagnostic_download(run_id, artifact_id):
        if not re.fullmatch(r"[a-f0-9]{64}", artifact_id):
            raise GateError("Invalid diagnostic artifact ID.")
        result = service.get(run_id)
        artifact = next((item for item in result["artifacts"] if item["id"] == artifact_id), None)
        if artifact is None:
            if result["errors"]:
                return jsonify(error="Diagnostic retrieval failed or was bounded; inspect the diagnostic view."), 502
            raise GateError("No accessible saved diagnostic artifact matches this run and ID.")
        response = Response(artifact["text"], content_type="text/plain; charset=utf-8")
        response.headers["Content-Disposition"] = (
            f'attachment; filename="factory-diagnostic-{artifact_id[:12]}.txt"')
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
