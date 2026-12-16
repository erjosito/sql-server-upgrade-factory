"""Synthetic application/HTTP/model fixtures; no real SQL, HTTP or Foundry calls."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import requests

from app import create_app
from application_validation import CATALOG, ApplicationTests, digest, execute_cases, run_binding, source_bundle
from engine_factory import SOURCE, Store
from examples.orders.app import APP_ID, DatabaseUnavailable, SqlOrders, create_app as create_orders_app
from factory import GateError
from test_query_comparison import recorded_run


class FixtureOrders:
    def __init__(self, count=100):
        self.data = [{"orderId": i, "amount": i * 10} for i in range(1, count + 1)]

    def orders(self, minimum, after, limit):
        return [row for row in self.data if row["amount"] >= minimum and row["orderId"] > after][:limit]

    def order(self, order_id):
        return [row for row in self.data if row["orderId"] == order_id]

    def summary(self):
        return {"orderCount": len(self.data), "totalAmount": sum(row["amount"] for row in self.data)}

    def identity(self):
        return {"applicationId": APP_ID, "databaseName": "FactoryUpgradeDemo", "serverName": SOURCE,
                "instanceName": "MSSQLSERVER", "sourceSha256": source_bundle()["files"][0]["sha256"]}


class LocalSession:
    """Run the actual sample routes through Flask, not a network or SQL substitute in production."""
    def __init__(self, repository):
        self.client = create_orders_app(repository).test_client()
        self.paths = []

    def get(self, url, **kwargs):
        self.paths.append((url, kwargs))
        parts = urlsplit(url)
        response = self.client.get(parts.path + ("?" + parts.query if parts.query else ""))
        wrapper = Mock(status_code=response.status_code)
        wrapper.iter_content.return_value = [response.data]
        wrapper.__enter__ = Mock(return_value=wrapper)
        wrapper.__exit__ = Mock(return_value=False)
        return wrapper

    def close(self):
        pass


class OrdersExampleTests(unittest.TestCase):
    def setUp(self):
        self.repository = FixtureOrders()
        self.client = create_orders_app(self.repository).test_client()

    def test_application_reads_paginates_filters_and_reports(self):
        self.assertIn(b"Read-only Orders example", self.client.get("/").data)
        page = self.client.get("/api/orders?limit=2&afterId=49&minAmount=500")
        self.assertEqual(page.json, {"orders": [{"orderId": 50, "amount": 500}, {"orderId": 51, "amount": 510}]})
        self.assertEqual(self.client.get("/api/orders/50").json, {"orderId": 50, "amount": 500})
        self.assertEqual(self.client.get("/api/orders/101").status_code, 404)
        self.assertEqual(self.client.get("/api/summary").json, {"orderCount": 100, "totalAmount": 50500})
        self.assertEqual(len(self.repository.data), 100)

    def test_invalid_inputs_mutations_and_nonlocal_access_are_rejected(self):
        for suffix in ("?limit=0", "?limit=101", "?afterId=-1", "?minAmount=1;DROP+TABLE+Orders",
                       "?limit=1&limit=2", "?query=SELECT+1", "/0", "/2147483648"):
            self.assertEqual(self.client.get("/api/orders" + suffix).status_code, 400, suffix)
        self.assertEqual(self.client.post("/api/orders", json={"amount": 1}).status_code, 405)
        self.assertEqual(self.client.get("/", base_url="http://example.invalid").status_code, 403)
        broken = Mock()
        broken.orders.side_effect = DatabaseUnavailable("Read unavailable.")
        response = create_orders_app(broken).test_client().get("/api/orders")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("orders", response.json)

    def test_sql_adapter_binds_parameters_checks_database_and_closes(self):
        cursor = Mock()
        cursor.fetchone.return_value = ["FactoryUpgradeDemo"]
        cursor.description = [("orderId",), ("amount",)]
        cursor.fetchall.return_value = [(50, 500)]
        connection = Mock()
        connection.cursor.return_value = cursor
        driver = SimpleNamespace(connect=Mock(return_value=connection), Error=type("SyntheticSqlError", (Exception,), {}))
        with patch.dict("sys.modules", {"pyodbc": driver}), patch.dict(os.environ, {"ORDERS_SQL_CONNECTION_STRING": "synthetic-private-dsn"}):
            self.assertEqual(SqlOrders().orders(500, 49, 2), [{"orderId": 50, "amount": 500}])
            sql, *values = cursor.execute.call_args.args
            self.assertIn("TOP (?)", sql)
            self.assertEqual(values, [2, 500, 49])
            self.assertNotIn("500", sql)
            cursor.close.assert_called_once()
            connection.close.assert_called_once()
            cursor.fetchone.return_value = ["WrongDatabase"]
            with self.assertRaisesRegex(DatabaseUnavailable, "must target"):
                SqlOrders().summary()
            driver.connect.side_effect = driver.Error("synthetic-private-dsn")
            with self.assertLogs(level="ERROR"), self.assertRaises(DatabaseUnavailable) as failure:
                SqlOrders().summary()
            self.assertNotIn("synthetic-private-dsn", str(failure.exception))


class ReadOnlyRunnerTests(unittest.TestCase):
    def run_cases(self, repository, cases=None):
        session = LocalSession(repository)
        with patch("application_validation.requests.Session", return_value=session):
            result = execute_cases("http://127.0.0.1:8090", list(CATALOG) if cases is None else cases,
                                   run_binding(recorded_run()), source_bundle()["files"][0]["sha256"])
        return result, session

    def test_catalog_passes_against_real_sample_routes_without_writes(self):
        result, session = self.run_cases(FixtureOrders())
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["cases"]), len(CATALOG))
        self.assertFalse(session.trust_env)
        self.assertTrue(all(not options["allow_redirects"] and options["timeout"] == (3, 10)
                            for _, options in session.paths))

    def test_empty_and_large_data_are_inconclusive_and_reconciliation_is_bounded(self):
        result, _ = self.run_cases(FixtureOrders(0))
        self.assertEqual(result["status"], "inconclusive")
        result, session = self.run_cases(FixtureOrders(501), ["summary-reconciliation"])
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(len(session.paths), 7)  # Identity, five pages, one bounded overflow probe.

    def test_wrong_identity_blocks_every_case_and_bad_summary_fails(self):
        repository = FixtureOrders()
        repository.identity = lambda: {"applicationId": "wrong"}
        result, session = self.run_cases(repository)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(session.paths), 1)
        repository = FixtureOrders()
        repository.summary = lambda: {"orderCount": 100, "totalAmount": 1}
        result, _ = self.run_cases(repository, ["summary-reconciliation"])
        self.assertEqual(result["status"], "failed")

    def test_timeout_redirect_and_oversized_responses_are_not_passes(self):
        for mode in ("timeout", "redirect", "oversize"):
            session = Mock()
            if mode == "timeout":
                session.get.side_effect = requests.Timeout("private connection detail")
            else:
                response = Mock(status_code=302 if mode == "redirect" else 200)
                response.iter_content.return_value = [b"x" * 65537]
                session.get.return_value.__enter__ = Mock(return_value=response)
                session.get.return_value.__exit__ = Mock(return_value=False)
            with self.subTest(mode=mode), patch("application_validation.requests.Session", return_value=session):
                result = execute_cases("http://127.0.0.1:8090", ["list-contract"],
                                       run_binding(recorded_run()), "a" * 64)
                self.assertEqual(result["status"], "blocked")
                self.assertNotIn("private connection", json.dumps(result))

    def test_empty_unsupported_or_duplicate_cases_never_pass_or_connect(self):
        for cases in ([], ["execute-sql"], ["list-contract", "list-contract"]):
            with patch("application_validation.requests.Session") as network:
                result = execute_cases("http://127.0.0.1:8090", cases, run_binding(recorded_run()), "a" * 64)
                self.assertEqual(result["status"], "blocked")
                network.assert_not_called()
        repository = FixtureOrders()
        repository.order = lambda order_id: [{"orderId": True, "amount": 10}]
        result, _ = self.run_cases(repository, ["detail-consistency"])
        self.assertEqual(result["status"], "failed")


class ApplicationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        environment = patch.dict(os.environ, {
            "FACTORY_PASSWORD": "", "FACTORY_EXECUTION_ENABLED": "false", "FACTORY_EXAMPLES_ENABLED": "false",
            "WEBSITE_SITE_NAME": "", "FACTORY_ORDERS_APP_URL": "http://127.0.0.1:8090",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Mock()
        self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.client = self.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}
        self.run = recorded_run()
        from test_engine_factory import selected_run
        created = selected_run(self.store)
        self.run.update({key: created[key] for key in ("id", "created", "kind", "source", "targets", "selection")})
        self.store.save(self.run)
        self.service = self.app.extensions["application_tests"]
        self.url = f"/api/runs/{created['id']}/application-tests"
        bundle = source_bundle()
        source_id = bundle["checks"][0]["id"]
        self.answer = {"result": {"summary": "Draft only", "findings": [], "unknowns": ["No writes tested."],
                                 "tests": [{"caseId": "list-contract", "rationale": "Read the list contract.",
                                            "evidenceIds": [source_id]}]},
                       "agent": "synthetic-agent", "agentVersion": "1", "advisoryOnly": True}
        self.azure._advise.return_value = self.answer

    def propose(self):
        response = self.client.post(self.url + "/proposals", json={
            "consent": True, "sourceDigest": source_bundle()["sourceDigest"]}, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        return response.json["latestProposal"]

    def approval_body(self, proposal, **changes):
        view = self.service.get(self.run["id"])
        latest = view["latestApproval"]
        return {"proposalId": proposal["id"], "proposalDigest": proposal["proposalDigest"],
                "caseIds": ["list-contract"], "decision": "approve", "expectedApprovalId": latest["id"] if latest else None,
                "sourceDigest": source_bundle()["sourceDigest"], "endpoint": view["endpoint"], **changes}

    def approve(self, proposal):
        response = self.client.post(self.url + "/approvals", json=self.approval_body(proposal), headers=self.headers)
        self.assertEqual(response.status_code, 201, response.json)
        return response.json["latestApproval"]

    def test_source_consent_and_no_arbitrary_paths_or_run_secrets_are_sent(self):
        for body in ({"consent": False, "sourceDigest": "x"}, {"consent": True, "sourceDigest": "x"},
                     {"consent": True, "sourceDigest": source_bundle()["sourceDigest"], "path": ".env"}):
            self.assertEqual(self.client.post(self.url + "/proposals", json=body, headers=self.headers).status_code, 409)
        self.azure._advise.assert_not_called()
        original = copy.deepcopy(self.store.get(self.run["id"]))
        proposal = self.propose()
        context = self.azure._advise.call_args.args[0]
        self.assertEqual(context["source"], "bundled-example-source")
        self.assertNotIn("targets", context)
        self.assertEqual(self.store.get(self.run["id"]), original)
        report = self.client.get(self.url + f"/proposals/{proposal['id']}/download").json
        self.assertEqual(report["proposalDigest"], digest(self.answer))
        self.assertEqual(report["source"]["sourceDigest"], source_bundle()["sourceDigest"])
        self.assertEqual(ApplicationTests(self.store, self.azure).get(self.run["id"])["latestProposal"]["id"], proposal["id"])
        self.azure.guest.assert_not_called()

    def test_approval_is_exact_and_validation_uses_only_the_approved_cases(self):
        proposal = self.propose()
        for changes in ({"caseIds": ["arbitrary-sql"]}, {"caseIds": ["pagination"]},
                        {"sourceDigest": "changed"}, {"endpoint": "http://169.254.169.254"},
                        {"proposalDigest": "changed"}):
            response = self.client.post(self.url + "/approvals", json=self.approval_body(proposal, **changes), headers=self.headers)
            self.assertEqual(response.status_code, 409, changes)
        approval = self.approve(proposal)
        session = LocalSession(FixtureOrders())
        with patch("application_validation.requests.Session", return_value=session):
            result = self.service.validate(self.run["id"])
        self.assertEqual(result["status"], "passed")
        self.assertEqual([row["caseId"] for row in result["cases"]], ["list-contract"])
        self.assertEqual(result["approvalDigest"], digest(approval))
        with self.assertRaises(GateError):
            self.service.require_current_validation(self.run)  # A separate result is not yet a Validate-stage result.
        self.run["stages"]["validate"]["details"]["applicationTests"] = result
        self.store.save(self.run)
        self.service.require_current_validation(self.run)
        self.assertFalse(self.service.get(self.run["id"])["requiresValidation"])
        self.approve(proposal)
        self.assertTrue(self.service.get(self.run["id"])["requiresValidation"])
        with self.assertRaises(GateError):
            self.service.require_current_validation(self.run)

    def test_selected_target_run_can_approve_validate_and_retain_application_evidence(self):
        self.run["kind"] = "target-instance-upgrade-v1"
        self.run["targets"][0].update(
            resourceId="/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/example-arc/"
                       "providers/Microsoft.AzureArcData/sqlServerInstances/example-source",
            serverResourceId="/subscriptions/11111111-1111-4111-8111-111111111111/resourceGroups/example-arc/"
                             "providers/Microsoft.HybridCompute/machines/example-source")
        self.store.save(self.run)
        proposal = self.propose()
        approval = self.approve(proposal)
        with patch("application_validation.requests.Session", return_value=LocalSession(FixtureOrders())):
            result = self.service.validate(self.run["id"])
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["approvalDigest"], digest(approval))
        self.run["stages"]["validate"]["details"]["applicationTests"] = result
        self.store.save(self.run)
        self.service.require_current_validation(self.run)
        self.assertTrue(self.service.get(self.run["id"])["signoffAllowed"])
        self.azure.guest.assert_not_called()

    def test_revocation_and_source_or_endpoint_changes_block_without_http(self):
        proposal = self.propose()
        self.approve(proposal)
        with patch.dict(os.environ, {"FACTORY_ORDERS_APP_URL": ""}), patch("application_validation.requests.Session") as network:
            self.assertEqual(self.service.validate(self.run["id"])["status"], "blocked")
            network.assert_not_called()
        body = self.approval_body(proposal, decision="revoke", caseIds=[])
        with patch.dict(os.environ, {"FACTORY_ORDERS_APP_URL": "https://invalid.example"}):
            response = self.client.post(self.url + "/approvals", json=body, headers=self.headers)
            self.assertEqual(response.status_code, 201)
            self.assertTrue(response.json["endpointError"])
        with patch("application_validation.requests.Session") as network:
            self.assertEqual(self.service.validate(self.run["id"])["status"], "blocked")
            network.assert_not_called()
        self.assertTrue(self.service.get(self.run["id"])["approvalStale"])

    def test_drafts_do_not_execute_and_stale_bindings_cannot_be_approved_or_passed(self):
        proposal = self.propose()
        with patch("application_validation.requests.Session") as network:
            self.assertEqual(self.service.validate(self.run["id"])["status"], "not-approved")
            network.assert_not_called()
        body = self.approval_body(proposal)
        self.approve(proposal)
        self.assertEqual(self.client.post(self.url + "/approvals", json=body, headers=self.headers).status_code, 409)
        bundle = source_bundle()
        bundle["sourceDigest"] = "changed-source"
        with patch("application_validation.source_bundle", return_value=bundle), patch("application_validation.requests.Session") as network:
            self.assertTrue(self.service.get(self.run["id"])["approvalStale"])
            self.assertEqual(self.service.validate(self.run["id"])["status"], "blocked")
            network.assert_not_called()
        self.run["targetBuild"] = "16.0.9999.1"
        with self.assertRaisesRegex(GateError, "immutable"):
            self.store.save(self.run)
        # Retain defense-in-depth coverage for out-of-band database corruption.
        with self.store.connect() as db:
            db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(self.run), self.run["id"]))
        with patch("application_validation.requests.Session") as network:
            self.assertEqual(self.service.validate(self.run["id"])["status"], "blocked")
            network.assert_not_called()

    def test_endpoint_change_during_execution_invalidates_result_and_journal_keeps_every_decision(self):
        proposal = self.propose()
        self.approve(proposal)

        def change_endpoint(*args):
            os.environ["FACTORY_ORDERS_APP_URL"] = "http://localhost:8090"
            return {"status": "passed", "cases": [{"caseId": "list-contract", "status": "passed"}]}

        with patch("application_validation.execute_cases", side_effect=change_endpoint):
            result = self.service.validate(self.run["id"])
        self.assertEqual(result["status"], "blocked")
        self.approve(proposal)
        journal = self.client.get(self.url + "/journal/download")
        self.assertEqual(journal.status_code, 200)
        self.assertEqual(len(journal.json["approvals"]), 2)
        self.assertEqual(journal.json["results"][0]["id"], result["id"])
        other = self.store.create()["id"]
        response = self.client.get(f"/api/runs/{other}/application-tests/proposals/{proposal['id']}/download")
        self.assertEqual(response.status_code, 409)

    def test_csrf_retention_and_historical_guards(self):
        body = {"consent": True, "sourceDigest": source_bundle()["sourceDigest"]}
        self.assertEqual(self.client.post(self.url + "/proposals", json=body).status_code, 403)
        self.propose()
        with self.assertRaisesRegex(GateError, "unexecuted drafts"):
            self.store.delete_draft(self.run["id"])
        self.store.save({**self.run, "archived": True})
        self.assertEqual(self.client.post(self.url + "/proposals", json=body, headers=self.headers).status_code, 409)

    def test_source_and_journal_use_existing_authentication(self):
        with patch.dict(os.environ, {"FACTORY_PASSWORD": "synthetic-only"}):
            app = create_app(self.store, self.azure)
            self.addCleanup(app.extensions["factory"].pool.shutdown)
            client = app.test_client()
            self.assertEqual(client.get("/api/application-example/source").status_code, 401)
            self.assertEqual(client.get(self.url + "/journal/download").status_code, 401)
            self.assertEqual(client.post(self.url + "/approvals", json={}).status_code, 401)

    def test_validate_integration_blocks_failed_approved_tests_without_hiding_native_checks(self):
        factory = self.app.extensions["factory"]
        from test_engine_factory import Lab
        lab = Lab()
        lab.major, lab.version = 16, self.run["targetBuild"]
        self.run["baseline"] = copy.deepcopy(lab.fixture)
        self.run["stages"]["validate"] = {"status": "running"}
        self.store.save(self.run)
        factory.azure = lab
        with patch.object(factory.application_tests, "validate", return_value={"status": "failed", "id": "synthetic-result"}):
            checks, details = factory.execute_stage("validate", self.run)
        app_checks = [row for row in checks if row["id"] == "approved-application-tests"]
        self.assertEqual(app_checks[0]["status"], "fail")
        self.assertEqual(details["applicationTests"]["status"], "failed")
        self.assertTrue(any(row["id"] == "database-integrity" for row in checks))

    def test_reapproval_requires_real_validate_rerun_before_signoff_and_completed_run_is_frozen(self):
        from test_engine_factory import Lab, selected_run
        factory = self.app.extensions["factory"]
        factory.azure = Lab()
        self.run = selected_run(self.store)
        self.url = f"/api/runs/{self.run['id']}/application-tests"

        def execute(stage, approved=False):
            factory.submit(self.run["id"], stage, approved)
            factory.pool.submit(lambda: None).result(timeout=5)
            saved = self.store.get(self.run["id"])
            self.assertEqual(saved["stages"][stage]["status"], "passed", saved["stages"][stage])
            return saved

        for stage in ("discover", "assess", "plan", "prepare", "upgrade", "validate"):
            if stage == "upgrade":
                self.store.approve_recovery(self.run["id"], {"approved": True, **{key: "DBA reference" for key in
                    ("backupEvidence", "restoreTestEvidence", "keyRecoveryEvidence", "recoveryPlan")}})
            self.run = execute(stage, stage in ("prepare", "upgrade"))
        self.assertEqual(self.run["stages"]["validate"]["details"]["applicationTests"]["status"], "not-approved")
        proposal = self.propose()
        self.approve(proposal)
        with self.assertRaisesRegex(GateError, "passing Validate"):
            factory.submit(self.run["id"], "signoff", approved=True)
        with patch("application_validation.requests.Session", return_value=LocalSession(FixtureOrders())):
            self.run = execute("validate")
        self.assertEqual(self.run["stages"]["validate"]["details"]["applicationTests"]["status"], "passed")
        self.run = execute("signoff", True)
        self.assertEqual(self.run["stages"]["signoff"]["details"]["approvedExampleTests"]["status"], "passed")
        with self.assertRaises(GateError):
            self.service.approve(self.run["id"], self.approval_body(proposal), "operator")

    def test_component_attestations_cannot_resolve_application_failure(self):
        from component_coverage import validation_resolved
        from test_component_coverage import fixture_run, post_inventory
        run = post_inventory(fixture_run())
        validation = run["stages"]["validate"]
        validation["details"]["componentValidationGate"]["additionalCheckIds"] = ["approved-application-tests"]
        application = {"id": "approved-application-tests", "status": "pass"}
        validation["checks"].insert(-1, application)
        self.assertTrue(validation_resolved(run, {"validationAccepted": True}))
        application["status"] = "fail"
        self.assertFalse(validation_resolved(run, {"validationAccepted": True}))
