"""Standalone, explicitly invoked OS-disk-only Azure operator example.

No controller imports, guest commands, SQL actions, lease operations or installers.
Run with: python -m operator_tools.azure_vm --help
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit


ARM = "https://management.azure.com"
COMPUTE = "2024-11-01"
DISK = "2024-03-02"
ARC = "2024-07-10"
COMMANDS = "2024-11-10-preview"
STEPS = ("deallocate-capture", "capture", "start-capture", "deallocate-reset",
         "reset-copy", "reset-swap", "start-reset", "cleanup-snapshot", "cleanup-disk")
UNRESOLVED = {"dispatching", "accepted", "uncertain"}
DISK_PROPERTIES = (
    "osType", "hyperVGeneration", "diskSizeGB", "encryption", "securityProfile",
    "diskIOPSReadWrite", "diskMBpsReadWrite", "tier", "burstingEnabled",
    "networkAccessPolicy", "diskAccessId", "publicNetworkAccess",
    "supportedCapabilities", "supportsHibernation", "optimizedForFrequentAttach",
    "purchasePlan", "logicalSectorSize", "dataAccessAuthMode", "performancePlus",
)


class GateError(RuntimeError):
    pass


class Uncertain(GateError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise GateError(message)


def resource_id(value, provider, kind):
    pattern = (r"/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[^/?#%\\]+"
               r"/providers/" + re.escape(provider) + "/" + kind + r"/[^/?#%\\]+")
    require(isinstance(value, str) and re.fullmatch(pattern, value, re.I),
            "An exact canonical ARM resource ID is required.")
    return value


def same_id(left, right):
    return isinstance(left, str) and isinstance(right, str) and left.lower() == right.lower()


class Journal:
    """Atomic local persistence; the CLI holds a separate exclusive lock."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None

    def save(self):
        pending = self.path.with_name(self.path.name + ".pending")
        # A leftover pending file must be investigated, never overwritten.
        with pending.open("x", encoding="utf-8") as stream:
            json.dump(self.data, stream, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, self.path)


class Azure:
    """Only direct ARM requests; requests has no automatic mutation retries."""

    def __init__(self):
        import requests
        from azure.identity import DefaultAzureCredential
        self.session = requests.Session()
        self.credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)

    def request(self, method, url, body=None, headers=None):
        require(url.startswith(ARM + "/"), "Only public Azure ARM is supported.")
        token = self.credential.get_token(ARM + "/.default").token
        return self.session.request(method, url, json=body, timeout=30, allow_redirects=False,
                                    headers={"Authorization": "Bearer " + token, **(headers or {})})


