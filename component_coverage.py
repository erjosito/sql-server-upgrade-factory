"""Bounded component observations and append-only, inventory-bound operator records."""
import hashlib
import json
import re
import uuid
from datetime import datetime

from flask import jsonify, request

from factory import GateError, SOURCE, now

LIMIT = 100
DB_LIMIT = 25
SECTIONS = {
    "services": ("name", "displayName", "state", "startMode"),
    "installedFeatures": ("kind", "instance", "instanceId", "version", "patchLevel", "features"),
    "odbcDrivers": ("name", "platform", "versionStatus"),
    "serverProperties": ("name", "value"),
    "agentSteps": ("jobId", "jobName", "jobEnabled", "stepId", "subsystem", "databaseName"),
    "linkedServers": ("name", "provider", "product"),
    "oledbProviders": ("name", "description"),
    "loadedModules": ("name", "company", "fileVersion", "productVersion"),
    "databases": ("name", "state", "isPublished", "isSubscribed", "isMergePublished", "isDistributor"),
    "databaseFeatures": ("databaseName", "status", "ssisCatalog", "reportCatalog", "mdsCatalog", "dqsCatalog",
                         "fullTextCatalogs", "clrAssemblies", "externalLibraries", "externalLanguages", "sqlErrorNumber"),
    "externalSources": ("databaseName", "name", "type", "externalTableCount"),
    "assemblies": ("databaseName", "name", "permissionSet"),
    "externalLibraries": ("databaseName", "name", "language"),
    "ssisPackages": ("databaseName", "projectFolder", "projectName", "packageName", "projectFormatVersion",
                     "packageFormatVersion", "versionMajor", "versionMinor", "versionBuild"),
    "ssisEnvironments": ("databaseName", "folderName", "environmentName"),
    "ssisReferences": ("databaseName", "projectFolder", "projectName", "environmentFolder", "environmentName", "referenceType", "validationStatus"),
}
STATUSES = {"captured", "partial", "permission_denied", "error", "unavailable", "budget_exhausted"}
NOTICE = ("Fixed metadata inventory only, not exhaustive software discovery or target compatibility certification. "
          "Bounds: 25 databases, 100 rows per other section, a 60-second cooperative collection budget and "
          "5-second SQL/CIM request timeouts. Known registry paths and loaded modules do not cover portable, unloaded or off-host software; exact ODBC patch versions are not collected. "
          "No packages, report contents, passwords, job command text or configuration secrets are collected. "
          "Not detected means no signal within successfully captured scope, not proven absence. "
          "SQL sysadmin visibility is required for complete bounded SQL metadata scope; limited or unproven visibility remains incomplete, without changing permissions. "
          "Operator records are attestations with references, not automated tests, AI approval or native Setup results.")
