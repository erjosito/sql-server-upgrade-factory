"""Interpret one versioned custom Audit report, never generic policy compliance."""
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote

NAME = "SqlUpgradeDbatoolsAudit"
VERSION = "1.0.0"
API = "2024-04-05"
REASON = "DbatoolsPresence:DbatoolsPresence:ObservationV1"
MAX_AGE_SECONDS = 24 * 60 * 60
LIMITS = (
    "Custom Windows x64 metadata audit of two Program Files module roots, not all-user inventory. "
    "Machine Configuration uses a package-isolated PowerShell context, not the executor account/runtime. "
    "Presence/approved-version metadata is not importability, SQL access or execution approval. "
    "Policy exemptions and feature enablement cannot be inferred from a missing guest assignment. "
    "Enablement requires separate scoped approval; see docs/machine-configuration-dbatools.md."
)


def _object(value):
    return value if isinstance(value, dict) else {}


def _versions(value):
    if (not isinstance(value, list) or len(value) > 32
            or any(not isinstance(item, str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,6}){1,3}", item)
                   for item in value) or len(set(value)) != len(value)):
        raise ValueError("Invalid bounded version metadata.")
    return value


def _payload(resources):
    if not isinstance(resources, list) or len(resources) > 32:
        raise ValueError("Invalid report resources.")
    observations = []
    for resource in resources:
        reasons = _object(resource).get("reasons", [])
        if not isinstance(reasons, list) or len(reasons) > 32:
            raise ValueError("Invalid report reasons.")
        for reason in reasons:
            reason = _object(reason)
            if reason.get("code") != REASON:
                continue
            phrase = reason.get("phrase")
            if not isinstance(phrase, str) or len(phrase) > 8192:
                raise ValueError("Invalid audit observation size.")
            observations.append(json.loads(phrase))
    if len(observations) != 1:
        raise ValueError("Exactly one custom observation is required; compliance alone is not module evidence.")
    value = observations[0]
    if not isinstance(value, dict) or value.get("schemaVersion") != "1" or value.get("packageVersion") != VERSION:
        raise ValueError("Unsupported custom observation schema/package.")
    if (value.get("roots") != ["ProgramFiles-WindowsPowerShell", "ProgramFiles-PowerShell"]
            or value.get("architecture") != "x64" or value.get("account") not in ("LocalSystem", "other")
            or not isinstance(value.get("runtimeVersion"), str)
            or not re.fullmatch(r"\d{1,6}(?:\.\d{1,6}){1,3}", value["runtimeVersion"])
            or type(value.get("complete")) is not bool):
        raise ValueError("Unsupported assessment context.")
    versions = _versions(value.get("versions"))
    approved = _versions(value.get("approvedVersions"))
    dependencies = _versions(value.get("dependencyVersions"))
    if not value["complete"]:
        state = "failed-assessment"
    elif not versions:
        state = "not-found-in-scope"
    elif approved and not set(versions).intersection(approved):
        state = "version-not-qualified"
    elif not dependencies:
        state = "dependencies-not-qualified"
    else:
        state = "present"
    facts = {key: value[key] for key in ("schemaVersion", "packageVersion", "roots", "architecture",
                                       "account", "runtimeVersion", "complete")}
    facts.update(versions=versions, approvedVersions=approved, dependencyVersions=dependencies,
                 qualification="approved-version metadata only" if approved else "no approved-version requirement")
    return state, facts


