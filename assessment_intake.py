"""Private assessment originals and conservative recognition of one observed SSMS export."""
import hashlib
import json
import math
import re
import uuid
from datetime import datetime

from flask import Response, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound, RequestEntityTooLarge

from factory import GateError, now
from assessment_cases import ARTIFACT, ARTIFACT_SHA256, CASE_ID, CASE_KIND, assessment_case

MAX_REPORT_BYTES = 1024 * 1024
MAX_SCOPE_BYTES = 8192
NOTICE = ("Original uploads and operator declarations are retained unchanged. Current recognition is "
          "derived from the private original using one observed SSMS SQL Server 2022 export format. "
          "Recognition and reported completion do not establish full scope, compatibility or approval. "
          "A major-release assessment does not establish coverage for a specific CU/build.")


def parse_report_json(content):
    def reject_constant(value):
        raise ValueError("Nonstandard JSON number.")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON object key.")
            result[key] = value
        return result
    return json.loads(content.decode("utf-8-sig"), parse_constant=reject_constant, object_pairs_hook=unique_object)


def report_validation(metadata, original):
    result = {"recognizer": "observed-ssms-2022-v1", "derivedAt": now(), "formatRecognized": False,
              "scopeValidated": False, "compatibilityStatus": "Not assessed",
              "status": "unrecognized", "issues": [], "report": None, "bindings": []}
    if hashlib.sha256(original).hexdigest() != metadata.get("sha256"):
        result.update(status="integrity-error", issues=["Original bytes do not match the retained SHA256; report interpretation is blocked."])
        return result
    def plain(value, limit=256):
        return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
                and not any(ord(char) < 32 for char in value))
    def version(value):
        return isinstance(value, str) and re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{1,6}\.\d{1,6}", value)
    def timestamp(value):
        if not isinstance(value, str) or not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})", value):
            raise ValueError("Report timestamps must contain an explicit offset and use the observed ISO format.")
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    try:
        report = parse_report_json(original)
        fields = {"Name", "Databases", "ServerInstances", "SourcePlatform", "Status", "StartedOn", "EndedOn",
                  "EvaluateFeatureRecommendations", "EvaluateCompatibilityIssues", "EvaluateFeatureParity",
                  "TargetPlatform", "DmaVersion"}
        if not isinstance(report, dict) or set(report) != fields:
            raise ValueError("The JSON fields do not match the narrowly observed SSMS export format.")
        if not plain(report["Name"]) or report["DmaVersion"] != {}:
            raise ValueError("The report name or DmaVersion does not match the supported observed shape.")
        if report["SourcePlatform"] != "SqlOnPrem" or report["TargetPlatform"] != "SqlServerWindows2022":
            raise ValueError("Only the observed SqlOnPrem to SqlServerWindows2022 report format is recognized.")
        for field in ("EvaluateFeatureRecommendations", "EvaluateCompatibilityIssues", "EvaluateFeatureParity"):
            if type(report[field]) is not bool:
                raise ValueError("Assessment-selection flags must be JSON booleans.")
        if timestamp(report["EndedOn"]) < timestamp(report["StartedOn"]):
            raise ValueError("The reported assessment end precedes its start.")
        statuses = {"Completed", "Partial", "Failed"}
        if not isinstance(report["Status"], str) or report["Status"] not in statuses:
            raise ValueError("The reported assessment status is not supported by this recognizer.")
        databases, instances = [], []
        seen_databases, seen_instances = set(), set()
        db_fields = {"Status", "AssessmentRecommendations", "Name", "SizeMB", "ServerVersion",
                     "ServerEdition", "CompatibilityLevel", "ServerName"}
        server_fields = {"ServerName", "Version", "Status", "AssessmentRecommendations"}
        for key, expected, target, seen in (
                ("Databases", db_fields, databases, seen_databases),
                ("ServerInstances", server_fields, instances, seen_instances)):
            if not isinstance(report[key], list) or not 1 <= len(report[key]) <= 400:
                raise ValueError("The observed format requires 1-400 database rows and 1-400 server rows.")
            for row in report[key]:
                if not isinstance(row, dict) or set(row) != expected:
                    raise ValueError("Database or server row fields do not match the observed format.")
                if (not isinstance(row["Status"], str) or row["Status"] not in statuses or not isinstance(row["AssessmentRecommendations"], list)
                        or not plain(row["ServerName"])):
                    raise ValueError("Row status, recommendation array or server name is unsupported.")
                source_version = row["ServerVersion"] if key == "Databases" else row["Version"]
                if not version(source_version):
                    raise ValueError("A reported source version is not a four-part SQL Server build.")
                identity = row["Name"] if key == "Databases" else row["ServerName"]
                if not plain(identity, 128 if key == "Databases" else 256) or identity.casefold() in seen:
                    raise ValueError("Duplicate or invalid database/server identities are not accepted.")
                seen.add(identity.casefold())
                item = {"serverName": row["ServerName"], "sourceVersion": source_version,
                        "status": row["Status"], "recommendationCount": len(row["AssessmentRecommendations"])}
                if key == "Databases":
                    size = row["SizeMB"]
                    if (type(size) not in (int, float) or not math.isfinite(size) or size < 0
                            or not plain(row["ServerEdition"]) or not plain(row["CompatibilityLevel"], 32) or row["CompatibilityLevel"] not in
                            {f"CompatLevel{level}" for level in range(80, 171, 10)}):
                        raise ValueError("Database size, edition or compatibility level is unsupported.")
                    if int(row["CompatibilityLevel"][11:]) > int(source_version.split(".")[0]) * 10:
                        raise ValueError("The reported compatibility level exceeds the reported source major version.")
                    item.update(name=row["Name"], sizeMB=size, edition=row["ServerEdition"],
                                compatibilityLevel=row["CompatibilityLevel"])
                target.append(item)
    except (UnicodeDecodeError, ValueError, RecursionError, OverflowError) as error:
        result["issues"].append(str(error) if isinstance(error, ValueError) else "The original cannot be recognized as supported UTF-8 report JSON.")
        return result
    declared = metadata.get("operatorDeclaredScope") or {}
    known = metadata.get("recordedScopeAtUpload") or {}
    source = declared.get("source") or ""
    declared_databases = declared.get("databases") or []
    reported_names = [row["name"] for row in databases]
    source_match = (all(row["serverName"].casefold() == source.casefold() for row in databases)
                    and any(str(target.get("source") or "").casefold() == source.casefold()
                            for target in known.get("targets", [])))
    build_match = bool(known.get("sourceBuild")) and all(
        row["sourceVersion"] == known["sourceBuild"] for row in databases + instances)
    target_match = (str(known.get("targetBuild") or "").split(".")[0] == "16"
                    and declared.get("targetBuild") == known.get("targetBuild"))
    database_match = bool(declared_databases) and {name.casefold() for name in declared_databases} == {
        name.casefold() for name in reported_names}
    endpoint_match = all(row["serverName"].casefold() == source.casefold() for row in instances)
    for label, matched, observed, expected in (
            ("Database host", source_match, [row["serverName"] for row in databases], source),
            ("Source build", build_match, [row["sourceVersion"] for row in databases + instances], known.get("sourceBuild")),
            ("Target major release", target_match, "SQL Server 2022 (major 16 only)", known.get("targetBuild")),
            ("Declared database coverage", database_match, reported_names, declared_databases),
            ("Server endpoint identity", endpoint_match, [row["serverName"] for row in instances], source)):
        result["bindings"].append({"field": label, "status": "matched" if matched else "not-validated",
                                   "reported": observed, "bound": expected})
    result["bindings"].append({"field": "SQL instance", "status": "operator-declared-only",
                               "reported": None, "bound": declared.get("instance")})
    if declared.get("resourceId"):
        result["bindings"].append({"field": "Azure Engine resource ID", "status": "operator-declared-only",
                                   "reported": None, "bound": declared["resourceId"]})
        result["issues"].append("Selecting an Azure Engine ID binds the upload to a planning target; "
                                "the report contains no verified Azure identity and does not prove that instance was assessed.")
    result["issues"].append("No explicit SQL instance identity is present in this observed report format; the instance remains operator-declared.")
    if not source_match:
        result["issues"].append("Reported database host names do not establish the bound source host.")
    if not build_match:
        result["issues"].append("Reported source builds do not match an independently recorded source build.")
    if not target_match:
        result["issues"].append("The report major target does not match the recorded target; no CU/build coverage is established.")
    if not database_match:
        result["issues"].append("No database coverage was declared ([]); parsed rows do not expand it."
                                if not declared_databases else "Reported database names differ from the operator-declared database scope.")
    if not endpoint_match:
        result["issues"].append("The server endpoint or IP alias is not independently mapped to the bound host/instance.")
    total = sum(row["recommendationCount"] for row in databases + instances)
    complete = report["Status"] == "Completed" and all(row["status"] == "Completed" for row in databases + instances)
    compatible_mode = (report["EvaluateCompatibilityIssues"] and not report["EvaluateFeatureRecommendations"]
                       and not report["EvaluateFeatureParity"])
    if not complete:
        result["issues"].append("Reported assessment/row completion is partial or failed; no zero-finding interpretation is made.")
    if not compatible_mode:
        result["issues"].append("The selected assessment modes differ from the observed compatibility-only export.")
    if total:
        result["issues"].append("Recommendation items are present, but their item schema has not been inspected; only their counts are shown.")
    declared_names = {name.casefold() for name in declared_databases}
    reported_name_set = {name.casefold() for name in reported_names}
    coverage = {
        "operatorDeclaredDatabases": declared_databases,
        "completedDatabases": [row["name"] for row in databases if row["status"] == "Completed"],
        "partialDatabases": [row["name"] for row in databases if row["status"] == "Partial"],
        "failedDatabases": [row["name"] for row in databases if row["status"] == "Failed"],
        "declaredNotReported": [name for name in declared_databases if name.casefold() not in reported_name_set],
        "reportedNotDeclared": [name for name in reported_names if name.casefold() not in declared_names],
        "skippedDatabases": None,
        "workloadCoverage": "unknown",
        "recommendationDetails": "not-inspected" if total else "no-items-reported",
    }
    if coverage["declaredNotReported"]:
        result["issues"].append("Some operator-declared databases have no reported result. Missing rows do not prove those databases were skipped.")
    result["issues"].append("Skipped databases and schema-only versus supplied-workload coverage are not established by this observed export format.")
    result.update(formatRecognized=True, status="recognized-unvalidated-scope",
                  report={"name": report["Name"], "status": report["Status"], "sourcePlatform": report["SourcePlatform"],
                          "targetPlatform": report["TargetPlatform"], "targetMajor": 16,
                          "startedOn": report["StartedOn"], "endedOn": report["EndedOn"],
                          "evaluateCompatibilityIssues": report["EvaluateCompatibilityIssues"],
                          "evaluateFeatureRecommendations": report["EvaluateFeatureRecommendations"],
                          "evaluateFeatureParity": report["EvaluateFeatureParity"], "dmaVersion": {},
                          "databases": databases, "serverInstances": instances, "reportedRecommendationCount": total,
                          "coverage": coverage,
                          "provenance": {"originalSha256": metadata["sha256"], "toolVersion": None,
                                         "toolVersionReason": "DmaVersion is empty; neither SSMS nor assessment-engine version is established."},
                          "reportedComplete": complete, "emptyCompatibilityResult": complete and compatible_mode and total == 0,
                          "currencyNotice": "Captured-state report only. Later feature/configuration changes, SQL Server 2025, application/performance acceptance and restore testing are not established."})
    return result


