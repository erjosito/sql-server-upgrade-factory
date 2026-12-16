"""Entirely mocked ARM tests; no Azure credentials, network or guest dispatch."""

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid

from operator_tools.azure_vm import ARM, GateError, Journal, Operator, Uncertain, digest


SUB = "11111111-1111-4111-8111-111111111111"
GROUP = f"/subscriptions/{SUB}/resourceGroups/lab"
VM = GROUP + "/providers/Microsoft.Compute/virtualMachines/sql"
ARC = GROUP + "/providers/Microsoft.HybridCompute/machines/sql"
DISK = GROUP + "/providers/Microsoft.Compute/disks/os"
SCOPE = {"owner": "operator@example.test", "vm": VM, "arc": ARC, "sourceDisk": DISK, "change": "CHG-22"}


class Response:
    def __init__(self, value=None, status=200, headers=None):
        self.value, self.status_code, self.headers = value or {}, status, headers or {}

    def json(self):
        return copy.deepcopy(self.value)


class MemoryJournal:
    def __init__(self):
        self.data = None
        self.saved = []

    def save(self):
        self.saved.append(copy.deepcopy(self.data))


class MockARM:
    def __init__(self, journal):
        self.journal = journal
        self.calls = []
        self.power = "running"
        self.queue = {"value": []}
        self.mutation_response = None
        self.operation_response = Response({"status": "InProgress"})
        self.operation_url = ARM + f"/subscriptions/{SUB}/providers/Microsoft.Compute/locations/eastus/operations/one"
        self.resources = {
            VM: {
                "id": VM, "name": "sql", "etag": '"vm-v1"', "location": "eastus",
                "tags": {"factoryOwner": SCOPE["owner"]},
                "properties": {
                    "provisioningState": "Succeeded",
                    "securityProfile": {"securityType": "TrustedLaunch",
                                        "uefiSettings": {"secureBootEnabled": True, "vTpmEnabled": True}},
                    "storageProfile": {
                        "imageReference": {"publisher": "MicrosoftWindowsServer", "sku": "2022-datacenter"},
                        "dataDisks": [],
                        "osDisk": {"name": "os", "createOption": "FromImage", "osType": "Windows",
                                   "caching": "ReadWrite", "deleteOption": "Delete",
                                   "diskSizeGB": 128, "writeAcceleratorEnabled": False,
                                   "managedDisk": {"id": DISK, "storageAccountType": "Premium_LRS",
                                                   "diskEncryptionSet": {"id": GROUP + "/des/one"}}},
                    },
                },
            },
            ARC: {"id": ARC, "name": "sql", "tags": {"factoryOwner": SCOPE["owner"]}},
            DISK: {
                "id": DISK, "etag": '"source-v1"', "location": "eastus", "zones": ["1"],
                "tags": {"factoryOwner": SCOPE["owner"]}, "sku": {"name": "Premium_LRS", "tier": "Premium"},
                "managedBy": VM,
                "properties": {
                    "uniqueId": "source-creation-identity", "provisioningState": "Succeeded",
                    "diskState": "Attached", "osType": "Windows", "hyperVGeneration": "V2",
                    "diskSizeGB": 128, "encryption": {"type": "EncryptionAtRestWithCustomerKey",
                                                     "diskEncryptionSetId": GROUP + "/des/one"},
                    "securityProfile": {"securityType": "TrustedLaunch"},
                    "tier": "P10", "networkAccessPolicy": "DenyAll", "publicNetworkAccess": "Disabled",
                    "burstingEnabled": False, "supportedCapabilities": {"architecture": "x64"},
                    "creationData": {"createOption": "FromImage"},
                },
            },
        }

    def request(self, method, url, body=None, headers=None):
        self.calls.append((method, url, copy.deepcopy(body), copy.deepcopy(headers)))
        path = urlsplit(url).path
        if method == "GET":
            if url == self.operation_url:
                return self.operation_response
            if path == VM + "/instanceView":
                return Response({"statuses": [{"code": "PowerState/" + self.power}]})
            if path == ARC + "/runCommands":
                return self.queue if isinstance(self.queue, Response) else Response(self.queue)
            return Response(self.resources[path]) if path in self.resources else Response(status=404)
        # Every mutation must already have durable dispatch intent.
        last = self.journal.saved[-1]["operations"]
        assert any(o["state"] == "dispatching" and o["target"] == path for o in last.values())
        assert headers["x-ms-client-request-id"]
        if method == "POST":
            self.power = "deallocated" if path.endswith("/deallocate") else "running"
        elif method == "PUT":
            resource = copy.deepcopy(body)
            resource.update(id=path, etag='"created-v1"')
            props = resource["properties"]
            if "/snapshots/" in path:
                source = self.resources[DISK]["properties"]
                for key in ("osType", "hyperVGeneration", "diskSizeGB"):
                    props[key] = source[key]
            props.update(uniqueId="creation-" + path.rsplit("/", 1)[1], provisioningState="Succeeded")
            if "/disks/" in path:
                props["diskState"] = "Unattached"
            self.resources[path] = resource
        elif method == "PATCH":
            os_disk = body["properties"]["storageProfile"]["osDisk"]
            self.resources[VM]["properties"]["storageProfile"]["osDisk"].update(copy.deepcopy(os_disk))
            self.resources[os_disk["managedDisk"]["id"]]["managedBy"] = VM
            self.resources[os_disk["managedDisk"]["id"]]["properties"]["diskState"] = "Attached"
            self.resources[DISK].pop("managedBy", None)
            self.resources[DISK]["properties"]["diskState"] = "Unattached"
        elif method == "DELETE":
            del self.resources[path]
        if isinstance(self.mutation_response, Exception):
            raise self.mutation_response
        return self.mutation_response or Response(status=200, headers={"x-ms-request-id": "accepted-request"})

    @property
    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.journal = MemoryJournal()
        self.arm = MockARM(self.journal)
        self.operator = Operator(self.arm, self.journal, attempts=2, interval=0, sleep=lambda _: None)
        self.operator.init(copy.deepcopy(SCOPE))
        self.approval = {"scope": copy.deepcopy(SCOPE), "task": self.journal.data["task"],
                         "approvedBy": "reviewer@example.test",
                         "steps": ["deallocate-capture", "capture", "start-capture", "deallocate-reset",
                                   "reset-copy", "reset-swap", "start-reset", "cleanup-snapshot", "cleanup-disk"],
                         "expiresAt": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
        self.clearance = {
            "task": self.journal.data["task"], "scopeDigest": digest(SCOPE), "change": "CHG-22",
            "resolvedBy": "operator@example.test", "observedAt": datetime.now(timezone.utc).isoformat(),
            "evidenceReferences": ["private-evidence/app-normal-resolution.json#sha256"],
            "appWorkCleared": True, "appLeasesCleared": True, "resolvedNormally": True,
            "dispatchQuiesced": True,
        }

    def run_step(self, step):
        return self.operator.execute(step, self.approval, self.clearance)

    def capture(self):
        self.run_step("deallocate-capture")
        self.run_step("capture")

    def reset_copy(self):
        self.capture()
        self.run_step("start-capture")
        self.run_step("deallocate-reset")
        self.run_step("reset-copy")

    def assert_blocked_without_write(self, step):
        before = len(self.arm.writes)
        with self.assertRaises(GateError):
            self.run_step(step)
        self.assertEqual(len(self.arm.writes), before)

    def test_init_is_read_only_and_binds_exact_scope(self):
        self.assertEqual(self.arm.writes, [])
        self.assertEqual(self.journal.data["scope"], SCOPE)
        self.assertEqual(self.journal.data["sourceUniqueId"], "source-creation-identity")
        for field in SCOPE:
            with self.subTest(field=field):
                approval = copy.deepcopy(self.approval)
                approval["scope"][field] += "-wrong"
                with self.assertRaises(GateError):
                    self.operator.execute("deallocate-capture", approval, self.clearance)
        self.assertEqual(self.arm.writes, [])

    def test_ownership_resource_identity_and_data_disks_fail_closed(self):
        for resource in (VM, ARC, DISK):
            original = copy.deepcopy(self.arm.resources[resource])
            for key, value in (("id", resource + "-wrong"), ("tags", {"factoryOwner": "someone-else"})):
                with self.subTest(resource=resource, field=key):
                    self.arm.resources[resource][key] = value
                    self.assert_blocked_without_write("deallocate-capture")
                    self.arm.resources[resource] = copy.deepcopy(original)
        profile = self.arm.resources[VM]["properties"]["storageProfile"]
        for disks in (None, [{"lun": 0, "managedDisk": {"id": "data"}}]):
            profile["dataDisks"] = disks
            self.assert_blocked_without_write("deallocate-capture")

    def test_initialization_rejects_correctly_owned_but_differently_named_host_pair(self):
        journal = MemoryJournal()
        arm = MockARM(journal)
        different_arc = ARC.rsplit("/", 1)[0] + "/another-host"
        arm.resources[different_arc] = arm.resources.pop(ARC)
        arm.resources[different_arc].update(id=different_arc, name="another-host")
        scope = copy.deepcopy(SCOPE)
        scope["arc"] = different_arc
        operator = Operator(arm, journal)
        with self.assertRaisesRegex(GateError, "host resource names"):
            operator.init(scope)
        self.assertIsNone(journal.data)
        self.assertEqual(journal.saved, [])
        self.assertEqual(arm.writes, [])

    def test_missing_or_changed_host_names_fail_closed(self):
        for resource in (VM, ARC):
            for name in (None, "", "another-host"):
                with self.subTest(resource=resource, name=name):
                    self.arm.resources[resource]["name"] = name
                    self.assert_blocked_without_write("deallocate-capture")
            self.arm.resources[resource]["name"] = "sql"

    def test_cold_capture_requires_empty_queue_before_deallocate_and_snapshot(self):
        blocked_queues = (
            {"value": [{"name": "unknown"}]},
            {"value": [{"name": "terminal", "properties": {"provisioningState": "Succeeded"}}]},
            {"value": [], "nextLink": "more"}, {}, {"value": None}, Response(status=403),
        )
        for queue in blocked_queues:
            with self.subTest(step="deallocate-capture", queue=queue):
                self.arm.queue = queue
                self.assert_blocked_without_write("deallocate-capture")
        self.arm.queue = {"value": []}
        self.run_step("deallocate-capture")
        for queue in blocked_queues:
            with self.subTest(step="capture", queue=queue):
                self.arm.queue = queue
                self.assert_blocked_without_write("capture")
        self.assertEqual(len(self.arm.writes), 1)
        self.assertEqual(self.arm.power, "deallocated")

    def test_source_disk_id_creation_identity_and_settings_cannot_change(self):
        os_disk = self.arm.resources[VM]["properties"]["storageProfile"]["osDisk"]
        os_disk["managedDisk"]["id"] = DISK + "-new"
        self.assert_blocked_without_write("deallocate-capture")
        os_disk["managedDisk"]["id"] = DISK
        disk_props = self.arm.resources[DISK]["properties"]
        disk_props["uniqueId"] = "new-source-same-path"
        self.assert_blocked_without_write("deallocate-capture")
        disk_props["uniqueId"] = "source-creation-identity"
        disk_props["encryption"] = {}
        self.assert_blocked_without_write("deallocate-capture")

    def test_approval_and_normal_app_resolution_must_be_fresh_and_attributed(self):
        for field, value in (("appWorkCleared", False), ("appLeasesCleared", False),
                             ("resolvedNormally", False), ("evidenceReferences", []),
                             ("dispatchQuiesced", False),
                             ("observedAt", "2000-01-01T00:00:00+00:00"), ("change", "other"),
                             ("resolvedBy", "")):
            original = copy.deepcopy(self.clearance)
            self.clearance[field] = value
            self.assert_blocked_without_write("deallocate-capture")
            self.clearance = original
        self.approval["expiresAt"] = "2000-01-01T00:00:00+00:00"
        self.assert_blocked_without_write("deallocate-capture")

    def test_capture_is_explicit_cold_and_never_automatically_restarts(self):
        self.assert_blocked_without_write("capture")
        self.capture()
        self.assertEqual(self.arm.power, "deallocated")
        self.assertEqual([c[0] for c in self.arm.writes], ["POST", "PUT"])
        self.assertTrue(self.arm.writes[-1][3]["If-None-Match"] == "*")
        self.assertEqual(self.journal.data["operations"]["capture"]["state"], "succeeded")
        self.assertIn("Not SQL backup/restore proof", self.journal.data["protection"]["limitations"])
        self.assert_blocked_without_write("capture")
        self.run_step("start-capture")
        self.assertEqual(self.arm.power, "running")

    def test_operator_can_explicitly_restart_after_aborting_or_terminally_failed_capture(self):
        self.run_step("deallocate-capture")
        self.journal.data["operations"]["capture"] = {"state": "failed", "error": {"type": "TerminalCaptureFailure"}}
        self.journal.save()
        self.run_step("start-capture")
        self.assertEqual(self.arm.power, "running")
        self.assertNotIn("protection", self.journal.data)
        self.assertEqual(self.journal.data["operations"]["capture"]["state"], "failed")

    def test_unresolved_vm_provisioning_blocks_before_dispatch(self):
        self.arm.resources[VM]["properties"]["provisioningState"] = "Updating"
        self.assert_blocked_without_write("deallocate-capture")

    def test_cleanup_can_remove_only_task_disk_after_operator_restores_original(self):
        self.reset_copy()
        self.run_step("reset-swap")
        restored = self.journal.data["planned"]["disk"]
        self.arm.resources[VM]["properties"]["storageProfile"]["osDisk"] = copy.deepcopy(
            self.journal.data["originalOsDisk"])
        self.arm.resources[DISK]["managedBy"] = VM
        self.arm.resources[DISK]["properties"]["diskState"] = "Attached"
        self.arm.resources[restored].pop("managedBy")
        self.arm.resources[restored]["properties"]["diskState"] = "Unattached"
        self.run_step("cleanup-disk")
        self.assertIn(DISK, self.arm.resources)
        self.assertNotIn(restored, self.arm.resources)
        self.assertEqual(self.journal.data["operations"]["reset-swap"]["state"], "succeeded")

    def test_capture_incomplete_or_wrong_coverage_never_allows_start(self):
        self.run_step("deallocate-capture")
        original = self.arm.request

        def partial(method, url, body=None, headers=None):
            result = original(method, url, body, headers)
            if method == "PUT":
                self.arm.resources[self.journal.data["planned"]["snapshot"]]["properties"]["diskSizeGB"] = 1
            return result

        with patch.object(self.arm, "request", side_effect=partial):
            with self.assertRaises(Uncertain):
                self.run_step("capture")
        self.assertEqual(self.arm.power, "deallocated")
        self.assertNotIn("snapshot", self.journal.data["resources"])
        self.assert_blocked_without_write("start-capture")

    def test_all_arc_commands_and_queue_uncertainty_block_reset(self):
        self.capture()
        for queue in ({"value": [{"name": "unknown", "properties": {}}]},
                      {"value": [{"name": "terminal", "properties": {"provisioningState": "Succeeded"}}]},
                      {"value": [], "nextLink": "more"}, {}, {"value": None},
                      Response(status=403)):
            with self.subTest(queue=queue):
                self.arm.queue = queue
                self.assert_blocked_without_write("deallocate-reset")
        self.assertEqual([c for c in self.arm.writes if "/runCommands" in c[1]], [])

    def test_queue_is_rechecked_before_disk_swap_and_old_agent_start(self):
        self.reset_copy()
        self.arm.queue = {"value": [{"name": "new-unknown"}]}
        self.assert_blocked_without_write("reset-swap")
        self.arm.queue = {"value": []}
        self.run_step("reset-swap")
        self.arm.queue = {"value": [{"name": "terminal"}]}
        self.assert_blocked_without_write("start-reset")

    def test_copy_and_swap_preserve_disk_sku_options_security_and_creation_semantics(self):
        for create_option in ("FromImage", "Attach"):
            with self.subTest(create_option=create_option):
                self.setUp()
                os_disk = self.arm.resources[VM]["properties"]["storageProfile"]["osDisk"]
                os_disk["createOption"] = create_option
                self.journal.data["originalOsDisk"]["createOption"] = create_option
                original_os = copy.deepcopy(os_disk)
                original_image = copy.deepcopy(self.arm.resources[VM]["properties"]["storageProfile"]["imageReference"])
                self.reset_copy()
                disk_id = self.journal.data["planned"]["disk"]
                disk = self.arm.resources[disk_id]
                self.assertEqual(Operator.disk_template(disk), self.journal.data["sourceTemplate"])
                self.assertEqual(disk["properties"]["creationData"]["createOption"], "Copy")
                self.run_step("reset-swap")
                patched = self.arm.writes[-1]
                expected = copy.deepcopy(original_os)
                expected.pop("createOption")
                expected["managedDisk"]["id"] = disk_id
                expected["name"] = disk_id.rsplit("/", 1)[1]
                self.assertEqual(patched[2]["properties"]["storageProfile"]["osDisk"], expected)
                self.assertNotIn("createOption", patched[2]["properties"]["storageProfile"]["osDisk"])
                self.assertEqual(self.arm.resources[VM]["properties"]["storageProfile"]["osDisk"]["createOption"],
                                 create_option)
                self.assertEqual(patched[2]["properties"]["securityProfile"],
                                 self.journal.data["vmSecurityProfile"])
                self.assertEqual(patched[3]["If-Match"], '"vm-v1"')
                self.assertEqual(self.arm.resources[VM]["properties"]["storageProfile"]["imageReference"], original_image)
                self.assertEqual(self.arm.power, "deallocated")
                self.run_step("start-reset")
                self.assertEqual(self.arm.power, "running")

    def test_os_disk_creation_semantics_change_blocks_swap(self):
        self.reset_copy()
        self.arm.resources[VM]["properties"]["storageProfile"]["osDisk"]["createOption"] = "Attach"
        self.assert_blocked_without_write("reset-swap")

    def test_preexisting_task_resource_name_is_not_overwritten_or_adopted(self):
        self.run_step("deallocate-capture")
        snapshot = self.journal.data["planned"]["snapshot"]
        self.arm.resources[snapshot] = {"id": snapshot, "tags": self.operator.tags()}
        self.assert_blocked_without_write("capture")
        self.assert_blocked_without_write("cleanup-snapshot")
        self.assertNotIn("snapshot", self.journal.data["resources"])

    def test_timeout_keeps_accepted_identity_blocks_replay_and_reconciles_get_only(self):
        self.arm.mutation_response = Response(status=202, headers={
            "Azure-AsyncOperation": self.arm.operation_url, "x-ms-request-id": "request-22"})
        with self.assertRaises(Uncertain):
            self.run_step("deallocate-capture")
        op = self.journal.data["operations"]["deallocate-capture"]
        self.assertEqual(op["state"], "uncertain")
        self.assertEqual(op["operation"], self.arm.operation_url)
        self.assertEqual(op["requestId"], "request-22")
        self.assert_blocked_without_write("deallocate-capture")
        self.assert_blocked_without_write("capture")
        before = len(self.arm.calls)
        self.arm.operation_response = Response({"status": "Succeeded"})
        self.operator.reconcile("deallocate-capture")
        self.assertTrue(all(call[0] == "GET" for call in self.arm.calls[before:]))
        self.assertEqual(op["state"], "succeeded")
        self.assert_blocked_without_write("deallocate-capture")

    def test_202_without_identity_and_transport_loss_never_blindly_replay(self):
        for result in (Response(status=202), OSError("connection lost after send")):
            with self.subTest(result=result):
                self.setUp()
                self.arm.mutation_response = result
                with self.assertRaises(Uncertain):
                    self.run_step("deallocate-capture")
                self.assert_blocked_without_write("deallocate-capture")
                with self.assertRaises(GateError):
                    self.operator.reconcile("deallocate-capture")
                self.assertEqual(len(self.arm.writes), 1)

    def test_unknown_status_or_foreign_operation_endpoint_never_counts_as_success(self):
        for endpoint in (self.arm.operation_url, "https://evil.example/operation",
                         ARM + "/subscriptions/00000000-0000-0000-0000-000000000000/operations/one"):
            with self.subTest(endpoint=endpoint):
                self.setUp()
                self.arm.mutation_response = Response(status=202, headers={"Azure-AsyncOperation": endpoint})
                self.arm.operation_response = Response({"status": "Unknown"})
                with self.assertRaises(Uncertain):
                    self.run_step("deallocate-capture")
                self.assertEqual(self.journal.data["operations"]["deallocate-capture"]["state"], "uncertain")
                if endpoint != self.arm.operation_url:
                    self.assertFalse(any(c[0] == "GET" and c[1] == endpoint for c in self.arm.calls))

    def test_async_terminal_failure_is_recorded_without_replay(self):
        self.arm.mutation_response = Response(status=202, headers={"Azure-AsyncOperation": self.arm.operation_url})
        self.arm.operation_response = Response({"status": "Failed"})
        with self.assertRaises(Uncertain):
            self.run_step("deallocate-capture")
        self.assertEqual(self.journal.data["operations"]["deallocate-capture"]["state"], "failed")
        self.assert_blocked_without_write("deallocate-capture")
        self.assert_blocked_without_write("capture")
        self.assertEqual(len(self.arm.writes), 1)

    def test_uncertain_disk_swap_can_be_reconciled_without_writing_or_starting(self):
        self.reset_copy()
        self.arm.mutation_response = Response(status=202, headers={"Azure-AsyncOperation": self.arm.operation_url})
        with self.assertRaises(Uncertain):
            self.run_step("reset-swap")
        self.assertEqual(self.arm.power, "deallocated")
        self.assert_blocked_without_write("start-reset")
        self.arm.operation_response = Response({"status": "Succeeded"})
        before = len(self.arm.calls)
        self.operator.reconcile("reset-swap")
        self.assertTrue(all(call[0] == "GET" for call in self.arm.calls[before:]))
        self.assertEqual(self.arm.power, "deallocated")
        self.assertEqual(self.journal.data["operations"]["reset-swap"]["state"], "succeeded")

    def test_data_disk_added_or_source_changed_after_capture_blocks_reset(self):
        self.capture()
        vm = self.arm.resources[VM]
        vm["properties"]["storageProfile"]["dataDisks"] = [{"lun": 0}]
        self.assert_blocked_without_write("deallocate-reset")
        vm["properties"]["storageProfile"]["dataDisks"] = []
        vm["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"] = DISK + "-other"
        self.assert_blocked_without_write("deallocate-reset")

    def test_reset_disk_security_downgrade_is_not_accepted(self):
        self.capture()
        self.run_step("deallocate-reset")
        original = self.arm.request

        def downgrade(method, url, body=None, headers=None):
            response = original(method, url, body, headers)
            if method == "PUT":
                self.arm.resources[self.journal.data["planned"]["disk"]]["properties"]["securityProfile"] = {}
            return response

        with patch.object(self.arm, "request", side_effect=downgrade):
            with self.assertRaises(Uncertain):
                self.run_step("reset-copy")
        self.assertNotIn("disk", self.journal.data["resources"])
        self.assert_blocked_without_write("reset-swap")
        self.assert_blocked_without_write("cleanup-disk")

    def test_completed_copy_security_is_rechecked_immediately_before_swap(self):
        self.reset_copy()
        disk = self.arm.resources[self.journal.data["planned"]["disk"]]
        disk["properties"]["encryption"] = {"type": "EncryptionAtRestWithPlatformKey"}
        self.assert_blocked_without_write("reset-swap")

    def test_captured_snapshot_coverage_is_rechecked_before_copy(self):
        self.capture()
        self.run_step("deallocate-reset")
        snapshot = self.arm.resources[self.journal.data["planned"]["snapshot"]]
        snapshot["properties"]["creationData"]["sourceResourceId"] = DISK + "-another"
        self.assert_blocked_without_write("reset-copy")

    def test_persistence_failure_prevents_dispatch(self):
        with patch.object(self.journal, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.run_step("deallocate-capture")
        self.assertEqual(self.arm.writes, [])

    def test_cleanup_only_exact_created_resource_with_matching_creation_id_and_etag(self):
        self.capture()
        snapshot_id = self.journal.data["planned"]["snapshot"]
        snapshot = self.arm.resources[snapshot_id]
        snapshot["properties"]["uniqueId"] = "recreated-same-name"
        self.assert_blocked_without_write("cleanup-snapshot")
        snapshot["properties"]["uniqueId"] = self.journal.data["resources"]["snapshot"]["uniqueId"]
        original_id = self.journal.data["planned"]["snapshot"]
        self.journal.data["planned"]["snapshot"] = DISK
        self.assert_blocked_without_write("cleanup-snapshot")
        self.journal.data["planned"]["snapshot"] = original_id
        self.run_step("cleanup-snapshot")
        self.assertNotIn(snapshot_id, self.arm.resources)
        self.assertIn(DISK, self.arm.resources)
        self.assertEqual(self.journal.data["protectionStatus"], "deleted")
        self.assertEqual(self.arm.writes[-1][3]["If-Match"], '"created-v1"')
        self.assert_blocked_without_write("cleanup-snapshot")

    def test_cleanup_rejects_changed_tags_or_unverified_manifest(self):
        self.capture()
        snapshot_id = self.journal.data["planned"]["snapshot"]
        tags = self.arm.resources[snapshot_id]["tags"]
        tags["operatorTask"] = "another-task"
        self.assert_blocked_without_write("cleanup-snapshot")
        tags["operatorTask"] = self.journal.data["task"]
        self.journal.data["resources"]["snapshot"]["created"] = False
        self.assert_blocked_without_write("cleanup-snapshot")

    def test_cleanup_refuses_attached_replacement_disk(self):
        self.reset_copy()
        self.run_step("reset-swap")
        self.assert_blocked_without_write("cleanup-disk")
        self.assertIn(DISK, self.arm.resources)

    def test_failed_start_is_not_replayed_and_does_not_change_capture_evidence(self):
        self.capture()
        protection = copy.deepcopy(self.journal.data["protection"])
        self.arm.mutation_response = OSError("start response lost")
        with self.assertRaises(Uncertain):
            self.run_step("start-capture")
        self.assertEqual(self.journal.data["protection"], protection)
        self.assert_blocked_without_write("start-capture")
        self.assert_blocked_without_write("cleanup-snapshot")

    def test_journal_persists_atomically_without_overwriting_pending_evidence(self):
        path = Path(".operator-journal-test-" + uuid.uuid4().hex + ".json")
        pending = path.with_name(path.name + ".pending")
        try:
            journal = Journal(path)
            journal.data = {"operation": "dispatching"}
            journal.save()
            self.assertEqual(Journal(path).data, journal.data)
            pending.write_text("crash evidence", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                journal.save()
            self.assertEqual(pending.read_text(encoding="utf-8"), "crash evidence")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), journal.data)
        finally:
            path.unlink(missing_ok=True)
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
