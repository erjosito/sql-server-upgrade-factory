"""Pure, informational comparisons of retained in-place Query Store snapshots."""
import math
import re
from datetime import datetime, timezone
from uuid import UUID

from factory import SOURCE

NOTICE = (
    "Informational SQL Query Store mean execution duration only, not application end-to-end latency, "
    "p95, causal attribution or performance acceptance. Workload mix, parameters, cache, capture "
    "policy and retention may differ. No thresholds or readiness gates are changed."
    " Post-upgrade evidence needs complete retained runtime intervals after the recorded completion; "
    "an immediate Validate may have no comparable workload."
)
POLICY = "fully_contained_regular_intervals"


def _time(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def _integer(value, minimum=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _number(value):
    try:
        return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _guid(value):
    try:
        parsed = UUID(value)
        return str(parsed) if parsed.int else None
    except (ValueError, TypeError, AttributeError):
        return None


def post_upgrade_start(run):
    """Only recorded successful target-build evidence establishes the cutover boundary."""
    from execution_audit import effective_upgrade
    upgrade = effective_upgrade(run)
    observed = upgrade.get("details", {}).get("observed", {})
    started, finished = _time(upgrade.get("started")), _time(upgrade.get("finished"))
    targets = run.get("targets")
    selected = run.get("kind") == "target-instance-upgrade-v1"
    if selected:
        from targets import assignment
        from factory import GateError
        try:
            assignment(run)
        except GateError:
            return None
    if ((not selected and (run.get("kind") != "instance-upgrade-v1" or run.get("source") != SOURCE))
            or run.get("recovery") or "previewSnapshot" in run
            or not isinstance(targets, list) or (not selected and targets != [{"server": SOURCE, "instance": "MSSQLSERVER"}])
            or upgrade.get("status") != "passed" or not started or not finished or finished <= started
            or not run.get("targetBuild") or observed.get("version") != run["targetBuild"]):
        return None
    return finished.astimezone(timezone.utc).isoformat()


def _reference(snapshot):
    if not isinstance(snapshot, dict):
        return {"status": "not_captured"}
    return {key: snapshot.get(key) for key in (
        "status", "schemaVersion", "source", "scope", "purpose", "capturedAtUtc", "completedAtUtc",
        "windowStartUtc", "windowEndUtc", "controlBoundaryUtc", "windowPolicy", "limitPerDatabase",
        "limitations", "representativeWorkload", "queryLimitPerDatabase", "planIdLimitPerQuery", "queryAggregatePolicy",
    )}


def _aggregate(db, snapshot):
    if db.get("status") != "captured":
        return None, f"Query Store evidence is {db.get('status', 'unavailable')}, not a captured workload."
    queries, coverage = db.get("queries"), db.get("coverage", {})
    if (not isinstance(queries, list) or not queries or len(queries) > 20
            or not isinstance(db.get("querySampleTruncated"), bool)
            or not _integer(coverage.get("queriesInWindow"), 1)
            or len(queries) > coverage["queriesInWindow"]
            or db["querySampleTruncated"] != (len(queries) < coverage["queriesInWindow"])
            or not _integer(coverage.get("executionCount"), 1)
            or not _integer(coverage.get("completeIntervalCount"), 1)):
        return None, "Missing, zero or incomplete query/execution/complete-interval coverage."
    first, last = _time(coverage.get("firstIntervalUtc")), _time(coverage.get("lastIntervalUtc"))
    if not first or not last or not (_time(snapshot["windowStartUtc"]) <= first < last <= _time(snapshot["windowEndUtc"])):
        return None, "Observed runtime interval boundaries are not proven inside the requested window."
    result, seen = {}, set()
    for query in queries:
        if not isinstance(query, dict):
            return None, "Invalid captured query aggregate."
        query_id = query.get("queryId")
        query_hash, text_hash = query.get("queryHash"), query.get("queryTextHash")
        initial = _time(query.get("initialCompileStartUtc"))
        plan_ids, plan_count = query.get("planIds"), query.get("planCount")
        if (not _integer(query_id, 1) or query_id in seen or query.get("aggregateComplete") is not True
                or not _integer(query.get("objectId")) or not _integer(query.get("contextSettingsId"))
                or not isinstance(query_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{16}", query_hash)
                or not isinstance(text_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", text_hash)
                or not initial or initial > _time(snapshot["capturedAtUtc"])):
            return None, "Complete query identity/hash/context aggregation is not proven."
        if (not isinstance(plan_ids, list) or not 1 <= len(plan_ids) <= 20
                or not all(_integer(value, 1) for value in plan_ids)
                or len(set(plan_ids)) != len(plan_ids) or not _integer(plan_count, 1)
                or len(plan_ids) > plan_count
                or query.get("planIdsTruncated") is not (len(plan_ids) < plan_count)):
            return None, "Bounded plan identity/count evidence is invalid."
        executions, total = query.get("executionCount"), query.get("totalDurationMs")
        if not _integer(executions, 1) or not _number(total):
            return None, "Missing, zero or invalid execution counts/duration totals."
        key = (query_id, query_hash.lower(), query["objectId"], query["contextSettingsId"], text_hash.lower(),
               query["initialCompileStartUtc"])
        seen.add(query_id)
        if key in result:
            return None, "Duplicate query aggregates make weighting ambiguous."
        mean = total / executions
        result[key] = {"executionCount": executions, "totalDurationMs": total,
                       "meanDurationMs": mean if mean > 0 else None,
                       "planIds": sorted(plan_ids), "planCount": plan_count,
                       "planIdsOmittedCount": plan_count - len(plan_ids)}
    executions = sum(query["executionCount"] for query in result.values())
    if executions > coverage["executionCount"] or (not db["querySampleTruncated"] and executions != coverage["executionCount"]):
        return None, "Selected query totals are inconsistent with the recorded workload coverage."
    return result, None


def compare_query_store(run):
    """Derive a view only. Never collect SQL, mutate a run or backfill missing artifacts."""
    before = (run.get("baseline") or {}).get("queryStoreEvidence")
    after = run.get("stages", {}).get("validate", {}).get("details", {}).get("queryStoreEvidence")
    result = {
        "schemaVersion": 1, "status": "not_captured", "notice": NOTICE, "informationalOnly": True,
        "before": _reference(before), "after": _reference(after), "databases": [],
    }

    def reject(reason):
        result.update(status="not_comparable", reason=reason)
        return result

    if not isinstance(before, dict) or not isinstance(after, dict):
        result["reason"] = "Genuine before and after Query Store snapshots were not both captured."
        return result
    boundary = post_upgrade_start(run)
    if not boundary:
        return reject("Successful in-place Upgrade completion and observed target build are not proven.")
    from execution_audit import effective_upgrade
    upgrade = effective_upgrade(run)
    result["upgradeStartedUtc"], result["upgradeCompletedUtc"] = upgrade["started"], boundary
    for snapshot, purpose in ((before, "prepare_baseline"), (after, "post_upgrade")):
        if (snapshot.get("schemaVersion") != 2 or snapshot.get("windowPolicy") != POLICY
                or snapshot.get("queryAggregatePolicy") != "all_retained_plans_for_selected_queries"
                or snapshot.get("queryLimitPerDatabase") != 20 or snapshot.get("planIdLimitPerQuery") != 20
                or snapshot.get("purpose") != purpose or snapshot.get("status") != "collected"
                or snapshot.get("units", {}).get("duration") != "ms"):
            return reject("Comparable schema-2, regular-execution window evidence is missing or unavailable.")
        times = [_time(snapshot.get(key)) for key in (
            "windowStartUtc", "windowEndUtc", "capturedAtUtc", "completedAtUtc")]
        if any(value is None for value in times) or not (times[0] < times[1] <= times[2] <= times[3]):
            return reject("Snapshot UTC window/capture boundaries are missing or invalid.")
        scope = snapshot.get("scope", {})
        if (scope.get("runId") != run.get("id")
                or str(scope.get("sourceHost", "")).casefold() != run["source"].casefold()
                or scope.get("instanceName") != "MSSQLSERVER" or not scope.get("serverName")):
            return reject("Snapshots are not bound to the same recorded in-place run and SQL instance.")
    if (before["scope"]["serverName"] != after["scope"]["serverName"]
            or before["scope"].get("engineVersion") != run.get("baseline", {}).get("version")
            or after["scope"].get("engineVersion") != upgrade["details"]["observed"]["version"]):
        return reject("The observed SQL instance/engine identity does not match the recorded upgrade.")
    if (_time(after.get("controlBoundaryUtc")) != _time(boundary)
            or _time(before["completedAtUtc"]) > _time(upgrade["started"])
            or _time(before["windowEndUtc"]) > _time(upgrade["started"])
            or _time(after["windowStartUtc"]) < _time(boundary)
            or _time(before["windowEndUtc"]) > _time(after["windowStartUtc"])):
        return reject("Nonoverlapping pre-upgrade and post-completion windows excluding upgrade time are not proven.")
    collections = []
    for snapshot in (before, after):
        databases = snapshot.get("databases")
        if not isinstance(databases, list) or not all(isinstance(db, dict) and isinstance(db.get("databaseName"), str) for db in databases):
            return reject("Captured database scope is invalid.")
        mapped = {db["databaseName"]: db for db in databases}
        if len(mapped) != len(databases):
            return reject("Duplicate database names make captured scope ambiguous.")
        collections.append(mapped)
    before_dbs, after_dbs = collections
    comparable = False
    incomplete = False
    for name in sorted(before_dbs.keys() | after_dbs.keys()):
        left, right = before_dbs.get(name), after_dbs.get(name)
        item = {"databaseName": name, "status": "not_comparable", "queries": []}
        result["databases"].append(item)
        if not left or not right:
            item["reason"] = "Database was not captured on both sides."
            incomplete = True
            continue
        item.update(beforeCoverage=left.get("coverage"), afterCoverage=right.get("coverage"),
                    beforeState=left.get("status"), afterState=right.get("status"),
                    beforeOptions=left.get("options"), afterOptions=right.get("options"),
                    beforeQuerySampleTruncated=left.get("querySampleTruncated"),
                    afterQuerySampleTruncated=right.get("querySampleTruncated"))
        before_guid, after_guid = _guid(left.get("databaseGuid")), _guid(right.get("databaseGuid"))
        if not before_guid or before_guid != after_guid:
            item["reason"] = "Stable database GUID identity is not proven."
            incomplete = True
            continue
        left_queries, left_error = _aggregate(left, before)
        right_queries, right_error = _aggregate(right, after)
        if left_error or right_error:
            item["reason"] = left_error or right_error
            incomplete = True
            continue
        keys = left_queries.keys() & right_queries.keys()
        item.update(unmatchedBeforeQueries=len(left_queries.keys() - right_queries.keys()),
                    unmatchedAfterQueries=len(right_queries.keys() - left_queries.keys()),
                    omittedBeforeQueries=left["coverage"]["queriesInWindow"] - len(left_queries),
                    omittedAfterQueries=right["coverage"]["queriesInWindow"] - len(right_queries))
        sampled = item["omittedBeforeQueries"] + item["omittedAfterQueries"]
        if sampled:
            incomplete = True
        if not keys:
            item["reason"] = "No identical query ID/hash/text-hash/object/context/initial-compile identity was captured on both sides."
            incomplete = True
            continue
        for key in sorted(keys):
            left_query, right_query = left_queries[key], right_queries[key]
            row = {
                "queryId": key[0], "queryHash": key[1], "objectId": key[2],
                "contextSettingsId": key[3], "before": left_query, "after": right_query,
                "planIdSetChanged": (None if left_query["planIdsOmittedCount"] or right_query["planIdsOmittedCount"]
                                     else left_query["planIds"] != right_query["planIds"]),
                "status": "not_comparable", "changeMs": None, "changePercent": None,
            }
            item["queries"].append(row)
            a, b = left_query["meanDurationMs"], right_query["meanDurationMs"]
            if a is None or b is None:
                row["reason"] = "Nonpositive measured duration; no zero-valued comparison or percentage inferred."
                incomplete = True
                continue
            delta, percent = b - a, (b - a) / a * 100
            if not math.isfinite(delta) or not math.isfinite(percent):
                row["reason"] = "Duration change is outside the finite numeric range; no comparison inferred."
                incomplete = True
                continue
            row.update(status="comparable", changeMs=delta, changePercent=percent)
            comparable = True
        valid = sum(row["status"] == "comparable" for row in item["queries"])
        omissions = item["unmatchedBeforeQueries"] + item["unmatchedAfterQueries"]
        item["status"] = "partial" if valid and (sampled or omissions or valid < len(keys)) else "comparable" if valid else "not_comparable"
        if omissions:
            incomplete = True
        if not valid:
            item["reason"] = "Matched identities lack comparable nonzero duration measurements."
    result["status"] = "partial" if comparable and incomplete else "comparable" if comparable else "not_comparable"
    result["reason"] = ("Only the displayed matched queries have comparable retained measurements."
                        if comparable else "No database/query has proven comparable before/after evidence.")
    return result
