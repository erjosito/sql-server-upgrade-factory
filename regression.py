"""Append-only DBA regression policies and evaluations; never executes SQL."""
import hashlib
import json
import math
import uuid

from flask import jsonify, request

from factory import GateError, now
from query_comparison import compare_query_store

NOTICE = (
    "Advisory database regression policy only, not application correctness, p95, causal attribution "
    "or production acceptance. The required cohort is the selected baseline queries, not the entire "
    "workload. Missing required measurements are inconclusive. No SQL, tuning or Signoff changes."
)
PROFILE_FIELDS = {
    "name", "databases", "minimumExecutions", "maxIncreaseMs", "maxIncreasePercent", "workloadComparable",
}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1_000_000_000 and math.isfinite(value)


def validate_profile(profile):
    if not isinstance(profile, dict) or set(profile) != PROFILE_FIELDS:
        raise GateError("Supply the exact regression profile fields; arbitrary tests or SQL are not supported.")
    name = profile["name"]
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or not name.isprintable():
        raise GateError("Policy name must contain 1 to 120 printable single-line characters.")
    databases = profile["databases"]
    if (not isinstance(databases, list) or not 1 <= len(databases) <= 50
            or any(not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.isprintable()
                   for value in databases)
            or len(set(databases)) != len(databases)):
        raise GateError("Select 1 to 50 distinct exact database names, each at most 128 printable characters.")
    if type(profile["minimumExecutions"]) is not int or not 1 <= profile["minimumExecutions"] <= 1_000_000_000:
        raise GateError("Minimum executions must be an integer from 1 to 1000000000 on each side.")
    if not _number(profile["maxIncreaseMs"]) or not _number(profile["maxIncreasePercent"]):
        raise GateError("Both duration thresholds must be finite numbers from 0 to 1000000000.")
    if type(profile["workloadComparable"]) is not bool:
        raise GateError("Explicitly declare whether the DBA confirms comparable workload windows.")
    return {**profile, "name": name.strip(), "databases": sorted(databases)}


def evidence_bundle(run):
    from execution_audit import effective_upgrade
    upgrade = effective_upgrade(run)
    return {
        "run": {key: run.get(key) for key in ("id", "kind", "source", "targets", "targetBuild", "recovery")},
        "sourceBuild": (run.get("baseline") or {}).get("version"),
        "upgrade": {key: upgrade.get(key) for key in
                    (("status", "started", "finished", "continuationId") if upgrade.get("continuationId") else
                     ("status", "started", "finished"))},
        "observedTargetBuild": upgrade.get("details", {}).get("observed", {}).get("version"),
        "before": (run.get("baseline") or {}).get("queryStoreEvidence"),
        "after": run.get("stages", {}).get("validate", {}).get("details", {}).get("queryStoreEvidence"),
    }


def _context_reason(before, after):
    if not before or not after:
        return "Database observations are missing."
    left, right = before.get("compatibilityLevel"), after.get("compatibilityLevel")
    if type(left) is not int or type(right) is not int or left != right:
        return "Equal recorded database compatibility levels are required; uplift is a separate comparison."
    a, b = before.get("options"), after.get("options")
    if any(not isinstance(options, dict) or options.get("actualState") != "READ_WRITE"
           or options.get("captureMode") not in ("ALL", "AUTO")
           or type(options.get("intervalMinutes")) is not int or options["intervalMinutes"] <= 0
           for options in (a, b)):
        return "Healthy Query Store capture mode and interval metadata are required on both sides."
    if any(a.get(key) != b.get(key) for key in ("captureMode", "intervalMinutes")):
        return "Query Store capture mode or interval settings differ."
    return None


