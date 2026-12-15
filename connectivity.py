"""Explicit, owned-lab active connection snapshots stored outside upgrade evidence."""
import json
import logging
import uuid
from datetime import datetime

import requests
from flask import jsonify, request

from engine_factory import KIND, SOURCE, UncertainExecution
from factory import GateError, now

NOTICE = (
    "Explicit read-only capture of currently established SQL connections on the owned pilot. "
    "Not failed connection attempts, hourly Arc history, all past clients or a query-to-client map. "
    "Existing Arc connection history is available in the portal but is not imported here. "
    "No baseline, readiness rule, feature configuration or license is changed."
)
ACTION = "connectivity-snapshot"
MAX_ROWS = 200
LOG = logging.getLogger(__name__)
ROW_FIELDS = (
    "sessionId", "connectionId", "transport", "clientAddress", "clientPort",
    "addressKind", "hostName", "programName", "databaseName",
)


def _eligibility(run):
    if run.get("archived") or run.get("closeout") or "previewSnapshot" in run or run.get("readOnly"):
        return "Archived or imported read-only records cannot capture live connectivity."
    if run.get("kind") != KIND or run.get("source") != SOURCE:
        return "Live connectivity is restricted to the fixed, ownership-checked pilot."
    targets = run.get("targets")
    if (not isinstance(targets, list) or len(targets) != 1 or not isinstance(targets[0], dict)
            or targets[0].get("server") != SOURCE or targets[0].get("instance") != "MSSQLSERVER"):
        return "The recorded target must be the fixed pilot default instance."
    if run.get("recovery"):
        return "Reset runs are historical records and cannot capture current connectivity."
    return None


def _busy(db):
    from execution_audit import unsettled_jobs, upgrade_resolved
    if unsettled_jobs(db):
        return True
    for row in db.execute("""SELECT data FROM runs WHERE EXISTS
            (SELECT 1 FROM json_each(data,'$.stages') s
             WHERE json_extract(s.value,'$.status') IN ('running','uncertain'))
            OR json_extract(data,'$.recovery.status') IN ('running','uncertain')"""):
        run = json.loads(row["data"])
        if run.get("recovery", {}).get("status") in ("running", "uncertain") or any(
                stage.get("status") in ("running", "uncertain") and not (key == "upgrade" and upgrade_resolved(run))
                for key, stage in run.get("stages", {}).items()):
            return True
    return False


