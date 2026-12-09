"""Synthetic regression evidence only; never connects to SQL or Azure."""
import copy
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from engine_factory import Store
from factory import GateError
from regression import Regression, _digest, evaluate_regression, evidence_bundle, validate_profile
from test_query_comparison import query, recorded_run


def regression_run():
    run = recorded_run()
    for snapshot in (run["baseline"]["queryStoreEvidence"], run["stages"]["validate"]["details"]["queryStoreEvidence"]):
        snapshot["databases"][0].update(
            compatibilityLevel=150, options={"actualState": "READ_WRITE", "captureMode": "AUTO", "intervalMinutes": 60})
    return run


def profile(**changes):
    return {"name": "Synthetic DBA policy", "databases": ["Example"], "minimumExecutions": 4,
            "maxIncreaseMs": 10, "maxIncreasePercent": 20, "workloadComparable": True, **changes}


def policy(run, **changes):
    return {"id": "p", "version": 1, "profile": profile(**changes), "workloadEvidenceDigest": _digest(evidence_bundle(run))}


class RegressionEvaluationTests(unittest.TestCase):
    def test_paired_strict_thresholds_and_sample_requirements(self):
        run = regression_run()
        original = copy.deepcopy(run)
        for changes, expected in (
            ({}, "regressed"),
            ({"maxIncreaseMs": 19}, "passed"),
            ({"maxIncreasePercent": 100}, "passed"),
            ({"minimumExecutions": 5}, "inconclusive"),
            ({"workloadComparable": False}, "inconclusive"),
        ):
            with self.subTest(changes=changes):
                result = evaluate_regression(run, policy(run, **changes))
                self.assertEqual(result["status"], expected)
                self.assertTrue(result["databases"][0]["queries"][0]["thresholdExceeded"] is not None)
        self.assertEqual(run, original)

    def test_missing_baseline_queries_cannot_disappear_into_a_subset_pass(self):
        run = regression_run()
        second = query()
        second.update(queryId=2, queryHash="0x0000000000000002", queryTextHash="2" * 64)
        before = run["baseline"]["queryStoreEvidence"]["databases"][0]
        before["queries"].append(second)
        before["coverage"].update(queriesInWindow=2, executionCount=20)
        result = evaluate_regression(run, policy(run, maxIncreaseMs=100))
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["counts"], {"passed": 1, "regressed": 0, "inconclusive": 1})
        self.assertEqual(result["databases"][0]["queries"][1]["queryId"], 2)
        self.assertIn("no identical", result["databases"][0]["queries"][1]["reason"])
        # A proven breach must remain visible even with other missing requirements.
        result = evaluate_regression(run, policy(run))
        self.assertEqual(result["status"], "regressed")
        self.assertEqual(result["counts"]["inconclusive"], 1)

    def test_sample_pass_is_explicitly_not_whole_workload_acceptance(self):
        run = regression_run()
        for snapshot in (run["baseline"]["queryStoreEvidence"], run["stages"]["validate"]["details"]["queryStoreEvidence"]):
            db = snapshot["databases"][0]
            db["querySampleTruncated"] = True
            db["coverage"].update(queriesInWindow=100, executionCount=1000)
        result = evaluate_regression(run, policy(run, maxIncreaseMs=100))
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["databases"][0]["omittedBeforeQueries"], 99)
        self.assertIn("not the entire workload", result["notice"])

    def test_missing_or_changed_capture_context_never_passes(self):
        for change in (
            {"compatibilityLevel": None},
            {"compatibilityLevel": 160},
            {"options": {}},
            {"options": None},
            {"options": {"actualState": "READ_WRITE", "captureMode": "CUSTOM", "intervalMinutes": 60}},
            {"options": {"actualState": "READ_ONLY", "captureMode": "AUTO", "intervalMinutes": 60}},
            {"options": {"actualState": "READ_WRITE", "captureMode": "ALL", "intervalMinutes": 60}},
        ):
            with self.subTest(change=change):
                run = regression_run()
                run["stages"]["validate"]["details"]["queryStoreEvidence"]["databases"][0].update(change)
                self.assertEqual(evaluate_regression(run, policy(run))["status"], "inconclusive")

    def test_missing_databases_snapshots_identities_and_upgrade_boundaries(self):
        run = regression_run()
        result = evaluate_regression(run, policy(run, databases=["Example", "Missing"], maxIncreaseMs=100))
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("No required baseline", result["databases"][1]["reason"])
        for mutation in ("snapshot", "identity", "upgrade"):
            candidate = regression_run()
            if mutation == "snapshot":
                del candidate["baseline"]["queryStoreEvidence"]
            elif mutation == "identity":
                candidate["stages"]["validate"]["details"]["queryStoreEvidence"]["databases"][0]["databaseGuid"] = "2" * 36
            else:
                candidate["stages"]["upgrade"]["status"] = "uncertain"
            self.assertEqual(evaluate_regression(candidate, policy(candidate))["status"], "inconclusive")

    def test_workload_confirmation_is_bound_to_the_actual_observations(self):
        run = regression_run()
        confirmed = policy(run, maxIncreaseMs=100)
        run["stages"]["validate"]["details"]["queryStoreEvidence"]["databases"][0]["queries"][0]["totalDurationMs"] += 1
        result = evaluate_regression(run, confirmed)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("confirmation does not bind", result["databases"][0]["queries"][0]["reason"])

    def test_profile_validation_rejects_ambiguous_or_nonfinite_input(self):
        for changes in (
            {"minimumExecutions": True}, {"minimumExecutions": 0}, {"minimumExecutions": 2.5},
            {"maxIncreaseMs": float("nan")}, {"maxIncreasePercent": float("inf")},
            {"maxIncreaseMs": -1}, {"maxIncreaseMs": 10**400}, {"maxIncreaseMs": False},
            {"databases": []}, {"databases": ["Example", "Example"]}, {"databases": ["bad\nname"]},
            {"workloadComparable": "yes"}, {"sql": "SELECT 1"}, {"name": "bad\nname"},
        ):
            with self.subTest(changes=changes), self.assertRaises(GateError):
                validate_profile(profile(**changes))


class RegressionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.environment = patch.dict(os.environ, {
            "FACTORY_PASSWORD": "synthetic-password", "FACTORY_SESSION_SECRET": "s" * 40,
            "FACTORY_EXAMPLES_ENABLED": "false", "FACTORY_EXECUTION_ENABLED": "false", "WEBSITE_SITE_NAME": "",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Mock()
        self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.client = self.app.test_client()
        self.auth = ("operator", "synthetic-password")
        self.client.get("/", auth=self.auth)
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}
        self.run = regression_run()
        created = self.store.create()
        self.run["id"] = created["id"]
        for snapshot in (self.run["baseline"]["queryStoreEvidence"], self.run["stages"]["validate"]["details"]["queryStoreEvidence"]):
            snapshot["scope"]["runId"] = created["id"]
        self.store.save(self.run)
        self.url = f"/api/runs/{created['id']}/regression"
        self.service = self.app.extensions["regression"]

    def post(self, suffix, body):
        return self.client.post(self.url + suffix, json=body, auth=self.auth, headers=self.headers)

    def add_policy(self, **changes):
        view = self.service.get(self.run["id"])
        return self.post("/policies", {"expectedVersion": len(view["policies"]),
                                      "evidenceDigest": view["evidenceDigest"], "profile": profile(**changes)})

    def evaluate(self):
        view = self.service.get(self.run["id"])
        return self.post("/evaluations", {"policyId": view["currentPolicy"]["id"], "evidenceDigest": view["evidenceDigest"]})

    def test_append_export_reload_and_get_do_not_change_run_or_execute(self):
        original = copy.deepcopy(self.store.get(self.run["id"]))
        response = self.add_policy()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["currentPolicy"]["version"], 1)
        self.assertIsNone(response.json["latestEvaluation"])
        response = self.evaluate()
        self.assertEqual(response.status_code, 201)
        latest = response.json["latestEvaluation"]
        self.assertEqual(latest["status"], "regressed")
        report_url = self.url + f"/evaluations/{latest['id']}/download"
        report = self.client.get(report_url, auth=self.auth)
        self.assertEqual(report.status_code, 200)
        self.assertIn("attachment;", report.headers["Content-Disposition"])
        self.assertEqual(report.json["evidenceDigest"], _digest(report.json["evidence"]))
        self.assertEqual(report.json["policy"], response.json["currentPolicy"])
        self.assertEqual(report.json["evidence"]["before"], original["baseline"]["queryStoreEvidence"])
        restarted = Regression(Store(Path(self.temp.name) / "factory.db"))
        self.assertEqual(restarted.report(self.run["id"], latest["id"]), report.json)
        self.assertEqual(self.store.get(self.run["id"]), original)
        saved = self.client.get(f"/api/runs/{self.run['id']}", auth=self.auth).json
        self.assertEqual(saved["databaseRegression"]["latestEvaluation"]["id"], latest["id"])
        self.assertEqual(len(self.service.get(self.run["id"])["evaluations"]), 1)
        self.assertEqual(self.azure.mock_calls, [])

    def test_selected_target_run_can_append_and_export_regression_evidence(self):
        self.run["kind"] = "target-instance-upgrade-v1"
        self.run["targets"][0].update(
            resourceId="/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/example-arc/"
                       "providers/Microsoft.AzureArcData/sqlServerInstances/example-source",
            serverResourceId="/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/example-arc/"
                             "providers/Microsoft.HybridCompute/machines/example-source")
        self.store.save(self.run)
        self.assertEqual(self.add_policy().status_code, 201)
        response = self.evaluate()
        self.assertEqual(response.status_code, 201)
        latest = response.json["latestEvaluation"]
        report = self.client.get(self.url + f"/evaluations/{latest['id']}/download", auth=self.auth)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json["status"], "regressed")
        self.assertEqual(self.store.get(self.run["id"])["kind"], "target-instance-upgrade-v1")
        self.assertEqual(self.azure.mock_calls, [])

    def test_policy_versions_and_evidence_changes_are_stale_not_overwritten(self):
        self.add_policy()
        latest = self.evaluate().json["latestEvaluation"]
        report = self.service.report(self.run["id"], latest["id"])
        self.add_policy(maxIncreaseMs=100)
        self.assertTrue(self.service.get(self.run["id"])["stale"])
        self.assertEqual(self.service.report(self.run["id"], latest["id"]), report)
        latest = self.evaluate().json["latestEvaluation"]
        self.assertEqual(latest["status"], "passed")
        self.run["baseline"]["queryStoreEvidence"]["databases"][0]["compatibilityLevel"] = 140
        self.store.save(self.run)
        self.assertTrue(self.service.get(self.run["id"])["stale"])
        # Saved policies and evaluations cannot be lost to an older worker run snapshot.
        self.assertEqual(len(self.service.get(self.run["id"])["policies"]), 2)

    def test_optimistic_guards_reject_stale_policy_and_evidence(self):
        first = self.add_policy().json
        self.assertEqual(self.post("/policies", {
            "expectedVersion": 0, "evidenceDigest": first["evidenceDigest"], "profile": profile()}).status_code, 409)
        self.add_policy()
        self.assertEqual(self.post("/evaluations", {
            "policyId": first["currentPolicy"]["id"], "evidenceDigest": first["evidenceDigest"]}).status_code, 409)
        view = self.service.get(self.run["id"])
        self.run["stages"]["upgrade"]["status"] = "uncertain"
        self.store.save(self.run)
        self.assertEqual(self.post("/evaluations", {
            "policyId": view["currentPolicy"]["id"], "evidenceDigest": view["evidenceDigest"]}).status_code, 409)
        self.assertEqual(self.post("/policies", {
            "expectedVersion": 2, "evidenceDigest": view["evidenceDigest"], "profile": profile()}).status_code, 409)
        self.assertEqual(self.service.get(self.run["id"])["evaluations"], [])

    def test_auth_csrf_historical_and_busy_guards(self):
        body = {"expectedVersion": 0, "profile": profile(), "evidenceDigest": self.service.get(self.run["id"])["evidenceDigest"]}
        self.assertEqual(self.client.post(self.url + "/policies", json=body).status_code, 401)
        self.assertEqual(self.client.post(self.url + "/policies", json=body, auth=self.auth).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        for flags in ({"archived": True}, {"readOnly": True}, {"previewSnapshot": {}}, {"recovery": {"status": "passed"}}):
            self.store.save({**self.run, **flags})
            self.assertEqual(self.post("/policies", body).status_code, 409)
        self.store.save(self.run)
        with self.store.connect() as db:
            db.execute("INSERT INTO jobs(id,run_id,action,status,started) VALUES(?,?,?,?,?)",
                       ("synthetic-job", self.run["id"], "upgrade", "uncertain", "2026-12-09"))
        self.assertEqual(self.post("/policies", body).status_code, 409)
        self.assertFalse(self.service.get(self.run["id"])["policyAllowed"])

    def test_policy_bearing_draft_is_retained_and_cross_run_export_is_rejected(self):
        draft = self.store.create()
        self.service.policy(draft["id"], {"expectedVersion": 0, "profile": profile(),
                                        "evidenceDigest": self.service.get(draft["id"])["evidenceDigest"]}, "local-operator")
        response = self.client.delete(f"/api/runs/{draft['id']}", auth=self.auth, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertIn("regression evidence", response.json["error"])
        with self.assertRaisesRegex(sqlite3.IntegrityError, "regression evidence"):
            self.store.delete_draft(draft["id"])
        self.add_policy()
        latest = self.evaluate().json["latestEvaluation"]
        with self.assertRaisesRegex(GateError, "Unknown regression evaluation"):
            self.service.report(draft["id"], latest["id"])
