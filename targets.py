"""Immutable native execution assignments resolved from complete live inventory."""
import copy
import re
import uuid

from factory import GateError, now
from planning import ENGINE_ID, MACHINE_ID

TARGET_KIND = "target-instance-upgrade-v1"


def target_runs(inventory, resource_ids, target_build):
    if not isinstance(resource_ids, list) or not 1 <= len(resource_ids) <= 400:
        raise GateError("Select 1 to 400 discovered Engine resource IDs.")
    if any(not isinstance(value, str) or len(value) > 2048 or not ENGINE_ID.fullmatch(value)
           for value in resource_ids):
        raise GateError("Each target requires a full Arc SQL Engine resource ID.")
    if len({value.casefold() for value in resource_ids}) != len(resource_ids):
        raise GateError("Duplicate Engine selections are not allowed.")
    if inventory.get("paginationComplete") is not True:
        raise GateError("Complete fresh discovery is required for execution assignment.")
    engines = {item["id"].casefold(): item for item in inventory["instances"]}
    machines = {item["id"].casefold(): item for item in inventory["machines"]}
    runs = []
    for resource_id in resource_ids:
        item = engines.get(resource_id.casefold())
        if item is None:
            raise GateError("Selected Engine is absent from fresh configured-scope discovery.")
        machine_id = item.get("machineResourceId", "")
        machine = machines.get(machine_id.casefold()) if isinstance(machine_id, str) else None
        if not machine or not MACHINE_ID.fullmatch(machine_id):
            raise GateError("Selected Engine requires its observed full Arc machine identity.")
        if item["id"].split("/")[2].casefold() != machine_id.split("/")[2].casefold():
            raise GateError("Engine and machine subscription identity disagree.")
        if item.get("instanceName") != "MSSQLSERVER":
            raise GateError("Native execution currently supports only the reported default MSSQLSERVER instance; named instances are not implemented.")
        host = item.get("host")
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,14}", host) or host.casefold() != machine["name"].casefold():
            raise GateError("A valid observed Windows host name matching the Arc machine is required.")
        target = {"resourceId": item["id"], "serverResourceId": machine_id,
                  "server": host, "instance": "MSSQLSERVER"}
        runs.append({"id": uuid.uuid4().hex, "kind": TARGET_KIND, "created": now(), "source": host,
                     "targets": [target], "targetBuild": target_build, "stages": {}, "analysis": {},
                     "scope": "Selected standalone SQL 2019 Developer default instance to chosen SQL 2022 Developer build; manual backup recovery",
                     "selection": {"immutable": True, "inventoryCollectedAt": inventory["collectedAt"],
                                   "scope": copy.deepcopy(inventory["scope"]), "paginationComplete": True}})
    return runs


def assignment(run):
    targets = run.get("targets")
    if run.get("kind") != TARGET_KIND or not isinstance(targets, list) or len(targets) != 1:
        raise GateError("A native run requires exactly one immutable execution target.")
    target = targets[0]
    if (not isinstance(target, dict) or not ENGINE_ID.fullmatch(str(target.get("resourceId", ""))) or
            not MACHINE_ID.fullmatch(str(target.get("serverResourceId", ""))) or
            target.get("instance") != "MSSQLSERVER" or target.get("server") != run.get("source") or
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,14}", str(target.get("server", "")))):
        raise GateError("Invalid native execution assignment; no pilot fallback is permitted.")
    return target


def scoped_inventory(inventory, target):
    machine_id = target["serverResourceId"].casefold()
    return {**inventory, "selectionOnly": True,
            "instances": [item for item in inventory["instances"]
                          if item["id"].casefold() == target["resourceId"].casefold()],
            "machines": [item for item in inventory["machines"] if item["id"].casefold() == machine_id],
            "services": [item for item in inventory["services"]
                         if str(item.get("machineResourceId") or "").casefold() == machine_id]}