def evaluate_regression(run, policy):
    """Evaluate every baseline-selected query; a matched subset cannot erase missing requirements."""
    profile = policy["profile"]
    comparison = compare_query_store(run)
    bundle = evidence_bundle(run)
    bundle_digest = _digest(bundle)
    before = {db["databaseName"]: db for db in (bundle["before"] or {}).get("databases", [])}
    after = {db["databaseName"]: db for db in (bundle["after"] or {}).get("databases", [])}
    compared = {db["databaseName"]: db for db in comparison["databases"]}
    databases = []
    counts = dict(passed=0, regressed=0, inconclusive=0)
    for name in profile["databases"]:
        left, right, observed = before.get(name), after.get(name), compared.get(name, {})
        context_reason = _context_reason(left, right)
        matches = {query["queryId"]: query for query in observed.get("queries", [])}
        database = {"databaseName": name, "queries": [], "status": "inconclusive",
                    "omittedBeforeQueries": observed.get("omittedBeforeQueries"),
                    "omittedAfterQueries": observed.get("omittedAfterQueries"),
                    "unmatchedAfterQueries": observed.get("unmatchedAfterQueries")}
        databases.append(database)
        baseline_queries = (left or {}).get("queries", [])
        if not baseline_queries:
            database["reason"] = "No required baseline query cohort was captured for this database."
            counts["inconclusive"] += 1
            continue
        for required in baseline_queries:
            matched = matches.get(required.get("queryId"))
            row = {"queryId": required.get("queryId"), "queryHash": required.get("queryHash"),
                   "status": "inconclusive", "thresholdExceeded": None}
            database["queries"].append(row)
            reason = None
            if not matched or matched["status"] != "comparable":
                reason = ((matched or {}).get("reason") or observed.get("reason")
                          or ("The required baseline query has no identical comparable post-upgrade measurement."
                              if comparison["status"] in ("partial", "comparable") else comparison["reason"]))
            else:
                row["measurement"] = matched
                exceeded = (matched["changeMs"] > profile["maxIncreaseMs"]
                            and matched["changePercent"] > profile["maxIncreasePercent"])
                row["thresholdExceeded"] = exceeded
                if any(matched[side]["executionCount"] < profile["minimumExecutions"] for side in ("before", "after")):
                    reason = "Insufficient executions on one or both sides."
                elif context_reason:
                    reason = context_reason
                elif not profile["workloadComparable"]:
                    reason = "DBA confirmation of comparable workload windows is not recorded."
                elif policy.get("workloadEvidenceDigest") != bundle_digest:
                    reason = "Workload confirmation does not bind these observations; append a policy version after reviewing them."
                else:
                    row["status"] = "regressed" if exceeded else "passed"
                    reason = ("Both absolute and relative duration increase limits were exceeded."
                              if exceeded else "The paired duration increase limits were not both exceeded.")
            row["reason"] = reason
            counts[row["status"]] += 1
        statuses = {row["status"] for row in database["queries"]}
        database["status"] = "regressed" if "regressed" in statuses else "inconclusive" if "inconclusive" in statuses else "passed"
    status = "regressed" if counts["regressed"] else "inconclusive" if counts["inconclusive"] else "passed"
    return {
        "schemaVersion": 1, "evaluatorVersion": 1, "status": status, "counts": counts, "databases": databases,
        "notice": NOTICE, "policy": policy, "evidence": bundle, "evidenceDigest": bundle_digest,
        "comparison": comparison,
        "windows": {side: {key: (bundle[side] or {}).get(key) for key in ("windowStartUtc", "windowEndUtc")}
                    for side in ("before", "after")},
        "rule": "Regression requires strictly exceeding BOTH maxIncreaseMs AND maxIncreasePercent.",
        "scope": "Baseline-selected query cohort only; omitted workload and newly appearing queries are not accepted.",
    }


