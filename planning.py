"""Immutable assignment of discovered Engine resources, never execution authority."""
import json
import re
import uuid

from factory import GateError, now

PLANNING_KIND = "assessment-planning-v1"
ENGINE_ID = re.compile(
    r"^/subscriptions/[a-f0-9-]{36}/resourceGroups/[^/?#]+/providers/"
    r"Microsoft\.AzureArcData/sqlServerInstances/[^/?#]+$", re.IGNORECASE)
MACHINE_ID = re.compile(
    r"^/subscriptions/[a-f0-9-]{36}/resourceGroups/[^/?#]+/providers/"
    r"Microsoft\.HybridCompute/machines/[^/?#]+$", re.IGNORECASE)


def create_planning_record(store, inventory, resource_ids, target_build):
    if not isinstance(resource_ids, list) or not 1 <= len(resource_ids) <= 400:
        raise GateError("Select 1 to 400 discovered Engine resource IDs.")
    if any(not isinstance(value, str) or len(value) > 2048 or not ENGINE_ID.fullmatch(value) for value in resource_ids):
        raise GateError("Each selected target must be a full Arc SQL Engine resource ID.")
    selected_ids = {value.casefold() for value in resource_ids}
    if len(selected_ids) != len(resource_ids):
        raise GateError("A resource may appear only once in a run.")
    if inventory.get("paginationComplete") is not True:
        raise GateError("Target assignment requires complete discovery pagination; partial inventory is not accepted.")
    engines = {item["id"].casefold(): item for item in inventory["instances"]}
    selected, targets = [], []
    for resource_id in resource_ids:
        item = engines.get(resource_id.casefold())
        if item is None:
            raise GateError("A selected Engine is not present in the fresh configured-scope inventory.")
        machine = item.get("machineResourceId")
        if (not item.get("host") or not item.get("instanceName") or not isinstance(machine, str)
                or not MACHINE_ID.fullmatch(machine)):
            raise GateError("Selected Engine must resolve to an observed Arc machine and reported instance name.")
        if item["id"].split("/")[2].casefold() != machine.split("/")[2].casefold():
            raise GateError("Engine and machine subscription identity disagree; investigate inventory before assignment.")
        selected.append(item)
        targets.append({"resourceId": item["id"], "serverResourceId": machine,
                        "server": item["host"], "instance": item["instanceName"]})
    machine_ids = {target["serverResourceId"].casefold() for target in targets}
    captured = {**inventory, "instances": selected, "selectionOnly": True,
                "machines": [item for item in inventory["machines"] if item["id"].casefold() in machine_ids],
                "services": [item for item in inventory["services"]
                             if str(item.get("machineResourceId") or "").casefold() in machine_ids]}
    created = now()
    run_id = uuid.uuid4().hex
    data = {"id": run_id, "kind": PLANNING_KIND, "created": created, "source": targets[0]["server"],
            "targets": targets, "targetBuild": target_build, "analysis": {},
            "scope": "Read-only assessment and planning assignment; no native execution capability.",
            "selection": {"inventoryCollectedAt": inventory["collectedAt"], "scope": inventory["scope"],
                          "paginationComplete": True, "immutable": True,
                          "notice": "Resource IDs and reported instance names are inventory observations, not guest verification or authorization."},
            "stages": {"discover": {"status": "observed", "finished": inventory["collectedAt"], "checks": [{
                "id": "assigned-resource-ids", "status": "observed", "observed": [target["resourceId"] for target in targets],
                "expected": "Operator-selected Engine identities from the fresh configured discovery scope."}],
                "details": captured}}}
    with store.connect() as db:
        db.execute("INSERT INTO runs(id,created,data) VALUES(?,?,?)", (run_id, created, json.dumps(data)))
    return data
