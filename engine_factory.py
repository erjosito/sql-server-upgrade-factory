"""Approval-gated, identity-bound Arc SQL upgrades and the legacy disposable pilot."""
import base64
import gzip
import hashlib
import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from pathlib import Path

import requests
from azure.core.exceptions import HttpResponseError, ResourceExistsError
from azure.storage.blob import BlobLeaseClient, BlobServiceClient, BlobSasPermissions, generate_blob_sas

from factory import Azure as BaseAzure, Store as BaseStore, GateError, SOURCE, SUBSCRIPTION, GROUP, UTC, now, check, azure_read
from configuration import Configuration, OWNER, RG, LOCATION, flag, render_guest
from planning import PLANNING_KIND
from query_comparison import post_upgrade_start
from component_coverage import ComponentCoverage, component_context, coverage_view, validation_resolved
from targets import TARGET_KIND, assignment, target_runs, scoped_inventory
from upgrade_profiles import DEFAULT_TARGET_BUILD, target_profile
from execution_audit import ExecutionAudit, report, retain_control, upgrade_resolved

STAGES = ("discover", "assess", "plan", "prepare", "upgrade", "validate", "signoff")
KIND = "instance-upgrade-v1"
TARGET_BUILD = DEFAULT_TARGET_BUILD
COMPUTE = f"/resourceGroups/{RG}/providers/Microsoft.Compute"
VM_PATH = COMPUTE + f"/virtualMachines/{SOURCE}"
ARC_PATH = f"/resourceGroups/{GROUP}/providers/Microsoft.HybridCompute/machines/{SOURCE}"


class UncertainExecution(GateError):
    pass


def inline_guest_script(script):
    limit = 28 * 1024
    if len(script.encode("utf-8")) <= limit:
        return script
    payload = base64.b64encode(gzip.compress(script.encode("utf-8"), mtime=0)).decode("ascii")
    bootstrap = f"""param([string]$EvidenceUri)
$ErrorActionPreference = 'Stop'
$factorySourceBytes = [Convert]::FromBase64String('{payload}')
$factorySourceStream = [IO.MemoryStream]::new($factorySourceBytes)
$factorySourceGzip = [IO.Compression.GzipStream]::new($factorySourceStream, [IO.Compression.CompressionMode]::Decompress)
$factorySourceReader = [IO.StreamReader]::new($factorySourceGzip, [Text.Encoding]::UTF8)
try {{ $factoryExpandedScript = $factorySourceReader.ReadToEnd() }}
finally {{ $factorySourceReader.Dispose(); $factorySourceGzip.Dispose(); $factorySourceStream.Dispose() }}
& ([scriptblock]::Create($factoryExpandedScript)) -EvidenceUri $EvidenceUri
"""
    if len(bootstrap.encode("utf-8")) > limit:
        raise GateError("The fixed guest script exceeds the bounded Arc inline payload after compression.")
    return bootstrap


class Store(BaseStore):
    @staticmethod
    def _machine_identity(run):
        if not isinstance(run, dict):
            return None
        if run.get("kind") == TARGET_KIND:
            try:
                return assignment(run)["serverResourceId"].casefold()
            except GateError:
                return None
        if (run.get("kind") == KIND and SOURCE and GROUP and SUBSCRIPTION
                and run.get("source") == SOURCE):
            return f"/subscriptions/{SUBSCRIPTION}{ARC_PATH}".casefold()
        return None

    def _job_blocks(self, run, status, other):
        if status == "running":
            return True
        current, previous = self._machine_identity(run), self._machine_identity(other)
        return not current or not previous or current == previous

    def create_targets(self, inventory, resource_ids, target_build):
        target_profile(target_build)
        runs = target_runs(inventory, resource_ids, target_build)
        with self.connect() as db:
            db.executemany("INSERT INTO runs VALUES (?,?,?)",
                           [(run["id"], run["created"], json.dumps(run)) for run in runs])
        return runs

    def save(self, data):
        current = self.get(data["id"])
        if current.get("kind") == TARGET_KIND:
            for key in ("kind", "source", "targets", "targetBuild", "selection"):
                if current.get(key) != data.get(key):
                    raise GateError("Native execution identity and target build are immutable.")
        elif current.get("kind") == KIND and current.get("targetBuild") != data.get("targetBuild"):
            raise GateError("The target build is immutable. Create a new run to choose another target.")
        super().save(data)

    def approve_recovery(self, run_id, body):
        fields = ("backupEvidence", "restoreTestEvidence", "keyRecoveryEvidence", "recoveryPlan")
        if (not isinstance(body, dict) or set(body) != {*fields, "approved"} or body["approved"] is not True or
                any(not isinstance(body[field], str) or not 1 <= len(body[field].strip()) <= 2000 for field in fields)):
            raise GateError("Explicit approval and backupEvidence, restoreTestEvidence, keyRecoveryEvidence and recoveryPlan references (1-2000 characters each) are required.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self._locked_run(db, run_id)
            assignment(run)
            if (run.get("archived") or "previewSnapshot" in run or run["stages"].get("prepare", {}).get("status") != "passed"
                    or run["stages"].get("upgrade") or
                    db.execute("SELECT 1 FROM jobs WHERE status IN ('running','uncertain')").fetchone()):
                raise GateError("Recovery approval requires completed preparation and no active/uncertain work or started Upgrade.")
            if run.get("recoveryReadiness"):
                raise GateError("Recovery approval is already recorded and immutable.")
            run["recoveryReadiness"] = {**{field: body[field].strip() for field in fields},
                                       "approved": True, "recordedAt": now(),
                                       "baselineSha256": baseline_digest(run)}
            db.execute("UPDATE runs SET data=? WHERE id=?", (json.dumps(run), run_id))
        return run

    def create(self, target_build=TARGET_BUILD):
        target_profile(target_build)
        if not SOURCE:
            raise GateError("No native pilot is configured. Estate discovery and wave planning remain available; "
                            "assigning arbitrary servers to upgrade runs is not implemented.")
        run_id = uuid.uuid4().hex
        data = {"id": run_id, "kind": KIND, "created": now(), "source": SOURCE,
                "targets": [{"server": SOURCE, "instance": "MSSQLSERVER"}],
                "targetBuild": target_build, "stages": {}, "analysis": {},
                "scope": "Dedicated lab Database Engine upgrade and instance preservation"}
        with self.connect() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?)", (run_id, data["created"], json.dumps(data)))
        return data

    def list(self):
        with self.connect() as db:
            return [json.loads(row["data"]) for row in db.execute(
                "SELECT data FROM runs WHERE json_extract(data,'$.kind') IN (?,?,?,?) ORDER BY created DESC LIMIT 1000",
                (KIND, TARGET_KIND, "read-only-assessment-case", PLANNING_KIND))]


