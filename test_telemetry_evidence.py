import copy
import unittest

import test_engine_factory as engine_tests


class TelemetryStageTests(unittest.TestCase):
    setUp = engine_tests.EngineTests.setUp
    tearDown = engine_tests.EngineTests.tearDown
    def test_plan_copies_only_assess_callers(self):
        snapshot = {"status": "empty_snapshot", "rows": [], "capturedAtUtc": "2026-12-08T12:00:00Z"}
        self.run["stages"]["assess"] = {"details": {"observed": {"callerSnapshot": snapshot}}}
        self.run["stages"]["upgrade"] = {"details": {"observed": {"callerSnapshot": {"rows": ["post-upgrade"]}}}}
        _, details = self.factory.execute_stage("plan", self.run)
        self.assertEqual(details["callerSnapshot"], snapshot)
        self.assertEqual(self.lab.calls, [])

    def test_old_plan_does_not_invent_callers(self):
        self.run["stages"]["validate"] = {"details": {"callerSnapshot": {"status": "captured"}}}
        _, details = self.factory.execute_stage("plan", self.run)
        self.assertIsNone(details["callerSnapshot"])
        self.assertEqual(self.lab.calls, [])

    def test_prepare_preserves_frozen_telemetry(self):
        evidence = {"status": "collected", "databases": [{"status": "disabled"}]}
        snapshot = {"status": "empty_snapshot", "rows": []}
        self.lab.fixture.update(queryStoreEvidence=copy.deepcopy(evidence), callerSnapshot=snapshot)
        _, details = self.factory.execute_stage("prepare", self.run)
        self.assertEqual(details["baseline"]["queryStoreEvidence"], evidence)
        self.assertEqual(self.store.get(self.run["id"])["baseline"]["callerSnapshot"], snapshot)
