import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from app import create_app
from configuration import Configuration, ConfigurationError
from discovery import discovery_scope, resource_pages
from engine_factory import GateError, Store, TARGET_BUILD
from factory import Azure
from planning import PLANNING_KIND, create_planning_record

SUB = "11111111-1111-4111-8111-111111111111"
OTHER_SUB = "33333333-3333-4333-8333-333333333333"


def resources(subscription=SUB):
    base = f"/subscriptions/{subscription}/resourceGroups/estate/providers/"
    machine = {"id": base + "Microsoft.HybridCompute/machines/same-host", "name": "same-host",
               "subscriptionId": subscription, "resourceGroup": "estate",
               "properties": {"status": "Connected", "osName": "Windows"}}
    engine = {"id": base + "Microsoft.AzureArcData/sqlServerInstances/same-host_INSTANCE",
              "name": "same-host_INSTANCE", "subscriptionId": subscription, "resourceGroup": "estate",
              "properties": {"containerResourceId": machine["id"], "instanceName": "INSTANCE",
                             "serviceType": "Engine", "currentVersion": "15.0.4455.2"}}
    return engine, machine


def inventory():
    pairs = [resources(), resources(OTHER_SUB)]
    azure = Azure()
    azure.arm = Mock(side_effect=[{"data": [pair[0] for pair in pairs]},
                                  {"data": [pair[1] for pair in pairs]}])
    return azure.discover()


class DiscoveryTests(unittest.TestCase):
    def test_explicit_management_group_or_subscription_scope_and_optional_rg(self):
        config = Configuration.load({"FACTORY_MANAGEMENT_GROUP_ID": "customer-estate"})
        self.assertEqual(discovery_scope(config), {"managementGroups": ["customer-estate"], "resourceGroupFilter": None})
        with self.assertRaises(ConfigurationError):
            Configuration.load({"AZURE_SUBSCRIPTION_ID": SUB, "FACTORY_MANAGEMENT_GROUP_ID": "customer-estate"})
        azure = Mock()
        azure.arm.return_value = {"data": []}
        with patch.dict(os.environ, {"FACTORY_MANAGEMENT_GROUP_ID": "customer-estate"}, clear=True):
            self.assertEqual(resource_pages(azure, "microsoft.hybridcompute/machines"), [])
        body = azure.arm.call_args.args[2]
        self.assertEqual(body["managementGroups"], ["customer-estate"])
        self.assertNotIn("subscriptions", body)
        self.assertNotIn("resourceGroup =~", body["query"])

    def test_sql_and_machine_pages_are_both_completed_and_joined_by_full_id(self):
        first, first_machine = resources()
        second, second_machine = resources(OTHER_SUB)
        first_machine["properties"]["status"] = "Disconnected"
        azure = Azure()
        azure.arm = Mock(side_effect=[
            {"data": [first], "$skipToken": "engine-page-2", "resultTruncated": "true"},
            {"data": [second]},
            {"data": [first_machine], "$skipToken": "machine-page-2"},
            {"data": [second_machine]}])
        snapshot = azure.discover()
        self.assertEqual(len(snapshot["instances"]), 2)
        self.assertEqual({row["machineResourceId"] for row in snapshot["instances"]},
                         {first_machine["id"], second_machine["id"]})
        self.assertEqual([row["hostStatus"] for row in snapshot["instances"]], ["Disconnected", "Connected"])
        self.assertTrue(snapshot["paginationComplete"])
        self.assertIn("only resources visible", snapshot["notice"])
        self.assertEqual(azure.arm.call_args_list[1].args[2]["options"]["$skipToken"], "engine-page-2")
        self.assertEqual(azure.arm.call_args_list[3].args[2]["options"]["$skipToken"], "machine-page-2")

    def test_partial_duplicate_and_failed_pages_never_return_successful_inventory(self):
        engine, _ = resources()
        cases = [
            [{"data": [engine], "resultTruncated": True}],
            [{"data": [engine], "$skipToken": "repeat"}, {"data": [], "$skipToken": "repeat"}],
            [{"data": [engine], "$skipToken": "next"}, {"data": [engine]}],
            [{"data": [engine], "$skipToken": "next"}, requests.HTTPError("access denied")],
            [{"data": [engine], "totalRecords": 2}],
        ]
        for pages in cases:
            with self.subTest(pages=len(pages)):
                azure = Mock()
                azure.arm.side_effect = pages
                with self.assertRaises((GateError, requests.HTTPError)):
                    resource_pages(azure, "microsoft.azurearcdata/sqlserverinstances")


class PlanningAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Mock()
        self.azure.discover.return_value = inventory()
        with patch.dict(os.environ, {"FACTORY_PASSWORD": "test-only", "FACTORY_EXECUTION_ENABLED": "false"}):
            self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.client = self.app.test_client()
        self.auth = ("operator", "test-only")
        self.client.get("/", auth=self.auth)
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}
        self.ids = [row["id"] for row in self.azure.discover.return_value["instances"]]

    def create(self, ids=None):
        # Historical planning records remain readable and nonexecutable after native assignment ships.
        from types import SimpleNamespace
        try:
            run = create_planning_record(self.store, self.azure.discover(),
                                         self.ids if ids is None else ids, TARGET_BUILD)
            return SimpleNamespace(status_code=201, json=run)
        except GateError as error:
            return SimpleNamespace(status_code=409, json={"error": str(error)})

    def test_full_id_selection_is_immutable_non_executable_and_available_readonly(self):
        self.assertEqual(self.client.post("/api/runs", json={"resourceIds": self.ids}).status_code, 401)
        self.assertEqual(self.client.post("/api/runs", json={"resourceIds": self.ids}, auth=self.auth).status_code, 403)
        response = self.create()
        self.assertEqual(response.status_code, 201)
        run = response.json
        self.assertEqual(run["kind"], PLANNING_KIND)
        self.assertEqual([target["resourceId"] for target in run["targets"]], self.ids)
        self.assertEqual(len({target["serverResourceId"] for target in run["targets"]}), 2)
        self.assertEqual(run["stages"]["discover"]["status"], "observed")
        self.assertNotIn("assess", run["stages"])
        self.assertNotIn("baseline", run)
        self.azure.discover.return_value = {"instances": []}
        self.assertEqual(self.store.get(run["id"]), run)
        self.assertIn(run["id"], [item["id"] for item in self.client.get("/api/runs", auth=self.auth).json])
        self.assertFalse(self.client.get(f"/api/runs/{run['id']}/plan-options", auth=self.auth).json["candidates"][0]["executionAvailable"])
        for action in ("discover", "assess", "plan", "prepare", "upgrade", "validate", "signoff", "recover"):
            result = self.client.post(f"/api/runs/{run['id']}/actions/{action}", json={"approved": True},
                                      auth=self.auth, headers=self.headers)
            self.assertEqual(result.status_code, 409)
            with self.assertRaises(GateError):
                self.app.extensions["factory"].submit(run["id"], action, approved=True)
        self.assertEqual(self.store.jobs(run["id"]), [])
        components_url = f"/api/runs/{run['id']}/components"
        component_view = self.client.get(components_url, auth=self.auth).json
        self.assertFalse(component_view["reviewAllowed"])
        self.assertFalse(component_view["upgradeAllowed"])
        self.assertIsNone(component_view["inventoryDigest"])
        from test_component_coverage import phase_record
        review = phase_record(component_view, "ssis", "plan")
        self.assertEqual(self.client.post(components_url + "/reviews", json=review,
                                         auth=self.auth, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.get(components_url, auth=self.auth).json["reviewHistoryCount"], 0)
        self.azure.guest.assert_not_called()
        self.azure.owned.assert_not_called()
        self.assertEqual(self.store.get(run["id"]), run)

    def test_unknown_duplicate_unresolved_or_partial_selection_is_rejected(self):
        for ids in ([], self.ids * 2, ["same-host"], [self.ids[0] + "missing"]):
            with self.subTest(ids=ids):
                self.assertEqual(self.create(ids).status_code, 409)
        for mutate in ("partial", "unresolved", "unknown-instance"):
            snapshot = inventory()
            if mutate == "partial":
                snapshot["paginationComplete"] = False
            elif mutate == "unresolved":
                snapshot["instances"][0]["machineResourceId"] = None
            else:
                snapshot["instances"][0]["instanceName"] = None
            self.azure.discover.return_value = snapshot
            self.assertEqual(self.create().status_code, 409)
        self.assertEqual(self.store.list(), [])

    def test_intake_binds_resource_id_even_for_same_host_and_instance_across_subscriptions(self):
        run = self.create().json
        route = f"/api/runs/{run['id']}/upgrade-assessment"
        scope = {"source": "same-host", "instance": "INSTANCE", "targetBuild": run["targetBuild"], "databases": []}
        def upload(declared):
            with io.BytesIO(b'{"syntheticTest":true}') as content:
                response = self.client.post(route, data={"report": (content, "synthetic.json"),
                                                        "scope": json.dumps(declared)},
                                            auth=self.auth, headers=self.headers)
            response.request.environ["wsgi.input"].close()
            self.addCleanup(response.close)
            return response
        self.assertEqual(upload(scope).status_code, 409)
        self.assertEqual(upload({**scope, "resourceId": self.ids[0] + "missing"}).status_code, 409)
        response = upload({**scope, "resourceId": self.ids[1]})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["operatorDeclaredScope"]["resourceId"], self.ids[1])
        self.assertIsNone(self.client.get(route, auth=self.auth).json["knownScope"]["sourceBuild"])
        self.assertEqual(self.store.get(run["id"]), run)

    def test_selected_id_cannot_validate_identity_unproven_report_with_matching_names(self):
        from test_assessment_intake import synthetic_ssms_report
        run = self.create().json
        scope = {"source": "same-host", "instance": "INSTANCE", "resourceId": self.ids[1],
                 "sourceBuild": "15.0.4455.2", "targetBuild": run["targetBuild"], "databases": ["ActualDb"]}
        report = synthetic_ssms_report("same-host")
        report["ServerInstances"][0]["ServerName"] = "same-host"
        with io.BytesIO(json.dumps(report).encode()) as content:
            response = self.client.post(f"/api/runs/{run['id']}/upgrade-assessment",
                                        data={"report": (content, "synthetic.json"), "scope": json.dumps(scope)},
                                        auth=self.auth, headers=self.headers)
        response.request.environ["wsgi.input"].close()
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 201)
        validation = response.json["validation"]
        self.assertTrue(validation["formatRecognized"])
        self.assertTrue(validation["report"]["emptyCompatibilityResult"])
        self.assertFalse(validation["scopeValidated"])
        self.assertEqual(validation["compatibilityStatus"], "Not assessed")
        identity = next(binding for binding in validation["bindings"] if binding["field"] == "Azure Engine resource ID")
        self.assertEqual(identity["status"], "operator-declared-only")
        self.assertIsNone(identity["reported"])
        self.assertEqual(self.store.get(run["id"]), run)


if __name__ == "__main__":
    unittest.main()
