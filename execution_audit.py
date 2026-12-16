"""Durable, append-only execution observations; never a source of retry authority."""
import json
import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

from factory import GateError, now
from upgrade_profiles import target_profile

_observer = ContextVar("factory_execution_observer", default=None)
PHASES = {"dispatching", "accepted", "terminal", "evidence-verified", "cleanup-pending", "command-removed",
          "stage-finished", "stage-interrupted", "reboot-requesting", "reboot-waiting", "reboot-verified",
          "compute-dispatching", "compute-accepted", "compute-finished"}
NOTICE = ("Controller observations, not independent workload acceptance. Verified guest artifacts are retained "
          "before command cleanup. Original job and stage outcomes are never rewritten by continuation.")


def report(phase, operation=None, **data):
    observer = _observer.get()
    if observer:
        observer[0](phase, operation, data)


def retain_control(blob_name, lease_id):
    observer = _observer.get()
    if observer:
        return observer[1](blob_name, lease_id)


@contextmanager
def observing(events, control):
    token = _observer.set((events, control))
    try:
        yield
    finally:
        _observer.reset(token)


def upgrade_resolved(run):
    continuation = run.get("upgradeContinuation", {})
    return (continuation.get("status") == "verified" and
            continuation.get("targetBuild") == run.get("targetBuild") and
            run.get("stages", {}).get("upgrade", {}).get("status") == "uncertain")


def effective_upgrade(run):
    """Derived comparison boundary only; the original stage is never modified."""
    original = run.get("stages", {}).get("upgrade", {})
    if not upgrade_resolved(run):
        return original
    continuation = run["upgradeContinuation"]
    return {**original, "status": "passed", "finished": continuation["finishedAt"],
            "details": {**original.get("details", {}), "observed": continuation["verification"]["observed"]},
            "continuationId": continuation["id"]}


def unsettled_jobs(db):
    rows = db.execute("""SELECT j.*,r.data AS run_data FROM jobs j LEFT JOIN runs r ON r.id=j.run_id
                         WHERE j.status IN ('running','uncertain')""").fetchall()
    result = []
    for row in rows:
        run = json.loads(row["run_data"]) if row["run_data"] else {}
        if not (row["status"] == "uncertain" and upgrade_resolved(run) and
                run["upgradeContinuation"].get("originalJobId") == row["id"]):
            result.append(row)
    return result


def attribution(body, extra):
    required = {"approved", "actor", "changeReference", "reason", *extra}
    if not isinstance(body, dict) or set(body) != required or body.get("approved") is not True:
        raise GateError("Explicit approval, actor, changeReference, reason and the requested evidence fields are required.")
    for key in required - {"approved"}:
        value = body[key]
        if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 2000 or
                any(not character.isprintable() for character in value)):
            raise GateError(f"{key} must contain 1-2000 printable, single-line characters.")
        if re.search(r"(?i)(?:password|pwd|token|secret|sig|authorization)\s*[:=]|-----BEGIN", value):
            raise GateError("Use secret-safe references, not credentials, signed URLs or key material.")
    return {key: value.strip() if isinstance(value, str) else value for key, value in body.items()}


