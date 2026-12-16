"""Separate approved pinned-module installation and supplemental SQL identity observation."""
import json
import re
import threading

import requests
from flask import jsonify, request

from configuration import flag
from execution_audit import unsettled_jobs
from factory import GateError, now
from targets import TARGET_KIND, assignment

NOTICE = ("Optional read-only dbatools identity observation, not an Assess pass or upgrade support. "
          "Requires separately approved installation of dbatools 2.5.5 and dbatools.library 2025.8.5. "
          "Runs once per run as Windows PowerShell 5.1 x64 LocalSystem using integrated authentication "
          "and local named pipes with connection-only encryption and certificate trust. "
          "No installation, servicing lookup, SQL changes or automatic retry.")
INSTALL_NOTICE = ("Separately approved, fixed dbatools 2.5.5 / dbatools.library 2025.8.5 installation. "
                  "No SQL execution. Installation is not SQL permissions or readiness validation. "
                  "Saved results only on GET; no automatic retry.")
PINS = (("dbatools.library", "2025.8.5", "02579a96ee3d2fd4c37b134ecad2ef270d05d04f83aa01149790c7fd7f12bb01"),
        ("dbatools", "2.5.5", "a897bbdf146f1190b4239b28647aa96539569f71fc41eb4bb5ff99b9be678b1b"))
SIGNER = "33C788A6A72BEEF315CF9C10FF093048A9608B72"


def validate_result(result, run):
    target = assignment(run)
    if (not isinstance(result, dict) or result.get("runId") != run["id"] or result.get("target") != target
            or result.get("operation") != "dbatools-assessment"
            or len(json.dumps(result).encode()) > 65536
            or not re.fullmatch(r"[a-f0-9]{64}", str(result.get("sha256", "")))
            or not re.fullmatch(re.escape(run["id"]) + r"/factory-engine-[a-f0-9]{20}\.json",
                                str(result.get("artifact", "")))):
        raise GateError("Missing or incorrectly scoped dbatools evidence.")
    if result.get("status") not in ("observed", "import_failed", "sql_failed", "identity_failed", "runtime_failed"):
        raise GateError("Unknown dbatools observation outcome.")
    if result["status"] == "observed":
        sql = result.get("sql", {})
        runtime = result.get("runtime", {})
        modules = result.get("modules", [])
        if (sql.get("machineName", "").casefold() != target["server"].casefold()
                or sql.get("serverName", "").casefold() != target["server"].casefold()
                or sql.get("instanceName") is not None
                or not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", str(sql.get("version", "")))
                or not sql.get("edition") or runtime.get("sid") != "S-1-5-18"
                or runtime.get("psVersion") != "5.1" or runtime.get("is64Bit") is not True
                or [(m.get("name"), m.get("version")) for m in modules] !=
                   [("dbatools.library", "2025.8.5"), ("dbatools", "2.5.5")]
                or any(m.get("signatureStatus") != "Valid" or not m.get("sourceSha256") for m in modules)):
            raise GateError("Observed SQL identity, runtime or pinned modules do not match the selected target.")
        for module in modules:
            root = rf"C:\Program Files\WindowsPowerShell\Modules\{module['name']}\{module['version']}"
            if (module.get("manifest", "").casefold() != (root + "\\" + module["name"] + ".psd1").casefold()
                    or module.get("loadedPath", "").casefold() != (root + "\\" + module["name"] + ".psm1").casefold()
                    or module.get("loadedVersion") != module["version"]
                    or module.get("signerThumbprint", "").upper() != SIGNER
                    or module.get("signedFileCount") != 2
                    or not re.fullmatch(r"[a-f0-9]{64}", module["sourceSha256"])):
                raise GateError("Imported dbatools source paths, versions or signer differ from the exact pins.")
    return result


