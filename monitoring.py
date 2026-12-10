"""Read-only AMA configuration checks and bounded, resource-scoped stage evidence."""
import hashlib
import json
import logging
import math
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests
from azure.core.exceptions import ClientAuthenticationError
from flask import jsonify, request

from factory import GateError, now

ARM = "https://management.azure.com"
STAGES = ("discover", "assess", "plan", "prepare", "upgrade", "validate", "signoff")
MAX_BYTES = 1024 * 1024
MAX_ROWS = 200
MAX_RECORD_BYTES = 2 * 1024 * 1024
RESOURCE = re.compile(
    r"^/subscriptions/[0-9a-f-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/providers/"
    r"(Microsoft\.AzureArcData/sqlServerInstances|Microsoft\.HybridCompute/machines|"
    r"Microsoft\.Insights/dataCollectionRules|Microsoft\.OperationalInsights/workspaces)/[A-Za-z0-9_.()-]+$", re.I)
NOTICE = ("Supplemental host monitoring, not SQL compatibility, query latency, Setup success or acceptance. "
          "Configuration and observed ingestion are separate. Missing data is not health. "
          "No agent, DCR, permissions or SQL settings are changed. Logs can arrive late; refresh preserves the same recorded window. "
          "Event/message bodies, command lines and query text are not collected.")
STREAMS = {"Microsoft-Perf": "Perf", "Microsoft-InsightsMetrics": "InsightsMetrics",
           "Microsoft-Event": "Event", "Microsoft-Syslog": "Syslog"}


def _id(value, kind):
    return isinstance(value, str) and len(value) <= 2048 and RESOURCE.fullmatch(value) and (
        f"/providers/{kind}/".casefold() in value.casefold())