def observation(machine_id, assignments, machine_properties, read, errors, clock=None):
    """`read` is ArcFeatures' budgeted/cached ARM GET; assignments are its cached list."""
    facts = {"machineResourceId": machine_id, "packageName": NAME, "expectedPackageVersion": VERSION,
             "apiVersion": API, "maximumAgeSeconds": MAX_AGE_SECONDS,
             "agentConnection": machine_properties.get("status") if machine_properties.get("status")
             in ("Connected", "Disconnected", "Error") else "unknown"}
    row = {"id": "dbatools-audit", "title": "dbatools custom Machine Configuration audit",
           "state": "unknown", "facts": facts, "limitations": LIMITS,
           "eligibility": {"state": "prerequisites-unverified", "reasons": [
               "Approved Audit package, Arc agent health and scoped Azure read access required.",
               "Machine Configuration is a paid per-server add-on unless entitled; licensing is not verified."]}}

    def fail(message):
        errors.append({"resource": machine_id, "message": message})
        facts["reportingError"] = message
        return row

    if assignments is None:
        return fail("Custom dbatools assignment reporting unavailable; absence is not established.")
    selected = []
    for item in assignments:
        properties = _object(_object(item).get("properties"))
        configuration = _object(properties.get("guestConfiguration"))
        if _object(item).get("name") == NAME or configuration.get("name") == NAME:
            selected.append(item)
    if not selected:
        row["state"] = "not-assigned"
        return row
    if len(selected) != 1:
        return fail("Custom audit assignment identity is ambiguous or mismatched.")
    assignment_name = selected[0].get("name")
    # Microsoft's policy generator appends $pid + uniqueString(assignmentId, referenceId).
    if not isinstance(assignment_name, str) or not re.fullmatch(re.escape(NAME) + r"(?:\$pid[a-z0-9]{13})?", assignment_name):
        return fail("Custom audit assignment name is not a supported direct or generated policy identity.")
    assignment_id = machine_id + "/providers/Microsoft.GuestConfiguration/guestConfigurationAssignments/" + assignment_name
    if str(selected[0].get("id", "")).casefold() != assignment_id.casefold():
        return fail("Custom audit assignment identity is ambiguous or mismatched.")
    properties = _object(selected[0].get("properties"))
    configuration = _object(properties.get("guestConfiguration"))
    facts.update(assignmentResourceId=assignment_id, assignmentLink="https://portal.azure.com/#resource/"
                 + quote(assignment_id, safe="/"), assignmentCompliance=properties.get("complianceStatus")
                 if properties.get("complianceStatus") in ("Compliant", "NonCompliant", "Pending") else "unknown",
                 provisioningState=properties.get("provisioningState")
                 if properties.get("provisioningState") in ("Succeeded", "Failed", "Canceled", "Created") else "unknown")
    if configuration.get("name") != NAME:
        return fail("Custom assignment package name does not match the supported audit.")
    if configuration.get("assignmentType") is None:
        row["state"] = "pending"
        return row
    if configuration.get("assignmentType") != "Audit":
        return fail("Custom assignment is not the supported versioned Audit package.")
    if isinstance(configuration.get("contentHash"), str) and re.fullmatch(r"[0-9a-fA-F]{64}", configuration["contentHash"]):
        facts["reportedContentHash"] = configuration["contentHash"]
    if properties.get("provisioningState") in ("Failed", "Canceled"):
        row["state"] = "failed-assessment"
        return row
    if properties.get("complianceStatus") not in ("Compliant", "NonCompliant", "Pending"):
        return fail("Custom assignment compliance unavailable or exempt; module presence remains unknown.")
    if properties.get("provisioningState") != "Succeeded":
        row["state"] = "pending"
        return row
    if facts["agentConnection"] in ("Disconnected", "Error"):
        row["state"] = "agent-unavailable"
        return row
    report_id = properties.get("latestReportId")
    if not report_id:
        row["state"] = "pending" if properties.get("complianceStatus") == "Pending" else "unknown"
        return row
    if not isinstance(report_id, str) or not re.fullmatch(
            re.escape(assignment_id) + r"/reports/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
            + r"(?:_" + re.escape(assignment_name) + r")?",
            report_id, re.IGNORECASE):
        return fail("Custom audit latest report identity is outside the exact machine assignment.")
    report = read(report_id + "?api-version=" + API)
    if report is None:
        return fail("Latest custom audit report unavailable; versions and presence remain unknown.")
    data = _object(report.get("properties"))
    binding = _object(data.get("assignment"))
    reported_configuration = _object(binding.get("configuration"))
    if (str(report.get("id", "")).casefold() != report_id.casefold()
            or str(_object(data.get("vm")).get("id", "")).casefold() != machine_id.casefold()
            or binding.get("name") != assignment_name or reported_configuration.get("name") != NAME):
        return fail("Custom audit report machine/package binding mismatch.")
    facts.update(reportResourceId=report_id, reportLink="https://portal.azure.com/#resource/"
                 + quote(report_id, safe="/"))
    try:
        evaluated = data.get("endTime")
        timestamp = datetime.fromisoformat(evaluated.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError("Missing timezone.")
        age = ((clock or datetime.now(timezone.utc)) - timestamp).total_seconds()
        if age < -300:
            raise ValueError("Future report timestamp.")
        facts.update(evaluatedAt=timestamp.isoformat(), ageSeconds=max(0, int(age)))
        details = _object(data.get("details"))
        state, metadata = _payload(details.get("resources"))
        if data.get("complianceStatus") not in ("Compliant", "NonCompliant"):
            raise ValueError("Report has no completed compliance status.")
        expected = "Compliant" if state == "present" else "NonCompliant"
        if data.get("complianceStatus") != expected or details.get("complianceStatus") != expected:
            raise ValueError("Custom observation and compliance disagree.")
        facts.update(metadata, lastReportedOutcome=state)
        row["state"] = "stale" if age > MAX_AGE_SECONDS else state
    except (ValueError, TypeError, AttributeError):
        return fail("Custom audit report is missing, malformed or inconsistent; no presence inferred.")
    return row