def validate_installation(result, run):
    installation = result.get("installation", {}) if isinstance(result, dict) else {}
    if (not isinstance(result, dict) or result.get("runId") != run["id"] or result.get("target") != assignment(run)
            or len(json.dumps(result).encode()) > 65536
            or not re.fullmatch(r"[a-f0-9]{64}", str(result.get("sha256", "")))
            or not re.fullmatch(re.escape(run["id"]) + r"/factory-engine-[a-f0-9]{20}\.json",
                                str(result.get("artifact", "")))
            or installation.get("schemaVersion") != 1
            or installation.get("status") not in ("installed", "already-present", "failed")
            or installation.get("SQLExecuted") is not False):
        raise GateError("Missing or incorrectly scoped fixed dbatools installation evidence.")
    if installation["status"] != "failed":
        imported = installation.get("importCheck", {})
        if (imported.get("status") != "passed" or imported.get("dbatoolsVersion") != "2.5.5"
                or imported.get("libraryVersion") != "2025.8.5" or imported.get("SQLExecuted") is not False):
            raise GateError("Pinned dbatools installation import was not established.")
        context = installation.get("context", {})
        if (context.get("account") != "LocalSystem" or context.get("architecture") != "x64"
                or context.get("edition") != "Desktop" or not str(context.get("runtimeVersion", "")).startswith("5.1.")):
            raise GateError("Installation runtime must be Windows PowerShell 5.1 x64 LocalSystem.")
        modules = installation.get("modules")
        if not isinstance(modules, list) or len(modules) != 2:
            raise GateError("Both exact installed module fingerprints are required.")
        for name, version, package_hash in PINS:
            matches = [module for module in modules if module.get("name") == name]
            expected_path = rf"C:\Program Files\WindowsPowerShell\Modules\{name}\{version}\{name}.psd1"
            if (len(matches) != 1 or matches[0].get("version") != version
                    or matches[0].get("path", "").casefold() != expected_path.casefold()
                    or not re.fullmatch(r"[a-fA-F0-9]{64}", str(matches[0].get("sha256", "")))
                    or matches[0].get("packageSha256", "").lower() != package_hash
                    or matches[0].get("signature", {}).get("status") != "Valid"
                    or matches[0].get("signature", {}).get("thumbprint", "").upper() != SIGNER):
                raise GateError("Installation source, path, version or signer differs from the fixed pins.")
    return result