class Regression:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS regression_policies
                (id TEXT PRIMARY KEY,run_id TEXT NOT NULL,version INTEGER NOT NULL,record TEXT NOT NULL,
                 UNIQUE(run_id,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_evaluations
                (id TEXT PRIMARY KEY,run_id TEXT NOT NULL,created TEXT NOT NULL,record TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_regression_run BEFORE DELETE ON runs
                WHEN EXISTS (SELECT 1 FROM regression_policies WHERE run_id=OLD.id)
                  OR EXISTS (SELECT 1 FROM regression_evaluations WHERE run_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Run retains regression evidence'); END""")

    @staticmethod
    def _reason(run):
        if run.get("archived") or run.get("closeout") or run.get("readOnly") or "previewSnapshot" in run or run.get("recovery"):
            return "Archived, imported, read-only or reset records cannot append regression records."
        if run.get("kind") not in ("instance-upgrade-v1", "target-instance-upgrade-v1", "assessment-planning-v1"):
            return "This run kind does not support regression records."
        return None

    @staticmethod
    def _busy(db):
        from execution_audit import unsettled_jobs
        return bool(unsettled_jobs(db))

    @staticmethod
    def _policies(db, run_id):
        return [json.loads(row["record"]) for row in db.execute(
            "SELECT record FROM regression_policies WHERE run_id=? ORDER BY version", (run_id,))]

    def get(self, run_id):
        with self.store.connect() as db:
            run = self.store._locked_run(db, run_id)
            policies = self._policies(db, run_id)
            summaries = [dict(row) for row in db.execute("""
                SELECT id,created,json_extract(record,'$.status') status,
                    json_extract(record,'$.policy.version') policyVersion
                FROM regression_evaluations WHERE run_id=? ORDER BY rowid DESC""", (run_id,))]
            latest = db.execute("SELECT record FROM regression_evaluations WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                (run_id,)).fetchone()
            latest = json.loads(latest["record"]) if latest else None
            reason = self._reason(run)
            if not reason and self._busy(db):
                reason = "Controller work is running or uncertain; wait for a stable recorded boundary."
        policy = policies[-1] if policies else None
        digest = _digest(evidence_bundle(run))
        stale = bool(latest and (latest["evidenceDigest"] != digest or not policy or latest["policy"]["id"] != policy["id"]))
        if latest:
            latest = {key: value for key, value in latest.items() if key not in ("evidence", "comparison")}
        return {"notice": NOTICE, "currentPolicy": policy, "policies": policies, "latestEvaluation": latest,
                "evaluations": summaries, "evidenceDigest": digest, "stale": stale,
                "policyAllowed": reason is None, "evaluationAllowed": reason is None and policy is not None,
                "unavailableReason": reason}

    def policy(self, run_id, body, operator):
        if (not isinstance(body, dict) or set(body) != {"expectedVersion", "evidenceDigest", "profile"}
                or type(body["expectedVersion"]) is not int):
            raise GateError("Supply expectedVersion, evidenceDigest and a regression profile.")
        profile = validate_profile(body["profile"])
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            reason = self._reason(run)
            if reason:
                raise GateError(reason)
            if self._busy(db):
                raise GateError("Controller work is running or uncertain.")
            if body["evidenceDigest"] != _digest(evidence_bundle(run)):
                raise GateError("Regression evidence changed. Reload before confirming workload comparability.")
            policies = self._policies(db, run_id)
            if body["expectedVersion"] != len(policies):
                raise GateError("Regression policy changed. Reload before appending another version.")
            if len(policies) >= 100:
                raise GateError("The bounded policy journal is full. Retain it and start a separately scoped run.")
            record = {"schemaVersion": 1, "id": uuid.uuid4().hex, "runId": run_id, "version": len(policies) + 1,
                      "createdAt": now(), "operator": operator, "profile": profile,
                      "workloadEvidenceDigest": _digest(evidence_bundle(run)) if profile["workloadComparable"] else None}
            db.execute("INSERT INTO regression_policies VALUES(?,?,?,?)",
                       (record["id"], run_id, record["version"], json.dumps(record, allow_nan=False)))
        return self.get(run_id)

    def evaluate(self, run_id, body, operator):
        if not isinstance(body, dict) or set(body) != {"policyId", "evidenceDigest"}:
            raise GateError("Supply the current policyId and evidenceDigest.")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            reason = self._reason(run)
            if reason:
                raise GateError(reason)
            if self._busy(db):
                raise GateError("Controller work is running or uncertain.")
            policies = self._policies(db, run_id)
            if not policies or policies[-1]["id"] != body["policyId"] or _digest(evidence_bundle(run)) != body["evidenceDigest"]:
                raise GateError("Regression policy or evidence changed. Reload before evaluating.")
            count = db.execute("SELECT COUNT(*) FROM regression_evaluations WHERE run_id=?", (run_id,)).fetchone()[0]
            if count >= 100:
                raise GateError("The bounded evaluation journal is full. Retain it and start a separately scoped run.")
            record = {**evaluate_regression(run, policies[-1]), "id": uuid.uuid4().hex, "runId": run_id,
                      "createdAt": now(), "operator": operator}
            db.execute("INSERT INTO regression_evaluations VALUES(?,?,?,?)",
                       (record["id"], run_id, record["createdAt"], json.dumps(record, allow_nan=False)))
        return self.get(run_id)

    def report(self, run_id, evaluation_id):
        with self.store.connect() as db:
            self.store._locked_run(db, run_id)
            row = db.execute("SELECT record FROM regression_evaluations WHERE run_id=? AND id=?",
                             (run_id, evaluation_id)).fetchone()
        if not row:
            raise GateError("Unknown regression evaluation for this run.")
        return json.loads(row["record"])


def register_regression(app, store):
    service = Regression(store)
    app.extensions["regression"] = service

    @app.get("/api/runs/<run_id>/regression")
    def regression(run_id):
        return jsonify(service.get(run_id))

    @app.post("/api/runs/<run_id>/regression/policies")
    def regression_policy(run_id):
        operator = request.authorization.username if request.authorization else "local-operator"
        return jsonify(service.policy(run_id, request.get_json(), operator)), 201

    @app.post("/api/runs/<run_id>/regression/evaluations")
    def regression_evaluation(run_id):
        operator = request.authorization.username if request.authorization else "local-operator"
        return jsonify(service.evaluate(run_id, request.get_json(), operator)), 201

    @app.get("/api/runs/<run_id>/regression/evaluations/<evaluation_id>/download")
    def regression_report(run_id, evaluation_id):
        record = service.report(run_id, evaluation_id)
        response = jsonify(record)
        response.headers["Content-Disposition"] = f'attachment; filename="regression-{record["id"]}.json"'
        return response