RULE_SOURCE = "https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server"
PHASE_FIELDS = {
    "plan": {"scopeRef", "planRef", "outageRef", "versionSupportRef"},
    "recovery": {"scopeRef", "backupRef", "recoveryRef", "artifactProtectionRef"},
    "validation": {"scopeRef", "testRef", "acceptanceRef"},
}
POLICIES = {
    "ssis": ("SSIS runtimes and catalog", ("services", "installedFeatures", "databaseFeatures", "agentSteps",
                                         "ssisPackages", "ssisEnvironments", "ssisReferences"),
             "Inventory runtime/package target versions, execution hosts, SSISDB and Agent dependencies; assign a separate supported SSIS/catalog upgrade path and owner.",
             "Protect SSISDB backup and catalog encryption recovery material, projects, environments, configuration and source packages without exposing secrets.",
             "Record representative package, environment, connection and Agent scheduling tests for the observed dependencies."),
    "agent-integrations": ("Agent integration steps", ("agentSteps",),
                           "Review each SSIS, CmdExec, PowerShell and replication step's runtime/driver owner and outage; commands and parameters are not collected.",
                           "Protect job definitions, proxy/credential recovery and required scripts/installers through an approved secret-safe export procedure.",
                           "Record actual component-owner job execution and scheduling results, including external dependencies."),
    "ssrs": ("SSRS and report catalogs", ("services", "installedFeatures", "databaseFeatures"),
             "SSRS is separately installed/serviced; identify server version, catalog host, owner and supported report-server upgrade/outage path.",
             "Protect report catalogs, configuration, extensions and SSRS encryption-key backup plus password using approved protected storage.",
             "Record report rendering, subscriptions, data-source, authentication and custom-extension tests."),
    "ssas": ("SSAS", ("services", "installedFeatures"),
             "Identify SSAS version, mode, models and owner; plan its supported separate upgrade and client/provider outage.",
             "Protect SSAS database backups, configuration, keys and deployment artifacts under the SSAS owner's recovery plan.",
             "Record model processing, connectivity, calculation and representative query tests."),
    "dqs": ("Data Quality Services", ("installedFeatures", "databaseFeatures"),
            "Confirm DQS runtime/catalog signals and supported DQS upgrade/update steps; DQS is removed in SQL Server 2025, not SQL Server 2022.",
            "Protect DQS databases, knowledge bases, configuration and required encryption recovery artifacts through the DQS owner.",
            "Record actual DQS knowledge-base, cleansing/matching and dependent workflow tests."),
    "mds": ("Master Data Services", ("installedFeatures", "databaseFeatures"),
            "Confirm MDS catalog/web application ownership and supported update path; MDS is removed in SQL Server 2025, not SQL Server 2022.",
            "Protect MDS database, web configuration, models and recovery material through its application owner.",
            "Record MDS model, web/API, integration and client workflow tests."),
    "polybase": ("PolyBase and external sources", ("services", "serverProperties", "externalSources"),
                 "Review connectors, credentials and topology separately; TYPE=HADOOP is unsupported in SQL Server 2022 and later.",
                 "Protect external-source definitions, connector installers and secret recovery references without copying credentials into evidence.",
                 "Record actual external-source connectivity and representative external-query tests."),
    "ml": ("Machine Learning and external scripts", ("services", "serverProperties", "databaseFeatures", "externalLibraries"),
           "Identify Launchpad, language runtimes, package versions and external execution owners; plan supported separate runtime/package work.",
           "Protect external runtime/package manifests, installers, configuration and database recovery artifacts through approved storage.",
           "Record representative external-script, package, permission and model execution tests."),
    "fulltext": ("Full-Text Search", ("services", "serverProperties", "databaseFeatures"),
                 "Review installed Full-Text support, filters, word breakers, language resources and application outage/repopulation needs.",
                 "Protect database/catalog backups and required third-party filter installers/configuration.",
                 "Record population status and representative Full-Text query/filter/language tests."),
    "replication": ("Replication", ("databases", "agentSteps", "installedFeatures"),
                   "Identify publisher/distributor/subscriber versions and topology; the replication owner must approve supported upgrade order and outage.",
                   "Protect distribution/publication databases, replication configuration and protected credential recovery procedures.",
                   "Record agent health, synchronization, latency and publication/subscription acceptance."),
    "clr": ("CLR assemblies", ("serverProperties", "assemblies"),
            "Review assembly permissions, signing/trust, supported .NET/runtime dependencies and application ownership.",
            "Protect assembly deployment/source/signing recovery material and database backups; no assembly code is collected or executed.",
            "Record application-owned CLR function/procedure and permission/trust tests."),
    "providers": ("Linked servers and OLE DB/ODBC providers", ("linkedServers", "oledbProviders", "odbcDrivers"),
                  "Record exact driver/provider versions and architecture externally; names alone are not patch versions or proof of target support.",
                  "Protect linked-server definitions, provider/driver installers/configuration and credential recovery references without exposing secrets.",
                  "Record actual linked-server, authentication, distributed-query and application driver tests."),
    "thirdparty": ("Other loaded extensions", ("loadedModules",),
                   "Review non-Microsoft or unidentified loaded module metadata with the vendor; unloaded/unregistered extensions and arbitrary software are outside scope.",
                   "Protect vendor installers, licenses, configuration and vendor-supported recovery material through the component owner.",
                   "Record vendor/application-owned tests for each referenced observed extension."),
}