class Azure(BaseAzure):
    def target_inventory(self, run):
        target = assignment(run)
        inventory = self.discover()
        resolved = target_runs(inventory, [target["resourceId"]], run["targetBuild"])[0]
        if {key: value.casefold() for key, value in resolved["targets"][0].items()} != {
                key: value.casefold() for key, value in target.items()}:
            raise GateError("Fresh discovered execution identity differs from this immutable assignment.")
        return scoped_inventory(inventory, target)

    def execution_target(self, run):
        target = assignment(run)
        self.target_inventory(run)
        target_profile(run.get("targetBuild"))
        engine = self.arm("GET", "https://management.azure.com" + target["resourceId"] + "?api-version=2023-03-15-preview")
        properties = engine.get("properties", {})
        if (str(engine.get("id", "")).casefold() != target["resourceId"].casefold()
                or str(properties.get("containerResourceId", "")).casefold() != target["serverResourceId"].casefold()
                or properties.get("instanceName") != target["instance"]):
            raise GateError("The live SQL resource no longer binds the selected machine and default instance.")
        machine = self.arm("GET", "https://management.azure.com" + target["serverResourceId"] + "?api-version=2024-07-10")
        if (str(machine.get("id", "")).casefold() != target["serverResourceId"].casefold()
                or machine.get("properties", {}).get("status") != "Connected"
                or not re.fullmatch(r"[a-z0-9]{2,40}", str(machine.get("location", "")))):
            raise GateError("The exact selected Arc machine must be connected and have a valid location.")
        return target, machine

    def _stage_context(self, run, stage, discovery_scope="run"):
        context = super()._stage_context(run, stage, discovery_scope)
        view = run.get("componentCoverage") or coverage_view(run)
        bounded = component_context(view)
        context["componentCoverage"] = bounded
        if len(context["checks"]) < 100:
            context["checks"].append({
                "id": "component-observation-scope", "status": "observed" if view["scopeComplete"] else "not_assessed",
                "observed": bounded,
                "expected": "Bounded metadata and explicit operator attestations, not package testing, complete software compatibility or native Setup approval."})
        for index, item in enumerate(view["components"]):
            if len(context["checks"]) >= 100:
                context.setdefault("limits", {})["omittedComponentChecks"] = len(view["components"]) - index
                break
            signals = [{"section": signal["section"], "row": {
                key: value[:120] if isinstance(value, str) else value
                for key, value in signal["row"].items()}} for signal in item["signals"][:2]]
            context["checks"].append({
                "id": "component-" + item["id"], "status": item["assessment"],
                "observed": {"detection": item["detection"], "signals": signals, "maxSignals": 2,
                             "additionalDisplayedSignalsOmitted": max(0, len(item["signals"]) - len(signals)),
                             "viewSignalLimit": 30, "mayOmitFurtherSignals": len(item["signals"]) == 30,
                             "operatorAttestations": {phase: record["decision"] if record else "not_recorded"
                                                      for phase, record in item["ownerRecords"].items()}},
                "expected": "Metadata detection only; target-specific support and component-owner functional tests are separate. Names/version strings may be excerpted to 120 characters."})
        context["notice"] += " " + view["notice"]
        return context

    def _discovery_context(self, inventory=None):
        context = super()._discovery_context(inventory)
        context["componentScope"] = "Arc resource discovery is not host/installed-feature inventory. No SSIS/package/report/component testing or compatibility is established."
        return context

    @contextmanager
    def execution_lock(self, run_id, target=None):
        account = os.environ.get("FACTORY_STORAGE_ACCOUNT")
        if not account:
            raise GateError("Private control storage is required.")
        storage = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=self.credential)
        container = storage.get_container_client("factory-evidence")
        try:
            container.create_container()
        except ResourceExistsError:
            pass
        # Machine-wide isolation covers Setup, servicing and reboot across SQL resources.
        identity = target["serverResourceId"].casefold() if target else f"/subscriptions/{SUBSCRIPTION}{ARC_PATH}".casefold()
        pilot_identity = f"/subscriptions/{SUBSCRIPTION}{ARC_PATH}".casefold()
        lock_name = SOURCE if not target or identity == pilot_identity else hashlib.sha256(identity.encode()).hexdigest()
        blob = container.get_blob_client("_control/" + lock_name + ".lock")
        if not blob.exists():
            try:
                blob.upload_blob(b"", overwrite=False)
            except ResourceExistsError:
                pass
        try:
            lease = blob.acquire_lease(lease_duration=-1)
        except HttpResponseError as error:
            if error.status_code == 409:
                raise GateError("Another controller holds this machine's execution lock. Inspect that run before proceeding.") from error
            raise
        retain = False
        try:
            job_id = retain_control("_control/" + lock_name + ".lock", lease.id)
            blob.upload_blob(json.dumps({"run": run_id, "job": job_id, "acquiredAt": now()}), overwrite=True, lease=lease)
            yield
        except (UncertainExecution, requests.RequestException) as error:
            retain = True
            cause = (re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?[redacted]", str(error))[:1500]
                     if isinstance(error, UncertainExecution) else type(error).__name__)
            raise UncertainExecution("Execution is uncertain. The cross-controller lock remains held; "
                                     "inspect remote work before releasing it. Cause: " + cause) from error
        finally:
            if not retain:
                try:
                    lease.release()
                except Exception as error:
                    raise UncertainExecution("Execution finished but the exact lease release was not confirmed; inspect before continuing.") from error

    def owned(self):
        Configuration.load(require_executor=True)
        if not flag("FACTORY_LAB_ENABLED"):
            raise GateError("Guest and Compute operations require explicit disposable-lab opt-in.")
        vm = self.arm("GET", VM_PATH + "?api-version=2024-11-01")
        machine = self.arm("GET", ARC_PATH + "?api-version=2024-07-10")
        for resource in (vm, machine):
            if resource["name"] != SOURCE or resource.get("tags", {}).get("factoryOwner") != OWNER:
                raise GateError("The target is not the dedicated prototype-owned lab.")
        return vm, machine

    def guest(self, operation, run):
        if operation == "postmortem":
            self._postmortem_guard(run)
        execution = {}
        try:
            return self._guest(operation, run, execution)
        except Exception as error:
            if execution.get("dispatched") and not execution.get("removed"):
                if isinstance(error, UncertainExecution):
                    raise
                raise UncertainExecution("Arc command outcome or cleanup is unresolved; no replay is permitted. "
                                         f"Inspect command {execution['command']} ({type(error).__name__}).") from error
            raise
        finally:
            if operation in ("upgrade", "service", "validate"):
                record = {"operation": operation, "recordedAt": now(),
                          "originalArcCommand": execution.get("command"),
                          "originalExecutionState": execution.get("state")}
                if (not execution.get("terminal") or execution.get("state") not in ("Succeeded", "Failed") or
                        execution.get("cleanupPending")):
                    reason = ("Terminal Arc command cleanup is pending" if execution.get("cleanupPending") else
                              "Original remote execution is not proven terminal")
                    record.update(status="deferred", reason=reason + "; no competing diagnostic command submitted.")
                else:
                    try:
                        record.update(self.collect_postmortem(run), status="collected")
                    except Exception as error:
                        message = re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?[redacted]", str(error))
                        message = re.sub(r"(?i)(authorization\s*[:=]\s*)(?:Bearer\s+)?\S+", r"\1[redacted]", message)
                        message = re.sub(r"(?i)((?:password|pwd|token|secret|sig)\s*[:=]\s*)\S+", r"\1[redacted]", message)
                        record.update(status="failed", error={"type": type(error).__name__, "message": message[:1200]})
                run.setdefault("postmortems", []).append(record)

    def _postmortem_guard(self, run):
        if run.get("kind") == TARGET_KIND:
            target, _ = self.execution_target(run)
            path = "https://management.azure.com" + target["serverResourceId"]
        else:
            path = ARC_PATH
            if run.get("source") != SOURCE or run.get("kind") != KIND or not re.fullmatch(r"[a-f0-9]{32}", run.get("id", "")):
                raise GateError("Postmortem collection requires a native execution run.")
            self.owned()
        commands = self.arm("GET", path + "/runCommands?api-version=2024-11-10-preview")
        if not isinstance(commands.get("value"), list) or commands.get("nextLink") or any(
                item.get("properties", {}).get("instanceView", {}).get("executionState") not in
                ("Succeeded", "Failed", "TimedOut", "Canceled") for item in commands.get("value", [])):
            raise GateError("Postmortem deferred: another owned Arc command is active or its state is unknown.")
        return path

    def collect_postmortem(self, run):
        return self.guest("postmortem", run)

    def _guest(self, operation, run, execution):
        operations = {"assess", "baseline", "media", "quiesce", "resume-services", "upgrade", "service",
                      "validate", "request-reboot", "boot-state", "caller-snapshot", "postmortem"}
        if operation not in operations or not re.fullmatch(r"[a-f0-9]{32}", run["id"]):
            raise GateError("Invalid fixed guest operation.")
        target = None
        location, arc_path = LOCATION, ARC_PATH
        if run.get("kind") == TARGET_KIND:
            target, machine = self.execution_target(run)
            location = machine["location"]
            arc_path = "https://management.azure.com" + target["serverResourceId"]
            if operation == "quiesce":
                raise GateError("Selected machines do not support disposable-lab checkpoints.")
            commands = self.arm("GET", arc_path + "/runCommands?api-version=2024-11-10-preview")
            if (not isinstance(commands.get("value"), list) or commands.get("nextLink") or any(
                    item.get("properties", {}).get("instanceView", {}).get("executionState") not in
                    ("Succeeded", "Failed", "TimedOut", "Canceled") for item in commands["value"])):
                raise GateError("Another selected-machine command is active or unknown; inspect before execution.")
        else:
            self.owned()
        host = target["serverResourceId"] if target else SOURCE
        account = os.environ.get("FACTORY_STORAGE_ACCOUNT")
        if not account:
            raise GateError("Private evidence storage is required.")
        storage = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=self.credential)
        container = storage.get_container_client("factory-evidence")
        try:
            container.create_container()
        except ResourceExistsError:
            pass
        command = ("factory-postmortem-" if operation == "postmortem" else "factory-engine-") + uuid.uuid4().hex[:20]
        execution["command"] = command
        blob_name = f"{run['id']}/" + ("diagnostics/" if operation == "postmortem" else "") + command + ".json"
        start, end = datetime.now(UTC) - timedelta(minutes=5), datetime.now(UTC) + timedelta(hours=2)
        key = storage.get_user_delegation_key(start, end)
        sas = generate_blob_sas(account, "factory-evidence", blob_name, user_delegation_key=key,
            permission=BlobSasPermissions(write=True, create=True), start=start, expiry=end, protocol="https")
        uri = f"https://{account}.blob.core.windows.net/factory-evidence/{blob_name}?{sas}"
        script = (Path(__file__).parent / "scripts" /
                  ("postmortem.ps1" if operation == "postmortem" else "instance-stage.ps1")).read_text(encoding="utf-8")
        if operation != "postmortem":
            telemetry = (Path(__file__).parent / "scripts" / "telemetry-evidence.ps1").read_text(encoding="utf-8")
            script = script.replace("# __TELEMETRY_EVIDENCE__", telemetry)
            components = (Path(__file__).parent / "scripts" / "component-evidence.ps1").read_text(encoding="utf-8")
            script = script.replace("# __COMPONENT_EVIDENCE__", components)
        script = script.replace("__QUERY_STORE_POST_START__", post_upgrade_start(run) or "")
        script = render_guest(script, run["id"], operation, target=target, target_build=run["targetBuild"])
        script = inline_guest_script(script)
        path = arc_path + f"/runCommands/{command}?api-version=2024-11-10-preview"
        timeout = (120 if operation == "postmortem" else 2700 if operation in ("upgrade", "service") else 1800 if operation == "media"
                   else 180 if operation in ("request-reboot", "boot-state", "caller-snapshot") else 1200)
        try:
            report("dispatching", operation, command=command, machine=arc_path)
            execution["dispatched"] = True
            self.arm("PUT", path, {"location": location, "properties": {
                "source": {"script": script}, "timeoutInSeconds": timeout, "asyncExecution": False,
                "protectedParameters": [{"name": "EvidenceUri", "value": uri}]}})
            report("accepted", operation, command=command)
            deadline = time.monotonic() + timeout + 180
            while time.monotonic() < deadline:
                time.sleep(5)
                try:
                    result = self.arm("GET", path)
                except requests.HTTPError as error:
                    if error.response.status_code == 404:
                        continue
                    raise
                view = result.get("properties", {}).get("instanceView", {})
                if view.get("executionState") in ("Succeeded", "Failed", "TimedOut", "Canceled"):
                    execution.update(terminal=True, state=view["executionState"])
                    report("terminal", operation, command=command, executionState=view["executionState"],
                           wrapperExitCode=view.get("exitCode"))
                    break
            else:
                raise UncertainExecution(f"Remote execution is uncertain. Inspect {host}/{command}; do not retry.")
        except requests.RequestException as error:
            status = f" (HTTP {error.response.status_code})" if error.response is not None else ""
            raise UncertainExecution(f"Remote transport interrupted{status}. Inspect {host}/{command}; do not retry.") from error
        execution["cleanupPending"] = True
        container.get_blob_client(blob_name + ".execution.json").upload_blob(
            json.dumps({"command": command, "operation": operation, "instanceView": view}), overwrite=False)
        if view.get("executionState") in ("TimedOut", "Canceled"):
            raise UncertainExecution(f"Inspect {host}/{command} and its child processes before further execution.")
        try:
            if view.get("executionState") != "Succeeded" or view.get("exitCode") != 0:
                raise GateError(f"Arc {operation} failed: {view.get('error', '')[:1600]} (command {command})")
            match = re.search(r"FACTORY_JSON:(\{[^\r\n]*\})", view.get("output", ""))
            if not match:
                raise GateError(f"Missing guest evidence for {command}.")
            digest = json.loads(match.group(1))["artifactSha256"]
            payload = container.get_blob_client(blob_name).download_blob().readall()
            if hashlib.sha256(payload).hexdigest() != digest:
                raise GateError("The guest evidence digest does not match the stored artifact.")
            evidence = json.loads(payload)
            if target and (evidence.get("target") != target or evidence.get("runId") != run["id"]):
                raise GateError("Guest evidence does not match the selected Engine, machine and run identities.")
            if operation == "postmortem" and (evidence.get("runId") != run["id"] or
                    str(evidence.get("host", "")).casefold() != str(target["server"] if target else SOURCE).casefold()):
                raise GateError("Diagnostic evidence does not match the exact run and guest host.")
            result = {**evidence, "arcCommand": command, "host": target["server"] if target else SOURCE,
                      "artifact": blob_name, "sha256": digest, "collectedAt": now()}
            report("evidence-verified", operation, command=command, artifact=blob_name, sha256=digest, evidence=result,
                   nativeExitCode=evidence.get("setupExit", evidence.get("patchExit")),
                   restartRequired=evidence.get("restartRequired"))
        finally:
            # Retain verified evidence first, but still remove terminal commands to prevent restored-agent replay.
            report("cleanup-pending", operation, command=command)
            self.remove_guest_command(path)
            execution.update(cleanupPending=False, removed=True)
            report("command-removed", operation, command=command)
        return result

    def remove_guest_command(self, path):
        self.arm("DELETE", path)
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                self.arm("GET", path)
            except requests.HTTPError as error:
                if error.response is not None and error.response.status_code == 404:
                    return
                raise
        raise UncertainExecution("Terminal Arc command deletion has not completed; inspect before further guest execution.")

    @contextmanager
    def continuation_lock(self, run, control):
        account = os.environ.get("FACTORY_STORAGE_ACCOUNT")
        if not account:
            raise GateError("Private control storage is required.")
        storage = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=self.credential)
        blob = storage.get_blob_client("factory-evidence", control["blob_name"])
        owner = json.loads(blob.download_blob().readall())
        if owner.get("run") != run["id"] or owner.get("job") != control["job_id"]:
            raise GateError("The retained lease no longer belongs to the exact original run and job.")
        lease = BlobLeaseClient(blob, lease_id=control["lease_id"])
        lease.renew()
        # Any failed verification keeps the original lease. No break-lease operation is supported.
        yield
        lease.release()

    def verify_continuation(self, run, installers, events):
        if run.get("kind") == KIND:
            vm, _ = self.owned()
            expected = run.get("checkpoint", {}).get("originalDisk")
            actual = vm["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"]
            if not expected or actual.casefold() != expected.casefold():
                raise GateError("The pilot OS disk changed since preparation; this guest cannot continue the original Upgrade.")
        path = self._postmortem_guard(run)
        commands = self.arm("GET", path + "/runCommands?api-version=2024-11-10-preview")
        if not isinstance(commands.get("value"), list) or commands.get("nextLink"):
            raise GateError("Complete Arc command enumeration is required.")
        verified = {event.get("command") for event in events if event["phase"] == "evidence-verified"}
        removable = []
        for item in commands["value"]:
            name = str(item.get("name", "")).split("/")[-1]
            state = item.get("properties", {}).get("instanceView", {}).get("executionState")
            if (not re.fullmatch(r"factory-(?:engine|postmortem)-[a-f0-9]{20}", name) or
                    name not in verified or state != "Succeeded"):
                raise GateError("An unverified, unsuccessful or foreign Arc command remains; no command was deleted.")
            removable.append(name)
        for name in removable:
            self.remove_guest_command(path + f"/runCommands/{name}?api-version=2024-11-10-preview")
            report("command-removed", "continuation-cleanup", command=name)
        observed = self.guest("postmortem", run)
        if (observed.get("installerProbe", {}).get("status") != "observed" or
                type(observed["installerProbe"].get("count")) is not int or observed["installerProbe"]["count"] != 0 or
                observed.get("bootProbe", {}).get("status") != "observed" or
                observed.get("sql", {}).get("status") != "observed" or
                observed["sql"].get("version") != run["targetBuild"] or
                "Developer" not in observed["sql"].get("edition", "") or
                {row.get("name"): row.get("status") for row in observed.get("services", [])} !=
                {"MSSQLSERVER": "Running", "SQLSERVERAGENT": "Running"}):
            raise GateError("Fresh installer absence, exact engine build, boot and both running SQL services were not proven.")
        for operation, proof in installers.items():
            if not proof["evidence"]["restartRequired"]:
                continue
            label = "engine-setup" if operation == "upgrade" else "cu-servicing"
            request = run.get("reboots", {}).get(label, {}).get("request")
            if not request:
                # The request result may have been verified immediately before a cleanup interruption.
                requests_after = [event for event in events if event["sequence"] > proof["sequence"] and
                                  event["operation"] == "request-reboot" and event["phase"] == "evidence-verified"]
                if operation == "upgrade" and "service" in installers:
                    requests_after = [event for event in requests_after if event["sequence"] < installers["service"]["sequence"]]
                if len(requests_after) != 1:
                    raise GateError("The required restart request cannot be identified uniquely; it will not be replayed.")
                request = requests_after[0]["evidence"]
            try:
                boot = datetime.fromisoformat(observed["bootTime"])
                before = datetime.fromisoformat(request["beforeBootTime"])
                requested = datetime.fromisoformat(request["requestedAt"])
                if (request["restartRequested"] is not True or not all(item.tzinfo for item in (boot, before, requested))
                        or boot <= before or boot < requested):
                    raise ValueError("Boot did not advance.")
            except (KeyError, TypeError, ValueError) as error:
                raise GateError("A required installer restart has not been independently observed; no restart was replayed.") from error
        fresh = self.guest("assess", run)
        if (fresh.get("version") != run["targetBuild"] or fresh.get("major") != 16 or
                "Developer" not in fresh.get("edition", "") or fresh.get("pendingReboot") is not False):
            raise GateError("Fresh exact-build readiness or absence of a pending restart was not proven.")
        return {"observed": fresh, "postmortem": observed,
                "installerProofs": {operation: {"command": proof["command"], "sha256": proof["sha256"],
                                               "artifact": proof["artifact"]} for operation, proof in installers.items()},
                "scope": "Verification only. Native Setup, servicing, restart and service-start were not replayed."}

    def power_state(self):
        result = self.arm("GET", VM_PATH + "/instanceView?api-version=2024-11-01")
        states = [item["code"].split("/", 1)[1] for item in result["statuses"]
                  if item["code"].startswith("PowerState/")]
        if len(states) != 1:
            raise GateError("VM power state is unavailable.")
        return states[0]

    def compute_action(self, action, body=None, record=None):
        path = VM_PATH + ("" if action == "update" else "/" + action) + "?api-version=2024-11-01"
        token = self.credential.get_token("https://management.azure.com/.default").token
        report("compute-dispatching", action, resource=VM_PATH)
        response = self.http.request("PATCH" if action == "update" else "POST",
            f"https://management.azure.com/subscriptions/{SUBSCRIPTION}" + path,
            json=body, headers={"Authorization": "Bearer " + token}, timeout=90)
        response.raise_for_status()
        status_endpoint = response.headers.get("Azure-AsyncOperation")
        operation = status_endpoint or response.headers.get("Location")
        if record:
            record({"action": action, "acceptedAt": now(), "httpStatus": response.status_code,
                    "operation": operation.split("?", 1)[0] if operation else None})
        report("compute-accepted", action, httpStatus=response.status_code,
               operationIdentity=operation.split("?", 1)[0] if operation else None)
        if response.status_code == 202 and not operation:
            raise UncertainExecution("Compute accepted the action without a verifiable operation status.")
        if operation:
            if not operation.startswith("https://management.azure.com/"):
                raise UncertainExecution("Compute returned an unexpected operation endpoint.")
            deadline = time.monotonic() + 2700
            status = None
            while time.monotonic() < deadline:
                token = self.credential.get_token("https://management.azure.com/.default").token
                polled = azure_read(
                    lambda: self.http.get(operation, headers={"Authorization": "Bearer " + token}, timeout=90))
                polled.raise_for_status()
                result = polled.json() if polled.content else {}
                status = result.get("status")
                if status == "Succeeded" or (not status_endpoint and polled.status_code in (200, 204)
                                             and status not in ("InProgress", "Running", "Failed", "Canceled")):
                    if record:
                        record({"action": action, "operation": operation.split("?", 1)[0],
                                "status": "Succeeded", "finishedAt": now()})
                    report("compute-finished", action, operationIdentity=operation.split("?", 1)[0])
                    return
                if status in ("Failed", "Canceled"):
                    raise GateError("Compute action failed: " + json.dumps(result.get("error", {})))
                time.sleep(5)
            raise UncertainExecution(
                f"Compute {action} polling expired; last status={status!r}. "
                f"Inspect {operation.split('?', 1)[0]}; do not retry.")
        report("compute-finished", action, httpStatus=response.status_code)

    def wait_power(self, expected):
        for _ in range(60):
            if self.power_state() == expected:
                return
            time.sleep(5)
        raise UncertainExecution(f"VM did not reach {expected}. Inspect it before another operation.")

    def disk_wait(self, resource):
        for _ in range(90):
            result = self.arm("GET", resource + "?api-version=2024-03-02")
            state = result["properties"].get("provisioningState")
            if state == "Succeeded":
                return result
            if state == "Failed":
                raise GateError("Disk/checkpoint provisioning failed.")
            time.sleep(5)
        raise UncertainExecution("Disk/checkpoint provisioning remains uncertain.")

    def checkpoint(self, run, persist):
        if run.get("kind") == TARGET_KIND:
            raise GateError("Selected targets use manual backup recovery, not disposable VM checkpoints.")
        vm, _ = self.owned()
        profile = vm["properties"]["storageProfile"]
        if profile.get("dataDisks"):
            raise GateError("This lab reset supports an OS-disk-only instance. Data disks require a complete recovery plan.")
        snapshot = COMPUTE + "/snapshots/factory-" + run["id"][:20]
        run["checkpoint"] = {"state": "preparing", "snapshot": snapshot,
                             "originalDisk": profile["osDisk"]["managedDisk"]["id"]}
        persist(run)
        try:
            stopped = self.guest("quiesce", run)
            if not stopped["sqlStopped"]:
                raise GateError("SQL must stop cleanly before checkpointing.")
        except UncertainExecution:
            raise
        except GateError:
            self.guest("resume-services", run)
            raise

        def phase(name):
            run["checkpoint"]["phase"] = name
            persist(run)

        def failure(key, error):
            message = re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?[redacted]", str(error))
            run["checkpoint"][key] = {
                "phase": run["checkpoint"]["phase"], "type": type(error).__name__,
                "message": message[:2000], "recordedAt": now()}
            persist(run)

        def operation(evidence):
            recorded = run["checkpoint"].setdefault("computeOperations", {}).setdefault(evidence["action"], {})
            recorded.update(evidence)
            persist(run)

        try:
            phase("deallocate")
            self.compute_action("deallocate", record=operation)
            phase("wait-deallocated")
            self.wait_power("deallocated")
            phase("snapshot-create")
            self.arm("PUT", snapshot + "?api-version=2024-03-02", {
                "location": LOCATION, "tags": {"factoryOwner": OWNER, "runId": run["id"]},
                "sku": {"name": "Standard_LRS"}, "properties": {"incremental": True,
                    "creationData": {"createOption": "Copy", "sourceResourceId": run["checkpoint"]["originalDisk"]}}})
            phase("snapshot-wait")
            saved = self.disk_wait(snapshot)
            run["checkpoint"].update(state="ready", hyperVGeneration=saved["properties"]["hyperVGeneration"],
                                      capturedAt=now(), consistency="SQL stopped; VM deallocated; all persistent state on OS disk")
            persist(run)
        except Exception as error:
            failure("captureError", error)
            raise
        finally:
            try:
                phase("start")
                self.compute_action("start", record=operation)
                phase("wait-running")
                self.wait_power("running")
                phase("resume-services")
                self.guest("resume-services", run)
                phase("resumed")
            except Exception as error:
                failure("resumeError", error)
                raise
        return run["checkpoint"]

    def recover(self, run):
        if run.get("kind") == TARGET_KIND:
            raise GateError("Selected targets require the approved manual DBA restore runbook; automatic lab reset is unavailable.")
        vm, _ = self.owned()
        checkpoint = run.get("checkpoint", {})
        if checkpoint.get("state") != "ready":
            raise GateError("A completed lab checkpoint is required.")
        if vm["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"] != checkpoint["originalDisk"]:
            raise GateError("The current OS disk differs from this run's source disk. Recovery is blocked.")
        commands = self.arm("GET", ARC_PATH + "/runCommands?api-version=2024-11-10-preview")
        if commands.get("nextLink") or any(c["name"].startswith("factory-engine-") for c in commands["value"]):
            raise GateError("Remove verified-terminal engine commands before restoring an older agent disk.")
        snapshot = self.arm("GET", checkpoint["snapshot"] + "?api-version=2024-03-02")
        if snapshot.get("tags", {}).get("factoryOwner") != OWNER or snapshot["tags"].get("runId") != run["id"]:
            raise GateError("Checkpoint ownership does not match this run.")
        name = "factory-reset-" + run["id"][:20]
        disk = COMPUTE + "/disks/" + name
        self.arm("PUT", disk + "?api-version=2024-03-02", {
            "location": LOCATION, "tags": {"factoryOwner": OWNER, "runId": run["id"]},
            "sku": {"name": "StandardSSD_LRS"}, "properties": {"osType": "Windows",
                "hyperVGeneration": checkpoint["hyperVGeneration"],
                "creationData": {"createOption": "Copy", "sourceResourceId": snapshot["id"]}}})
        restored = self.disk_wait(disk)
        self.compute_action("deallocate")
        self.wait_power("deallocated")
        self.compute_action("update", {"properties": {"storageProfile": {"osDisk": {
            "name": name, "osType": "Windows", "deleteOption": "Detach",
            "managedDisk": {"id": restored["id"]}}}}})
        self.compute_action("start")
        self.wait_power("running")
        self.guest("resume-services", run)
        result = self.guest("validate", run)
        result["restoredDisk"] = restored["id"]
        return result

    def reboot(self, run, persist, label):
        evidence = {"state": "requesting", "startedAt": now()}
        run.setdefault("reboots", {})[label] = evidence
        persist(run)
        report("reboot-requesting", label)
        try:
            request = self.guest("request-reboot", run)
        except GateError as error:
            raise UncertainExecution("Guest restart request could not be verified; inspect without replay: " + str(error)) from error
        evidence.update(state="requested", request=request)
        persist(run)
        try:
            before = datetime.fromisoformat(request["beforeBootTime"])
            requested = datetime.fromisoformat(request["requestedAt"])
            earliest = datetime.fromisoformat(request["earliestRestartAt"])
            delay = request["delaySeconds"]
            if (not before.tzinfo or not requested.tzinfo or not earliest.tzinfo or
                    request["restartRequested"] is not True or not isinstance(delay, int) or
                    not 60 <= delay <= 120 or earliest != requested + timedelta(seconds=delay)):
                raise ValueError("Invalid accepted restart schedule.")
        except (KeyError, TypeError, ValueError) as error:
            raise UncertainExecution("Guest restart metadata is invalid; do not replay the request.") from error
        deadline = time.monotonic() + 900
        # A command in flight during the intended restart would itself become uncertain.
        wait_seconds = delay + 120
        evidence.update(state="waiting-for-reboot", waitSeconds=wait_seconds,
                        firstProbeNotBefore=(datetime.now(UTC) + timedelta(seconds=wait_seconds)).isoformat())
        persist(run)
        report("reboot-waiting", label)
        time.sleep(wait_seconds)
        while time.monotonic() < deadline:
            try:
                observed = self.guest("boot-state", run)
                boot = datetime.fromisoformat(observed["bootTime"])
                if not boot.tzinfo:
                    raise ValueError("Boot observation lacks a timezone.")
            except (GateError, KeyError, TypeError, ValueError) as error:
                raise UncertainExecution("Fresh guest boot could not be verified; do not replay the restart: " + str(error)) from error
            evidence["lastObservation"] = observed
            persist(run)
            report("reboot-verified", label)
            if boot > before and boot >= requested:
                try:
                    resumed = self.guest("resume-services", run)
                except GateError as error:
                    raise UncertainExecution("SQL service readiness after the observed reboot is uncertain; inspect without replay: " + str(error)) from error
                if resumed.get("major") != 16 or resumed.get("sqlServicesRunning") is not True:
                    raise UncertainExecution("The rebooted SQL 2022 engine and both services were not verified; inspect without replay.")
                evidence.update(state="verified", resumed=resumed, finishedAt=now())
                persist(run)
                return evidence
            time.sleep(30)
        raise UncertainExecution("Guest boot time did not advance after the restart request; inspect without replay.")