def _date(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError()
        return result.astimezone(timezone.utc)
    except (ValueError, AttributeError, TypeError) as error:
        raise GateError("Monitoring requires valid timezone-aware recorded stage timestamps.") from error


def targets(run):
    """Resolve only immutable assignments or exact, unambiguous recorded discovery."""
    result = []
    inventory = run.get("stages", {}).get("discover", {}).get("details", {}).get("instances", [])
    for selected in run.get("targets", []):
        if selected.get("resourceId") or selected.get("serverResourceId"):
            matches = [selected]
        else:
            matches = [row for row in inventory
                       if row.get("serviceType", "Engine") == "Engine"
                       and str(row.get("host", "")).casefold() == str(selected.get("server", "")).casefold()
                       and row.get("instanceName") == selected.get("instance")]
        if len(matches) != 1:
            continue
        item = matches[0]
        engine = item.get("resourceId") or item.get("id")
        machine = item.get("serverResourceId") or item.get("machineResourceId")
        if (_id(engine, "Microsoft.AzureArcData/sqlServerInstances")
                and _id(machine, "Microsoft.HybridCompute/machines")
                and engine.split("/")[2].casefold() == machine.split("/")[2].casefold()):
            result.append({"resourceId": engine, "machineResourceId": machine,
                           "instance": selected.get("instance"), "server": selected.get("server")})
    return result


def window(run, stage):
    if stage not in STAGES:
        raise GateError("Unknown monitoring stage.")
    recorded = run.get("stages", {}).get(stage, {})
    if recorded.get("status") not in ("passed", "blocked", "failed", "uncertain", "observed"):
        raise GateError("Monitoring requires a recorded finished stage; it never creates or completes stages.")
    end = _date(recorded.get("finished"))
    started = _date(recorded.get("started") or recorded.get("finished"))
    if end < started:
        raise GateError("Monitoring window timestamps are reversed.")
    if end > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise GateError("Recorded monitoring window is in the future.")
    if stage in ("discover", "assess", "plan", "prepare"):
        end = _date(recorded.get("started") or recorded.get("finished"))
        start, purpose = end - timedelta(hours=24), "Pre-stage host baseline (not representative workload certification)"
    else:
        start = _date(recorded.get("started") or recorded.get("finished"))
        purpose = "Recorded stage observation, not proof of successful upgrade"
        upgrade = run.get("stages", {}).get("upgrade", {})
        if stage in ("validate", "signoff") and upgrade.get("status") == "passed":
            start = _date(upgrade.get("finished"))
            purpose = "Post-upgrade host observation through recorded stage finish, not application acceptance"
    if end < start:
        raise GateError("Monitoring window timestamps are reversed.")
    capped = end - start > timedelta(hours=24)
    start = max(start, end - timedelta(hours=24))
    return {"startUtc": start.isoformat(), "endUtc": end.isoformat(), "purpose": purpose,
            "capped": capped, "maximumHours": 24}


def _reason(run):
    if run.get("archived") or "previewSnapshot" in run or run.get("recovery") or run.get("readOnly"):
        return "Archived, imported or reset records cannot collect live monitoring evidence."
    if run.get("kind") not in ("instance-upgrade-v1", "target-instance-upgrade-v1", "assessment-planning-v1"):
        return "This record has no supported immutable monitoring target."
    return None


class Monitoring:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS monitoring_evidence
                (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, stage TEXT NOT NULL, created TEXT NOT NULL, data TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_monitoring_run BEFORE DELETE ON runs
                WHEN EXISTS (SELECT 1 FROM monitoring_evidence WHERE run_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Run retains monitoring evidence'); END""")

    def read(self, run_id, stage):
        if stage not in STAGES:
            raise GateError("Unknown monitoring stage.")
        run = self.store.get(run_id)
        with self.store.connect() as db:
            rows = db.execute("SELECT data FROM monitoring_evidence WHERE run_id=? AND stage=? "
                              "ORDER BY created DESC LIMIT 10", (run_id, stage)).fetchall()
        reason = _reason(run)
        try:
            recorded_window = window(run, stage)
        except GateError as error:
            recorded_window = None
            reason = reason or str(error)
        resolved = targets(run)
        records = []
        for row in rows:
            record = json.loads(row["data"])
            unsigned = {key: value for key, value in record.items() if key != "sha256"}
            if hashlib.sha256(json.dumps(unsigned, sort_keys=True, allow_nan=False).encode()).hexdigest() != record.get("sha256"):
                raise GateError("Stored monitoring evidence failed its integrity check.")
            records.append(record)
        return {"records": records, "targets": resolved,
                "collectionAllowed": not reason and bool(resolved),
                "unavailableReason": reason or (None if resolved else "No unambiguous recorded full Arc target identities."),
                "window": recorded_window, "notice": NOTICE}

    def _json(self, method, url, deadline, body=None, logs=False):
        if not hasattr(self.azure, "credential") or not hasattr(self.azure, "http"):
            raise GateError("A read-only Azure credential and HTTP transport are required for monitoring retrieval.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GateError("Monitoring collection time budget exhausted; coverage is incomplete.")
        scope = "https://api.loganalytics.io/.default" if logs else ARM + "/.default"
        token = self.azure.credential.get_token(scope).token
        with self.azure.http.request(method, url, json=body,
                                     headers={"Authorization": "Bearer " + token},
                                     timeout=(min(5, remaining), min(15, remaining)),
                                     allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                status = response.status_code
                raise GateError(("Monitoring access denied" if status in (401, 403) else "Monitoring request failed")
                                + f" (HTTP {status}); verify scoped Reader/Log Analytics query access and connectivity.")
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_BYTES or time.monotonic() > deadline:
                    raise GateError("Monitoring response exceeded the size/time budget; coverage is incomplete.")
        def invalid_number(value):
            raise GateError("Monitoring response contains a nonfinite number.")
        result = json.loads(data, parse_constant=invalid_number)
        if not isinstance(result, dict) or result.get("error"):
            raise GateError("Monitoring returned an invalid or partial response; coverage is incomplete.")
        return result

    def _list(self, path, deadline):
        url = ARM + path
        prefix = urlsplit(url).path.casefold()
        seen, rows = set(), []
        for _ in range(4):
            if url in seen:
                raise GateError("Monitoring pagination repeated; coverage is incomplete.")
            seen.add(url)
            page = self._json("GET", url, deadline)
            values = page.get("value")
            if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
                raise GateError("Invalid monitoring resource list.")
            rows.extend(values)
            if len(rows) > 32:
                raise GateError("Monitoring resource limit exceeded; narrow the configured scope.")
            url = page.get("nextLink")
            if not url:
                return rows
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc != "management.azure.com"
                    or parsed.path.casefold() != prefix or parsed.fragment):
                raise GateError("Unexpected monitoring pagination destination.")
        raise GateError("Monitoring pagination limit exceeded; coverage is incomplete.")

    def _configuration(self, target, dto, deadline):
        engine = self._json("GET", ARM + target["resourceId"] + "?api-version=2026-01-01", deadline)
        props = engine.get("properties", {})
        if (str(engine.get("id", "")).casefold() != target["resourceId"].casefold()
                or str(props.get("containerResourceId", "")).casefold() != target["machineResourceId"].casefold()
                or props.get("instanceName") != target["instance"]):
            raise GateError("Current Arc Engine identity no longer matches the recorded monitoring target.")
        machine = target["machineResourceId"]
        extensions = self._list(machine + "/extensions?api-version=2024-07-10", deadline)
        agents = [{"name": row.get("name"), "state": row.get("properties", {}).get("provisioningState"),
                   "version": row.get("properties", {}).get("typeHandlerVersion")}
                  for row in extensions if row.get("properties", {}).get("publisher") == "Microsoft.Azure.Monitor"
                  and row.get("properties", {}).get("type") in ("AzureMonitorWindowsAgent", "AzureMonitorLinuxAgent")]
        dto["configuration"]["agents"] = agents
        associations = self._list(machine + "/providers/Microsoft.Insights/dataCollectionRuleAssociations"
                                  "?api-version=2024-03-11", deadline)
        rules = {}
        for association in associations:
            rule = association.get("properties", {}).get("dataCollectionRuleId")
            if rule:
                if not _id(rule, "Microsoft.Insights/dataCollectionRules"):
                    raise GateError("Invalid associated monitoring rule identity.")
                rules[rule.casefold()] = rule
        if len(rules) > 8:
            raise GateError("More than eight associated DCRs; coverage is incomplete.")
        workspaces = {}
        for rule_id in rules.values():
            rule = self._json("GET", ARM + rule_id + "?api-version=2023-03-11", deadline)
            if str(rule.get("id", "")).casefold() != rule_id.casefold():
                raise GateError("Monitoring rule response identity mismatch.")
            properties = rule.get("properties", {})
            destinations = {row.get("name"): row.get("workspaceResourceId") for row in
                            properties.get("destinations", {}).get("logAnalytics", [])}
            sources = properties.get("dataSources", {})
            source_streams = {stream for source_list in sources.values() if isinstance(source_list, list)
                              for source in source_list if isinstance(source, dict) for stream in source.get("streams", [])}
            inspected = {"resourceId": rule_id, "state": properties.get("provisioningState"),
                         "supportedTables": [], "unsupportedFlows": False,
                         "azureMonitorWorkspaceDestination": bool(
                             properties.get("destinations", {}).get("monitoringAccounts")),
                         "unsupportedReasons": [],
                         "dataCollectionEndpointConfigured": bool(properties.get("dataCollectionEndpointId")),
                         "performanceCounterSelections": [], "eventSelectionCount": 0}
            if inspected["azureMonitorWorkspaceDestination"]:
                inspected["unsupportedReasons"].append(
                    "Azure Monitor workspace metrics are outside this Log Analytics collector. "
                    "Their ingestion and health have not been checked.")
            for source in sources.get("performanceCounters", []):
                counters = source.get("counterSpecifiers", [])
                if not isinstance(counters, list) or not all(isinstance(value, str) for value in counters):
                    raise GateError("Invalid performance counter configuration.")
                joined = " ".join(counters).casefold()
                inspected["performanceCounterSelections"].append({
                    "selectionCount": len(counters), "samplingFrequencySeconds": source.get("samplingFrequencyInSeconds"),
                    "cpuSelected": "processor" in joined, "memorySelected": "memory" in joined,
                    "diskSelected": "disk" in joined})
            inspected["eventSelectionCount"] = sum(len(source.get("xPathQueries", []))
                                                  for source in sources.get("windowsEventLogs", []))
            dto["configuration"]["rules"].append(inspected)
            for flow in properties.get("dataFlows", []):
                declared_streams = set(flow.get("streams", []))
                streams = declared_streams & source_streams
                supported = {STREAMS[value] for value in streams if value in STREAMS}
                if (flow.get("transformKql", "source").strip() != "source" or flow.get("outputStream")
                        or declared_streams - STREAMS.keys() or declared_streams - source_streams):
                    inspected["unsupportedFlows"] = True
                    continue
                for destination in flow.get("destinations", []):
                    workspace = destinations.get(destination)
                    if not supported or workspace is None:
                        continue
                    if not _id(workspace, "Microsoft.OperationalInsights/workspaces"):
                        raise GateError("Invalid monitoring workspace identity.")
                    key = workspace.casefold()
                    entry = workspaces.setdefault(key, {"resourceId": workspace, "tables": set()})
                    if properties.get("provisioningState") != "Succeeded":
                        continue
                    entry["tables"].update(supported)
                    inspected["supportedTables"] = sorted(set(inspected["supportedTables"]) | supported)
        if len(workspaces) > 4:
            raise GateError("More than four monitoring workspaces; coverage is incomplete.")
        configured = any(agent["state"] == "Succeeded" for agent in agents) and any(
            item["tables"] for item in workspaces.values())
        dto["configuration"]["status"] = "configured" if configured else "not-configured"
        if (not configured and any(agent["state"] == "Succeeded" for agent in agents)
                and any(rule["azureMonitorWorkspaceDestination"] for rule in dto["configuration"]["rules"])):
            dto["configuration"]["status"] = "unsupported"
        tables = {table for item in workspaces.values() for table in item["tables"]}
        gaps = []
        if not any(agent["state"] == "Succeeded" for agent in agents):
            gaps.append("No successfully provisioned AMA extension was observed.")
        if not rules:
            gaps.append("No associated data collection rule was observed.")
        if not tables & {"Perf", "InsightsMetrics"}:
            gaps.append("No supported direct host performance flow was observed.")
        if not tables & {"Event", "Syslog"}:
            gaps.append("No supported direct operating-system event flow was observed.")
        if any(rule["unsupportedFlows"] or rule["state"] != "Succeeded" for rule in dto["configuration"]["rules"]):
            gaps.append("Some DCR flows are unsupported or their provisioning is incomplete.")
        dto["configuration"]["coverageGaps"] = gaps
        dto["configuration"]["limitations"] = (
            "Supported direct Log Analytics flows only, not Azure Monitor workspace/OpenTelemetry metrics. "
            "Unsupported does not mean monitoring is absent or unhealthy. Filters, counters and event selections may be partial; "
            "DCE/AMPLS/network reachability and SQL/application coverage are not certified by ARM provisioning.")
        return workspaces if configured else {}

    def _query(self, workspace_id, table, machine, recorded_window, deadline):
        start, end = recorded_window["startUtc"], recorded_window["endUtc"]
        scope = (f'{table} | where _ResourceId =~ "{machine}" '
                 f"| where TimeGenerated between (datetime({start}) .. datetime({end})) ")
        if table == "Heartbeat":
            query = scope + "| summarize Samples=count(), LastSeenUtc=max(TimeGenerated)"
        elif table == "Perf":
            query = scope + ("| where ObjectName in~ ('Processor','Processor Information','Memory','LogicalDisk','PhysicalDisk') "
                             "| where ObjectName !in~ ('Processor','Processor Information') or InstanceName =~ '_Total' "
                             "| summarize Samples=count(), Average=avg(CounterValue), Minimum=min(CounterValue), "
                             "Maximum=max(CounterValue), FirstSeenUtc=min(TimeGenerated), LastSeenUtc=max(TimeGenerated) "
                             "by ObjectName, CounterName, InstanceName | order by ObjectName asc, CounterName asc | take 201")
        elif table == "InsightsMetrics":
            query = scope + ("| where Namespace in ('Processor','Memory','LogicalDisk') "
                             "| summarize Samples=count(), Average=avg(Val), Minimum=min(Val), Maximum=max(Val), "
                             "FirstSeenUtc=min(TimeGenerated), LastSeenUtc=max(TimeGenerated) "
                             "by Namespace, Name | order by Namespace asc, Name asc | take 201")
        elif table == "Event":
            query = scope + ("| summarize Samples=count(), FirstSeenUtc=min(TimeGenerated), LastSeenUtc=max(TimeGenerated) "
                             "by EventLog, Source, EventID, EventLevelName | order by Samples desc | take 201")
        else:
            query = scope + ("| summarize Samples=count(), FirstSeenUtc=min(TimeGenerated), LastSeenUtc=max(TimeGenerated) "
                             "by Facility, SeverityLevel, ProcessName | order by Samples desc | take 201")
        data = self._json("POST", f"https://api.loganalytics.azure.com/v1/workspaces/{workspace_id}/query", deadline,
                          {"query": query, "timespan": start + "/" + end}, logs=True)
        tables = data.get("tables")
        if not isinstance(tables, list) or len(tables) != 1:
            raise GateError("Unexpected monitoring query tables.")
        columns, rows = tables[0].get("columns", []), tables[0].get("rows")
        names = [column.get("name") for column in columns if isinstance(column, dict)]
        allowed = {"Samples", "LastSeenUtc", "FirstSeenUtc", "Average", "Minimum", "Maximum", "TimeGenerated",
                   "ObjectName", "CounterName", "InstanceName", "Namespace", "Name", "EventLog", "Source",
                   "EventID", "EventLevelName", "Facility", "SeverityLevel", "ProcessName"}
        if (not names or not all(isinstance(name, str) for name in names) or len(set(names)) != len(names)
                or set(names) - allowed or len(names) != len(columns)
                or not isinstance(rows, list) or len(rows) > MAX_ROWS + 1):
            raise GateError("Invalid monitoring query columns or rows.")
        safe = []
        for row in rows:
            if not isinstance(row, list) or len(row) != len(names):
                raise GateError("Invalid monitoring query row.")
            if any(not isinstance(value, (str, int, float, bool, type(None))) or
                   isinstance(value, str) and len(value) > 256 or
                   isinstance(value, float) and not math.isfinite(value) for value in row):
                raise GateError("Monitoring query returned unsupported or oversized field values.")
            if any(isinstance(value, str) and re.search(
                    r"(?i)(password|pwd|accountkey|sig|client_secret|authorization)\s*[:=]"
                    r"|bearer\s+\S+|(?:server|data source)\s*=.*;", value)
                   for value in row):
                raise GateError("Monitoring metadata contains potentially sensitive values; response was not retained.")
            safe.append(dict(zip(names, row)))
        return {"table": table, "status": "captured" if rows else "no-data",
                "rows": safe[:MAX_ROWS], "truncated": len(safe) > MAX_ROWS}

    def collect(self, run_id, stage, resource_id):
        run = self.store.get(run_id)
        reason = _reason(run)
        if reason:
            raise GateError(reason)
        selected = [item for item in targets(run) if item["resourceId"].casefold() == str(resource_id).casefold()]
        if len(selected) != 1:
            raise GateError("Select exactly one recorded full Arc Engine identity.")
        recorded_window, target = window(run, stage), selected[0]
        binding = json.dumps([target, recorded_window], sort_keys=True)
        dto = {"id": uuid.uuid4().hex, "runId": run_id, "stage": stage, "createdAt": now(),
               "target": target, "window": recorded_window, "status": "unavailable",
               "configuration": {"status": "unknown", "agents": [], "rules": []},
               "workspaces": [], "notice": NOTICE, "usableExecution": False}
        deadline = time.monotonic() + 60
        retained_bytes = 0
        try:
            workspaces = self._configuration(target, dto, deadline)
            dto["status"] = dto["configuration"]["status"] if not workspaces else "captured"
            for entry in workspaces.values():
                item = {"resourceId": entry["resourceId"], "queries": []}
                dto["workspaces"].append(item)
                workspace = self._json("GET", ARM + entry["resourceId"] + "?api-version=2023-09-01", deadline)
                if str(workspace.get("id", "")).casefold() != entry["resourceId"].casefold():
                    raise GateError("Monitoring workspace response identity mismatch.")
                workspace_id = str(uuid.UUID(workspace.get("properties", {}).get("customerId", "")))
                for table in ("Heartbeat", *sorted(entry["tables"])):
                    try:
                        if retained_bytes >= MAX_RECORD_BYTES:
                            raise GateError("Monitoring record size budget exhausted; coverage is incomplete.")
                        result = self._query(workspace_id, table, target["machineResourceId"], recorded_window, deadline)
                        size = len(json.dumps(result, allow_nan=False).encode())
                        if retained_bytes + size > MAX_RECORD_BYTES:
                            retained_bytes = MAX_RECORD_BYTES
                            raise GateError("Monitoring record size budget exhausted; coverage is incomplete.")
                        retained_bytes += size
                    except (GateError, requests.RequestException, ClientAuthenticationError, ValueError) as error:
                        result = {"table": table, "status": "unavailable", "error": self._error(error),
                                  "rows": [], "truncated": False}
                        dto["status"] = "incomplete"
                    item["queries"].append(result)
                    if result["truncated"]:
                        dto["status"] = "incomplete"
            queries = [query for item in dto["workspaces"] for query in item["queries"]]
            if dto["configuration"].get("coverageGaps") and queries:
                dto["status"] = "incomplete"
            if queries and dto["status"] == "captured" and any(
                    not query["rows"] or query["table"] == "Heartbeat"
                    and not any(row.get("Samples", 0) > 0 for row in query["rows"]) for query in queries):
                dto["status"] = "no-data"
            dto["configuration"]["ingestionVerifiedForWindow"] = bool(queries) and all(
                any(row.get("Samples", 0) > 0 for row in query["rows"]) for query in queries)
        except (GateError, requests.RequestException, ClientAuthenticationError, ValueError, TypeError) as error:
            dto["error"] = self._error(error)
            dto["status"] = "incomplete" if dto["workspaces"] else "unavailable"
        dto["finishedAt"] = now()
        dto["sha256"] = hashlib.sha256(json.dumps(dto, sort_keys=True, allow_nan=False).encode()).hexdigest()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.store._locked_run(db, run_id)
            if (_reason(current) or target not in targets(current)
                    or json.dumps([target, window(current, stage)], sort_keys=True) != binding):
                raise GateError("Monitoring target/window changed during retrieval; evidence was not attached.")
            db.execute("INSERT INTO monitoring_evidence VALUES(?,?,?,?,?)",
                       (dto["id"], run_id, stage, dto["createdAt"], json.dumps(dto, allow_nan=False)))
        return dto

    @staticmethod
    def _error(error):
        if isinstance(error, GateError):
            return str(error)
        return "Monitoring retrieval failed (" + type(error).__name__ + "); inspect permissions and service connectivity."

    def after_stage(self, run_id, stage):
        """Only native stage workers call this; monitoring never changes their outcomes."""
        try:
            run = self.store.get(run_id)
            resolved = targets(run)
            if len(resolved) == 1:
                self.collect(run_id, stage, resolved[0]["resourceId"])
        except Exception:
            logging.exception("Supplemental monitoring capture failed for run %s stage %s; native outcome retained.",
                              run_id, stage)


def register_monitoring(app, service):
    app.extensions["monitoring"] = service

    @app.get("/api/runs/<run_id>/monitoring/<stage>")
    def monitoring_read(run_id, stage):
        return jsonify(service.read(run_id, stage))

    @app.post("/api/runs/<run_id>/monitoring/<stage>")
    def monitoring_collect(run_id, stage):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"resourceId"}:
            raise GateError("Supply only the selected recorded resourceId; queries and time windows are server controlled.")
        return jsonify(service.collect(run_id, stage, body["resourceId"])), 201