def _instant(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def _relation(run, captured):
    instant = _instant(captured)
    from execution_audit import effective_upgrade
    upgrade = effective_upgrade(run)
    finished, started = _instant(upgrade.get("finished")), _instant(upgrade.get("started"))
    if instant and finished and upgrade.get("status") == "passed" and instant >= finished:
        return "post_upgrade"
    if instant and started and instant < started:
        return "pre_upgrade"
    return "unknown"


def _snapshot(result):
    if result.get("host") != SOURCE:
        raise GateError("The returned connectivity evidence host does not match the fixed pilot.")
    snapshot = result.get("callerSnapshot")
    if not isinstance(snapshot, dict) or snapshot.get("schemaVersion") != 1:
        raise GateError("Invalid connectivity snapshot schema.")
    if snapshot.get("status") not in ("captured", "empty_snapshot", "permission_denied", "error", "unavailable"):
        raise GateError("Invalid connectivity collection status.")
    start, end = _instant(snapshot.get("capturedAtUtc")), _instant(snapshot.get("completedAtUtc"))
    if not start or not end or end < start:
        raise GateError("Connectivity collection timestamps are missing or invalid.")
    rows = snapshot.get("rows")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise GateError("Connectivity snapshot exceeds the 200-row limit or has invalid rows.")
    if snapshot.get("limit") != MAX_ROWS or not isinstance(snapshot.get("truncated"), bool):
        raise GateError("Connectivity snapshot bounds were not recorded.")
    if snapshot["status"] == "empty_snapshot" and rows:
        raise GateError("An empty snapshot cannot contain connection rows.")
    if snapshot["status"] not in ("captured", "empty_snapshot") and rows:
        raise GateError("An unsuccessful snapshot cannot claim observed connection rows.")
    seen = set()
    safe_rows = []
    for row in rows:
        if not isinstance(row, dict):
            raise GateError("Invalid connectivity row.")
        if (row.get("addressKind") not in ("tcp_ip", "local", "non_ip_transport", "unavailable")
                or not isinstance(row.get("sessionId"), int) or isinstance(row.get("sessionId"), bool)):
            raise GateError("Invalid connectivity session or transport classification.")
        try:
            connection_id = str(uuid.UUID(row.get("connectionId")))
        except (ValueError, AttributeError, TypeError) as error:
            raise GateError("Connectivity row requires an actual connection ID.") from error
        if connection_id in seen:
            raise GateError("Duplicate connection IDs would inflate snapshot counts.")
        seen.add(connection_id)
        safe = {}
        for field in ROW_FIELDS:
            value = row.get(field)
            if value is not None and (not isinstance(value, (str, int)) or isinstance(value, bool)):
                raise GateError("Invalid connectivity field type.")
            if isinstance(value, str) and len(value) > 512:
                raise GateError("Connectivity field exceeds its bounded length.")
            safe[field] = value
        safe["connectionId"] = connection_id
        safe_rows.append(safe)
    if snapshot["status"] == "captured" and not rows:
        raise GateError("Captured connectivity must contain actual observed rows.")
    # Keep only the collector's public fields, not arbitrary guest payload keys.
    safe = {key: snapshot[key] for key in (
        "schemaVersion", "status", "capturedAtUtc", "completedAtUtc", "limit", "truncated"
    )}
    for key in ("source", "limitations", "requiredPermission", "errorType"):
        value = snapshot.get(key)
        if value is not None:
            if not isinstance(value, str) or len(value) > 2048:
                raise GateError("Invalid connectivity metadata.")
            safe[key] = value
    if isinstance(snapshot.get("sqlErrorNumber"), int):
        safe["sqlErrorNumber"] = snapshot["sqlErrorNumber"]
    safe["rows"] = safe_rows
    return safe


class Connectivity:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS connectivity_observations
                (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, requested_at TEXT NOT NULL, data TEXT NOT NULL)""")

    def get(self, run_id):
        with self.store.connect() as db:
            run = self.store._locked_run(db, run_id)
            row = db.execute("""SELECT data FROM connectivity_observations
                WHERE run_id=? ORDER BY requested_at DESC,rowid DESC LIMIT 1""", (run_id,)).fetchone()
            latest = json.loads(row["data"]) if row else None
            if latest and latest.get("status") == "running":
                job = db.execute("SELECT status,finished FROM jobs WHERE id=? AND run_id=?",
                                 (latest.get("jobId"), run_id)).fetchone()
                if job and job["status"] == "uncertain":
                    latest.update(status="uncertain", finishedAtUtc=job["finished"],
                                  message="Controller interruption left this capture uncertain. Inspect remote execution.")
            reason = _eligibility(run)
            if not reason and _busy(db):
                reason = "Native work is running or uncertain. Inspect and settle it before capturing connections."
        return {"latest": latest, "captureAllowed": reason is None,
                "unavailableReason": reason, "notice": NOTICE}

    def capture(self, run_id):
        observation_id, job_id = uuid.uuid4().hex, uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            reason = _eligibility(run)
            if reason:
                raise GateError(reason)
            if _busy(db):
                raise GateError("Native work is running or uncertain. No connectivity guest command was submitted.")
            requested = now()
            observation = {
                "id": observation_id, "jobId": job_id, "schemaVersion": 1, "runId": run_id, "sourceHost": SOURCE,
                "instance": "MSSQLSERVER", "kind": "active_session_snapshot", "status": "running",
                "requestedAtUtc": requested, "relationToUpgrade": "unknown", "callerSnapshot": None,
            }
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       (job_id, run_id, ACTION, "running", requested))
            db.execute("INSERT INTO connectivity_observations VALUES(?,?,?,?)",
                       (observation_id, run_id, requested, json.dumps(observation)))
        failed = False
        uncertain = False
        try:
            # The normal guest executor still enforces the original Azure/guest ownership guards.
            with self.azure.execution_lock(run_id):
                result = self.azure.guest("caller-snapshot", run)
                snapshot = _snapshot(result)
                observation.update(
                    status="captured" if snapshot["status"] in ("captured", "empty_snapshot") else "unavailable",
                    callerSnapshot=snapshot, relationToUpgrade=_relation(run, snapshot["capturedAtUtc"]),
                    provenance={key: result.get(key) for key in ("host", "arcCommand", "artifact", "sha256", "collectedAt")},
                )
        except Exception as error:
            failed = True
            uncertain = isinstance(error, (UncertainExecution, requests.RequestException))
            observation.update(
                status="uncertain" if uncertain else "failed", errorType=type(error).__name__,
                message=("Connectivity execution is uncertain. Inspect the remote command before any further work."
                         if uncertain else "Connectivity capture failed. No successful current observation was recorded."),
            )
            LOG.error("Connectivity capture %s failed (%s); inspect private execution evidence.",
                      observation_id, type(error).__name__)
        observation["finishedAtUtc"] = now()
        with self.store.connect() as db:
            db.execute("UPDATE connectivity_observations SET data=? WHERE id=?",
                       (json.dumps(observation), observation_id))
            db.execute("UPDATE jobs SET status=?,finished=?,error=? WHERE id=?",
                       ("uncertain" if uncertain else "failed" if failed else "completed",
                        observation["finishedAtUtc"], observation.get("message"), job_id))
        return self.get(run_id), 502 if failed else 200


def register_connectivity(app, store, azure):
    service = Connectivity(store, azure)
    app.extensions["connectivity"] = service

    @app.get("/api/runs/<run_id>/connectivity")
    def current_connectivity(run_id):
        return jsonify(service.get(run_id))

    @app.post("/api/runs/<run_id>/connectivity/capture")
    def capture_connectivity(run_id):
        if request.get_json() != {}:
            raise GateError("Supply an empty JSON object for an explicit current connection snapshot.")
        data, status = service.capture(run_id)
        return jsonify(data), status