def _instant(value):
    if not isinstance(value, str) or len(value) > 48:
        raise GateError("Component inventory timestamps must be explicit-offset ISO timestamps.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise GateError("Invalid component inventory timestamp.") from error
    if parsed.tzinfo is None:
        raise GateError("Component inventory timestamps require an explicit offset.")
    return parsed


def _plain(value, maximum=512):
    return (isinstance(value, str) and 0 < len(value) <= maximum and value == value.strip()
            and not any(ord(char) < 32 for char in value))


def normalize_inventory(raw, run, engine_version):
    if not isinstance(raw, dict) or type(raw.get("schemaVersion")) is not int or raw.get("schemaVersion") != 1:
        raise GateError("Component inventory schema is missing or unsupported.")
    scope = raw.get("scope")
    if not isinstance(scope, dict) or set(scope) != {"runId", "sourceHost", "instanceName", "engineVersion"}:
        raise GateError("Component inventory must record exact run, host, instance and engine bindings.")
    targets = run.get("targets") or [{"server": run.get("source"), "instance": run.get("instanceName", "MSSQLSERVER")}]
    if (not isinstance(targets, list) or len(targets) != 1 or not isinstance(targets[0], dict) or scope["runId"] != run.get("id")
            or not _plain(scope["sourceHost"]) or scope["sourceHost"].casefold() != str(run.get("source") or "").casefold()
            or str(targets[0].get("server") or "").casefold() != scope["sourceHost"].casefold()
            or scope["instanceName"] != (targets[0].get("instance") or "MSSQLSERVER")
            or not _plain(scope["engineVersion"], 40) or scope["engineVersion"] != engine_version):
        raise GateError("Component inventory binding differs from the recorded run/source/version.")
    if _instant(raw.get("completedAtUtc")) < _instant(raw.get("capturedAtUtc")):
        raise GateError("Component inventory completion precedes collection.")
    supplied = raw.get("sections")
    if not isinstance(supplied, dict) or set(supplied) != set(SECTIONS):
        raise GateError("Component inventory must explicitly report every required metadata section.")
    sections = {}
    for name, columns in SECTIONS.items():
        section = supplied[name]
        limit = DB_LIMIT if name in ("databases", "databaseFeatures") else LIMIT
        if (not isinstance(section, dict) or not isinstance(section.get("status"), str) or section.get("status") not in STATUSES
                or type(section.get("truncated")) is not bool or section.get("limit") != limit
                or not isinstance(section.get("rows"), list) or len(section["rows"]) > limit):
            raise GateError("Invalid component section status, row bound or truncation declaration.")
        safe = {"status": section["status"], "truncated": section["truncated"], "limit": limit, "rows": [], "errors": []}
        for field in ("errorType", "sqlErrorNumber"):
            if field in section:
                value = section[field]
                if value is not None and (type(value) not in (str, int) or isinstance(value, str) and not _plain(value, 128)):
                    raise GateError("Invalid sanitized component collection error metadata.")
                safe[field] = value
        errors = section.get("errors", [])
        if not isinstance(errors, list) or len(errors) > DB_LIMIT:
            raise GateError("Invalid bounded component collection error list.")
        for error in errors:
            if not isinstance(error, dict):
                raise GateError("Invalid component collection error.")
            item = {key: error.get(key) for key in ("databaseName", "status", "errorType", "sqlErrorNumber")}
            if any(value is not None and (type(value) not in (str, int) or
                   isinstance(value, str) and not _plain(value, 128)) for value in item.values()):
                raise GateError("Invalid sanitized component collection error.")
            safe["errors"].append(item)
        for row in section["rows"]:
            if not isinstance(row, dict):
                raise GateError("Invalid component metadata row.")
            item = {}
            for field in columns:
                value = row.get(field)
                if value is not None and (type(value) not in (str, int, bool)
                                          or isinstance(value, str) and (len(value) > 512 or any(ord(char) < 32 for char in value))):
                    raise GateError("Component metadata fields must be bounded scalar values.")
                item[field] = value
            identities = (("databaseName", "projectFolder", "projectName", "packageName") if name == "ssisPackages" else
                ("databaseName", "folderName", "environmentName") if name == "ssisEnvironments" else
                ("databaseName", "projectFolder", "projectName", "environmentName") if name == "ssisReferences" else
                ("databaseName",) if name in ("databaseFeatures", "externalSources", "assemblies", "externalLibraries") else (
                ("kind", "instance") if name == "installedFeatures" else
                ("jobId", "subsystem") if name == "agentSteps" else ("name",)))
            if any(not _plain(item[field], 256) for field in identities):
                raise GateError("A component observation lacks a required metadata identity.")
            if name == "ssisPackages" and any(type(item[field]) is not int or item[field] < 0 for field in (
                    "projectFormatVersion", "packageFormatVersion", "versionMajor", "versionMinor", "versionBuild")):
                raise GateError("SSIS package format/version observations require explicit nonnegative integers.")
            if name == "ssisReferences" and (item["referenceType"] not in ("A", "R")
                    or item["referenceType"] == "A" and not _plain(item["environmentFolder"], 128)):
                raise GateError("SSIS environment references require a recorded relative or absolute binding.")
            if name == "databaseFeatures":
                if item["status"] not in ("captured", "permission_denied", "error", "unavailable", "budget_exhausted"):
                    raise GateError("Invalid per-database component collection status.")
                if item["status"] == "captured" and any(type(item[field]) is not int or item[field] < 0 for field in (
                        "ssisCatalog", "reportCatalog", "mdsCatalog", "dqsCatalog", "fullTextCatalogs",
                        "clrAssemblies", "externalLibraries", "externalLanguages")):
                    raise GateError("Captured database feature markers require explicit nonnegative counts.")
            safe["rows"].append(item)
        if safe["status"] not in ("captured", "partial") and safe["rows"]:
            raise GateError("An unsuccessful component section cannot claim successful metadata rows.")
        sections[name] = safe
    return {"schemaVersion": 1, "scope": dict(scope), "capturedAtUtc": raw["capturedAtUtc"],
            "completedAtUtc": raw["completedAtUtc"], "sections": sections,
            "limitations": NOTICE}


def _selected(run, post=False):
    stages = run.get("stages", {})
    containers = ([stages.get("validate", {}).get("details", {})] if post else [
        run.get("baseline") or {}, stages.get("prepare", {}).get("details", {}).get("baseline") or {},
        stages.get("assess", {}).get("details", {}).get("observed") or {}])
    for container in containers:
        if isinstance(container, dict) and "componentInventory" in container:
            try:
                inventory = normalize_inventory(container["componentInventory"], run, container.get("version"))
                encoded = json.dumps(inventory, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
                return inventory, hashlib.sha256(encoded).hexdigest(), None
            except GateError as error:
                return None, None, str(error)
    return None, None, "No recorded post-upgrade component inventory." if post else "No recorded pre-upgrade component inventory."


def _scope_issues(inventory):
    if inventory is None:
        return ["No bound component inventory was captured."]
    sections = inventory["sections"]
    issues = [f"{name}: status {section['status']}, truncated {section['truncated']}, collection errors {len(section['errors'])}."
              for name, section in sections.items()
              if section["status"] != "captured" or section["truncated"] or section["errors"]]
    databases = sections["databases"]["rows"]
    features = sections["databaseFeatures"]["rows"]
    names = [row["name"] for row in databases]
    observed = [row["databaseName"] for row in features]
    if ("master" not in names or not all(_plain(name, 128) for name in names) or len(set(names)) != len(names)
            or set(names) != set(observed) or len(observed) != len(names)
            or any(row["status"] != "captured" for row in features)):
        issues.append("Database feature coverage is missing, duplicated, offline or unsuccessful for part of the recorded database inventory.")
    props = {row["name"]: row["value"] for row in sections["serverProperties"]["rows"]}
    missing = [name for name in ("IsFullTextInstalled", "IsPolyBaseInstalled", "IsAdvancedAnalyticsInstalled",
                                 "clr enabled", "external scripts enabled")
               if type(props.get(name)) is not int or props[name] not in (0, 1)]
    if missing:
        issues.append("Required installation/configuration markers are not captured: " + ", ".join(missing))
    visibility = [row["value"] for row in sections["serverProperties"]["rows"] if row["name"] == "MetadataSysadmin"]
    if len(visibility) != 1 or type(visibility[0]) is not int or visibility[0] != 1:
        issues.append("Complete SQL metadata visibility is not proven; row-filtered/limited results cannot establish absence.")
    if any(row["databaseName"] not in names for section in (
            "externalSources", "assemblies", "externalLibraries", "ssisPackages", "ssisEnvironments", "ssisReferences")
           for row in sections[section]["rows"]):
        issues.append("Per-database component metadata references a database outside the captured inventory.")
    engines = [row for row in sections["installedFeatures"]["rows"] if row["kind"] == "SQL"
               and str(row["instance"]).casefold() == inventory["scope"]["instanceName"].casefold()]
    if (len(engines) != 1 or not _plain(engines[0]["features"])
            or not (_plain(engines[0]["version"]) or _plain(engines[0]["patchLevel"]))):
        issues.append("The bound SQL instance's installed feature list or registry version is missing or ambiguous.")
    return issues


def _signals(inventory):
    if inventory is None:
        return {key: [] for key in POLICIES}
    sections = inventory["sections"]
    rows = lambda name: sections[name]["rows"]
    signals = {key: [] for key in POLICIES}
    def add(key, section, selected):
        for row in selected:
            signals[key].append({"section": section, "row": row})
    for row in rows("services"):
        name = str(row.get("name") or "").lower()
        for key, pattern in (("ssis", r"msdts|ssisscaleout"), ("ssrs", r"reportserver|reportingservices"),
                             ("ssas", r"msolap|msmd"), ("polybase", r"polybase"), ("ml", r"launchpad"),
                             ("fulltext", r"sqlfdlauncher|msftesql")):
            if re.search(pattern, name):
                add(key, "services", [row])
    for row in rows("installedFeatures"):
        kind = str(row.get("kind") or "").upper()
        text = str(row.get("features") or "").upper()
        for key, matched in (("ssis", kind == "SSIS" or "IS_SERVER" in text),
                             ("ssrs", kind == "RS"), ("ssas", kind == "OLAP"),
                             ("dqs", bool(re.search(r"(?:SQL_)?DQ(?:_ADV)?(?:[,\s;]|$)", text))),
                             ("mds", "MDS" in text), ("replication", "REPL" in text)):
            if matched:
                add(key, "installedFeatures", [row])
    for row in rows("databaseFeatures"):
        for key, field in (("ssis", "ssisCatalog"), ("ssrs", "reportCatalog"), ("dqs", "dqsCatalog"),
                           ("mds", "mdsCatalog"), ("fulltext", "fullTextCatalogs"), ("clr", "clrAssemblies"),
                           ("ml", "externalLibraries")):
            if row.get(field) is True or type(row.get(field)) is int and row[field] > 0:
                add(key, "databaseFeatures", [row])
        if type(row.get("externalLanguages")) is int and row["externalLanguages"] > 0:
            add("ml", "databaseFeatures", [row])
    for row in rows("serverProperties"):
        if row.get("value") == 1:
            for key, prop in (("polybase", "IsPolyBaseInstalled"), ("ml", "IsAdvancedAnalyticsInstalled"),
                              ("ml", "external scripts enabled"), ("fulltext", "IsFullTextInstalled"), ("clr", "clr enabled")):
                if row.get("name") == prop:
                    add(key, "serverProperties", [row])
    for row in rows("agentSteps"):
        subsystem = row.get("subsystem")
        if subsystem != "TSQL":
            add("agent-integrations", "agentSteps", [row])
        if subsystem == "SSIS":
            add("ssis", "agentSteps", [row])
        if subsystem in ("ANALYSISCOMMAND", "ANALYSISQUERY"):
            add("ssas", "agentSteps", [row])
        if subsystem in ("Distribution", "LogReader", "Merge", "QueueReader", "Snapshot"):
            add("replication", "agentSteps", [row])
    add("replication", "databases", [row for row in rows("databases") if any(
        row.get(field) in (True, 1) for field in ("isPublished", "isSubscribed", "isMergePublished", "isDistributor"))])
    for name, key in (("externalSources", "polybase"), ("assemblies", "clr"), ("externalLibraries", "ml"),
                      ("linkedServers", "providers"), ("oledbProviders", "providers"), ("odbcDrivers", "providers"),
                      ("loadedModules", "thirdparty"), ("ssisPackages", "ssis"), ("ssisEnvironments", "ssis"),
                      ("ssisReferences", "ssis")):
        add(key, name, rows(name))
    return signals


def coverage_view(run, reviews=()):
    inventory, digest, error = _selected(run)
    post, post_digest, post_error = _selected(run, post=True)
    scope_issues, post_scope_issues = _scope_issues(inventory), _scope_issues(post)
    complete, post_complete = not scope_issues, not post_scope_issues
    signals, after = _signals(inventory), _signals(post)
    target = run.get("targetBuild")
    major = int(target.split(".")[0]) if isinstance(target, str) and re.fullmatch(r"\d{2}\.\d+\.\d+\.\d+", target) else None
    blockers = []
    if major is not None and major >= 17:
        for key in ("dqs", "mds"):
            if signals[key] or after[key]:
                blockers.append({"id": f"{key}-removed-sql2025", "componentId": key,
                                 "message": f"{POLICIES[key][0]} is removed in SQL Server 2025 and later. This is a documented rule applied to detected metadata, not a reproduced native Setup failure.",
                                 "source": RULE_SOURCE})
    if major is not None and major >= 16 and any(
            row.get("type") == "HADOOP" for snapshot in (inventory, post) if snapshot
            for row in snapshot["sections"]["externalSources"]["rows"]):
        blockers.append({"id": "hadoop-removed-sql2022", "componentId": "polybase",
                         "message": "TYPE=HADOOP external sources are unsupported in SQL Server 2022 and later.",
                         "source": RULE_SOURCE})
    applicable = {}
    for record in reviews:
        if (record.get("inventoryDigest") == digest and record.get("targetBuild") == target
                and (record.get("phase") != "validation" or record.get("postInventoryDigest") == post_digest)):
            applicable[(record["componentId"], record["phase"])] = record
    components, upgrade_reasons, acceptance_reasons = [], [], []
    if not complete:
        upgrade_reasons.append("Required pre-upgrade metadata scope is incomplete or missing; operator text cannot replace observations.")
        upgrade_reasons.extend(scope_issues)
    if major is None:
        upgrade_reasons.append("A valid immutable target build is required.")
    if not post_complete:
        acceptance_reasons.append("Required post-upgrade metadata scope is incomplete or missing.")
        acceptance_reasons.extend(post_scope_issues)
    for key, (name, required, plan, recovery, validation) in POLICIES.items():
        required_complete = inventory is not None and all(
            inventory["sections"][section]["status"] == "captured" and not inventory["sections"][section]["truncated"]
            for section in required)
        detection = "detected" if signals[key] else "not_detected" if required_complete and complete else "unknown"
        records = {phase: applicable.get((key, phase)) for phase in PHASE_FIELDS}
        if signals[key]:
            for phase in ("plan", "recovery"):
                if not records[phase] or records[phase]["decision"] != "reviewed":
                    upgrade_reasons.append(f"{name}: current-inventory {phase} owner record is required.")
        needs_test = bool(signals[key] or after[key])
        if needs_test and (not records["validation"] or records["validation"]["decision"] != "tested"):
            acceptance_reasons.append(f"{name}: inventory-pair-bound operator test/acceptance evidence is required.")
        before_rows = {json.dumps(item, sort_keys=True) for item in signals[key]}
        after_rows = {json.dumps(item, sort_keys=True) for item in after[key]}
        components.append({"id": key, "name": name, "detection": detection, "signals": signals[key][:30],
                           "postSignals": after[key][:30], "observationLimit": 30,
                           "preSignalCount": len(signals[key]), "postSignalCount": len(after[key]),
                           "signalDisplayTruncated": len(signals[key]) > 30 or len(after[key]) > 30,
                           "comparison": "not_recorded" if inventory is None or post is None else
                           "same_bounded_metadata" if before_rows == after_rows else "metadata_changed",
                           "differentPreRows": len(before_rows - after_rows) if post is not None else None,
                           "differentPostRows": len(after_rows - before_rows) if post is not None else None,
                           "assessment": "known_blocker" if any(item["componentId"] == key for item in blockers) else
                           "review_required" if signals[key] else detection,
                           "plan": plan, "recovery": recovery, "validation": validation,
                           "ownerRecords": records, "testRequired": needs_test})
    upgrade_reasons += [item["message"] for item in blockers]
    acceptance_reasons += upgrade_reasons
    upgrade_reasons = list(dict.fromkeys(upgrade_reasons))
    acceptance_reasons = list(dict.fromkeys(acceptance_reasons))
    return {"schemaVersion": 1, "runId": run.get("id"), "targetBuild": target,
            "inventory": inventory, "inventoryDigest": digest, "inventoryError": error,
            "postInventory": post, "postInventoryDigest": post_digest, "postInventoryError": post_error,
            "scopeComplete": complete, "postScopeComplete": post_complete,
            "scopeIssues": scope_issues, "postScopeIssues": post_scope_issues,
            "knownBlockers": blockers, "components": components,
            "upgradeAllowed": not upgrade_reasons, "upgradeReasons": upgrade_reasons,
            "validationAccepted": not acceptance_reasons, "acceptanceReasons": acceptance_reasons,
            "notice": NOTICE}


def component_context(view):
    return {"inventoryDigest": view["inventoryDigest"], "postInventoryDigest": view["postInventoryDigest"],
            "capturedAtUtc": view["inventory"]["capturedAtUtc"] if view["inventory"] else None,
            "postCapturedAtUtc": view["postInventory"]["capturedAtUtc"] if view["postInventory"] else None,
            "targetBuild": view["targetBuild"], "scopeComplete": view["scopeComplete"],
            "knownBlockers": view["knownBlockers"], "notice": NOTICE,
            "components": [{"id": item["id"], "detection": item["detection"], "assessment": item["assessment"],
                            "observedSignalsShown": len(item["signals"]), "maxSignalsShown": 30,
                            "preSignalCount": item["preSignalCount"], "postSignalCount": item["postSignalCount"],
                            "signalDisplayTruncated": item["signalDisplayTruncated"],
                            "comparison": item["comparison"],
                            "operatorAttestations": {phase: record["decision"] if record else "not_recorded"
                                                     for phase, record in item["ownerRecords"].items()},
                            "operatorRecordIds": {phase: record.get("id") if record else None
                                                  for phase, record in item["ownerRecords"].items()}}
                           for item in view["components"]]}


def validation_resolved(run, view):
    validation = run.get("stages", {}).get("validate", {})
    checks = validation.get("checks", [])
    gate = validation.get("details", {}).get("componentValidationGate", {})
    ids = gate.get("nativeCheckIds")
    additional_ids = gate.get("additionalCheckIds", [])
    required = {"live-target-build", "database-integrity", "smoke-transaction", "instance-identity",
                "component-post-inventory-scope"}
    if (gate.get("schemaVersion") != 1 or gate.get("nativeChecksPassed") is not True
            or not isinstance(ids, list) or not all(isinstance(item, str) for item in ids)
            or not isinstance(additional_ids, list) or any(item != "approved-application-tests" for item in additional_ids)
            or len(set(additional_ids)) != len(additional_ids)
            or not required.issubset(ids) or len({item.get("id") for item in checks}) != len(checks)
            or {item.get("id") for item in checks} != {*ids, *additional_ids, "component-test-acceptance"}):
        return False
    failures = [item["id"] for item in checks if item.get("status") != "pass"]
    return (validation.get("status") == "blocked" and bool(checks) and failures == ["component-test-acceptance"]
            and view["validationAccepted"])


class ComponentCoverage:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS component_reviews
                       (id TEXT PRIMARY KEY,run_id TEXT NOT NULL,created TEXT NOT NULL,record TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS retain_component_review_run
                       BEFORE DELETE ON runs WHEN EXISTS (SELECT 1 FROM component_reviews WHERE run_id=OLD.id)
                       BEGIN SELECT RAISE(ABORT,'Run retains component owner evidence'); END""")

    def _records(self, db, run_id):
        return [json.loads(row["record"]) for row in db.execute(
            "SELECT record FROM component_reviews WHERE run_id=? ORDER BY created,rowid", (run_id,))]

    def for_run(self, run):
        with self.store.connect() as db:
            records = self._records(db, run["id"])
        view = coverage_view(run, records)
        reason = self._reason(run)
        view.update(reviewAllowed=reason is None, reviewUnavailableReason=reason,
                    reviewHistory=records[-100:], reviewHistoryCount=len(records), reviewHistoryTruncated=len(records) > 100)
        return view

    def get(self, run_id):
        return self.for_run(self.store.get(run_id))

    @staticmethod
    def _reason(run):
        if run.get("kind") == "target-instance-upgrade-v1" and not (
                run.get("archived") or run.get("closeout") or "previewSnapshot" in run or run.get("recovery")):
            from targets import assignment
            try:
                assignment(run)
            except GateError as error:
                return str(error)
            return None
        if run.get("archived") or run.get("closeout") or "previewSnapshot" in run or run.get("kind") != "instance-upgrade-v1" or run.get("recovery"):
            return "Archived, imported or reset historical records cannot append component owner records."
        if run.get("source") != SOURCE:
            return "Only the fixed owned native pilot accepts component owner records."
        if run.get("targets") != [{"server": SOURCE, "instance": "MSSQLSERVER"}]:
            return "Component owner evidence requires the unchanged fixed pilot/default-instance binding."
        return None

    def review(self, run_id, body, operator):
        fields = {"componentId", "phase", "inventoryDigest", "targetBuild", "owner", "decision", "evidence"}
        if not isinstance(body, dict) or set(body) not in (fields, fields | {"postInventoryDigest"}):
            raise GateError("Supply one component, phase, immutable inventory/target binding, owner, decision and evidence references.")
        key, phase = body["componentId"], body["phase"]
        if not isinstance(key, str) or key not in POLICIES or not isinstance(phase, str) or phase not in PHASE_FIELDS:
            raise GateError("Select exactly one known component and review phase; blanket approval is not supported.")
        if not _plain(body["owner"], 128):
            raise GateError("Record a responsible component owner.")
        decisions = ("tested", "blocked") if phase == "validation" else ("reviewed", "blocked")
        if body["decision"] not in decisions:
            raise GateError("Select an explicit supported operator decision, not a compatibility override.")
        evidence = body["evidence"]
        if (not isinstance(evidence, dict) or set(evidence) != PHASE_FIELDS[phase]
                or any(not _plain(value, 256) for value in evidence.values())):
            raise GateError("Provide every phase-specific scope/plan/recovery/test reference as bounded plain text; never include secrets.")
        if any(re.search(r"(?i)(?:password|pwd|token|secret|sig)\s*[:=]|-----BEGIN", value) for value in evidence.values()):
            raise GateError("Use secret-safe document references, not credentials, tokens or key material.")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.store._locked_run(db, run_id)
            reason = self._reason(run)
            if reason:
                raise GateError(reason)
            if db.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone():
                raise GateError("A controller job is running; append owner evidence only at a stable recorded boundary.")
            records = self._records(db, run_id)
            view = coverage_view(run, records)
            if not view["inventoryDigest"] or body["inventoryDigest"] != view["inventoryDigest"] or body["targetBuild"] != view["targetBuild"]:
                raise GateError("Inventory/target binding changed or is missing; reload recorded observations.")
            if phase == "validation":
                if not view["postInventoryDigest"] or body.get("postInventoryDigest") != view["postInventoryDigest"]:
                    raise GateError("Validation records require the exact recorded pre/post inventory pair.")
            elif "postInventoryDigest" in body:
                raise GateError("Only a validation record can bind post-upgrade inventory.")
            if len(records) >= 2000:
                raise GateError("The bounded component review journal is full; retain it and start a separately scoped run.")
            item = view["components"][list(POLICIES).index(key)]
            if item["detection"] != "detected" and not (phase == "validation" and item["postSignals"]):
                raise GateError("This component has no recorded detection signal; missing observations cannot be attested into existence.")
            record = {**body, "id": uuid.uuid4().hex, "runId": run_id, "createdAt": now(),
                      "recordType": "operator-attestation", "operator": str(operator or "authenticated-operator")[:128],
                      "notice": "Reference-backed operator record only; not an automated verification or target compatibility certification."}
            db.execute("INSERT INTO component_reviews VALUES(?,?,?,?)",
                       (record["id"], run_id, record["createdAt"], json.dumps(record)))
        return self.get(run_id)


def register_components(app, service):
    app.extensions["components"] = service

    @app.get("/api/runs/<run_id>/components")
    def components(run_id):
        return jsonify(service.get(run_id))

    @app.post("/api/runs/<run_id>/components/reviews")
    def component_review(run_id):
        request.max_content_length = 8192
        operator = request.authorization.username if request.authorization else "local-operator"
        return jsonify(service.review(run_id, request.get_json(), operator)), 201