def known_scope(run):
    observed = run.get("stages", {}).get("assess", {}).get("details", {}).get("observed", {})
    baseline = run.get("baseline") or {}
    targets = run.get("targets") or []
    if not targets and isinstance(run.get("source"), str):
        targets = [{"server": run["source"], "instance": run.get("instanceName")}]
    return {"targets": [{"source": target.get("server"), "instance": target.get("instance"),
                         **({"resourceId": target["resourceId"]} if target.get("resourceId") else {})}
                        for target in targets],
            "sourceBuild": baseline.get("version") or observed.get("version"),
            "databaseNames": [database["name"] for database in baseline.get("databases", [])
                              if isinstance(database, dict) and isinstance(database.get("name"), str)],
            "targetBuild": run.get("targetBuild")}


def curated_case_intake(run):
    marker = run.get("previewSnapshot")
    evidence = run.get("assessmentCase")
    recognized = (run.get("id") == CASE_ID and run.get("kind") == CASE_KIND
            and isinstance(marker, dict) and marker.get("source") == ARTIFACT.name
            and isinstance(evidence, dict) and evidence.get("artifactSha256") == ARTIFACT_SHA256)
    if not recognized:
        return False
    original = assessment_case()
    return (all(run.get(field) == original.get(field)
                for field in ("source", "instanceName", "targets", "targetBuild", "stages"))
            and known_scope(run) == known_scope(original))