class Operator:
    def __init__(self, azure, journal, attempts=60, interval=5, sleep=time.sleep):
        require(isinstance(attempts, int) and 1 <= attempts <= 120, "Polling attempts must be 1..120.")
        require(0 <= interval <= 30, "Polling interval must be 0..30 seconds.")
        self.azure, self.journal = azure, journal
        self.attempts, self.interval, self.sleep = attempts, interval, sleep

    @property
    def state(self):
        require(self.journal.data is not None, "Initialize a new journal first.")
        return self.journal.data

    def url(self, resource, version=COMPUTE):
        return ARM + resource + "?api-version=" + version

    def read(self, resource, version=COMPUTE, missing=False):
        response = self.azure.request("GET", self.url(resource, version))
        if missing and response.status_code == 404:
            return None
        require(response.status_code == 200, "ARM read unavailable; fail closed.")
        return response.json()

    def init(self, scope):
        require(self.journal.data is None, "Never overwrite an existing task journal.")
        required = {"owner", "vm", "arc", "sourceDisk", "change"}
        require(set(scope) == required and all(isinstance(v, str) and v.strip() for v in scope.values()),
                "Explicit owner, VM, Arc machine, source disk and change reference are required.")
        resource_id(scope["vm"], "Microsoft.Compute", "virtualMachines")
        resource_id(scope["arc"], "Microsoft.HybridCompute", "machines")
        resource_id(scope["sourceDisk"], "Microsoft.Compute", "disks")
        subscription = scope["vm"].split("/")[2]
        require(all(s.split("/")[2].lower() == subscription.lower()
                    for s in (scope["arc"], scope["sourceDisk"])), "Cross-subscription tasks are unsupported.")
        task = uuid.uuid4().hex
        group = scope["vm"].rsplit("/", 4)[0]
        self.journal.data = {
            "schema": 1, "task": task, "scope": scope, "scopeDigest": digest(scope),
            "createdAt": now(), "operations": {}, "resources": {},
            "planned": {"snapshot": group + "/providers/Microsoft.Compute/snapshots/operator-" + task,
                        "disk": group + "/providers/Microsoft.Compute/disks/operator-" + task},
        }
        try:
            vm, disk = self.validate(initial=True)
            self.state["originalOsDisk"] = copy.deepcopy(vm["properties"]["storageProfile"]["osDisk"])
            self.state["vmSecurityProfile"] = copy.deepcopy(vm["properties"].get("securityProfile"))
            self.state["sourceTemplate"] = self.disk_template(disk)
            require(disk["properties"].get("uniqueId"), "Source disk creation identity is required.")
            self.state["sourceUniqueId"] = disk["properties"]["uniqueId"]
            self.state["location"] = vm["location"]
            require(disk["location"].lower() == vm["location"].lower(), "VM/disk location mismatch.")
            self.journal.save()
        except Exception:
            self.journal.data = None
            raise
        return self.state

    def owned(self, resource, expected):
        require(same_id(resource.get("id"), expected), "Wrong ARM resource identity.")
        require(resource.get("tags", {}).get("factoryOwner") == self.state["scope"]["owner"],
                "Wrong or absent factoryOwner tag.")

    def validate(self, initial=False, reconcile=False, cleanup=False):
        s = self.state
        require(s.get("schema") == 1 and digest(s["scope"]) == s["scopeDigest"], "Journal scope changed.")
        scope = s["scope"]
        vm = self.read(scope["vm"])
        arc = self.read(scope["arc"], ARC)
        disk = self.read(scope["sourceDisk"], DISK)
        for observed, expected in ((vm, scope["vm"]), (arc, scope["arc"]), (disk, scope["sourceDisk"])):
            self.owned(observed, expected)
        require(reconcile or vm["properties"].get("provisioningState") == "Succeeded",
                "VM provisioning is incomplete or unknown; investigate other infrastructure work.")
        vm_name, arc_name = vm.get("name"), arc.get("name")
        require(isinstance(vm_name, str) and vm_name and isinstance(arc_name, str) and arc_name
                and vm_name.casefold() == arc_name.casefold()
                and vm_name.casefold() == scope["vm"].rsplit("/", 1)[1].casefold()
                and arc_name.casefold() == scope["arc"].rsplit("/", 1)[1].casefold(),
                "VM and Arc host resource names must agree with each other and their scoped IDs.")
        profile = vm["properties"]["storageProfile"]
        require(profile.get("dataDisks") == [], "Explicitly empty dataDisks is required; OS disk only.")
        os_disk = profile["osDisk"]
        require(os_disk.get("createOption") in ("FromImage", "Attach"), "Unsupported OS disk creation semantics.")
        require(not os_disk.get("diffDiskSettings") and not os_disk.get("encryptionSettings"),
                "Ephemeral disks and guest Azure Disk Encryption are unsupported.")
        require(not disk["properties"].get("encryptionSettingsCollection"),
                "Guest Azure Disk Encryption is unsupported.")
        require(not disk.get("extendedLocation") and not vm.get("extendedLocation"),
                "Extended locations are not qualified.")
        security = disk["properties"].get("securityProfile", {})
        require(security.get("securityType") in (None, "TrustedLaunch"),
                "Confidential/security-specialized disks are not qualified.")
        require(vm["properties"].get("securityProfile", {}).get("securityType") in (None, "TrustedLaunch"),
                "Confidential/security-specialized VMs are not qualified.")
        require(disk.get("sku", {}).get("name") in
                ("Standard_LRS", "StandardSSD_LRS", "StandardSSD_ZRS", "Premium_LRS", "Premium_ZRS"),
                "Only conventional managed OS disk SKUs are supported.")
        require(not disk.get("managedByExtended"), "Shared disks are unsupported.")
        require(disk["properties"].get("maxShares", 1) == 1, "Shared disks are unsupported.")
        require(disk["properties"].get("provisioningState") == "Succeeded", "Source disk is not healthy.")
        expected = scope["sourceDisk"]
        swap = s["operations"].get("reset-swap", {})
        if swap.get("state") == "succeeded":
            expected = s["planned"]["disk"]
        current = os_disk.get("managedDisk", {}).get("id")
        allow_swapped = reconcile and swap.get("state") in UNRESOLVED and same_id(current, s["planned"]["disk"])
        allow_original_cleanup = cleanup and same_id(current, scope["sourceDisk"])
        require(same_id(current, expected) or allow_swapped or allow_original_cleanup,
                "Source OS disk changed; do not operate.")
        if not initial:
            require(disk["properties"].get("uniqueId") == s["sourceUniqueId"], "Source disk was replaced.")
            original = copy.deepcopy(s["originalOsDisk"])
            if same_id(current, s["planned"]["disk"]):
                original["name"] = s["planned"]["disk"].rsplit("/", 1)[1]
                original["managedDisk"]["id"] = s["planned"]["disk"]
            require(os_disk == original, "VM OS disk options changed.")
            require(vm["properties"].get("securityProfile") == s["vmSecurityProfile"],
                    "VM security profile changed.")
            require(self.disk_template(disk) == s["sourceTemplate"], "Source disk properties changed.")
        return vm, disk

    @staticmethod
    def disk_template(disk):
        require("sku" in disk and "location" in disk, "Disk SKU/location missing.")
        result = {k: copy.deepcopy(disk[k]) for k in ("location", "sku", "zones") if k in disk}
        result["sku"].pop("tier", None)  # SKU tier is read-only; properties.tier is writable.
        result["properties"] = {k: copy.deepcopy(disk["properties"][k])
                                for k in DISK_PROPERTIES if k in disk["properties"]}
        return result

    def approval(self, step, approval, clearance):
        s = self.state
        require(approval.get("scope") == s["scope"] and approval.get("task") == s["task"],
                "Approval must bind the exact task, owner, VM, Arc, source disk and change.")
        require(step in approval.get("steps", []) and approval.get("approvedBy"),
                "Explicit attributed approval for this step is required.")
        try:
            expiry = datetime.fromisoformat(approval["expiresAt"])
            valid = 0 < (expiry - datetime.now(timezone.utc)).total_seconds() <= 86400
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(clearance["observedAt"])).total_seconds()
        except (KeyError, ValueError, TypeError):
            valid, age = False, -1
        require(valid, "Approval expired, lacks timezone, or exceeds one day.")
        require(clearance.get("scopeDigest") == s["scopeDigest"] and clearance.get("task") == s["task"]
                and clearance.get("change") == s["scope"]["change"] and clearance.get("resolvedBy")
                and clearance.get("evidenceReferences") and 0 <= age <= 900
                and all(clearance.get(k) is True for k in
                        ("appWorkCleared", "appLeasesCleared", "resolvedNormally", "dispatchQuiesced")),
                "Fresh attributed evidence of normal app work/lease resolution is required; never break leases.")
        return {"approval": copy.deepcopy(approval), "clearance": copy.deepcopy(clearance)}

    def power(self):
        view = self.read(self.state["scope"]["vm"] + "/instanceView")
        states = [s.get("code") for s in view.get("statuses", []) if s.get("code", "").startswith("PowerState/")]
        require(len(states) == 1, "Power state unknown.")
        return states[0].split("/", 1)[1]

    def empty_queue(self):
        queue = self.read(self.state["scope"]["arc"] + "/runCommands", COMMANDS)
        require(queue.get("value") == [] and not queue.get("nextLink"), "Arc queue is not proven EMPTY.")

    def need(self, step):
        require(self.state["operations"].get(step, {}).get("state") == "succeeded",
                "Required prior step not verified: " + step)

    def tags(self):
        return {"factoryOwner": self.state["scope"]["owner"], "operatorTask": self.state["task"],
                "operatorScope": self.state["scopeDigest"]}

    def planned(self, kind):
        expected = self.state["scope"]["vm"].rsplit("/", 4)[0]
        expected += "/providers/Microsoft.Compute/" + ("snapshots" if kind == "snapshot" else "disks")
        expected += "/operator-" + self.state["task"]
        require(self.state["planned"].get(kind) == expected, "Task resource manifest changed.")
        return expected

    def check_created(self, kind):
        resource = self.planned(kind)
        item = self.state["resources"].get(kind, {})
        require(item.get("created") is True and not item.get("deletedAt")
                and item.get("id") == resource and item.get("uniqueId"),
                "Cleanup/use requires exact verified task-created resource evidence.")
        observed = self.read(resource, DISK)
        require(observed.get("id") == resource and observed.get("tags") == self.tags()
                and observed.get("properties", {}).get("uniqueId") == item["uniqueId"],
                "Resource identity/creation provenance changed.")
        require(observed["properties"].get("provisioningState") == "Succeeded", "Task resource is not healthy.")
        self.coverage(kind, observed)
        return observed

    def coverage(self, kind, observed):
        props = observed["properties"]
        expected_source = self.state["scope"]["sourceDisk"] if kind == "snapshot" else self.planned("snapshot")
        require(same_id(props.get("creationData", {}).get("sourceResourceId"), expected_source)
                and props.get("creationData", {}).get("createOption") == "Copy", "Incorrect copy provenance.")
        if kind == "disk":
            require(self.disk_template(observed) == self.state["sourceTemplate"], "Copied disk options changed.")
        else:
            for key in ("osType", "hyperVGeneration", "diskSizeGB", "encryption", "securityProfile"):
                require(props.get(key) == self.state["sourceTemplate"]["properties"].get(key),
                        "Snapshot does not cover original disk properties: " + key)

    def prepare(self, step):
        s = self.state
        vm = s["scope"]["vm"]
        if step.startswith("deallocate-"):
            if step == "deallocate-capture":
                require("capture" not in s["operations"], "Capture sequence already entered.")
            else:
                self.need("capture")
            self.empty_queue()
            return "POST", vm + "/deallocate", None, {}
        if step.startswith("start-"):
            self.need("deallocate-capture" if step == "start-capture" else "reset-swap")
            require("deallocate-reset" not in s["operations"] or step == "start-reset",
                    "Cannot start the capture phase after reset has begun.")
            if step == "start-reset":
                self.empty_queue()
                self.check_created("disk")
            return "POST", vm + "/start", None, {}
        if step in ("capture", "reset-copy", "reset-swap"):
            self.need("deallocate-capture" if step == "capture" else "deallocate-reset")
            require(self.power() == "deallocated", "A verified deallocated VM is required.")
            self.empty_queue()
            if step != "capture":
                self.need("capture")
                snapshot = self.check_created("snapshot")
                require(snapshot["properties"].get("provisioningState") == "Succeeded", "Snapshot is incomplete.")
                require(same_id(snapshot["properties"].get("creationData", {}).get("sourceResourceId"),
                                s["scope"]["sourceDisk"]), "Snapshot source/coverage mismatch.")
            if step == "reset-swap":
                self.need("reset-copy")
                restored = self.check_created("disk")
                require(restored["properties"].get("provisioningState") == "Succeeded", "Restored disk incomplete.")
                require(not restored.get("managedBy") and restored["properties"].get("diskState") == "Unattached",
                        "Reset disk must be unattached.")
                os_disk = copy.deepcopy(s["originalOsDisk"])
                os_disk.pop("createOption")  # Immutable creation semantics are verified, not sent in a swap.
                os_disk["name"] = self.planned("disk").rsplit("/", 1)[1]
                os_disk["managedDisk"]["id"] = self.planned("disk")
                properties = {"storageProfile": {"osDisk": os_disk}}
                if s["vmSecurityProfile"] is not None:
                    properties["securityProfile"] = s["vmSecurityProfile"]
                current, _ = self.validate()
                require(current.get("etag"), "VM ETag is required for a conditional disk swap.")
                return "PATCH", vm, {"properties": properties}, {"If-Match": current["etag"]}
            kind = "snapshot" if step == "capture" else "disk"
            target = self.planned(kind)
            require(self.read(target, DISK, missing=True) is None, "Resource already exists; never adopt or overwrite.")
            if kind == "snapshot":
                body = {"location": s["location"], "sku": {"name": "Standard_LRS"},
                        "properties": {"incremental": False}}
                for key in ("encryption", "securityProfile"):
                    if key in s["sourceTemplate"]["properties"]:
                        body["properties"][key] = copy.deepcopy(s["sourceTemplate"]["properties"][key])
                source = s["scope"]["sourceDisk"]
            else:
                body = copy.deepcopy(s["sourceTemplate"])
                source = self.planned("snapshot")
            body["tags"] = self.tags()
            body["properties"]["creationData"] = {"createOption": "Copy", "sourceResourceId": source}
            return "PUT", target, body, {"If-None-Match": "*"}
        kind = step.removeprefix("cleanup-")
        require(kind in ("snapshot", "disk"), "Unknown step.")
        observed = self.check_created(kind)
        require(not observed.get("managedBy") and not observed.get("managedByExtended"),
                "Never delete an attached resource.")
        if kind == "disk":
            require(not same_id(self.read(vm)["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"],
                                self.planned(kind)), "Cannot clean up the attached OS disk.")
            require(observed["properties"].get("diskState") == "Unattached", "Disk attachment state is unknown.")
        require(observed.get("etag"), "ETag required for conditional cleanup.")
        return "DELETE", self.planned(kind), None, {"If-Match": observed["etag"]}

    def execute(self, step, approval, clearance):
        require(step in STEPS, "Unknown operator step.")
        require(step not in self.state["operations"], "Step already attempted; reconcile, never blindly retry.")
        require(not any(o.get("state") in UNRESOLVED for o in self.state["operations"].values()),
                "Unresolved prior dispatch; read-only reconcile first.")
        evidence = self.approval(step, approval, clearance)
        self.validate(cleanup=step.startswith("cleanup-"))
        method, target, body, headers = self.prepare(step)
        version = DISK if step in ("capture", "reset-copy", "cleanup-snapshot", "cleanup-disk") else COMPUTE
        op = {"state": "dispatching", "method": method, "target": target, "startedAt": now(),
              "requestDigest": digest(body), "clientRequestId": str(uuid.uuid4()), **evidence}
        self.state["operations"][step] = op
        self.journal.save()  # Durable intent BEFORE any Azure write.
        try:
            response = self.azure.request(method, self.url(target, version), body,
                                          {**headers, "x-ms-client-request-id": op["clientRequestId"]})
            op.update(httpStatus=response.status_code, acceptedAt=now(),
                      requestId=response.headers.get("x-ms-request-id"),
                      operation=response.headers.get("Azure-AsyncOperation") or response.headers.get("Location"),
                      asyncStatus=bool(response.headers.get("Azure-AsyncOperation")))
            op["state"] = "accepted"
            self.journal.save()
            require(response.status_code in (200, 201, 202, 204), "Dispatch not confirmed; investigate without replay.")
            if response.status_code == 202:
                require(op["operation"], "Accepted without operation identity; do not retry.")
            if not op["operation"]:
                op["completedResponse"] = True
                self.journal.save()
            self.finish(step)
        except Exception as error:
            if op["state"] != "failed":
                op["state"] = "uncertain"
            op["error"] = {"type": type(error).__name__, "recordedAt": now()}
            self.journal.save()
            raise Uncertain("Operation unresolved/failed. Inspect journal and reconcile; no automatic replay.") from error
        return op

    def operation_url(self, url):
        parsed = urlsplit(url)
        scope = self.state["scope"]["vm"]
        subscription = scope.split("/")[2]
        require(parsed.scheme == "https" and parsed.netloc == "management.azure.com"
                and parsed.path.lower().startswith("/subscriptions/" + subscription.lower() + "/")
                and not parsed.fragment, "Untrusted operation endpoint.")
        return url

    def postcondition(self, step):
        s = self.state
        if step.startswith("deallocate-"):
            return self.power() == "deallocated"
        if step.startswith("start-"):
            return self.power() == "running"
        if step == "reset-swap":
            self.validate(reconcile=True, cleanup=step.startswith("cleanup-"))
            vm = self.read(s["scope"]["vm"])
            return (same_id(vm["properties"]["storageProfile"]["osDisk"]["managedDisk"]["id"], self.planned("disk"))
                    and vm["properties"].get("provisioningState") == "Succeeded")
        if step.startswith("cleanup-"):
            kind = step.removeprefix("cleanup-")
            if self.read(self.planned(kind), DISK, missing=True) is not None:
                return False
            s["resources"][kind]["deletedAt"] = now()
            if kind == "snapshot":
                s["protectionStatus"] = "deleted"
            return True
        kind = "snapshot" if step == "capture" else "disk"
        observed = self.read(self.planned(kind), DISK)
        require(observed.get("id") == self.planned(kind) and observed.get("tags") == self.tags(),
                "Created resource identity mismatch.")
        props = observed["properties"]
        if props.get("provisioningState") != "Succeeded":
            return False
        self.coverage(kind, observed)
        require(props.get("uniqueId"), "Azure unique creation identity missing.")
        existing = s["resources"].get(kind)
        require(not existing or existing["uniqueId"] == props["uniqueId"], "Task resource was replaced.")
        s["resources"][kind] = {"id": self.planned(kind), "uniqueId": props["uniqueId"],
                                "created": True, "verifiedAt": now()}
        if kind == "snapshot":
            s["protection"] = {
                "scope": copy.deepcopy(s["scope"]), "capturedAt": now(),
                "snapshot": self.planned("snapshot"), "snapshotUniqueId": props["uniqueId"],
                "availability": "verified-at-capture",
                "coverage": "OS managed disk only; VM deallocated; no data disks",
                "consistency": "Cold infrastructure copy; application consistency not established",
                "limitations": "Not SQL backup/restore proof, off-host protection, or post-write failback acceptance",
                "procedure": "operator_tools/README.md",
            }
            s["protection"]["evidenceDigest"] = digest(s["protection"])
            s["protectionStatus"] = "captured"
        return True

    def finish(self, step):
        op = self.state["operations"][step]
        require(op.get("httpStatus") in (200, 201, 202, 204), "No accepted dispatch evidence; manual investigation required.")
        require(op.get("operation") or op.get("completedResponse"), "No verifiable accepted operation; no replay.")
        for attempt in range(self.attempts):
            complete = bool(op.get("completedResponse"))
            if op.get("operation"):
                response = self.azure.request("GET", self.operation_url(op["operation"]))
                require(response.status_code in (200, 202, 204), "Operation status read unavailable.")
                result = response.json() if response.status_code != 204 else {}
                status = result.get("status") or result.get("properties", {}).get("provisioningState")
                op["lastStatus"] = status
                if status in ("Failed", "Canceled", "Cancelled"):
                    op["state"] = "failed"
                    self.journal.save()
                    raise GateError("Accepted Azure operation failed; do not replay.")
                complete = status == "Succeeded"
                if not op.get("asyncStatus") and response.status_code == 204:
                    complete = True
            if complete and self.postcondition(step):
                op.update(state="succeeded", verifiedAt=now())
                self.journal.save()
                return
            if attempt + 1 < self.attempts:
                self.sleep(self.interval)
        raise Uncertain("Bounded polling expired; inspect accepted identity, never replay.")

    def reconcile(self, step):
        require(step in self.state["operations"], "No operation to reconcile.")
        op = self.state["operations"][step]
        self.validate(reconcile=True)
        if op["state"] == "succeeded":
            return op
        require(op["state"] in UNRESOLVED, "Terminal failure requires a separately reviewed plan, not replay.")
        try:
            self.finish(step)  # GET only; never dispatch or cancel an Azure operation.
        except Exception as error:
            if op["state"] != "failed":
                op["state"] = "uncertain"
            op["error"] = {"type": type(error).__name__, "recordedAt": now()}
            self.journal.save()
            raise
        return op


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("init", "reconcile", *STEPS))
    parser.add_argument("--journal", required=True)
    for key in ("owner", "vm", "arc", "source-disk", "change"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--approval", help="Explicit JSON approval; required for every mutation")
    parser.add_argument("--clearance", help="Fresh normal app work/lease resolution evidence JSON")
    parser.add_argument("--operation", choices=STEPS, help="Previously attempted step for read-only reconcile")
    parser.add_argument("--attempts", type=int, default=60)
    args = parser.parse_args(argv)
    scope = {"owner": args.owner, "vm": args.vm, "arc": args.arc,
             "sourceDisk": args.source_disk, "change": args.change}
    path = Path(args.journal)
    lock = path.with_name(path.name + ".lock")
    # Never automatically remove another process/crash's local lock.
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(fd, str(os.getpid()).encode())
        journal = Journal(path)
        operator = Operator(Azure(), journal, attempts=args.attempts)
        if args.step == "init":
            result = operator.init(scope)
        else:
            require(operator.state["scope"] == scope, "Explicit command-line scope differs from journal.")
            if args.step == "reconcile":
                require(args.operation, "--operation is required.")
                result = operator.reconcile(args.operation)
            else:
                require(args.approval and args.clearance, "--approval and --clearance are required.")
                result = operator.execute(args.step, json.loads(Path(args.approval).read_text(encoding="utf-8")),
                                          json.loads(Path(args.clearance).read_text(encoding="utf-8")))
        print(json.dumps(result, indent=2))
    finally:
        os.close(fd)
        lock.unlink()


if __name__ == "__main__":
    main()