class DbatoolsAssessment:
    def __init__(self, factory):
        self.factory, self.store = factory, factory.store
        self.lock = threading.Lock()
        with self.store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS dbatools_observations
                (job_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, action TEXT NOT NULL, recorded_at TEXT NOT NULL, data TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_dbatools_observation BEFORE DELETE ON runs
                WHEN EXISTS (SELECT 1 FROM dbatools_observations WHERE run_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Run retains dbatools evidence'); END""")
            for operation in ("UPDATE", "DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS dbatools_no_{operation.lower()}
                    BEFORE {operation} ON dbatools_observations
                    BEGIN SELECT RAISE(ABORT,'dbatools evidence is append-only'); END""")

    def reason(self, run, db, action="dbatools-assessment"):
        if not flag("FACTORY_EXECUTION_ENABLED"):
            return "Guest execution is disabled in this controller."
        if run.get("kind") != TARGET_KIND:
            return "Create a fresh inventory-selected run; legacy and assessment-only records cannot execute."
        assignment(run)
        if any(run.get(key) for key in ("archived", "closeout", "recovery", "readOnly")) or "previewSnapshot" in run:
            return "Archived, closed, imported and historical runs retain saved evidence only."
        if any(record.get("status") in ("running", "uncertain") for record in run.get("stages", {}).values()):
            return "Original running or uncertain stage outcomes must not be bypassed."
        if db.execute("SELECT 1 FROM jobs WHERE run_id=? AND action=?", (run["id"], action)).fetchone():
            return "This one-shot operation was already requested. Inspect saved evidence; no retry on this run."
        if any(self.store._job_blocks(run, row["status"], json.loads(row["run_data"]) if row["run_data"] else None)
               for row in unsettled_jobs(db)):
            return "Another job is running or unresolved work blocks this host."
        return None

    def get(self, run_id, action="dbatools-assessment"):
        run = self.store.get(run_id)
        with self.store.connect() as db:
            reason = self.reason(run, db, action)
            records = [json.loads(row["data"]) for row in db.execute(
                "SELECT data FROM dbatools_observations WHERE run_id=? AND action=? ORDER BY rowid", (run_id, action))]
            jobs = [dict(row) for row in db.execute(
                "SELECT id,status,error,started,finished FROM jobs WHERE run_id=? AND action=?",
                (run_id, action))]
        return {"notice": INSTALL_NOTICE if action == "dbatools-install" else NOTICE,
                "captureAllowed": reason is None, "unavailableReason": reason,
                "status": records[-1]["status"] if records else jobs[-1]["status"] if jobs else "not_collected",
                "observations": records, "jobs": jobs}

    def capture(self, run_id, action="dbatools-assessment"):
        with self.lock:
            run = self.store.get(run_id)
            with self.store.connect() as db:
                reason = self.reason(run, db, action)
            if reason:
                raise GateError(reason)
            job = self.store.claim(run_id, action)
            try:
                self.factory.pool.submit(self._work, run, action, job)
            except Exception:
                self.store.finish(job, "Controller could not start the one-shot operation; no guest dispatch occurred.")
                raise
        return {**self.get(run_id, action), "jobId": job}, 202

    def _work(self, run, action, job):
        from diagnostics import redact_text
        from engine_factory import UncertainExecution
        run_id = run["id"]
        record = {"jobId": job, "startedAt": now(), "operatorApproved": True}
        error_message, uncertain, preflight_complete = None, False, False
        try:
            with self.factory.execution_audit.observe(run_id, job, action):
                self.factory.azure.execution_target(run)
                preflight_complete = True
                with self.factory.azure.execution_lock(run_id, assignment(run)):
                    result = self.factory.azure.guest(action, run)
                    if action == "dbatools-install":
                        validated = validate_installation(result, run)["installation"]
                        status, success = validated["status"], validated["status"] in ("installed", "already-present")
                    else:
                        status = validate_result(result, run)["status"]
                        success = status == "observed"
                    record.update(status=status, evidence=result)
                    if not success:
                        error_message = "dbatools operation did not succeed: " + status
        except Exception as error:
            uncertain = isinstance(error, UncertainExecution) or (
                preflight_complete and isinstance(error, requests.RequestException))
            error_message = redact_text(str(error))[:1600]
            record.update(status="uncertain" if uncertain else "failed", error=error_message)
        record["finishedAt"] = now()
        with self.store.connect() as db:
            db.execute("INSERT INTO dbatools_observations VALUES(?,?,?,?,?)",
                       (job, run_id, action, now(), json.dumps(record)))
        self.store.finish(job, error_message, uncertain=uncertain)


def register_dbatools(app, factory):
    service = DbatoolsAssessment(factory)
    app.extensions["dbatools_assessment"] = service

    @app.get("/api/runs/<run_id>/dbatools-assessment")
    def get_dbatools(run_id):
        return jsonify(service.get(run_id))

    @app.post("/api/runs/<run_id>/dbatools-assessment")
    def capture_dbatools(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"approved"} or body["approved"] is not True:
            raise GateError("Supply only approved=true for the fixed, read-only dbatools identity query.")
        data, status = service.capture(run_id)
        return jsonify(data), status

    @app.get("/api/runs/<run_id>/dbatools/install")
    def get_dbatools_installation(run_id):
        return jsonify(service.get(run_id, "dbatools-install"))

    @app.post("/api/runs/<run_id>/dbatools/install")
    def install_dbatools(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"approved"} or body["approved"] is not True:
            raise GateError("Supply only approved=true for the separately approved fixed dbatools installation.")
        data, status = service.capture(run_id, "dbatools-install")
        return jsonify(data), status
