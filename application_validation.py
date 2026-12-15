"""Source-guided, reviewed example tests. Model output never becomes executable code."""
import hashlib
import json
import os
import uuid
from pathlib import Path

import requests
from flask import jsonify, request

from factory import GateError, advisory_schema, now

ROOT = Path(__file__).parent
EXAMPLE_FILES = (Path("examples") / "orders" / "app.py", Path("examples") / "orders" / "README.md")
RUNNER_VERSION = 1
CATALOG = {
    "list-contract": "Read /api/orders?limit=2; require at most two ordered, typed order records.",
    "detail-consistency": "Read one listed order and its detail; require identical ID and amount. Empty data is inconclusive.",
    "pagination": "Read two orders then page after the first; require the second order. Fewer than two rows is inconclusive.",
    "amount-filter": "Read /api/orders?minAmount=500&limit=100; every returned amount must be >=500. Empty data is inconclusive.",
    "summary-reconciliation": "Reconcile the default visible orders with summary count/total. Read at most 500 records; larger data is inconclusive.",
    "invalid-limit": "Read /api/orders?limit=0; require HTTP 400, not a successful empty result.",
}
NOTICE = (
    "Bundled example only. LLM-selected catalog cases are draft proposals, not executed tests or business acceptance. "
    "Approval binds exact source, cases, run and endpoint. Only reviewed, fixed read-only HTTP operations execute."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def source_bundle():
    files, checks = [], []
    for relative in EXAMPLE_FILES:
        path = ROOT / relative
        if path.is_symlink() or ROOT.resolve() not in path.resolve().parents:
            raise GateError("Bundled example sources must be regular files inside the application.")
        raw = path.read_bytes()
        if len(raw) > 32768:
            raise GateError("Bundled example source exceeds its reviewed size limit.")
        text = raw.decode("utf-8")
        lines = text.splitlines()
        name, sha = relative.as_posix(), hashlib.sha256(raw).hexdigest()
        files.append({"path": name, "sha256": sha, "lineCount": len(lines)})
        for offset in range(0, len(lines), 40):
            checks.append({"id": f"orders-{relative.name.replace('.', '-')}-L{offset + 1}-L{min(offset + 40, len(lines))}",
                           "status": "source-only", "observed": {
                               "path": name, "sha256": sha, "startLine": offset + 1,
                               "endLine": min(offset + 40, len(lines)), "text": "\n".join(lines[offset:offset + 40])},
                           "expected": "Source reference only; not evidence of running or passing tests."})
    bundle = {"schemaVersion": 1, "exampleId": "orders", "files": files, "checks": checks,
              "catalog": CATALOG, "runnerVersion": RUNNER_VERSION}
    return {**bundle, "sourceDigest": digest(bundle)}


def proposal_schema(knowledge_ids, source_ids):
    schema = advisory_schema(knowledge_ids)
    schema["properties"]["tests"] = {
        "type": "array", "minItems": 1, "maxItems": len(CATALOG),
        "items": {"type": "object", "additionalProperties": False,
                  "properties": {"caseId": {"type": "string", "enum": list(CATALOG)},
                                 "rationale": {"type": "string", "minLength": 1, "maxLength": 2000},
                                 "evidenceIds": {"type": "array", "minItems": 1,
                                                 "items": {"type": "string", "enum": source_ids}}},
                  "required": ["caseId", "rationale", "evidenceIds"]},
    }
    schema["required"].append("tests")
    return schema


def endpoint():
    value = os.getenv("FACTORY_ORDERS_APP_URL", "")
    if not value:
        return None
    if value not in ("http://127.0.0.1:8090", "http://localhost:8090"):
        raise GateError("The first Orders runner accepts only the explicitly configured loopback example on port 8090.")
    return value


def run_binding(run):
    return {key: run.get(key) for key in ("id", "kind", "source", "targets", "targetBuild")}


class CaseFailure(ValueError):
    pass


class CaseIncomplete(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise CaseFailure(message)


def _orders(payload):
    _require(isinstance(payload, dict) and set(payload) == {"orders"} and isinstance(payload["orders"], list),
             "Order list response has an invalid shape.")
    rows = payload["orders"]
    _require(len(rows) <= 100 and all(isinstance(row, dict) and set(row) == {"orderId", "amount"}
             and type(row["orderId"]) is int and 0 < row["orderId"] <= 2147483647
             and type(row["amount"]) is int and 0 <= row["amount"] <= 2147483647 for row in rows),
             "Order rows have invalid types, IDs or bounds.")
    _require(all(a["orderId"] < b["orderId"] for a, b in zip(rows, rows[1:])), "Order IDs are not strictly increasing.")
    return rows


def execute_cases(base, cases, binding, app_sha):
    """Fixed routes/algorithms only. No URLs, code, SQL or assertions are supplied by the LLM."""
    if (not isinstance(cases, list) or not cases or len(cases) > len(CATALOG)
            or any(not isinstance(case, str) or case not in CATALOG for case in cases) or len(set(cases)) != len(cases)):
        return {"status": "blocked", "identity": None, "cases": [],
                "reason": "Execution requires a nonempty, distinct set of supported catalog cases."}
    session = requests.Session()
    session.trust_env = False

    def get(path, status=200):
        with session.get(base + path, timeout=(3, 10), allow_redirects=False, stream=True) as response:
            _require(response.status_code == status, f"Expected HTTP {status} from a fixed application operation.")
            if status != 200:
                return None
            chunks, length = [], 0
            for chunk in response.iter_content(8192):
                length += len(chunk)
                _require(length <= 65536, "Application response exceeded 64 KiB.")
                chunks.append(chunk)
            try:
                return json.loads(b"".join(chunks))
            except (ValueError, UnicodeError) as error:
                raise CaseFailure("Application returned invalid JSON.") from error

    results = []
    identity = None
    try:
        try:
            identity = get("/api/identity")
            target = binding["targets"][0]
            _require(isinstance(identity, dict)
                     and set(identity) == {"applicationId", "sourceSha256", "databaseName", "serverName", "instanceName"}
                     and identity.get("applicationId") == "factory-orders-example-v1"
                     and identity.get("sourceSha256") == app_sha and identity.get("databaseName") == "FactoryUpgradeDemo"
                     and str(identity.get("serverName", "")).casefold() == target["server"].casefold()
                     and identity.get("instanceName") == target["instance"],
                     "Application-reported source/database/instance identity does not match the approved run.")
        except (CaseFailure, requests.RequestException) as error:
            return {"status": "blocked", "identity": None,
                    "cases": [{"caseId": case, "status": "blocked",
                               "reason": str(error) if isinstance(error, CaseFailure) else "Application identity request failed."}
                              for case in cases]}
        for case in cases:
            try:
                if case == "invalid-limit":
                    get("/api/orders?limit=0", 400)
                elif case == "list-contract":
                    _require(len(_orders(get("/api/orders?limit=2"))) <= 2, "The requested list limit was exceeded.")
                elif case == "detail-consistency":
                    rows = _orders(get("/api/orders?limit=1"))
                    if not rows:
                        raise CaseIncomplete("No order is available for a positive detail test.")
                    detail = _orders({"orders": [get(f"/api/orders/{rows[0]['orderId']}")]})
                    _require(detail == rows, "Order detail differs from the listed record.")
                elif case == "pagination":
                    rows = _orders(get("/api/orders?limit=2"))
                    if len(rows) < 2:
                        raise CaseIncomplete("Two orders are required to test the page boundary.")
                    page = _orders(get(f"/api/orders?limit=1&afterId={rows[0]['orderId']}"))
                    _require(page == [rows[1]], "Keyset pagination did not return the next order.")
                elif case == "amount-filter":
                    rows = _orders(get("/api/orders?minAmount=500&limit=100"))
                    if not rows:
                        raise CaseIncomplete("No qualifying orders are available to exercise the amount filter.")
                    _require(all(row["amount"] >= 500 for row in rows), "The minimum amount filter was not respected.")
                elif case == "summary-reconciliation":
                    all_rows, after = [], 0
                    for _ in range(5):
                        page = _orders(get(f"/api/orders?limit=100&afterId={after}"))
                        _require(all(row["orderId"] > after for row in page), "Pagination repeated or reversed records.")
                        all_rows.extend(page)
                        if len(page) < 100:
                            break
                        after = page[-1]["orderId"]
                    else:
                        if _orders(get(f"/api/orders?limit=1&afterId={after}")):
                            raise CaseIncomplete("Reconciliation is bounded to 500 records.")
                    summary = get("/api/summary")
                    _require(isinstance(summary, dict) and set(summary) == {"orderCount", "totalAmount"}
                             and type(summary["orderCount"]) is int and type(summary["totalAmount"]) is int,
                             "Summary has an invalid shape.")
                    _require(summary == {"orderCount": len(all_rows), "totalAmount": sum(row["amount"] for row in all_rows)},
                             "Summary does not reconcile with the bounded visible order set; also check concurrent data changes.")
                else:
                    raise CaseFailure("Case is not in the reviewed runner catalog.")
                results.append({"caseId": case, "status": "passed", "reason": "The fixed read-only assertions passed."})
            except (CaseFailure, CaseIncomplete, requests.RequestException) as error:
                results.append({"caseId": case, "status": "inconclusive" if isinstance(error, CaseIncomplete) else "failed",
                                "reason": str(error) if isinstance(error, (CaseFailure, CaseIncomplete)) else "Application request failed."})
    finally:
        session.close()
    statuses = {row["status"] for row in results}
    return {"status": "failed" if "failed" in statuses else "inconclusive" if "inconclusive" in statuses else "passed",
            "identity": identity, "cases": results}


class ApplicationTests:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure
        with store.connect() as db:
            for table in ("application_proposals", "application_approvals", "application_results"):
                db.execute(f"CREATE TABLE IF NOT EXISTS {table} "
                           "(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,created TEXT NOT NULL,record TEXT NOT NULL)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_application_test_run BEFORE DELETE ON runs
                WHEN EXISTS (SELECT 1 FROM application_proposals WHERE run_id=OLD.id)
                  OR EXISTS (SELECT 1 FROM application_approvals WHERE run_id=OLD.id)
                  OR EXISTS (SELECT 1 FROM application_results WHERE run_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Run retains application test records'); END""")

    @staticmethod
    def _guard(run):
        if (run.get("archived") or run.get("closeout") or run.get("readOnly") or "previewSnapshot" in run or run.get("recovery")
                or run.get("stages", {}).get("signoff", {}).get("status") == "passed"
                or run.get("kind") not in ("instance-upgrade-v1", "target-instance-upgrade-v1", "assessment-planning-v1")):
            raise GateError("Historical, imported or unsupported runs cannot append application test records.")
        targets = run.get("targets")
        if (not isinstance(targets, list) or len(targets) != 1
                or not targets[0].get("server") or targets[0].get("instance") != "MSSQLSERVER"):
            raise GateError("The first Orders example supports one bound standalone default instance only.")

    @staticmethod
    def _stable(db):
        from execution_audit import unsettled_jobs
        if unsettled_jobs(db):
            raise GateError("Controller work is running or uncertain; wait for a stable boundary.")

    @staticmethod
    def _latest(db, table, run_id):
        row = db.execute(f"SELECT record FROM {table} WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)).fetchone()
        return json.loads(row["record"]) if row else None

    @staticmethod
    def _append(db, table, run_id, record, limit=100):
        if db.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id=?", (run_id,)).fetchone()[0] >= limit:
            raise GateError("The bounded application-test journal is full; retain it and start a separately scoped run.")
        record = {**record, "id": uuid.uuid4().hex, "runId": run_id, "createdAt": now()}
        db.execute(f"INSERT INTO {table} VALUES(?,?,?,?)", (record["id"], run_id, record["createdAt"], json.dumps(record)))
        return record

    @staticmethod
    def _inputs(run, bundle, url):
        return {"run": run_binding(run), "sourceDigest": bundle["sourceDigest"], "endpoint": url,
                "runnerVersion": RUNNER_VERSION}

    def get(self, run_id):
        bundle = source_bundle()
        with self.store.connect() as db:
            run = self.store._locked_run(db, run_id)
            proposal = self._latest(db, "application_proposals", run_id)
            approval = self._latest(db, "application_approvals", run_id)
            result = self._latest(db, "application_results", run_id)
            history = [dict(row) for row in db.execute("""
                SELECT id,created,json_extract(record,'$.sourceDigest') sourceDigest
                FROM application_proposals WHERE run_id=? ORDER BY rowid DESC""", (run_id,))]
            reason = None
            try:
                self._guard(run)
                self._stable(db)
            except GateError as error:
                reason = str(error)
        url, endpoint_error = None, None
        try:
            url = endpoint()
        except GateError as error:
            endpoint_error = str(error)
        stale = bool(approval and (approval["inputs"] != self._inputs(run, bundle, url) or approval["decision"] != "approve"))
        stage_result = run.get("stages", {}).get("validate", {}).get("details", {}).get("applicationTests", {})
        current_pass = bool(approval and not stale and stage_result.get("status") == "passed"
                            and stage_result.get("approvalDigest") == digest(approval))
        if proposal:
            proposal = {key: value for key, value in proposal.items() if key != "source"}
        return {"notice": NOTICE, "sourceDigest": bundle["sourceDigest"], "files": bundle["files"], "catalog": CATALOG,
                "latestProposal": proposal, "proposalHistory": history, "latestApproval": approval, "latestResult": result,
                "approvalStale": stale, "endpoint": url, "endpointError": endpoint_error,
                "requiresValidation": bool(approval and not stale and not current_pass),
                "signoffAllowed": approval is None or current_pass,
                "writeAllowed": reason is None, "unavailableReason": reason}

    def propose(self, run_id, body, operator):
        bundle = source_bundle()
        if not isinstance(body, dict) or set(body) != {"sourceDigest", "consent"} or body["consent"] is not True:
            raise GateError("Explicitly consent to sending only the reviewed bundled example source to the configured Foundry agent.")
        if body["sourceDigest"] != bundle["sourceDigest"]:
            raise GateError("Bundled source changed. Review it again before submitting.")
        with self.store.connect() as db:
            run = self.store._locked_run(db, run_id)
            self._guard(run)
            self._stable(db)
        context = {"source": "bundled-example-source", "checks": bundle["checks"], "testCatalog": CATALOG,
                   "notice": NOTICE, "sourceDigest": bundle["sourceDigest"]}
        answer = self.azure._advise(
            context, "Propose read-only application validation cases from the supplied source and contract. "
            "Select supported catalog cases and explain inputs, expected outcomes and limitations. "
            "Do not invent business requirements or report tests as executed.", intent="test-design")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.store._locked_run(db, run_id)
            self._guard(current)
            self._stable(db)
            if run_binding(current) != run_binding(run) or source_bundle()["sourceDigest"] != bundle["sourceDigest"]:
                raise GateError("Run or source changed while drafting; no proposal was retained.")
            self._append(db, "application_proposals", run_id, {
                "schemaVersion": 1, "sourceDigest": bundle["sourceDigest"], "source": bundle, "advisory": answer,
                "proposalDigest": digest(answer), "operator": operator, "status": "draft-not-executed"}, 50)
        return self.get(run_id)

    def approve(self, run_id, body, operator):
        fields = {"proposalId", "proposalDigest", "caseIds", "decision", "expectedApprovalId", "sourceDigest", "endpoint"}
        if not isinstance(body, dict) or set(body) != fields or body["decision"] not in ("approve", "revoke"):
            raise GateError("Supply the exact proposal, source, endpoint, selected cases, decision and previous approval ID.")
        cases = body["caseIds"]
        if (not isinstance(cases, list) or len(cases) > len(CATALOG)
                or any(not isinstance(case, str) or case not in CATALOG for case in cases) or len(set(cases)) != len(cases)):
            raise GateError("Select distinct supported read-only catalog cases.")
        bundle = source_bundle()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            self._guard(run)
            self._stable(db)
            previous = self._latest(db, "application_approvals", run_id)
            if body["expectedApprovalId"] != (previous["id"] if previous else None):
                raise GateError("Approval changed. Reload before deciding.")
            row = db.execute("SELECT record FROM application_proposals WHERE id=? AND run_id=?",
                             (body["proposalId"], run_id)).fetchone()
            proposal = json.loads(row["record"]) if row else None
            if not proposal or proposal["proposalDigest"] != body["proposalDigest"]:
                raise GateError("The proposal is missing or changed.")
            url = endpoint() if body["decision"] == "approve" else None
            if body["decision"] == "approve":
                proposed = {test["caseId"] for test in proposal["advisory"]["result"]["tests"]}
                if (not cases or not set(cases).issubset(proposed) or not url or body["endpoint"] != url
                        or body["sourceDigest"] != bundle["sourceDigest"] or proposal["sourceDigest"] != bundle["sourceDigest"]):
                    raise GateError("Approval requires current source, an explicitly configured endpoint and proposed cases.")
            elif cases or not previous:
                raise GateError("Revocation requires a previous approval and must not select cases.")
            self._append(db, "application_approvals", run_id, {
                "schemaVersion": 1, "decision": body["decision"], "proposalId": proposal["id"],
                "proposalDigest": proposal["proposalDigest"], "caseIds": sorted(cases),
                "inputs": previous["inputs"] if body["decision"] == "revoke" else self._inputs(run, bundle, url),
                "operator": operator})
        return self.get(run_id)

    def validate(self, run_id):
        """Called only by the existing Validate stage; no new native execution permission."""
        bundle = source_bundle()
        with self.store.connect() as db:
            run = self.store._locked_run(db, run_id)
            approval = self._latest(db, "application_approvals", run_id)
        if not approval:
            return {"status": "not-approved", "notice": "No approved application tests; application acceptance is not assessed."}
        started = now()
        try:
            self._guard(run)
            url = endpoint()
            if approval["decision"] != "approve" or not url or approval["inputs"] != self._inputs(run, bundle, url):
                raise GateError("Application approval is revoked or stale, or the configured endpoint is missing.")
            app_sha = bundle["files"][0]["sha256"]
            result = execute_cases(url, approval["caseIds"], run_binding(run), app_sha)
        except GateError as error:
            result = {"status": "blocked", "cases": [], "reason": str(error)}
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.store._locked_run(db, run_id)
            latest = self._latest(db, "application_approvals", run_id)
            try:
                current_inputs = self._inputs(current, source_bundle(), endpoint())
            except GateError:
                current_inputs = None
            if (not latest or latest["id"] != approval["id"] or run_binding(current) != run_binding(run)
                    or current.get("archived") or current.get("closeout") or current.get("recovery")
                    or current_inputs != approval["inputs"]):
                result = {"status": "blocked", "cases": [], "reason": "Run, source, endpoint or approval changed during validation."}
            return self._append(db, "application_results", run_id, {
                **result, "startedAt": started, "finishedAt": now(), "approvalId": approval["id"],
                "approvalDigest": digest(approval), "inputs": approval["inputs"], "runnerVersion": RUNNER_VERSION,
                "notice": "Fixed read-only example tests only; application-reported SQL identity, not independent guest evidence."})

    def require_current_validation(self, run):
        with self.store.connect() as db:
            approval = self._latest(db, "application_approvals", run["id"])
        if not approval:
            return
        result = run.get("stages", {}).get("validate", {}).get("details", {}).get("applicationTests", {})
        if (approval["decision"] != "approve" or approval["inputs"] != self._inputs(run, source_bundle(), endpoint())
                or result.get("status") != "passed" or result.get("approvalDigest") != digest(approval)):
            raise GateError("The currently approved application tests need a passing Validate result; stale/revoked approval cannot sign off.")

    def report(self, run_id, proposal_id):
        with self.store.connect() as db:
            self.store._locked_run(db, run_id)
            row = db.execute("SELECT record FROM application_proposals WHERE run_id=? AND id=?",
                             (run_id, proposal_id)).fetchone()
        if not row:
            raise GateError("Unknown application proposal for this run.")
        return json.loads(row["record"])

    def journal(self, run_id):
        with self.store.connect() as db:
            self.store._locked_run(db, run_id)
            return {"runId": run_id, "notice": NOTICE, **{
                key: [json.loads(row["record"]) for row in db.execute(
                    f"SELECT record FROM {table} WHERE run_id=? ORDER BY rowid", (run_id,))]
                for key, table in (("approvals", "application_approvals"), ("results", "application_results"))}}


def register_application_tests(app, service):
    app.extensions["application_tests"] = service

    @app.get("/api/application-example/source")
    def application_source():
        return jsonify(source_bundle())

    @app.get("/api/runs/<run_id>/application-tests")
    def application_tests(run_id):
        return jsonify(service.get(run_id))

    @app.post("/api/runs/<run_id>/application-tests/proposals")
    def propose_tests(run_id):
        operator = request.authorization.username if request.authorization else "local-operator"
        return jsonify(service.propose(run_id, request.get_json(), operator)), 201

    @app.post("/api/runs/<run_id>/application-tests/approvals")
    def approve_tests(run_id):
        operator = request.authorization.username if request.authorization else "local-operator"
        return jsonify(service.approve(run_id, request.get_json(), operator)), 201

    @app.get("/api/runs/<run_id>/application-tests/proposals/<proposal_id>/download")
    def proposal_report(run_id, proposal_id):
        record = service.report(run_id, proposal_id)
        response = jsonify(record)
        response.headers["Content-Disposition"] = f'attachment; filename="application-proposal-{record["id"]}.json"'
        return response

    @app.get("/api/runs/<run_id>/application-tests/journal/download")
    def application_journal(run_id):
        response = jsonify(service.journal(run_id))
        response.headers["Content-Disposition"] = 'attachment; filename="application-validation-journal.json"'
        return response
