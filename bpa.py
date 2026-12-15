"""Retrieve existing BPA evidence from the configured Azure Log Analytics workspace."""
import hashlib
import json
import re
import uuid
from datetime import datetime

import requests
from azure.core.exceptions import ClientAuthenticationError
from flask import jsonify, request

from factory import GateError, now

API_VERSION = "2026-01-01"
ARM = "https://management.azure.com"
ACTION = "Microsoft.OperationalInsights/workspaces/query/read"
MAX_ROWS = 1000
MAX_BYTES = 2 * 1024 * 1024
NOTICE = ("Existing Azure Arc SQL best practices reports are supplemental Assess evidence, not a complete "
          "target-version upgrade assessment or execution approval. Retrieval never runs or enables BPA. "
          "No report is not a passing assessment. Reports may lag ingestion by up to two hours.")
RESOURCE = re.compile(
    r"^/subscriptions/[0-9a-f-]{36}/resourceGroups/[^/?#%\\]+/providers/"
    r"Microsoft\.AzureArcData/sqlServerInstances/[^/?#%\\]+$", re.I)


def _eligibility(run):
    if run.get("kind") == "read-only-assessment-case":
        return "Read-only assessment cases cannot collect live BPA evidence."
    if run.get("archived") or run.get("closeout") or "previewSnapshot" in run:
        return "Archived runs and imported preview snapshots cannot import BPA evidence."
    assess = run.get("stages", {}).get("assess", {})
    if assess.get("status") not in ("passed", "blocked") or not assess.get("checks") or not (
            assess.get("details", {}).get("observed")):
        return "An actually recorded Assess with observed checks is required."
    if not run.get("targets"):
        return "An actual recorded run target is required."
    return None


def _targets(run, instances):
    targets = []
    for item in instances:
        if not isinstance(item, dict):
            continue
        if any(str(item.get("host", "")).casefold() == str(target.get("server", "")).casefold()
               and str(item.get("instanceName", "")).casefold() == str(target.get("instance", "")).casefold()
               and (not target.get("resourceId") or
                    str(item.get("id", "")).casefold() == target["resourceId"].casefold())
               for target in run.get("targets", [])):
            resource_id = item.get("id", "")
            if isinstance(resource_id, str) and RESOURCE.fullmatch(resource_id) and item.get("serviceType", "Engine") == "Engine":
                targets.append({"resourceId": resource_id, "name": item.get("name"),
                                "instanceName": item.get("instanceName")})
    return targets


def _safe_text(value):
    if not isinstance(value, (str, int, float, bool)):
        return None
    text = str(value)
    if re.search(r"(?i)(password|pwd|accountkey|sharedaccesssignature|client_secret|authorization)\s*[:=]"
                 r"|(?:server|data source)\s*=.*;|bearer\s+\S+", text):
        return "[Sensitive content omitted]"
    return text[:2000]


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 80:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _guid(value):
    try:
        return str(uuid.UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def _records(page):
    columns, rows = page.get("columns"), page.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list) or len(columns) > 100:
        raise GateError("Invalid BPA tabular response.")
    names = [col.get("name") if isinstance(col, dict) else None for col in columns]
    if not all(isinstance(name, str) for name in names) or len(set(names)) != len(names):
        raise GateError("Invalid BPA response columns.")
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(names):
            raise GateError("Invalid BPA response row.")
        record = {key.casefold(): value for key, value in zip(names, row)}
        body = record.get("body")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except json.JSONDecodeError as error:
                raise GateError("Invalid BPA report body.") from error
        if isinstance(body, dict):
            record.update({key.casefold(): value for key, value in body.items()})
        result.append(record)
    return result


