"""Read-only Arc feature configuration, never readiness or recoverability approval."""
import copy
import re
import time

import requests
from azure.core.exceptions import ClientAuthenticationError

from azure_reads import AzureReads
from factory import GateError, now
from monitoring import _id
from machine_configuration import observation as dbatools_observation

SQL_API = "2026-01-01"
NOTICE = ("Configuration observations only, not verified operation, ingestion, backup success, restore "
          "recoverability, licensing entitlement or upgrade approval. Null/omitted settings remain unknown; "
          "no portal defaults are inferred. No features, scans, backups or guest commands are enabled or run.")
SQL_FEATURES = (
    ("bpa", "SQL best practices assessment"),
    ("backup", "Arc automated SQL backups"),
    ("sql-monitoring", "SQL performance monitoring"),
    ("connections", "SQL client connection history"),
    ("migration", "Azure migration assessment"),
    ("sql-defender", "Reported SQL Defender status"),
)
HOST_FEATURES = (
    ("sql-extension", "Azure extension for SQL Server"),
    ("ama", "Azure Monitor Agent"),
    ("cti", "Change Tracking and Inventory extension"),
    ("defender-extension", "Defender for SQL extension"),
    ("data-collection", "Associated data collection rules"),
    ("patching", "Periodic update assessment"),
    ("agent-upgrade", "Arc agent automatic upgrade"),
    ("esu", "Extended Security Updates profile"),
    ("guest-configuration", "Machine configuration / native inventory"),
    ("defender-plan", "Subscription Defender for SQL plan"),
    ("dbatools-audit", "dbatools custom Machine Configuration audit"),
)
STREAMS = {"Microsoft-Perf", "Microsoft-InsightsMetrics", "Microsoft-Event", "Microsoft-Syslog",
           "Microsoft-OtelPerfMetrics", "Microsoft-ConfigurationData", "Microsoft-ConfigurationDataV2",
           "Microsoft-ConfigurationChange", "Microsoft-ConfigurationChangeV2"}


def _text(value):
    if not isinstance(value, str):
        return None
    if re.search(r"(?i)(password|pwd|accountkey|sig|client_secret|authorization)\s*[:=]|bearer\s+\S+", value):
        return "[Sensitive metadata omitted]"
    return value[:160]


def _object(value):
    return value if isinstance(value, dict) else {}


def _flag(parent, key):
    if key not in parent:
        return "not-returned"
    value = parent[key]
    if value is None:
        return "not-reported"
    enabled = _object(value).get("enabled")
    return ("enabled" if enabled else "disabled") if type(enabled) is bool else "unknown"


def _row(key, title, state="unknown", facts=None, limits="", eligibility=None):
    return {"id": key, "title": title, "state": state, "facts": facts or {},
            "eligibility": eligibility or {"state": "not-evaluated", "reasons": []},
            "limitations": limits}


def _eligibility(properties, os_name, feature):
    reasons = []
    license_type = properties.get("licenseType")
    if license_type in ("Free", "LicenseOnly"):
        reasons.append("Reported instance licenseType is not Paid/PAYG; required feature licensing is not established.")
    if os_name and "linux" in os_name.casefold() and feature in ("bpa", "sql-monitoring", "connections"):
        reasons.append("This feature requires Windows.")
    if feature == "sql-monitoring" and properties.get("edition") not in (None, "Standard", "Enterprise"):
        reasons.append("SQL performance monitoring requires a supported Standard/Enterprise edition.")
    return {"state": "ineligible" if reasons else "prerequisites-unverified",
            "reasons": reasons or ["License declaration alone does not establish version, extension, network, guest permissions or entitlement."]}


