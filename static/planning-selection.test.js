const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag = "div", text = "") {
    this.tag = tag;
    this.textContent = text;
    this.children = [];
    this.listeners = {};
    this.value = "";
  }
  append(...children) { this.children.push(...children); }
  get firstChild() { return this.children[0]; }
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  setAttribute(name, value) { this[name] = value; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  querySelectorAll() {
    const visit = node => [node, ...(node.children || []).flatMap(visit)];
    return visit(this).filter(node => node.tag === "input" && node.checked);
  }
}

function sourceBetween(source, start, end) {
  const first = source.indexOf(start);
  const last = source.indexOf(end, first);
  assert.ok(first >= 0 && last > first, "Expected actual preview.js source boundaries");
  return source.slice(first, last);
}

(async () => {
  const source = fs.readFileSync(path.join(__dirname, "preview.js"), "utf8");
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const instances = [1, 2].map(index => ({
    id: `/subscriptions/${index}/resourceGroups/estate/providers/Microsoft.AzureArcData/sqlServerInstances/shared`,
    machineResourceId: `/subscriptions/${index}/resourceGroups/estate/providers/Microsoft.HybridCompute/machines/shared`,
    host: "shared", instanceName: "MSSQLSERVER", version: index === 1 ? "SQL Server 2019" : "SQL Server 2022",
    locationData: {name: index === 1 ? "DC-1" : "DC-2", city: "Madrid"}
  }));
  const snapshot = {instances: [...instances, {id: "unresolved", name: "unresolved"}],
    machines: instances.map(item => ({id: item.machineResourceId, name: "shared"})),
    services: [], paginationComplete: true, collectedAt: "2000-01-01T00:00:00Z"};
  const calls = [];
  const context = vm.createContext({
    controller: {executionEnabled: false, targetBuild: "16.0.4325.4", upgradeTargets: [
      {label: "SQL Server 2022 RTM", targetBuild: "16.0.1000.6", requiresPatch: false, warning: "Isolated tests only"},
      {label: "SQL Server 2022 CU28", targetBuild: "16.0.4325.4", requiresPatch: true}
    ]},
    currentRun: undefined,
    discovery: {instances: []},
    discoveryScopes: new Map(),
    inventoryViews: new Map(),
    document: {
      getElementById: get,
      querySelectorAll: () => get("new-run-targets").querySelectorAll()
    },
    element: (tag, text) => new Element(tag, text),
    busy: () => false,
    selectStage: () => {},
    loadRuns: async () => {},
    discoveryScope: () => "run",
    api: async (route, body) => {
      calls.push({route, body});
      return route === "/api/discovery" ? snapshot : {id: "native-record", kind: "target-instance-upgrade-v1"};
    }
  });
  vm.runInContext(sourceBetween(source, "function physicalLocation(", "async function refreshDiscovery("), context);
  vm.runInContext(sourceBetween(source, "function scopedInventory(", "function renderDiscovery("), context);
  vm.runInContext(sourceBetween(source, "function populateUpgradeTargets(", "function updateWaveSelections("), context);
  vm.runInContext(sourceBetween(source, "async function openNewRun(", 'document.getElementById("new-run").addEventListener'), context);
  vm.runInContext(sourceBetween(source, 'document.getElementById("new-run-form").addEventListener("submit"',
    'document.getElementById("run-select").addEventListener'), context);

  await context.openNewRun();
  assert.equal(calls[0].route, "/api/discovery", "Must refresh, not use a stale cached snapshot");
  assert.equal(get("create-run").disabled, true, "Require an explicit selection");
  const checkboxes = get("new-run-targets").children.filter(node => node.tag === "label")
    .map(label => label.children[0]);
  assert.equal(checkboxes.length, 3);
  assert.equal(checkboxes[0].disabled, false, "Read-only assignment must not require execution or a configured pilot");
  assert.equal(checkboxes[1].disabled, false);
  assert.equal(checkboxes[2].disabled, true, "An unresolved machine cannot be assigned");
  for (const input of checkboxes.slice(0, 2)) {
    input.checked = true;
    input.listeners.change();
  }
  assert.equal(get("create-run").disabled, false);
  assert.equal(get("new-run-target-build").children.length, 2);
  get("new-run-target-build").value = "16.0.1000.6";
  await get("new-run-form").listeners.submit({preventDefault() {}});
  const submitted = JSON.parse(JSON.stringify(calls.at(-1)));
  assert.equal(submitted.route, "/api/runs");
  assert.deepEqual(submitted.body.resourceIds, instances.map(item => item.id));
  assert.equal(submitted.body.targetBuild, "16.0.1000.6", "Submit the chosen target, not the controller default");
  assert.equal(get("new-run-dialog").open, false);
  assert.match(get("run-feedback").textContent, /Upgrade run created/);
  context.api = async (route, body) => {
    calls.push({route, body});
    return route === "/api/discovery" ? snapshot : {kind: "instance-upgrade-batch-v1",
      runs: [{id: "native-one", kind: "target-instance-upgrade-v1"},
        {id: "native-two", kind: "target-instance-upgrade-v1"}]};
  };
  await context.openNewRun(instances.map(item => item.id));
  await get("new-run-form").listeners.submit({preventDefault() {}});
  assert.equal(context.currentRun.id, "native-one");
  assert.match(get("run-feedback").textContent, /2 independent upgrade runs created/);

  await context.openNewRun([instances[1].id.toUpperCase()]);
  let choices = get("new-run-targets").children.filter(node => node.tag === "label")
    .map(label => label.children[0]);
  assert.equal(choices[0].checked, false);
  assert.equal(choices[1].checked, true, "Inventory selections must survive fresh discovery");
  assert.equal(get("create-run").disabled, false);
  await context.openNewRun(["/no-longer-present"]);
  assert.equal(get("create-run").disabled, true, "Never silently drop a stale selection");
  assert.match(get("new-run-status").textContent, /no longer available/);

  context.currentRun = undefined;
  const tableRoot = new Element();
  context.appendInventoryTable(tableRoot, snapshot.instances, "engine", value => value || "Not reported");
  const visit = node => [node, ...(node.children || []).flatMap(visit)];
  const nodes = visit(tableRoot);
  const find = id => nodes.find(node => node.id === id);
  const table = nodes.find(node => node.tag === "table");
  const rows = table.children[2].children;
  const selectVisible = table.children[1].children[0].children[0].children[0];
  const createSelected = nodes.find(node => node.tag === "button" && node.textContent.startsWith("New upgrade run"));
  const clearSelected = nodes.find(node => node.tag === "button" && node.textContent === "Clear selection");
  const selectionStatus = nodes.find(node => node.tag === "p" && node.textContent.includes("instances selected"));
  const version = find("inventory-version-engine");
  const location = find("inventory-location-engine");
  const search = find("inventory-search-engine");
  assert.equal(rows[2].children[0].children[0].disabled, true);
  assert.equal(createSelected.disabled, true);
  version.value = "SQL Server 2019";
  version.listeners.change();
  location.value = "DC-2, Madrid";
  location.listeners.change();
  assert.ok(rows.every(row => row.hidden), "Version and location filters must intersect");
  assert.equal(selectVisible.disabled, true);
  location.value = "DC-1, Madrid";
  location.listeners.change();
  assert.equal(rows[0].hidden, false);
  assert.equal(rows[1].hidden, true);
  selectVisible.checked = true;
  selectVisible.listeners.change();
  assert.equal(rows[0].children[0].children[0].checked, true);
  assert.equal(rows[1].children[0].children[0].checked, false);
  assert.equal(createSelected.disabled, false);
  version.value = "";
  version.listeners.change();
  location.value = "";
  location.listeners.change();
  search.value = "2022";
  search.listeners.input();
  assert.equal(rows[0].hidden, true);
  assert.equal(rows[1].hidden, false);
  assert.match(selectionStatus.textContent, /1 instances selected \(1 hidden by filters\)/);
  await createSelected.listeners.click();
  choices = get("new-run-targets").children.filter(node => node.tag === "label")
    .map(label => label.children[0]);
  assert.equal(choices[0].checked, true, "The inventory action opens review with exact selected resource IDs");
  assert.equal(choices[1].checked, false);
  clearSelected.listeners.click();
  assert.equal(createSelected.disabled, true);
  search.value = "";
  search.listeners.input();
  rows[0].children[0].children[0].checked = true;
  rows[0].children[0].children[0].listeners.change();
  assert.equal(selectVisible.indeterminate, true);
  const rerendered = new Element();
  context.appendInventoryTable(rerendered, snapshot.instances, "engine", value => value);
  assert.equal(visit(rerendered).find(node => node.tag === "p" && node.textContent.includes("instances selected"))
    .textContent.startsWith("1 instances selected"), true, "Rerenders preserve selection");
  const refreshed = new Element();
  context.appendInventoryTable(refreshed, [snapshot.instances[1]], "engine", value => value);
  assert.equal(visit(refreshed).find(node => node.tag === "p" && node.textContent.includes("instances selected"))
    .textContent.startsWith("0 instances selected"), true, "Removed instances must not remain selected");

  const many = Array.from({length: 401}, (_, index) => ({...instances[0], id: instances[0].id + index}));
  const large = new Element();
  context.appendInventoryTable(large, many, "engine", value => value);
  const largeNodes = visit(large);
  const allLarge = largeNodes.find(node => node["aria-label"] === "Select all shown eligible instances");
  allLarge.checked = true;
  allLarge.listeners.change();
  assert.equal(largeNodes.find(node => node.tag === "button" && node.textContent.startsWith("New upgrade run")).disabled,
    true, "More than 400 selected instances cannot be submitted");
  const named = new Element();
  context.appendInventoryTable(named, [{...instances[0], instanceName: "NAMED"}], "engine", value => value);
  assert.equal(visit(named).find(node => node.tag === "input" && node["aria-label"]?.startsWith("Select shared")).disabled,
    true, "Named instances must not silently execute against the default instance");

  context.recoveryReadinessViews = new Map();
  context.selectedStage = "prepare";
  context.currentRun = {id: "native-one", kind: "target-instance-upgrade-v1", stages: {},
    componentCoverage: {upgradeAllowed: true}};
  vm.runInContext(sourceBetween(source, "function appendRecoveryReadiness(", "function appendConnectivityControls("), context);
  const beforePrepare = new Element();
  context.appendRecoveryReadiness(beforePrepare);
  assert.equal(visit(beforePrepare).some(node => node.tag === "form"), false);
  context.currentRun.stages.prepare = {status: "passed"};
  const readiness = new Element();
  context.appendRecoveryReadiness(readiness);
  const readinessNodes = visit(readiness);
  const readinessForm = readinessNodes.find(node => node.tag === "form");
  const countBeforeReadiness = calls.length;
  await readinessForm.listeners.submit({preventDefault() {}});
  assert.equal(calls.length, countBeforeReadiness, "Never invent approval or evidence references");
  for (const input of readinessNodes.filter(node => node.tag === "textarea")) {
    input.value = `reference for ${input.id}`;
    input.listeners.input();
  }
  const approved = readinessNodes.find(node => node.tag === "input");
  approved.checked = true;
  approved.listeners.change();
  context.api = async (route, body) => {
    calls.push({route, body});
    throw new Error("Recovery reference could not be recorded.");
  };
  await readinessForm.listeners.submit({preventDefault() {}});
  const failedReadiness = new Element();
  context.appendRecoveryReadiness(failedReadiness);
  const failedNodes = visit(failedReadiness);
  assert.ok(failedNodes.some(node => node.textContent === "Recovery reference could not be recorded."));
  assert.equal(failedNodes.find(node => node.tag === "textarea").value, "reference for recovery-backupEvidence",
    "Failure must preserve evidence drafts");
  context.api = async (route, body) => {
    calls.push({route, body});
    const {componentCoverage, ...record} = context.currentRun;
    return {...record, recoveryReadiness: {...body, baselineSha256: "a".repeat(64)}};
  };
  await failedNodes.find(node => node.tag === "form").listeners.submit({preventDefault() {}});
  assert.equal(calls.at(-1).route, "/api/runs/native-one/recovery-readiness");
  assert.equal(calls.at(-1).body.approved, true);
  assert.equal(context.currentRun.componentCoverage.upgradeAllowed, true,
    "Recording recovery readiness must retain computed eligibility from the run DTO");
  assert.deepEqual(Object.keys(calls.at(-1).body).sort(),
    ["approved", "backupEvidence", "keyRecoveryEvidence", "recoveryPlan", "restoreTestEvidence"]);
  const recordedReadiness = new Element();
  context.appendRecoveryReadiness(recordedReadiness);
  assert.equal(visit(recordedReadiness).some(node => node.tag === "form"), false,
    "Recorded recovery attestations are immutable, not silently resubmitted");
  context.currentRun.infrastructureProtection = {evidenceReference: "<img onerror=alert(1)>",
    capturedAt: "2026-01-01T00:00:00Z", limitations: "OS disk only; not SQL restore proof"};
  const protection = new Element();
  context.appendRecoveryReadiness(protection);
  assert.ok(visit(protection).some(node => node.tag === "dd" && node.textContent === "<img onerror=alert(1)>"),
    "Operator-provided references must render as text, not markup or executable callbacks");
  assert.ok(visit(protection).some(node => node.textContent.includes("supplementary only")));

  context.currentRun = {targets: [{server: "shared", resourceId: instances[0].id,
    serverResourceId: instances[0].machineResourceId}]};
  const scoped = context.scopedInventory(snapshot);
  assert.equal(scoped.instances.length, 1, "Equal names across subscriptions must not widen assignment");
  assert.equal(scoped.instances[0].id, instances[0].id);
  assert.equal(scoped.machines.length, 1);

  const record = {id: "planning-record", kind: "assessment-planning-v1", targets: context.currentRun.targets,
    created: "2000-01-01T00:00:00Z", stages: {discover: {status: "observed"}}};
  const synthetic = {id: "synthetic-blocked-assessment", kind: "read-only-assessment-case",
    created: record.created, stages: {assess: {status: "blocked"}}};
  const immutable = JSON.stringify(record);
  let promptAnswer = "<tag> Synthetic name";
  context.currentRun = {...record};
  context.lifecycleBusy = false;
  context.renderRun = () => {};
  context.window = {prompt: () => promptAnswer};
  context.isAssessmentCase = run => run.kind === "read-only-assessment-case";
  context.api = async (route, body) => {
    calls.push({route, body});
    if (route === "/api/runs") return [{...record, displayName: promptAnswer || undefined}, synthetic];
    assert.equal(route, "/api/runs/planning-record/rename");
    return {...record, displayName: body.displayName || undefined, displayNameUpdatedAt: record.created};
  };
  vm.runInContext(sourceBetween(source, "async function loadRuns(", "async function updateRunLifecycle("), context);
  await context.renameCurrentRun();
  assert.equal(context.currentRun.displayName, promptAnswer);
  assert.equal(JSON.stringify(record), immutable, "Renaming must not rewrite planning assignments");
  assert.match(get("run-select").children[1].textContent, /<tag> Synthetic name.*non-executable/);
  assert.match(get("run-select").children[2].textContent, /SYNTHETIC blocked example/);
  assert.equal(context.lifecycleBusy, false);
  promptAnswer = "";
  await context.renameCurrentRun();
  assert.equal(context.currentRun.displayName, undefined);
  assert.match(get("run-select").children[1].textContent, /Assessment\/planning record \/ non-executable/);
  const beforeCancel = calls.length;
  promptAnswer = null;
  await context.renameCurrentRun();
  assert.equal(calls.length, beforeCancel, "Cancelled rename must not mutate a record");
  console.log("Inventory filters, batch creation, full-ID scope and metadata-only rename DOM tests passed.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