class Bpa:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS bpa_evidence
                       (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, resource_id TEXT NOT NULL,
                        fetched TEXT NOT NULL, data TEXT NOT NULL)""")

    def read(self, run_id):
        run = self.store.get(run_id)
        reason = _eligibility(run)
        instances = run.get("stages", {}).get("discover", {}).get("details", {}).get("instances", [])
        targets = _targets(run, instances)
        with self.store.connect() as db:
            reports = [json.loads(row["data"]) for row in db.execute(
                "SELECT data FROM bpa_evidence WHERE run_id=? ORDER BY fetched DESC LIMIT 20", (run_id,))]
        return {"reports": reports, "targets": targets, "collectionAllowed": reason is None and bool(targets),
                "unavailableReason": reason or (None if targets else "No matching actual Engine in recorded Discover evidence."),
                "status": "unavailable" if reason or not targets else "not-collected",
                "retrievalOnly": True, "usableExecution": False, "notice": NOTICE}

    def expert_context(self, run_id):
        persisted = self.read(run_id)["reports"]
        checks, metadata = [], []
        latest = persisted[:1]
        for report in latest:
            facts = {key: report.get(key) for key in
                     ("source", "resourceId", "fetchedAt", "assessmentTime", "reportId", "status", "completeness")}
            facts["usableExecution"] = False
            metadata.append(facts)
            prefix = "bpa-" + report["id"]
            checks.append({"id": prefix + "-report", "status": "unknown", "observed": facts,
                           "expected": "Supplemental BPA evidence only; no-report is not a pass or upgrade approval."})
            for index, finding in enumerate(report["findings"][:20], 1):
                facts = {key: finding[key] for key in
                         ("ruleId", "severity", "message", "recommendation", "category", "status") if key in finding}
                checks.append({"id": prefix + "-finding-" + str(index), "status": "unknown",
                               "observed": facts, "expected": "Review this reported BPA finding; do not infer target-version compatibility."})
        return {"checks": checks, "reports": metadata,
                "limits": {"reports": 1, "findings": 20,
                           "truncated": len(persisted) > 1 or any(len(row["findings"]) > 20 for row in latest)},
                "notice": NOTICE}

    def _json(self, response, dto):
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                dto["completeness"]["truncated"] = True
                raise GateError("BPA response exceeded the bounded response size.")
        return json.loads(data)

    def _logs_query(self, workspace_id, query, dto):
        token = self.azure.credential.get_token("https://api.loganalytics.io/.default").token
        url = "https://api.loganalytics.azure.com/v1/workspaces/" + workspace_id + "/query"
        with self.azure.http.request("POST", url, json={"query": query, "timespan": "P7D"},
                                     headers={"Authorization": "Bearer " + token},
                                     timeout=(10, 30), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                dto["status"] = "access-denied" if response.status_code in (401, 403) else "unavailable"
                dto["error"] = {"code": "LogAnalyticsHTTP" + str(response.status_code),
                                "message": "Configured BPA workspace query failed.",
                                "requiredAction": ACTION
                                if response.status_code in (401, 403) else None,
                                "requiredScope": dto["provenance"]["workspaceResourceId"]}
                return None
            result = self._json(response, dto)
        if not isinstance(result, dict) or result.get("error"):
            raise GateError("Log Analytics returned a partial or invalid query response.")
        tables = result.get("tables")
        if not isinstance(tables, list) or len(tables) != 1:
            raise GateError("Unexpected BPA workspace query result.")
        dto["completeness"]["pages"] += 1
        return _records(tables[0])

    def _log_analytics(self, resource_id, run, report_id, dto):
        instance = self.azure.arm("GET", ARM + resource_id + "?api-version=" + API_VERSION)
        machine = instance.get("properties", {}).get("containerResourceId", "")
        match = re.fullmatch(r"/subscriptions/([0-9a-f-]{36})/resourceGroups/([^/?#%\\]+)/providers/"
                             r"Microsoft\.HybridCompute/machines/([^/?#%\\]+)", machine, re.I)
        if not match or not any(str(target.get("server", "")).casefold() == match[3].casefold()
                                and str(target.get("instance", "")).casefold() ==
                                str(instance.get("properties", {}).get("instanceName", "")).casefold()
                                for target in run["targets"]):
            raise GateError("BPA workspace source does not match the assessed run target.")
        extension = self.azure.arm("GET", ARM + machine + "/extensions/WindowsAgent.SqlServer?api-version=2024-07-10")
        settings = extension.get("properties", {}).get("settings", {}).get("AssessmentSettings", {})
        workspace = settings.get("WorkspaceResourceId", "")
        if not workspace:
            dto["status"] = "not-configured"
            dto["error"] = {"code": "WorkspaceNotConfigured",
                            "message": "No BPA Log Analytics workspace is configured for the assessed source."}
            return
        workspace_match = re.fullmatch(
            r"/subscriptions/([0-9a-f-]{36})/resourceGroups/[^/?#%\\]+/providers/"
            r"Microsoft\.OperationalInsights/workspaces/[^/?#%\\]+", workspace, re.I)
        if not workspace_match or workspace_match[1].casefold() != match[1].casefold():
            raise GateError("No valid same-subscription BPA workspace is configured.")
        workspace_data = self.azure.arm("GET", ARM + workspace + "?api-version=2023-09-01")
        workspace_id = _guid(workspace_data.get("properties", {}).get("customerId"))
        if not workspace_id:
            raise GateError("Configured BPA workspace has no valid query identifier.")
        host = match[3]
        sql_instance = instance["properties"]["instanceName"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", host) or not re.fullmatch(r"[A-Za-z0-9_$.-]+", sql_instance):
            raise GateError("Unsupported BPA query scope characters.")
        dto["source"] = "Azure Log Analytics BPA CSV records"
        dto["provenance"].update(workspaceResourceId=workspace, workspaceId=workspace_id,
                                  table="SqlAssessment_CL", sourceFormat="12-column CSV",
                                  host=host, instanceName=sql_instance,
                                  assessmentCompletionVerified=False, lookbackDays=7,
                                  resourceAttribution="Configured workspace and exact host/instance; CSV has no Arc resource ID.",
                                  recordClassification="Unclassified records; numeric severity is not a pass/fail result.")
        scope = ('SqlAssessment_CL | where TimeGenerated > ago(7d) | extend f=parse_csv(RawData) '
                 f'| where array_length(f) == 12 and tostring(f[11]) =~ "{sql_instance}" '
                 f'| where tostring(f[7]) =~ "{host}" or tostring(f[7]) startswith "{host}:" '
                 '| extend reportId=tolower(tostring(f[1])), assessmentTime=todatetime(f[0]) ')
        if report_id:
            scope += f'| where reportId == "{_guid(report_id)}" '
        summaries = self._logs_query(workspace_id, scope + (
            "| summarize totalRows=count(), assessmentTime=max(assessmentTime), "
            "lastIngest=max(TimeGenerated) by reportId | top 1 by lastIngest desc"), dto)
        if summaries is None:
            return
        if not summaries:
            dto["status"] = "no-report"
            return
        summary = summaries[0]
        selected_id = _guid(summary.get("reportid"))
        total_rows = summary.get("totalrows")
        if not selected_id or not isinstance(total_rows, int) or total_rows < 1:
            raise GateError("Invalid BPA CSV report metadata.")
        dto["reportId"] = selected_id
        dto["assessmentTime"] = _timestamp(summary.get("assessmenttime"))
        dto["summary"] = [{"reportId": selected_id, "assessmentTime": dto["assessmentTime"],
                           "isSuccessful": None, "totalRows": total_rows}]
        dto["provenance"]["lastIngest"] = _timestamp(summary.get("lastingest"))
        findings = self._logs_query(workspace_id, scope + f'| where reportId == "{selected_id}" '
            f"| top {MAX_ROWS + 1} by TimeGenerated desc "
            "| project ruleId=tostring(f[2]), title=tostring(f[3]), recommendation=tostring(f[4]), "
            "severity=tostring(f[6]), target=tostring(f[7]), message=tostring(f[9]), category=tostring(f[10]), "
            "rawRecordHash=hash_sha256(RawData)", dto)
        if findings is None:
            return
        for record in findings[:MAX_ROWS]:
            dto["findings"].append({key: _safe_text(record.get(key.casefold())) for key in
                                    ("ruleId", "title", "recommendation", "severity", "target", "message", "category")})
        hashes = [record.get("rawrecordhash") for record in findings[:MAX_ROWS]]
        if all(isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) for value in hashes):
            digest = hashlib.sha256("\n".join(sorted(value.lower() for value in hashes)).encode()).hexdigest()
            dto["provenance"]["rawArtifactHash"] = {
                "algorithm": "SHA-256", "value": digest, "records": len(hashes),
                "scope": "Sorted SHA-256 hashes of retrieved RawData records, not the original source file."}
        dto["status"] = "incomplete"
        dto["completeness"].update(rows=len(dto["findings"]), totalRows=total_rows,
                                    queryComplete=len(findings) == total_rows and total_rows <= MAX_ROWS,
                                    truncated=total_rows > MAX_ROWS,
                                    fieldsTruncated=any(isinstance(value, str) and len(value) > 2000
                                                        for record in findings[:MAX_ROWS] for value in record.values()))
        dto["notice"] = (NOTICE + " These records were retrieved from the configured workspace's raw CSV table. "
                         "Numeric severity is preserved without guessing labels. All returned records are scoped to "
                         "the assessed host and instance; no successful completion summary was available.")
    def collect(self, run_id, resource_id, report_id=None):
        run = self.store.get(run_id)
        reason = _eligibility(run)
        if reason:
            raise GateError(reason)
        if not isinstance(resource_id, str) or not RESOURCE.fullmatch(resource_id):
            raise GateError("Supply the actual Arc SQL Engine resourceId.")
        if report_id is not None and not _guid(report_id):
            raise GateError("reportId must be a GUID.")
        inventory = self.azure.discover()
        targets = _targets(run, inventory.get("instances", []))
        target = next((item for item in targets if item["resourceId"].casefold() == resource_id.casefold()), None)
        if target is None:
            raise GateError("The Arc Engine does not match this run's actual assessed server and instance.")
        resource_id = target["resourceId"]
        dto = {"id": uuid.uuid4().hex, "runId": run_id, "resourceId": resource_id,
               "status": "incomplete", "fetchedAt": now(), "assessmentTime": None, "reportId": report_id,
               "source": "Azure Log Analytics BPA CSV records", "apiVersion": "v1",
               "provenance": {"resourceId": resource_id, "operation": ACTION,
                              "retrievalMethod": "configured-log-analytics-workspace", "resourceApiVersion": API_VERSION,
                              "inventoryCollectedAt": inventory.get("collectedAt"), "retrievalOnly": True},
               "completeness": {"complete": False, "pages": 0, "rows": 0, "truncated": False},
               "summary": [], "findings": [], "notice": NOTICE, "usableExecution": False}
        try:
            self._log_analytics(resource_id, run, report_id, dto)
        except ClientAuthenticationError:
            dto["status"] = "access-denied"
            dto["error"] = {"code": "AuthenticationRequired", "message": "Controller Azure authentication failed.",
                            "requiredAction": ACTION}
        except requests.RequestException:
            dto["status"] = "unavailable"
            dto["error"] = {"code": "TransportFailure", "message": "BPA workspace retrieval failed or timed out."}
        except (GateError, json.JSONDecodeError, UnicodeDecodeError):
            dto["status"] = "incomplete"
            dto["error"] = {"code": "InvalidReportResponse",
                            "message": "BPA workspace returned an invalid response. Evidence is incomplete."}
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.store._locked_run(db, run_id)
            reason = _eligibility(current)
            if reason or current.get("targets") != run.get("targets"):
                raise GateError(reason or "Run targets changed during retrieval.")
            db.execute("INSERT INTO bpa_evidence VALUES(?,?,?,?,?)",
                       (dto["id"], run_id, resource_id, dto["fetchedAt"], json.dumps(dto)))
        return dto


def register_bpa(app, store, azure):
    service = Bpa(store, azure)
    app.extensions["bpa"] = service

    @app.get("/api/runs/<run_id>/bpa")
    def bpa_read(run_id):
        return jsonify(service.read(run_id))

    @app.post("/api/runs/<run_id>/bpa")
    def bpa_collect(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) - {"resourceId", "reportId"} or "resourceId" not in body:
            raise GateError("Supply resourceId and optional reportId only.")
        return jsonify(service.collect(run_id, body["resourceId"], body.get("reportId")))