def baseline_digest(run):
    return hashlib.sha256(json.dumps(run.get("baseline"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def recovery_ready(run):
    record = run.get("recoveryReadiness", {})
    return record.get("approved") is True and record.get("baselineSha256") == baseline_digest(run)


def preservation(before, after, *, include_fixture=True):
    checks = [
        check("instance-identity", before["serverName"] == after["serverName"], after["serverName"], before["serverName"]),
        check("collation-preserved", before["collation"] == after["collation"], after["collation"], before["collation"])]
    keys = ("databases", "logins", "roles", "jobs", "configuration",
            "services", "linkedServers", "credentials", "endpoints", "encryption")
    for key in keys:
        expected = {json.dumps(item, sort_keys=True) for item in before[key]}
        observed = {json.dumps(item, sort_keys=True) for item in after[key]}
        checks.append(check(key + "-preserved", expected.issubset(observed),
                            {"before": len(expected), "after": len(observed), "missing": sorted(expected - observed)},
                            "Every captured artifact preserved; new system artifacts may be added"))
    if include_fixture:
        checks.append(check("fixture-preserved", before["fixture"] == after["fixture"], after["fixture"], before["fixture"]))
    checks.extend([
        check("database-integrity", after["integrityOk"], after["integrityOk"], True),
        check("smoke-transaction" if include_fixture else "local-metadata-transaction",
              after["smokeOk"], after["smokeOk"],
              True if include_fixture else "Local metadata transaction only; application tests require owner evidence")])
    return checks


class Factory:
    def __init__(self, store, azure):
        self.store, self.azure = store, azure
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.lock = threading.Lock()
        self.execution_audit = ExecutionAudit(store)
        self.components = ComponentCoverage(store)
        from application_validation import ApplicationTests
        self.application_tests = ApplicationTests(store, azure)
        from monitoring import Monitoring
        self.monitoring = Monitoring(store, azure)

    def submit(self, run_id, action, approved=False, stage=None):
        with self.lock:
            run = self.store.get(run_id)
            target_profile(run.get("targetBuild"))
            selected = run.get("kind") == TARGET_KIND
            if selected:
                assignment(run)
            if not selected and (run.get("kind") != KIND or run["source"] != SOURCE):
                raise GateError("This record is not an approved instance-upgrade run.")
            if action == "explain":
                if stage not in STAGES or not run["stages"].get(stage, {}).get("checks"):
                    raise GateError("Select an executed stage with observed checks.")
            elif action == "recover":
                if selected:
                    raise GateError("Selected targets require manual DBA recovery; lab reset is unavailable.")
                if not approved or run.get("checkpoint", {}).get("state") != "ready":
                    raise GateError("Lab reset requires explicit approval and a completed checkpoint.")
                if run.get("recovery"):
                    raise GateError("Do not repeat a recovery operation. Inspect its recorded result.")
            else:
                if action not in STAGES:
                    raise GateError("Unknown stage.")
                if run.get("recovery"):
                    raise GateError("A reset run is historical. Create a new run.")
                index = STAGES.index(action)
                component_view = self.components.for_run(run) if action in ("upgrade", "signoff") else None
                resolved_validation = action == "signoff" and validation_resolved(run, component_view)
                continued_upgrade = action == "validate" and upgrade_resolved(run)
                if index and run["stages"].get(STAGES[index - 1], {}).get("status") != "passed" and not (
                        resolved_validation or continued_upgrade):
                    raise GateError(f"Stage {STAGES[index - 1]} must pass first.")
                previous = run["stages"].get(action, {})
                revalidate = action == "validate" and self.application_tests.get(run_id)["requiresValidation"]
                if previous.get("status") == "passed" and not revalidate:
                    raise GateError("Stage already completed.")
                if action in ("prepare", "upgrade") and previous:
                    raise GateError("Never repeat a privileged operation after a partial or failed execution.")
                if action in ("prepare", "upgrade", "signoff") and not approved:
                    raise GateError("Explicit operator approval is required.")
                if action == "upgrade" and not component_view["upgradeAllowed"]:
                    raise GateError("Component upgrade gate: " + "; ".join(component_view["upgradeReasons"][:4]))
                if action == "upgrade" and selected and not recovery_ready(run):
                    raise GateError("Record digest-bound operator recovery readiness after Prepare before Upgrade.")
                if action == "signoff" and not component_view["validationAccepted"]:
                    raise GateError("Component acceptance gate: " + "; ".join(component_view["acceptanceReasons"][:4]))
                if action == "signoff":
                    self.application_tests.require_current_validation(run)
            job = self.store.claim(run_id, action)
            self.pool.submit(self._work, run_id, action, job, approved, stage)
            return job

    def continue_upgrade(self, run_id, body):
        with self.lock:
            record = self.execution_audit.claim_continuation(run_id, body)
            self.pool.submit(self._continue_upgrade, record)
            return record["jobId"]

    def _continue_upgrade(self, record):
        run = self.store.get(record["runId"])
        control = None
        try:
            original, installers, control = self.execution_audit.continuation_source(run)
            events = [event for event in self.execution_audit.events(run["id"], full=True)
                      if event["job_id"] == original["id"]]
            with self.execution_audit.observe(run["id"], record["jobId"], "verify-upgrade"):
                with self.azure.continuation_lock(run, control):
                    result = self.azure.verify_continuation(run, installers, events)
            self.execution_audit.finish_continuation(record, result=result)
        except Exception as error:
            from diagnostics import redact_text
            message = redact_text(str(error))
            if control:
                message = message.replace(control["lease_id"], "[redacted lease identity]")
            self.execution_audit.finish_continuation(record, error=message[:2000])

    def _work(self, run_id, action, job, approved, stage):
        run = self.store.get(run_id)
        target = run["analysis"] if action == "explain" else run if action == "recover" else run["stages"]
        key = stage if action == "explain" else "recovery" if action == "recover" else action
        target[key] = {"status": "running", "started": now(), "operatorApproved": approved}
        self.store.save(run)
        try:
            selected = run.get("kind") == TARGET_KIND
            lock = (self.azure.execution_lock(run_id, assignment(run)) if selected and action != "explain" else
                    self.azure.execution_lock(run_id) if action in ("prepare", "upgrade", "recover") else nullcontext())
            with self.execution_audit.observe(run_id, job, action), lock:
                if action == "explain":
                    target[key].update(status="completed", **self.azure.explain(
                        {**run, "componentCoverage": self.components.for_run(run)}, stage))
                else:
                    if action == "recover":
                        details = self.azure.recover(run)
                        checks = [check("source-engine-restored", details["major"] == 15, details["version"], "SQL Server 2019")]
                        checks += preservation(run["baseline"], details)
                    else:
                        checks, details = self.execute_stage(action, run)
                    target[key].update(status="passed" if all(c["status"] == "pass" for c in checks) else "blocked",
                                       checks=checks, details=details, finished=now())
                report("stage-finished", action, outcome=target[key]["status"])
            self.store.save(run)
            self.store.finish(job)
        except Exception as error:
            uncertain = isinstance(error, (UncertainExecution, requests.RequestException)) and (
                run.get("kind") == TARGET_KIND or action in ("prepare", "upgrade", "recover"))
            target[key].update(status="uncertain" if uncertain else "failed", error=str(error), finished=now())
            self.store.save(run)
            self.store.finish(job, str(error), uncertain=uncertain)
        if action in STAGES:
            self.monitoring.after_stage(run_id, action)

    def execute_stage(self, stage, run):
        if stage == "discover":
            inventory = self.azure.target_inventory(run) if run.get("kind") == TARGET_KIND else self.azure.discover()
            from arc_features import ArcFeatures
            inventory = ArcFeatures(self.azure).inventory(inventory)
            return [check("arc-estate-inventory", True,
                          {"arcEnabledServers": len(inventory["machines"]),
                           "databaseEngineInstances": len(inventory["instances"]),
                           "sqlServiceResources": len(inventory["services"])},
                          "Complete Azure Arc server and SQL resource collection")], {
                              **inventory, "componentScope": "Arc resource/feature configuration is not complete host package inventory. Fixed component metadata is first collected during Assess; missing observations remain unknown."}
        if stage == "assess":
            result = self.azure.guest("assess", run)
            unsupported = [s for s in result["externalSources"] if s["type_desc"] == "HADOOP"]
            unverified_keys = [row for row in result["tdeCertificates"] if
                               row["encryptorType"] != "CERTIFICATE" or not row["certificateName"] or
                               row["privateKeyLastBackupDate"] is None]
            component_view = coverage_view({**run, "stages": {**run["stages"],
                "assess": {"details": {"observed": result}}}})
            return [
                check("supported-engine-path", result["major"] == 15 and "Developer" in result["edition"],
                      {"version": result["version"], "edition": result["edition"]}, "SQL 2019 Developer to SQL 2022 Developer"),
                check("supported-os", result["osBuild"] >= 17763, result["os"], "Windows Server 2019 or later"),
                check("setup-identity", result["sysadmin"], result["sysadmin"], True),
                check("standalone-topology", not result["clustered"] and not result["hadr"],
                      {"clustered": result["clustered"], "hadr": result["hadr"]}, "Standalone pilot"),
                check("free-space", result["freeGB"] >= 15, result["freeGB"], "At least 15 GB"),
                check("pending-restart", not result["pendingReboot"], result["pendingReboot"], False),
                *([] if run.get("kind") == TARGET_KIND else [
                    check("checkpoint-disk-coverage", result["filesOnOsDisk"], result["filesOnOsDisk"], "All persistent SQL files on the captured OS disk")]),
                check("supported-external-dependencies", not unsupported, unsupported,
                      "No TYPE=HADOOP external sources requiring SQL 2022 remediation"),
                check("tde-certificate-recoverability", not unverified_keys, unverified_keys,
                      "Factory policy: recorded certificate private-key export; external protectors require manual recovery evidence"),
                check("component-known-target-rules", not component_view["knownBlockers"], component_view["knownBlockers"],
                      "Only documented rules for the recorded target; no known signal is not complete component approval")
            ], {"observed": result, "componentCoverage": component_context(component_view),
                "assessmentScope": "Custom readiness checks and bounded component observations; missing coverage/review gates Upgrade, and native Setup rules remain authoritative"}
        if stage == "plan":
            profile = target_profile(run["targetBuild"])
            return [check("target-build", True, run["targetBuild"], profile["label"])], {
                "method": ("In-place Database Engine upgrade /ACTION=Upgrade" +
                           (", followed by the selected CU" if profile["requiresPatch"] else "; no CU requested")),
                "instance": "MSSQLSERVER", "compatibility": "Preserve current database compatibility levels",
                "targetSelection": f"Selected at creation and immutable: {profile['label']} ({run['targetBuild']}). "
                                   "Selection is not target compatibility certification.",
                "targetWarning": profile["warning"],
                "outage": "In-place SQL Setup and any selected CU servicing require planned outages. "
                          "Backup-based failback requires a separately approved DBA recovery window.",
                "callerSnapshot": run.get("stages", {}).get("assess", {}).get("details", {}).get("observed", {}).get("callerSnapshot"),
                "recoveryPlan": {"method": "Manual DBA restore of pre-upgrade backups to an original-major-version-compatible SQL Server instance",
                                 "reset": "Operator runbook: provision or verify the compatible original-version instance, "
                                          "restore the protected databases, recover required instance artifacts, and verify "
                                          "integrity, application connectivity and business acceptance before failback",
                                 "coverage": "DBA must inventory all required user/system database backups, logins, jobs, "
                                             "configuration, dependencies and encryption protectors. This Plan does not verify production recovery coverage.",
                                 "status": "Manual operator runbook, not implemented or restore-tested by this factory",
                                 "downgrade": "There is no automatic in-place downgrade. Backups created after the SQL 2022 "
                                              "upgrade cannot be restored to SQL 2019; retain the pre-upgrade backups.",
                                 "acceptanceRequired": ["Verified off-host pre-upgrade backup copies and restore rehearsal",
                                                        "Recoverable certificates, private keys and required credentials",
                                                        "Compatible original-version instance and sufficient restore capacity",
                                                        "Approved recovery time, recovery point and post-upgrade data-loss/reconciliation acceptance"],
                                 "retention": "Retain pre-upgrade backups, required keys, instance exports and execution evidence under the DBA retention policy"},
                "labCheckpoint": ("Unavailable for selected targets; no Compute or disk reset is performed."
                                  if run.get("kind") == TARGET_KIND else
                                  "The disposable Azure pilot additionally enforces an OS-disk checkpoint as a lab-only safeguard, not backup-restore acceptance."),
                "componentPlan": component_context(self.components.for_run(run)),
                "componentWork": [{"componentId": item["id"], "detection": item["detection"], "plan": item["plan"],
                                  "recovery": item["recovery"], "validation": item["validation"]}
                                 for item in self.components.for_run(run)["components"]],
                "acceptance": {"engine": "Required", "instancePreservation": "Required",
                               "components": "Separate digest-bound owner plan, recovery and actual test evidence required; no add-on auto-installation",
                               "application": "Separate owner acceptance", "performance": "Separate representative workload acceptance"}}
        if stage == "prepare":
            run["baseline"] = self.azure.guest("baseline", run)
            self.store.save(run)
            run["media"] = self.azure.guest("media", run)
            self.store.save(run)
            checkpoint = None if run.get("kind") == TARGET_KIND else self.azure.checkpoint(run, self.store.save)
            return [check("baseline-integrity", run["baseline"]["integrityOk"], True, True),
                    check("backups-verified", bool(run["baseline"]["backups"]) and all(b["verifyOnly"] for b in run["baseline"]["backups"]),
                          len(run["baseline"]["backups"]), "COPY_ONLY backups with checksum and VERIFYONLY"),
                    check("media-provenance", run["media"]["setupSigned"], run["media"]["isoSha256"],
                          "Microsoft-signed Setup; recorded ISO hash and CU hash only when selected"),
                    check("media-target", run["media"].get("targetBuild") == run["targetBuild"] and
                          run["media"].get("servicingRequired") is target_profile(run["targetBuild"])["requiresPatch"],
                          {"targetBuild": run["media"].get("targetBuild"),
                           "servicingRequired": run["media"].get("servicingRequired")},
                          target_profile(run["targetBuild"])),
                    *([] if checkpoint is None else [
                        check("cold-checkpoint", checkpoint["state"] == "ready", checkpoint, "Completed cold checkpoint")])], {
                        "baseline": run["baseline"], "media": run["media"], "checkpoint": checkpoint,
                        "componentRecovery": component_context(self.components.for_run(run)),
                        "recoveryValidation": "COPY_ONLY/CHECKSUM and VERIFYONLY do not prove a successful restore. "
                                              "A DBA-operated restore of pre-upgrade backups to an original-major-compatible "
                                              "instance remains unimplemented and untested by this factory. Off-host copies, "
                                              "keys, restore capacity and RPO/data-loss acceptance must be verified separately. "
                                              "Post-upgrade SQL 2022 backups cannot restore SQL 2019. The disposable pilot "
                                              "checkpoint is only a lab constraint, not production backup-recovery coverage."}
        if stage == "upgrade":
            component_view = self.components.for_run(run)
            if not component_view["upgradeAllowed"]:
                raise GateError("Component upgrade gate: " + "; ".join(component_view["upgradeReasons"][:4]))
            if run.get("kind") == TARGET_KIND:
                if not recovery_ready(run):
                    raise GateError("Manual recovery readiness is missing or its baseline digest changed.")
                fresh = self.azure.guest("assess", run)
                previous = run["stages"]["assess"]["details"]["observed"]
                if (fresh["major"] != 15 or "Developer" not in fresh["edition"] or
                        fresh["clustered"] or fresh["hadr"] or fresh["pendingReboot"] or
                        fresh["osBuild"] < 17763 or fresh["freeGB"] < 15 or not fresh["sysadmin"] or
                        fresh["externalSources"] != previous["externalSources"] or
                        fresh["tdeCertificates"] != previous["tdeCertificates"] or
                        fresh.get("componentInventory", {}).get("sections") !=
                        previous.get("componentInventory", {}).get("sections")):
                    raise GateError("Live readiness or component evidence changed since Assess; do not execute Setup.")
            else:
                vm, _ = self.azure.owned()
                if vm["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"] != run["checkpoint"]["originalDisk"]:
                    raise GateError("The OS disk changed since preparation.")
            setup = self.azure.guest("upgrade", run)
            run["stages"][stage]["engineSetup"] = setup
            self.store.save(run)
            if setup["restartRequired"]:
                self.azure.reboot(run, self.store.save, "engine-setup")
            profile = target_profile(run["targetBuild"])
            patch = (self.azure.guest("service", run) if profile["requiresPatch"] else
                     {"status": "not-required", "targetBuild": run["targetBuild"]})
            run["stages"][stage]["servicing"] = patch
            self.store.save(run)
            if profile["requiresPatch"] and patch["restartRequired"]:
                self.azure.reboot(run, self.store.save, "cu-servicing")
            result = self.azure.guest("assess", run)
            exits = [setup["setupExit"]] + ([patch["patchExit"]] if profile["requiresPatch"] else [])
            return [check("upgraded-engine-build", result["version"] == run["targetBuild"], result["version"], run["targetBuild"]),
                    check("target-edition", "Developer" in result["edition"], result["edition"], "Developer"),
                    check("setup-completed", all(code in (0, 3010) for code in exits),
                          exits, "Successful Setup and selected servicing exits; RTM does not run a CU")], {
                              "engineSetup": setup, "servicing": patch, "observed": result}
        if stage == "validate":
            result = self.azure.guest("validate", run)
            component_view = self.components.for_run({**run, "stages": {**run["stages"],
                "validate": {"details": result}}})
            native_checks = [check("live-target-build", result["version"] == run["targetBuild"], result["version"], run["targetBuild"]),
                    *preservation(run["baseline"], result, include_fixture=run.get("kind") != TARGET_KIND),
                    check("component-post-inventory-scope", component_view["postScopeComplete"],
                          {"postInventoryDigest": component_view["postInventoryDigest"],
                           "error": component_view["postInventoryError"]}, "Complete bounded post-upgrade component observations")]
            result["componentValidationGate"] = {"schemaVersion": 1,
                "nativeChecksPassed": all(item["status"] == "pass" for item in native_checks),
                "nativeCheckIds": [item["id"] for item in native_checks]}
            application = self.application_tests.validate(run["id"])
            result["applicationTests"] = application
            application_checks = []
            if application["status"] != "not-approved":
                application_checks = [check("approved-application-tests", application["status"] == "passed",
                    {"resultId": application.get("id"), "status": application["status"]},
                    "All explicitly approved read-only example tests pass with current bindings")]
            result["componentValidationGate"]["additionalCheckIds"] = [item["id"] for item in application_checks]
            return [*native_checks,
                    *application_checks,
                    check("component-test-acceptance", component_view["validationAccepted"],
                          component_view["acceptanceReasons"],
                          "Explicit component-owner test evidence bound to the exact pre/post inventory pair, separate from engine smoke checks")], result
        if stage == "signoff":
            self.application_tests.require_current_validation(run)
            component_view = self.components.for_run(run)
            if not component_view["validationAccepted"]:
                raise GateError("Component acceptance gate: " + "; ".join(component_view["acceptanceReasons"][:4]))
            return [check("operator-signoff", True, "Explicit operator approval", "Accept verified engine and preservation outcomes"),
                    check("component-owner-acceptance", True, component_context(component_view),
                          "Recorded component-owner attestations with reference-backed tests; not an automated package certification")], {
                "engine": "Accepted", "instancePreservation": "Accepted",
                "componentAcceptance": component_context(component_view),
                "historicalValidateStatus": run.get("stages", {}).get("validate", {}).get("status"),
                "approvedExampleTests": run.get("stages", {}).get("validate", {}).get("details", {}).get(
                    "applicationTests", {"status": "not-approved"}),
                "application": "Separate owner acceptance required", "performance": "Separate representative workload acceptance required",
                "recoveryCheckpoint": (None if run.get("kind") == TARGET_KIND else run["checkpoint"]["snapshot"]),
                "manualRecovery": run.get("recoveryReadiness")}
        raise GateError("Unsupported stage.")
