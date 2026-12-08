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
  }
  append(...children) { this.children.push(...children); }
  get firstChild() { return this.children[0]; }
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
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
    host: "shared", instanceName: "MSSQLSERVER"
  }));
  const snapshot = {instances: [...instances, {id: "unresolved", name: "unresolved"}],
    machines: instances.map(item => ({id: item.machineResourceId, name: "shared"})),
    services: [], paginationComplete: true, collectedAt: "2000-01-01T00:00:00Z"};
  const calls = [];
  const context = vm.createContext({
    controller: {executionEnabled: false, targetBuild: "16.0.4325.4"},
    currentRun: undefined,
    discovery: {instances: []},
    discoveryScopes: new Map(),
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
      return route === "/api/discovery" ? snapshot : {id: "planning-record", kind: "assessment-planning-v1"};
    }
  });
  vm.runInContext(sourceBetween(source, "function scopedInventory(", "function renderDiscovery("), context);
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
  await get("new-run-form").listeners.submit({preventDefault() {}});
  const submitted = JSON.parse(JSON.stringify(calls.at(-1)));
  assert.equal(submitted.route, "/api/runs");
  assert.deepEqual(submitted.body.resourceIds, instances.map(item => item.id));
  assert.equal(submitted.body.targetBuild, "16.0.4325.4");
  assert.equal(get("new-run-dialog").open, false);
  assert.match(get("run-feedback").textContent, /cannot run native stages/);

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
  console.log("Read-only assignment, full-ID scope and metadata-only rename DOM tests passed.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
