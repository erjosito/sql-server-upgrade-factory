"""Synthetic unit fixtures only. These are never seeded as production evidence."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from engine_factory import SOURCE, Store, TARGET_BUILD
from query_comparison import compare_query_store, post_upgrade_start


def query(executions=10, total=190.0, plans=None):
    plans = plans or [1, 2]
    return {
        "queryId": 1, "queryHash": "0x0000000000000001", "queryTextHash": "1" * 64,
        "objectId": 0, "contextSettingsId": 1, "initialCompileStartUtc": "2026-12-01T00:00:00Z", "executionCount": executions,
        "totalDurationMs": total, "avgDurationMs": 999999, "planIds": plans, "planCount": len(plans),
        "planIdsTruncated": False, "aggregateComplete": True,
    }


def recorded_run():
    run = {
        "id": "a" * 32, "kind": "instance-upgrade-v1", "source": SOURCE,
        "targets": [{"server": SOURCE, "instance": "MSSQLSERVER"}], "targetBuild": TARGET_BUILD,
        "baseline": {"version": "15.0.4455.2"},
        "stages": {"upgrade": {
            "status": "passed", "started": "2026-12-08T11:00:00Z", "finished": "2026-12-08T12:00:00Z",
            "details": {"observed": {"version": TARGET_BUILD}}
        }, "validate": {"status": "passed", "details": {}}},
    }
    for purpose, start, end, rows in (
        ("prepare_baseline", "2026-12-08T08:00:00Z", "2026-12-08T10:00:00Z", [query()]),
        ("post_upgrade", "2026-12-08T12:00:00Z", "2026-12-08T14:00:00Z", [query(4, 152.0, [3])]),
    ):
        data = {
            "schemaVersion": 2, "status": "collected", "purpose": purpose,
            "windowPolicy": "fully_contained_regular_intervals",
            "queryAggregatePolicy": "all_retained_plans_for_selected_queries",
            "units": {"duration": "ms"}, "queryLimitPerDatabase": 20, "planIdLimitPerQuery": 20,
            "windowStartUtc": start, "windowEndUtc": end, "capturedAtUtc": end, "completedAtUtc": end,
            "controlBoundaryUtc": "2026-12-08T12:00:00Z" if purpose == "post_upgrade" else "",
            "source": "Per-database Query Store catalog views",
            "scope": {"runId": run["id"], "sourceHost": SOURCE, "serverName": SOURCE,
                      "instanceName": "MSSQLSERVER", "engineVersion": "15.0.4455.2" if purpose == "prepare_baseline" else TARGET_BUILD},
            "databases": [{
                "databaseName": "Example", "databaseGuid": "11111111-1111-1111-1111-111111111111",
                "status": "captured", "querySampleTruncated": False, "truncated": False,
                "queries": rows, "coverage": {
                    "queriesInWindow": 1, "plansInWindow": len(rows[0]["planIds"]), "completeIntervalCount": 2,
                    "executionCount": rows[0]["executionCount"], "firstIntervalUtc": start, "lastIntervalUtc": end,
                }
            }],
        }
        if purpose == "prepare_baseline":
            run["baseline"]["queryStoreEvidence"] = data
        else:
            run["stages"]["validate"]["details"]["queryStoreEvidence"] = data
    return run


class QueryComparisonTests(unittest.TestCase):
    def setUp(self):
        self.run = recorded_run()
        self.before = self.run["baseline"]["queryStoreEvidence"]
        self.after = self.run["stages"]["validate"]["details"]["queryStoreEvidence"]

    def test_verified_continuation_uses_later_boundary_without_rewriting_original_stage(self):
        original = self.run["stages"]["upgrade"]
        original["status"] = "uncertain"
        original["details"] = {}
        self.run["upgradeContinuation"] = {"id": "continuation", "status": "verified",
            "targetBuild": TARGET_BUILD, "finishedAt": "2026-12-08T12:30:00Z",
            "verification": {"observed": {"version": TARGET_BUILD}}}
        before = copy.deepcopy(self.run)
        self.assertEqual(post_upgrade_start(self.run), "2026-12-08T12:30:00+00:00")
        self.assertNotEqual(compare_query_store(self.run)["status"], "comparable")
        self.after["windowStartUtc"] = self.after["controlBoundaryUtc"] = "2026-12-08T12:30:00Z"
        self.after["databases"][0]["coverage"]["firstIntervalUtc"] = self.after["windowStartUtc"]
        self.assertEqual(compare_query_store(self.run)["status"], "comparable")
        self.assertEqual(self.run["stages"]["upgrade"], before["stages"]["upgrade"])

    def test_weighted_totals_across_changed_plans_not_mean_of_means(self):
        # Before: 1*100ms + 9*10ms = 190ms / 10 = 19ms, not (100+10)/2.
        original = copy.deepcopy(self.run)
        view = compare_query_store(self.run)
        self.assertEqual(view["status"], "comparable")
        row = view["databases"][0]["queries"][0]
        self.assertEqual(row["before"]["meanDurationMs"], 19)
        self.assertEqual(row["after"]["meanDurationMs"], 38)
        self.assertEqual(row["changeMs"], 19)
        self.assertEqual(row["changePercent"], 100)
        self.assertTrue(row["planIdSetChanged"])
        self.assertEqual(self.run, original)
        self.assertTrue(view["informationalOnly"])

    def test_busy_database_sample_keeps_complete_individual_query_means(self):
        for snapshot in (self.before, self.after):
            db = snapshot["databases"][0]
            db.update(truncated=True, querySampleTruncated=True)
            db["coverage"].update(queriesInWindow=1000, plansInWindow=3000, executionCount=10000)
        view = compare_query_store(self.run)
        self.assertEqual(view["status"], "partial")
        self.assertEqual(view["databases"][0]["omittedBeforeQueries"], 999)
        self.assertEqual(view["databases"][0]["queries"][0]["before"]["meanDurationMs"], 19)

    def test_plan_id_cap_does_not_invalidate_complete_query_duration(self):
        row = self.before["databases"][0]["queries"][0]
        row.update(planIds=list(range(1, 21)), planCount=100, planIdsTruncated=True)
        self.before["databases"][0].update(truncated=True)
        self.before["databases"][0]["coverage"]["plansInWindow"] = 100
        view = compare_query_store(self.run)
        self.assertEqual(view["status"], "comparable")
        result = view["databases"][0]["queries"][0]
        self.assertIsNone(result["planIdSetChanged"])
        self.assertEqual(result["before"]["planIdsOmittedCount"], 80)
        self.assertEqual(result["before"]["meanDurationMs"], 19)

    def test_overlapping_or_upgrade_time_windows_are_not_comparable(self):
        for change in (
            {"windowStartUtc": "2026-12-08T09:00:00Z"},
            {"windowStartUtc": "2026-12-08T11:30:00Z"},
            {"controlBoundaryUtc": "2026-12-08T11:00:00Z"},
        ):
            with self.subTest(change=change):
                run = copy.deepcopy(self.run)
                run["stages"]["validate"]["details"]["queryStoreEvidence"].update(change)
                self.assertEqual(compare_query_store(run)["status"], "not_comparable")

    def test_missing_old_schema_and_uncertain_upgrade_never_backfill(self):
        self.assertEqual(compare_query_store({})["status"], "not_captured")
        for schema in (None, 1):
            run = copy.deepcopy(self.run)
            run["baseline"]["queryStoreEvidence"]["schemaVersion"] = schema
            self.assertEqual(compare_query_store(run)["status"], "not_comparable")
        self.run["stages"]["upgrade"]["status"] = "uncertain"
        self.assertIsNone(post_upgrade_start(self.run))
        self.assertEqual(compare_query_store(self.run)["status"], "not_comparable")

    def test_disabled_permission_empty_and_short_windows_not_zero_comparisons(self):
        for status in ("disabled", "permission_denied", "empty", "no_workload_in_window", "window_too_short"):
            with self.subTest(status=status):
                run = copy.deepcopy(self.run)
                run["stages"]["validate"]["details"]["queryStoreEvidence"]["databases"][0]["status"] = status
                result = compare_query_store(run)
                self.assertEqual(result["status"], "not_comparable")
                self.assertIn(status, result["databases"][0]["reason"])
                self.assertEqual(result["databases"][0]["queries"], [])

    def test_zero_counts_zero_duration_and_incomplete_query_aggregates(self):
        for values in (
            {"executionCount": 0}, {"totalDurationMs": 0}, {"totalDurationMs": float("nan")},
            {"aggregateComplete": False}, {"planIdsTruncated": True},
        ):
            with self.subTest(values=values):
                run = copy.deepcopy(self.run)
                run["baseline"]["queryStoreEvidence"]["databases"][0]["queries"][0].update(values)
                result = compare_query_store(run)
                self.assertEqual(result["status"], "not_comparable")
                for row in result["databases"][0]["queries"]:
                    self.assertIsNone(row["changePercent"])
                    self.assertIsNone(row["changeMs"])

    def test_identity_change_or_missing_query_never_matches_only_by_hash(self):
        for scope in ("run", "database", "query", "text", "context", "initial_compile"):
            with self.subTest(scope=scope):
                run = copy.deepcopy(self.run)
                after = run["stages"]["validate"]["details"]["queryStoreEvidence"]
                if scope == "run":
                    after["scope"]["runId"] = "b" * 32
                elif scope == "database":
                    after["databases"][0]["databaseGuid"] = "22222222-2222-2222-2222-222222222222"
                elif scope == "initial_compile":
                    after["databases"][0]["queries"][0]["initialCompileStartUtc"] = "2026-12-08T12:30:00Z"
                else:
                    field = {"query": "queryId", "text": "queryTextHash", "context": "contextSettingsId"}[scope]
                    after["databases"][0]["queries"][0][field] = "2" * 64 if scope == "text" else 2
                self.assertEqual(compare_query_store(run)["status"], "not_comparable")

    def test_control_boundary_requires_actual_passed_target_build(self):
        self.assertEqual(post_upgrade_start(self.run), "2026-12-08T12:00:00+00:00")
        self.run["stages"]["upgrade"]["details"]["observed"]["version"] = "16.0.1000.6"
        self.assertIsNone(post_upgrade_start(self.run))

    def test_saved_get_derives_without_guest_calls_or_persisting_changes(self):
        from app import create_app
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"FACTORY_PASSWORD": ""}):
            store = Store(Path(temp) / "factory.db")
            run = store.create()
            synthetic = copy.deepcopy(self.run)
            synthetic["id"] = run["id"]
            for snapshot in (synthetic["baseline"]["queryStoreEvidence"],
                             synthetic["stages"]["validate"]["details"]["queryStoreEvidence"]):
                snapshot["scope"]["runId"] = run["id"]
            store.save(synthetic)
            azure = Mock()
            app = create_app(store, azure)
            response = app.test_client().get(f"/api/runs/{run['id']}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["queryLatencyComparison"]["status"], "comparable")
            self.assertEqual(store.get(run["id"]), synthetic)
            azure.guest.assert_not_called()
            azure.arm.assert_not_called()
