"""Bounded, paginated Resource Graph reads across an explicit customer scope."""
from configuration import Configuration

RESOURCE_GRAPH = ("https://management.azure.com/providers/Microsoft.ResourceGraph/"
                  "resources?api-version=2022-10-01")
VISIBILITY_NOTICE = (
    "Azure Resource Graph inventory includes only resources visible to the controller identity. "
    "Completed pagination is not proof of complete estate visibility or fresh guest state. "
    "Reported builds and selected resource IDs do not authorize execution."
)


def discovery_scope(config=None):
    config = config or Configuration.load()
    scope = ({"managementGroups": [config.management_group]} if config.management_group else
             {"subscriptions": [config.subscription]})
    return {**scope, "resourceGroupFilter": config.arc_group or None}


def resource_pages(azure, resource_type):
    from factory import GateError
    config = Configuration.load()
    scope = discovery_scope(config)
    scope.pop("resourceGroupFilter")
    query = f"Resources | where type =~ '{resource_type}' "
    if config.arc_group:
        query += f"| where resourceGroup =~ '{config.arc_group}' "
    query += "| project id, name, properties, subscriptionId, resourceGroup, location | order by id asc"
    records, tokens, identities = [], set(), set()
    token, expected_total = None, None
    for _ in range(100):
        options = {"resultFormat": "objectArray", "$top": 1000}
        if token:
            options["$skipToken"] = token
        page = azure.arm("POST", RESOURCE_GRAPH, {**scope, "query": query, "options": options})
        rows = page.get("data")
        if "totalRecords" in page:
            total = page["totalRecords"]
            if type(total) is not int or total < 0 or (expected_total is not None and total != expected_total):
                raise GateError("Resource Graph inventory changed during pagination; retry discovery before assignment.")
            expected_total = total
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                                             or not row["id"] for row in rows):
            raise GateError("Resource Graph returned an invalid page; no complete inventory was recorded.")
        for row in rows:
            key = row["id"].casefold()
            if key in identities:
                raise GateError("Resource Graph repeated a resource across pages; retry discovery before selecting targets.")
            identities.add(key)
        records.extend(rows)
        token = page.get("$skipToken")
        if not token:
            if page.get("resultTruncated") in (True, "true"):
                raise GateError("Inventory was truncated without a continuation token; narrow the discovery scope.")
            if expected_total is not None and len(records) != expected_total:
                raise GateError("Resource Graph record count is incomplete; no complete inventory was recorded.")
            return records
        if not isinstance(token, str) or token in tokens:
            raise GateError("Resource Graph repeated an invalid continuation token; inventory is incomplete.")
        tokens.add(token)
    raise GateError("Discovery exceeded 100 pages; narrow the configured scope. No partial inventory was recorded.")
