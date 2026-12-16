const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag = "div", text = "") {
    this.tag = tag; this._text = text; this.children = []; this.listeners = {}; this.dataset = {}; this.value = "";
  }
  get textContent() { return this._text + this.children.map(node => node.textContent).join(" "); }
  set textContent(value) { this._text = value; this.children = []; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(event, callback) { this.listeners[event] = callback; }
  setAttribute(name, value) { this[name] = value; }
}
const all = node => [node, ...node.children.flatMap(all)];
const source = fs.readFileSync(path.join(__dirname, "preview.js"), "utf8");
const between = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start)));

(async () => {
  const calls = [];
  const saved = [];
  const window = {confirm: () => true};
  const context = vm.createContext({window, document: {createElement: tag => new Element(tag)}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, "run-operations.js"), "utf8"), context);
  const operations = window.FactoryRunOperations;
  const root = new Element();
  const run = {id: "a".repeat(32), kind: "instance-upgrade-v1", targetBuild: "16.0.1000.6",
    stages: {prepare: {status: "passed"}}, jobs: [], executionAudit: {
      events: [{stage: "upgrade", operation: "upgrade", phase: "cleanup-pending", command: "<img onerror=unsafe>",
        recorded_at: "2020-01-01T00:00:00Z"}], totalEvents: 1, continuationAllowed: false}};
  const options = {executionEnabled: true, api: async (route, body) => calls.push({route, body}),
    onSaved: async id => saved.push(id)};
  const supplemental = new Element();
  const optionalRun = {id: run.id, dbatoolsAssessment: {captureAllowed: true, status: "not_collected", observations: []}};
  operations.renderDbatools(supplemental, optionalRun, options);
  assert.equal(calls.length, 0, "Opening optional Assess must never dispatch");
  assert.match(supplemental.textContent, /Optional read-only dbatools/);
  const optionalButton = all(supplemental).find(node => node.tag === "button");
  await optionalButton.listeners.click();
  assert.equal(calls[0].route, `/api/runs/${run.id}/dbatools-assessment`);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0].body)), {approved: true});
  assert.equal(optionalButton.disabled, true);
  calls.length = 0; saved.length = 0;
  optionalRun.dbatoolsAssessment = {captureAllowed: false, status: "uncertain", unavailableReason: "Retained lease",
    observations: [{status: "identity_failed", evidence: {serverName: "<img onerror=unsafe>"}}]};
  operations.renderDbatools(supplemental, optionalRun, options);
  assert.equal(all(supplemental).find(node => node.tag === "button").disabled, true);
  assert.match(supplemental.textContent, /Retained lease/);
  assert.match(supplemental.textContent, /<img onerror=unsafe>/);
  assert.equal(all(supplemental).some(node => node.tag === "img"), false);
  operations.render(root, run, options);
  assert.equal(calls.length, 0, "Opening saved history must not submit any request");
  assert.match(root.textContent, /Waiting for Arc command cleanup/);
  assert.ok(root.textContent.includes("<img onerror=unsafe>"));
  assert.equal(all(root).some(node => node.tag === "img"), false);
  assert.equal(all(root).filter(node => node.tag === "form").length, 1, "Only the metadata closeout form is available");
  let form = all(root).find(node => node.tag === "form");
  const values = {actor: "Operator", changeReference: "CHANGE-1", reason: "Rehearsal complete",
    restorationMethod: "Original disk restored", restorationEvidence: "private/source.json",
    restorationSha256: "a".repeat(64), assetsEvidence: "private/retired.json", assetsSha256: "b".repeat(64)};
  for (const [key, value] of Object.entries(values)) {
    const input = all(form).find(node => node.id === "operations-closeout-" + key);
    input.value = value;
    input.listeners.input();
  }
  operations.render(root, run, options);
  form = all(root).find(node => node.tag === "form");
  assert.equal(all(form).find(node => node.id === "operations-closeout-actor").value, "Operator");
  await form.listeners.submit({preventDefault() {}});
  assert.equal(calls.length, 1);
  assert.equal(calls[0].route, `/api/runs/${run.id}/closeout`);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0].body)), {approved: true, ...values});
  assert.deepEqual(saved, [run.id]);
  run.closeout = {...values, recordedAt: "2020-01-01T01:00:00Z", verification: "Operator-declared, not independently verified"};
  operations.render(root, run, options);
  assert.equal(all(root).some(node => node.tag === "form"), false);
  assert.match(root.textContent, /historical outcomes, not the current source state/);
  delete run.closeout;
  run.jobs = [{status: "uncertain", id: "original"}];
  run.stages.upgrade = {status: "uncertain"};
  run.executionAudit.continuationAllowed = true;
  operations.render(root, run, options);
  assert.equal(all(root).filter(node => node.tag === "form").length, 1, "Uncertain work cannot be closed out");
  form = all(root).find(node => node.tag === "form");
  assert.match(form.textContent, /no Setup, CU, reboot or service-start replay/);
  window.confirm = () => false;
  await form.listeners.submit({preventDefault() {}});
  assert.equal(calls.length, 1, "Canceled confirmation must submit nothing");
  operations.renderStageSummary(root, {...run, componentCoverage: {validationAccepted: true},
    stages: {validate: {checks: [{id: "live-target-build", status: "pass"}],
      details: {applicationTests: {status: "not-approved"}}}}}, "validate");
  assert.match(root.textContent, /1 \/ 1 passed/);
  assert.match(root.textContent, /Not assessed/);
  assert.match(root.textContent, /Not evaluated/);
  assert.match(root.textContent, /Restore test not established/);

  const checksContext = vm.createContext({document: {}, selectedStage: "validate",
    currentRun: {componentValidationResolved: true}, element: (tag, text, cls) => {
      const node = new Element(tag, text); node.className = cls; return node;
    }});
  vm.runInContext(between("function stateTone(", "function isPresentedEvidence("), checksContext);
  vm.runInContext(between("function appendChecks(", "function planOptionKey("), checksContext);
  const checks = [{id: "component-test-acceptance", status: "fail", observed: "Missing at validation time", expected: "Owner acceptance"}];
  const before = JSON.stringify(checks);
  const target = new Element();
  checksContext.appendChecks(target, checks, "check-");
  assert.match(target.textContent, /Resolved by acceptance/);
  assert.equal(JSON.stringify(checks), before, "Derived display must not rewrite the native audit");
  checksContext.currentRun.componentValidationResolved = false;
  target.replaceChildren();
  checksContext.appendChecks(target, checks, "check-");
  assert.doesNotMatch(target.textContent, /Resolved by acceptance/);
  assert.equal(target.children[0].children[2].dataset.state, "failed");

  const confirmations = [];
  const actionContext = vm.createContext({currentRun: {id: run.id, source: "server", targetBuild: "16.0.1000.6"},
    controller: {upgradeTargets: [{targetBuild: "16.0.1000.6", requiresPatch: false},
      {targetBuild: "16.0.4325.4", requiresPatch: true}]},
    isAssessmentCase: () => false, sqlBuildLabel: value => value, window: {confirm: text => { confirmations.push(text); return false; }}});
  vm.runInContext(between("async function act(", "async function openNewRun("), actionContext);
  await actionContext.act("upgrade");
  assert.match(confirmations[0], /without CU servicing/);
  actionContext.currentRun.targetBuild = "16.0.4325.4";
  await actionContext.act("upgrade");
  assert.match(confirmations[1], /followed by the selected CU/);
  console.log("PASS: actual execution phases, read-only rendering, attributed closeout, acceptance resolution and target-aware confirmation");
})().catch(error => { console.error(error); process.exitCode = 1; });
