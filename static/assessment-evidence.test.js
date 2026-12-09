"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag, text = "") {
    this.tag = tag;
    this.textContent = text;
    this.children = [];
    this.dataset = {};
    this.listeners = {};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  setAttribute() {}
}
const descendants = node => [node, ...node.children.flatMap(descendants)];
const text = node => descendants(node).map(child => child.textContent).join(" ");
const flush = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  const source = fs.readFileSync(path.join(__dirname, "preview.js"), "utf8");
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element("div"));
    return elements.get(id);
  };
  const calls = [];
  const context = vm.createContext({
    currentRun: undefined, selectedStage: "assess", controller: {}, lifecycleBusy: false,
    stages: {assess: {}}, assessmentIntake: new Map(), bpaEvidence: new Map(), collectedViews: new Map(),
    document: {getElementById: get, querySelectorAll: () => []},
    window: {FactoryComponentEvidence: {render() {}}},
    element: (tag, content) => new Element(tag, content),
    isAssessmentCase: run => run?.kind === "read-only-assessment-case",
    captureCollectedView() {}, busy: () => false, emptyDraft: () => false,
    setBadge() {}, renderRecovery() {}, appendChecks() {}, renderExpert() {},
    stageViewKey: () => `${context.currentRun?.id}:${context.selectedStage}`,
    appendAssessmentReport() {},
    api: (route, body) => new Promise((resolve, reject) => calls.push({route, body, resolve, reject}))
  });
  function load(start, end) {
    const first = source.indexOf(start);
    const last = source.indexOf(end, first);
    assert.ok(first >= 0 && last > first);
    vm.runInContext(source.slice(first, last), context);
  }
  load("function loadSavedAssessmentEvidence(", "async function uploadAssessment(");
  load("function appendAssessmentIntake(", "async function loadBpaEvidence(");
  load("async function loadBpaEvidence(", "function appendBpaEvidence(");
  load("function appendBpaEvidence(", "function appendAssessmentCase(");
  load("function renderRun(", "function expertKey(");
  const evidence = () => get("stage-evidence");

  context.renderRun();
  assert.equal(calls.length, 0, "No selected run must not fetch evidence");
  context.currentRun = {id: "first", stages: {}};
  context.selectedStage = "signoff";
  context.renderRun();
  assert.equal(calls.length, 0, "Other stages must not fetch Assess evidence");
  context.selectedStage = "assess";
  context.renderRun();
  context.renderRun();
  assert.deepEqual(calls.map(call => call.route), [
    "/api/runs/first/upgrade-assessment", "/api/runs/first/bpa"
  ]);
  assert.ok(calls.every(call => call.body === undefined), "Automatic loads must be reads, not Azure retrievals");
  assert.match(text(evidence()), /Loading saved uploads/);
  assert.match(text(evidence()), /Loading saved evidence/);
  assert.equal(descendants(evidence()).find(node => node.id === "bpa-evidence").open, true);

  calls[0].resolve({uploads: [{id: "upload", filename: "saved-ssms.json"}], knownScope: {}});
  calls[1].resolve({reports: [{id: "report", resourceId: "saved-engine", status: "no-report", findings: []}]});
  await flush();
  assert.match(text(evidence()), /saved-ssms.json/);
  assert.match(text(evidence()), /saved-engine/);
  assert.doesNotMatch(text(evidence()), /Load saved BPA evidence|Load uploads \/ open JSON intake/);
  context.renderRun();
  assert.equal(calls.length, 2, "Successful reads must not refetch on render");

  context.currentRun = {id: "second", stages: {}};
  context.renderRun();
  assert.equal(calls.length, 4, "Switching runs must load that run's evidence");
  context.currentRun = {id: "first", stages: {}};
  context.renderRun();
  calls[2].resolve({uploads: [{filename: "other-run.json"}], knownScope: {}});
  calls[3].resolve({reports: []});
  await flush();
  assert.match(text(evidence()), /saved-ssms.json/);
  assert.doesNotMatch(text(evidence()), /other-run.json/);

  context.currentRun = {id: "failed", stages: {}};
  context.renderRun();
  calls[4].reject(new Error("Uploads unavailable"));
  calls[5].reject(new Error("BPA unavailable"));
  await flush();
  assert.match(text(evidence()), /Uploads unavailable/);
  assert.match(text(evidence()), /BPA unavailable/);
  context.renderRun();
  assert.equal(calls.length, 6, "Failed reads must not enter an automatic retry loop");
  const retries = descendants(evidence()).filter(node => node.tag === "button");
  assert.deepEqual(retries.map(node => node.textContent), [
    "Retry loading saved uploads", "Retry loading saved BPA evidence"
  ]);
  retries.forEach(button => button.listeners.click());
  assert.equal(calls.length, 8);
  calls[6].resolve({uploads: [], knownScope: {}});
  calls[7].resolve({reports: []});
  await flush();
  assert.match(text(evidence()), /No JSON has been uploaded/);
  assert.match(text(evidence()), /No saved assessment report is available/);

  context.currentRun = {id: "synthetic", kind: "read-only-assessment-case", stages: {}};
  context.renderRun();
  assert.equal(calls.length, 9);
  assert.equal(calls[8].route, "/api/runs/synthetic/upgrade-assessment");
  assert.match(text(evidence()), /Retrieval is disabled/);
  calls[8].resolve({uploads: [], knownScope: {}});
  await flush();
  assert.equal(calls.length, 9, "Synthetic cases must not fetch BPA");
  console.log("Assessment evidence automatic loading tests passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