def unavailable_reason(run, scope):
    if run.get("archived"):
        return "Archived runs cannot accept uploads."
    if ("previewSnapshot" in run or run.get("kind") == CASE_KIND) and not curated_case_intake(run):
        return "Only the digest-pinned synthetic example can append external evidence to an imported read-only record."
    if not scope["targets"] or not scope["targetBuild"]:
        return "A recorded source and target build are required."
    return None


class AssessmentIntake:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS upgrade_assessment_uploads
                       (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, created TEXT NOT NULL,
                        metadata TEXT NOT NULL, original BLOB NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_upgrade_assessment_run
                       BEFORE DELETE ON runs WHEN EXISTS
                       (SELECT 1 FROM upgrade_assessment_uploads WHERE run_id=OLD.id)
                       BEGIN SELECT RAISE(ABORT, 'Run retains uploaded assessment evidence'); END""")

    def read(self, run_id):
        run = self.store.get(run_id)
        scope = known_scope(run)
        reason = unavailable_reason(run, scope)
        with self.store.connect() as db:
            uploads = []
            for row in db.execute("SELECT metadata,original FROM upgrade_assessment_uploads WHERE run_id=? ORDER BY created DESC",
                                  (run_id,)):
                metadata = json.loads(row["metadata"])
                uploads.append({**metadata, "validation": report_validation(metadata, bytes(row["original"]))})
        return {"uploads": uploads, "knownScope": scope, "uploadAllowed": reason is None,
                "unavailableReason": reason, "compatibilityStatus": "Not assessed",
                "notice": NOTICE, "maxReportBytes": MAX_REPORT_BYTES}

    def upload(self, run_id, filename, content, scope):
        state = self.read(run_id)
        if not state["uploadAllowed"]:
            raise GateError(state["unavailableReason"])
        if (not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,119}\.json", filename, re.I)
                or ".." in filename):
            raise GateError("Use a plain JSON filename of at most 125 ASCII characters, without paths or '..'.")
        if not content:
            raise BadRequest("The report is empty.")
        if len(content) > MAX_REPORT_BYTES:
            raise RequestEntityTooLarge("Assessment JSON must be at most 1 MiB.")
        try:
            parsed = parse_report_json(content)
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise BadRequest("Upload a well-formed UTF-8 JSON object or array; no schema recognition is implied.") from error
        if not isinstance(parsed, (dict, list)):
            raise BadRequest("Assessment JSON must contain an object or array.")
        required = {"source", "instance", "targetBuild", "databases"}
        if not isinstance(scope, dict) or not required.issubset(scope) or set(scope) - required - {"sourceBuild", "resourceId"}:
            raise GateError("Declare source, instance, targetBuild and databases; sourceBuild is optional.")
        for field in ("source", "instance", "targetBuild", "sourceBuild", "resourceId"):
            if field in ("sourceBuild", "resourceId") and field not in scope:
                continue
            value = scope[field]
            if (not isinstance(value, str) or not 1 <= len(value) <= (2048 if field == "resourceId" else 256) or value != value.strip()
                    or any(ord(char) < 32 for char in value)):
                raise GateError("Declared scope values must be nonempty plain strings of at most 256 characters.")
        databases = scope["databases"]
        if (not isinstance(databases, list) or len(databases) > 400
                or any(not isinstance(name, str) or not name.strip() or len(name) > 128
                       or any(ord(char) < 32 for char in name) for name in databases)
                or len({name.casefold() for name in databases}) != len(databases)):
            raise GateError("Declare at most 400 distinct database names; [] declares no database coverage.")
        known = state["knownScope"]
        if not any(scope["source"].casefold() == str(target["source"] or "").casefold()
                   and (not target["instance"] or scope["instance"].casefold() == str(target["instance"]).casefold())
                   and (not target.get("resourceId") or
                        str(scope.get("resourceId") or "").casefold() == target["resourceId"].casefold())
                   for target in known["targets"]):
            raise GateError("Operator-declared source/instance does not match the recorded run target.")
        if scope["targetBuild"] != known["targetBuild"]:
            raise GateError("Operator-declared target build does not match the immutable recorded target.")
        if scope.get("sourceBuild") and known["sourceBuild"] and scope["sourceBuild"] != known["sourceBuild"]:
            raise GateError("Operator-declared source build does not match recorded source evidence.")
        if known["databaseNames"] and not {name.casefold() for name in databases}.issubset(
                {name.casefold() for name in known["databaseNames"]}):
            raise GateError("Operator-declared database scope includes a name absent from the recorded baseline.")
        dto = {"id": uuid.uuid4().hex, "runId": run_id, "createdAt": now(), "filename": filename,
               "sha256": hashlib.sha256(content).hexdigest(), "sizeBytes": len(content),
               "status": "uploaded-awaiting-format-and-scope-validation",
               "compatibilityStatus": "Not assessed", "operatorDeclaredScope": scope,
               "recordedScopeAtUpload": known, "formatRecognized": False, "scopeValidated": False,
               "notice": NOTICE}
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
            current = json.loads(row["data"]) if row else None
            if (current is None or unavailable_reason(current, known_scope(current))
                    or known_scope(current) != known):
                raise GateError("The bound run changed or is no longer eligible; no upload was retained.")
            result = db.execute("""INSERT INTO upgrade_assessment_uploads
                                SELECT ?,?,?,?,? WHERE EXISTS
                                (SELECT 1 FROM runs WHERE id=?
                                 AND COALESCE(json_extract(data,'$.archived'),0)=0
                                 AND ((json_type(data,'$.previewSnapshot') IS NULL
                                       AND COALESCE(json_extract(data,'$.kind'),'')<>?)
                                      OR (id=? AND json_extract(data,'$.kind')=?
                                          AND json_type(data,'$.previewSnapshot')='object'
                                          AND json_extract(data,'$.previewSnapshot.source')=?
                                          AND json_extract(data,'$.assessmentCase.artifactSha256')=?)))""",
                                (dto["id"], run_id, dto["createdAt"], json.dumps(dto), content, run_id,
                                 CASE_KIND, CASE_ID, CASE_KIND, ARTIFACT.name, ARTIFACT_SHA256))
            if result.rowcount != 1:
                raise GateError("The bound run changed or is no longer eligible; no upload was retained.")
        return {**dto, "validation": report_validation(dto, content)}

    def original(self, run_id, upload_id):
        self.store.get(run_id)
        if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise NotFound("Unknown assessment upload.")
        with self.store.connect() as db:
            row = db.execute("SELECT metadata, original FROM upgrade_assessment_uploads WHERE run_id=? AND id=?",
                             (run_id, upload_id)).fetchone()
        if row is None:
            raise NotFound("Unknown assessment upload.")
        content = bytes(row["original"])
        if hashlib.sha256(content).hexdigest() != json.loads(row["metadata"])["sha256"]:
            raise GateError("Stored assessment digest mismatch; original download blocked.")
        return content


def register_upgrade_assessment(app, store):
    service = AssessmentIntake(store)
    app.extensions["upgrade_assessment"] = service

    @app.get("/api/runs/<run_id>/upgrade-assessment")
    def upgrade_assessment(run_id):
        return jsonify(service.read(run_id))

    @app.post("/api/runs/<run_id>/upgrade-assessment")
    def upload_upgrade_assessment(run_id):
        request.max_content_length = MAX_REPORT_BYTES + 32 * 1024
        if (set(request.files) != {"report"} or len(request.files.getlist("report")) != 1
                or set(request.form) != {"scope"} or len(request.form.getlist("scope")) != 1):
            raise BadRequest("Supply one report file and one operator-declared scope JSON field.")
        raw_scope = request.form["scope"]
        if len(raw_scope.encode("utf-8")) > MAX_SCOPE_BYTES:
            raise RequestEntityTooLarge("Declared scope is too large.")
        try:
            scope = json.loads(raw_scope)
        except (ValueError, RecursionError) as error:
            raise BadRequest("Scope must be a JSON object.") from error
        report = request.files["report"]
        return jsonify(service.upload(run_id, report.filename,
                                      report.stream.read(MAX_REPORT_BYTES + 1), scope)), 201

    @app.get("/api/runs/<run_id>/upgrade-assessment/<upload_id>/download")
    def download_upgrade_assessment(run_id, upload_id):
        return Response(service.original(run_id, upload_id), content_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="assessment-{upload_id}.json"'})