class ArcFeatures:
    def __init__(self, azure):
        self.reader = AzureReads(azure, time.monotonic() + 45)
        self.cache, self.errors = {}, []
        self.reads = 0

    def _read(self, path, listing=False):
        if path in self.cache:
            return self.cache[path]
        try:
            if self.reads >= 80:
                raise GateError("Arc feature inventory reached its 80-resource read limit; remaining configuration is unknown.")
            self.reads += 1
            result = self.reader.list(path) if listing else self.reader.get(path)
        except (GateError, requests.RequestException, ClientAuthenticationError, ValueError, TypeError) as error:
            message = str(error) if isinstance(error, GateError) else (
                "Arc configuration read failed (" + type(error).__name__ + "); check scoped permissions/connectivity.")
            self.errors.append({"resource": path.split("?")[0], "message": message})
            result = None
        self.cache[path] = result
        return result

    def _get_resource(self, resource_id, version):
        result = self._read(resource_id + "?api-version=" + version)
        if result is not None and str(result.get("id", "")).casefold() != resource_id.casefold():
            self.errors.append({"resource": resource_id, "message": "Arc configuration response identity mismatch."})
            return None
        return result

    def sql(self, item):
        identity, machine = item.get("id"), item.get("machineResourceId")
        result = {"sourceResourceId": identity, "apiVersion": SQL_API, "features": [], "errors": []}
        before = len(self.errors)
        if not (_id(identity, "Microsoft.AzureArcData/sqlServerInstances")
                and _id(machine, "Microsoft.HybridCompute/machines")
                and identity.split("/")[2].casefold() == machine.split("/")[2].casefold()):
            result["errors"].append("No valid exact Engine/machine identity; configuration was not queried.")
            result["features"] = [_row(key, title) for key, title in SQL_FEATURES]
            return result
        engine = self._get_resource(identity, SQL_API)
        properties = _object((engine or {}).get("properties"))
        if engine is not None and (
                str(properties.get("containerResourceId", "")).casefold() != machine.casefold()
                or properties.get("instanceName") != item.get("instanceName")
                or properties.get("serviceType") != "Engine"):
            self.errors.append({"resource": identity, "message": "Current Engine/machine/instance binding differs from inventory."})
            engine = None
        if engine is None:
            result["features"] = [_row(key, title) for key, title in SQL_FEATURES]
        else:
            result["reportedLicenseType"] = _text(properties.get("licenseType"))
            result["reportedEdition"] = _text(properties.get("edition"))
            for key, title, field in (
                    ("bpa", SQL_FEATURES[0][1], "bestPracticesAssessment"),
                    ("sql-monitoring", SQL_FEATURES[2][1], "monitoring"),
                    ("connections", SQL_FEATURES[3][1], "clientConnection")):
                value = _object(properties.get(field))
                facts = {"settingReturned": field in properties, "enabled": value.get("enabled")
                         if type(value.get("enabled")) is bool else None}
                if key == "bpa":
                    schedule = _object(value.get("schedule"))
                    cron = _object(schedule.get("cronTrigger"))
                    facts.update(scheduleEnabled=schedule.get("enabled") if type(schedule.get("enabled")) is bool else None,
                                 schedule={name: _text(cron.get(name)) for name in ("expression", "startTime", "timeZone")})
                result["features"].append(_row(key, title, _flag(properties, field), facts,
                    "Configured is not proof of a completed report, ingested telemetry or working collection. "
                    "BPA is not target-version upgrade compatibility assessment.",
                    _eligibility(properties, item.get("os"), key)))
            policy = properties.get("backupPolicy")
            retention = _object(policy).get("retentionPeriodDays")
            state = ("not-returned" if "backupPolicy" not in properties else "not-reported" if policy is None else "unknown")
            if type(retention) is int and 0 <= retention <= 35:
                state = "enabled" if retention else "disabled"
            facts = {name: _object(policy).get(name) if type(_object(policy).get(name)) is int else None
                     for name in ("retentionPeriodDays", "fullBackupDays", "differentialBackupHours", "transactionLogBackupMinutes")}
            result["features"].insert(1, _row("backup", SQL_FEATURES[1][1], state, facts,
                "Instance-level Arc policy only. Database overrides, SQL Agent/third-party/Azure Backup coverage, "
                "backup completion, retention availability, keys and a successful restore are not checked. "
                "No returned Arc policy does not prove the databases lack other backups.",
                _eligibility(properties, item.get("os"), "backup")))
            migration = _object(properties.get("migration"))
            assessment = _object(migration.get("assessment"))
            result["features"].append(_row("migration", SQL_FEATURES[4][1], _flag(migration, "assessment"),
                {"assessmentUploadTime": _text(assessment.get("assessmentUploadTime")),
                 "recommendationGeneratedAt": _text(assessment.get("targetRecommendationGenerationTime"))},
                "Azure migration readiness is separate from BPA and in-place SQL version compatibility. Enabled is not completion."))
            result["features"].append(_row("sql-defender", SQL_FEATURES[5][1],
                "reported" if properties.get("azureDefenderStatus") not in (None, "Unknown") else "unknown",
                {"reportedStatus": _text(properties.get("azureDefenderStatus")),
                 "statusUpdatedAt": _text(properties.get("azureDefenderStatusLastUpdated"))},
                "An installed extension or subscription plan is not verified per-instance protection or a vulnerability scan."))
        result["errors"].extend(error["message"] for error in self.errors[before:])
        return result

    def host(self, item):
        identity = item.get("id")
        result = {"sourceResourceId": identity, "apiVersion": "2024-07-10", "features": [], "errors": []}
        before = len(self.errors)
        if not _id(identity, "Microsoft.HybridCompute/machines"):
            result["errors"].append("No valid full Arc machine identity; configuration was not queried.")
            result["features"] = [_row(key, title) for key, title in HOST_FEATURES]
            return result
        machine = self._get_resource(identity, "2024-07-10")
        properties = _object((machine or {}).get("properties"))
        extensions = self._read(identity + "/extensions?api-version=2024-07-10", True)
        for key, title, publisher, types in (
                ("sql-extension", HOST_FEATURES[0][1], "Microsoft.AzureData", ("WindowsAgent.SqlServer", "LinuxAgent.SqlServer")),
                ("ama", HOST_FEATURES[1][1], "Microsoft.Azure.Monitor", ("AzureMonitorWindowsAgent", "AzureMonitorLinuxAgent")),
                ("cti", HOST_FEATURES[2][1], "Microsoft.Azure.ChangeTrackingAndInventory", ("ChangeTracking-Windows", "ChangeTracking-Linux")),
                ("defender-extension", HOST_FEATURES[3][1], "Microsoft.Azure.AzureDefenderForSQL",
                 ("AdvancedThreatProtection.Windows", "AdvancedThreatProtection.Linux"))):
            found = [_object(row.get("properties")) for row in extensions or []
                     if _object(row.get("properties")).get("publisher", "").casefold() == publisher.casefold()
                     and _object(row.get("properties")).get("type") in types]
            facts = {"extensions": [{"type": _text(value.get("type")), "state": _text(value.get("provisioningState")),
                                    "version": _text(value.get("typeHandlerVersion")),
                                    "automaticUpgrade": value.get("enableAutomaticUpgrade")
                                    if type(value.get("enableAutomaticUpgrade")) is bool else None} for value in found]}
            if key == "sql-extension":
                facts["assessmentWorkspaceObserved"] = None if extensions is None else any(
                    _id(_object(_object(value.get("settings")).get("AssessmentSettings")).get("WorkspaceResourceId"),
                        "Microsoft.OperationalInsights/workspaces") for value in found)
                facts["assessmentSettingScope"] = "Host extension metadata, not proof BPA is enabled for every SQL instance."
                facts["reportedHostLicenseTypes"] = [_text(_object(value.get("settings")).get("LicenseType")) for value in found]
            state = "unknown" if extensions is None else "not-observed" if not found else (
                "provisioned" if all(value.get("provisioningState") == "Succeeded" for value in found) else "not-ready")
            result["features"].append(_row(key, title, state, facts,
                "Provisioning is not feature operation, data ingestion, entitlement or complete machine inventory."))
        associations = self._read(identity + "/providers/Microsoft.Insights/dataCollectionRuleAssociations?api-version=2024-03-11", True)
        rules = {}
        for row in associations or []:
            rule = _object(row.get("properties")).get("dataCollectionRuleId")
            if rule and _id(rule, "Microsoft.Insights/dataCollectionRules"):
                rules[rule.casefold()] = rule
            elif rule:
                self.errors.append({"resource": identity, "message": "Invalid associated DCR identity."})
        observed = []
        if len(rules) > 4:
            self.errors.append({"resource": identity, "message": "Only the first four associated DCRs were inspected."})
        for rule_id in sorted(rules.values())[:4]:
            rule = self._get_resource(rule_id, "2023-03-11")
            if rule is None:
                continue
            values = _object(rule.get("properties"))
            streams = {stream for flow in values.get("dataFlows", []) for stream in flow.get("streams", [])}
            destinations = _object(values.get("destinations"))
            observed.append({"resourceId": rule_id, "state": _text(values.get("provisioningState")),
                             "declaredStreams": sorted(streams & STREAMS), "otherStreamCount": len(streams - STREAMS),
                             "logAnalyticsDestination": bool(destinations.get("logAnalytics")),
                             "azureMonitorWorkspaceDestination": bool(destinations.get("monitoringAccounts"))})
        result["features"].append(_row("data-collection", HOST_FEATURES[4][1],
            "unknown" if associations is None else "reported" if observed else "not-observed",
            {"rules": observed, "associatedRuleCount": len(rules)},
            "Declared routes only. AMA/CTI, Log Analytics and Azure Monitor workspace metrics are distinct; ingestion is not checked."))
        windows = _object(_object(properties.get("osProfile")).get("windowsConfiguration"))
        linux = _object(_object(properties.get("osProfile")).get("linuxConfiguration"))
        mode = _object((windows or linux).get("patchSettings")).get("assessmentMode")
        result["features"].append(_row("patching", HOST_FEATURES[5][1],
            "enabled" if mode == "AutomaticByPlatform" else "reported" if mode else "unknown",
            {"assessmentMode": _text(mode)},
            "No patch scan is initiated. Missing updates, reboot state and maintenance/dynamic-scope schedules are not verified."))
        automatic = _object(properties.get("agentUpgrade")).get("enableAutomaticUpgrade")
        result["features"].append(_row("agent-upgrade", HOST_FEATURES[6][1],
            ("enabled" if automatic else "disabled") if type(automatic) is bool else "unknown",
            {"agentVersion": _text(properties.get("agentVersion"))},
            "Arc agent upgrades and individual extension upgrades are separate settings."))
        esu = _object(_object(properties.get("licenseProfile")).get("esuProfile"))
        result["features"].append(_row("esu", HOST_FEATURES[7][1], "reported" if esu else "unknown",
            {name: _text(esu.get(name)) for name in ("esuEligibility", "esuKeyState", "licenseAssignmentState")},
            "Eligibility/assignment metadata does not prove ESU patch installation or license entitlement."))
        assignments = self._read(identity + "/providers/Microsoft.GuestConfiguration/guestConfigurationAssignments?api-version=2024-04-05", True)
        native = [_object(row.get("properties")) for row in assignments or [] if (
            row.get("name") == "MachineInventoryFeature"
            or _object(_object(row.get("properties")).get("guestConfiguration")).get("name") == "MachineInventoryFeature")]
        result["features"].append(_row("guest-configuration", HOST_FEATURES[8][1],
            "unknown" if assignments is None else "reported" if assignments else "not-observed",
            {"assignmentCount": None if assignments is None else len(assignments),
             "nonCompliantCount": None if assignments is None else sum(
                 _object(row.get("properties")).get("complianceStatus") == "NonCompliant" for row in assignments),
             "nativeMachineInventory": [{"complianceStatus": _text(row.get("complianceStatus")),
                                         "provisioningState": _text(row.get("provisioningState"))} for row in native]},
            "Native machine inventory is distinct from CTI. Policy compliance does not establish SQL upgrade readiness."))
        result["features"].append(dbatools_observation(identity, assignments, properties, self._read, self.errors))
        pricing_id = "/subscriptions/" + identity.split("/")[2] + "/providers/Microsoft.Security/pricings/SqlServerVirtualMachines"
        pricing = self._get_resource(pricing_id, "2024-01-01")
        plan = _object((pricing or {}).get("properties"))
        result["features"].append(_row("defender-plan", HOST_FEATURES[9][1],
            "reported" if pricing else "unknown",
            {name: _text(plan.get(name)) for name in ("pricingTier", "resourcesCoverageStatus")},
            "Subscription-level declaration only, not verified protection for this machine or SQL instance."))
        result["errors"].extend(error["message"] for error in self.errors[before:])
        return result

    def inventory(self, inventory):
        result = copy.deepcopy(inventory)
        for name, limit, collect, definitions in (
                ("instances", 30, self.sql, SQL_FEATURES), ("machines", 20, self.host, HOST_FEATURES)):
            for index, item in enumerate(result.get(name, [])):
                if index >= limit or time.monotonic() >= self.reader.deadline:
                    item["arcFeatures"] = {"features": [_row(key, title) for key, title in definitions],
                                           "errors": ["Arc feature collection limit reached; configuration remains unknown."]}
                else:
                    try:
                        item["arcFeatures"] = collect(item)
                    except (GateError, ValueError, TypeError, AttributeError) as error:
                        message = "Arc feature metadata could not be interpreted (" + type(error).__name__ + "); configuration remains unknown."
                        self.errors.append({"resource": item.get("id"), "message": message})
                        item["arcFeatures"] = {"features": [_row(key, title) for key, title in definitions],
                                               "errors": [message]}
        hosts = {item["id"].casefold(): item for item in result.get("machines", [])
                 if _id(item.get("id"), "Microsoft.HybridCompute/machines")}
        for item in result.get("instances", []):
            host = hosts.get(str(item.get("machineResourceId", "")).casefold())
            feature = next((row for row in (host or {}).get("arcFeatures", {}).get("features", [])
                            if row["id"] == "dbatools-audit"), None)
            item["dbatoolsAudit"] = copy.deepcopy(feature or _row(
                "dbatools-audit", "dbatools custom Machine Configuration audit",
                limits="No exact Arc host observation in this snapshot; no guest probe was run."))
        result["arcFeatureCollection"] = {
            "collectedAt": now(), "notice": NOTICE, "errors": self.errors, "resourceReads": self.reads,
            "status": "incomplete" if any(item.get("arcFeatures", {}).get("errors")
                                        for name in ("instances", "machines") for item in result.get(name, [])) else "collected",
            "limits": {"engines": 30, "machines": 20, "dcrsPerMachine": 4, "resourceReads": 80,
                       "maximumSeconds": 45, "listPages": 4, "listRows": 32, "responseBytes": 1024 * 1024}}
        return result