class ExecutionAudit:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS execution_events
                (sequence INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, job_id TEXT NOT NULL,
                 stage TEXT NOT NULL, recorded_at TEXT NOT NULL, phase TEXT NOT NULL, operation TEXT, data TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS execution_events_run ON execution_events(run_id,sequence)")
            # Lease IDs are private control capabilities, deliberately excluded from every view/export.
            db.execute("""CREATE TABLE IF NOT EXISTS execution_controls
                (job_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, blob_name TEXT NOT NULL, lease_id TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS execution_interventions
                (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, job_id TEXT NOT NULL, data TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_execution_audit_run BEFORE DELETE ON runs
                WHEN EXISTS (SELECT 1 FROM execution_events WHERE run_id=OLD.id)
                  OR EXISTS (SELECT 1 FROM execution_interventions WHERE run_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Run retains execution audit'); END""")

    @contextmanager
    def observe(self, run_id, job_id, stage):
        def event(phase, operation, data):
            if phase not in PHASES:
                raise GateError("Unknown durable execution phase.")
            with self.store.connect() as db:
                db.execute("""INSERT INTO execution_events
                    (run_id,job_id,stage,recorded_at,phase,operation,data) VALUES(?,?,?,?,?,?,?)""",
                    (run_id, job_id, stage, now(), phase, operation, json.dumps(data)))

        def control(blob_name, lease_id):
            with self.store.connect() as db:
                db.execute("INSERT INTO execution_controls VALUES(?,?,?,?)",
                           (job_id, run_id, blob_name, lease_id))
            return job_id

        with observing(event, control):
            yield

    def events(self, run_id, full=False):
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM execution_events WHERE run_id=? ORDER BY sequence", (run_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            data = json.loads(item.pop("data"))
            if not full:
                data.pop("evidence", None)
            result.append({**item, **data})
        return result

    def interventions(self, run_id):
        with self.store.connect() as db:
            return [json.loads(row["data"]) for row in db.execute(
                "SELECT data FROM execution_interventions WHERE run_id=? ORDER BY rowid", (run_id,))]

    def continuation_source(self, run):
        if run.get("kind") == "instance-upgrade-v1":
            raise GateError("Legacy pilot continuation is disabled; create a fresh inventory-selected run.")
        if (run.get("kind") != "target-instance-upgrade-v1" or
                run.get("archived") or run.get("recovery") or run.get("closeout") or
                run.get("previewSnapshot") or upgrade_resolved(run)):
            raise GateError("Historical, closed, imported or already continued runs cannot continue.")
        if run.get("stages", {}).get("upgrade", {}).get("status") != "uncertain":
            raise GateError("Continuation requires an uncertain Upgrade, not a retry of Setup.")
        jobs = [job for job in self.store.jobs(run["id"]) if job["action"] == "upgrade" and job["status"] == "uncertain"]
        if len(jobs) != 1:
            raise GateError("One exact original uncertain Upgrade job must be identifiable.")
        original = jobs[0]
        events = [event for event in self.events(run["id"], full=True) if event["job_id"] == original["id"]]
        installers = {}
        for operation, exit_key in (("upgrade", "setupExit"), ("service", "patchExit")):
            if operation == "service" and not target_profile(run["targetBuild"])["requiresPatch"]:
                continue
            proofs = [event for event in events if event["operation"] == operation and event["phase"] == "evidence-verified"]
            if len(proofs) != 1:
                raise GateError("Successful, digest-verified evidence for every selected installer is required; no installer will be replayed.")
            proof = proofs[0]
            result = proof["evidence"]
            if (type(result.get(exit_key)) is not int or result[exit_key] not in (0, 3010) or
                    type(result.get("restartRequired")) is not bool or
                    (result[exit_key] == 3010 and result["restartRequired"] is not True)):
                raise GateError("A required installer has no successful native result and explicit restart decision.")
            installers[operation] = proof
        with self.store.connect() as db:
            control = db.execute("SELECT * FROM execution_controls WHERE job_id=? AND run_id=?",
                                 (original["id"], run["id"])).fetchone()
        if not control:
            raise GateError("The original retained lease identity was not journaled. Manual investigation is required.")
        return original, installers, dict(control)

    def view(self, run):
        events = self.events(run["id"])
        try:
            self.continuation_source(run)
            allowed, reason = True, None
        except GateError as error:
            allowed, reason = False, str(error)
        return {"notice": NOTICE, "events": events[-200:], "totalEvents": len(events),
                "truncated": len(events) > 200, "continuationAllowed": allowed, "continuationReason": reason,
                "interventions": self.interventions(run["id"])}

    def claim_continuation(self, run_id, body):
        declared = attribution(body, set())
        run = self.store.get(run_id)
        original, _, _ = self.continuation_source(run)
        job_id = uuid.uuid4().hex
        record = {"id": uuid.uuid4().hex, "runId": run_id, "jobId": job_id, "originalJobId": original["id"],
                  "targetBuild": run["targetBuild"], "status": "running", "requestedAt": now(),
                  "attribution": {**declared, "identityAssurance": "Operator-declared under shared operator authentication"},
                  "scope": "Verify completed installers and current state only; no Setup, CU, restart or service-start replay"}
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.store._locked_run(db, run_id)
            if current != run:
                raise GateError("The run changed before continuation was claimed.")
            active = db.execute("SELECT id FROM jobs WHERE status IN ('running','uncertain')").fetchall()
            if {row["id"] for row in active} != {original["id"]}:
                raise GateError("Continuation requires the exact original uncertain job and no other running or uncertain work.")
            if db.execute("SELECT 1 FROM execution_interventions WHERE run_id=?", (run_id,)).fetchone():
                raise GateError("A continuation attempt is already retained. Inspect it; do not retry automatically.")
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       (job_id, run_id, "verify-upgrade", "running", now()))
            db.execute("INSERT INTO execution_interventions VALUES(?,?,?,?)",
                       (record["id"], run_id, job_id, json.dumps(record)))
        return record

    def finish_continuation(self, record, result=None, error=None):
        record = {**record, "status": "uncertain" if error else "verified", "finishedAt": now()}
        record.update({"error": error} if error else {"verification": result})
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE execution_interventions SET data=? WHERE id=?", (json.dumps(record), record["id"]))
            db.execute("UPDATE jobs SET status=?,finished=?,error=? WHERE id=?",
                       ("uncertain" if error else "completed", now(), error, record["jobId"]))
            if not error:
                run = self.store._locked_run(db, record["runId"])
                run["upgradeContinuation"] = record
                db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(run), record["runId"]))

    def closeout(self, run_id, body):
        fields = {"restorationMethod", "restorationEvidence", "restorationSha256", "assetsEvidence", "assetsSha256"}
        declared = attribution(body, fields)
        for key in ("restorationSha256", "assetsSha256"):
            if not re.fullmatch(r"[a-fA-F0-9]{64}", declared[key]):
                raise GateError("Closeout evidence requires SHA256 fingerprints of both retained evidence artifacts.")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            if (run.get("kind") not in ("instance-upgrade-v1", "target-instance-upgrade-v1") or
                    "previewSnapshot" in run or run.get("closeout") or not run.get("stages", {}).get("prepare")):
                raise GateError("Closeout requires a native prepared run without a previous immutable closeout.")
            if (any(job["status"] == "running" or job["run_id"] == run_id for job in unsettled_jobs(db)) or any(
                    stage.get("status") in ("running", "uncertain") and not (key == "upgrade" and upgrade_resolved(run))
                    for key, stage in run.get("stages", {}).items())):
                raise GateError("Running or uncertain execution must be investigated before closeout.")
            run["closeout"] = {**declared, "recordedAt": now(), "status": "closed",
                              "identityAssurance": "Operator-declared under shared operator authentication",
                              "verification": "Evidence references and digests recorded; not independently verified by the app",
                              "scope": "Source restoration and recovery-asset retirement attestation; not production backup-restore acceptance"}
            db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(run), run_id))
        return run["closeout"]
