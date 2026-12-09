"use strict";
const assert = require("node:assert/strict");
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ""; this.attributes = {}; this.events = {}; }
  appendChild(child) { this.children.push(child); return child; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
}
global.document = {createElement: tag => new Element(tag)};
global.window = {};
require("./regression.js");
const text = item => [item.textContent, ...item.children.map(text)].join(" ");
const elements = item => [item, ...item.children.flatMap(elements)];
function render(run, options) {
  const root = new Element("div");
  window.FactoryRegression.render(root, run, options);
  return root;
}
const profile = {
  name: "<img onerror=alert(1)>", databases: ["Example"], minimumExecutions: 30,
  maxIncreaseMs: 20, maxIncreasePercent: 25, workloadComparable: false
};
const policy = {id: "policy-a", version: 1, createdAt: "2026-12-09", profile};
const run = {id: "synthetic-run", databaseRegression: {
  notice: "Advisory database regression, not application acceptance.", policyAllowed: true, evaluationAllowed: true,
  currentPolicy: policy, policies: [policy], evaluations: [], evidenceDigest: "a".repeat(64), stale: false,
  latestEvaluation: {
    id: "evaluation-a", status: "inconclusive", policy, createdAt: "2026-12-09", evidenceDigest: "a".repeat(64),
    windows: {before: {windowStartUtc: "2026-12-08T08:00:00Z", windowEndUtc: "2026-12-08T10:00:00Z"}},
    counts: {passed: 1, regressed: 0, inconclusive: 1}, databases: [{
      databaseName: "<script>alert(2)</script>", status: "inconclusive", omittedBeforeQueries: 99,
      queries: [{queryId: 2, status: "inconclusive", reason: "Required query is missing."}]
    }]
  }
}};
assert.match(text(render({id: "old-run"})), /Regression records unavailable/);
let root = render(run);
assert.match(text(root), /not application acceptance/);
assert.match(text(root), /Required query is missing/);
assert.match(text(root), /before 99/);
assert.match(text(root), /2026-12-08T08:00:00Z/);
assert(elements(root).every(element => !["script", "img"].includes(element.tag)));
const report = elements(root).find(element => element.tag === "a");
assert.equal(report.href, "/api/runs/synthetic-run/regression/evaluations/evaluation-a/download");
root = render({...run, databaseRegression: {...run.databaseRegression, stale: true}});
assert.match(text(root), /STALE for current evidence or policy/);
assert.match(text(root), /Do not use this historical result/);
root = render({id: "empty", databaseRegression: {
  notice: "Advisory", currentPolicy: null, policies: [], evaluations: [], policyAllowed: false,
  evaluationAllowed: false, unavailableReason: "Archived record."
}});
assert.match(text(root), /Not evaluated/);
assert.match(text(root), /Archived record/);
assert(!elements(root).some(element => element.tag === "form"));

async function main() {
  const calls = [];
  let refreshed;
  const options = {
    api: async (path, body) => { calls.push({path, body}); },
    onSaved: async () => { refreshed = render(run, options); }
  };
  root = render(run, options);
  const form = elements(root).find(element => element.tag === "form");
  const field = label => elements(form).find(element => element.attributes["aria-label"] === label);
  field("Policy name").value = "Reviewed profile";
  field("Exact database names, one per line").value = "Example\nOther";
  const checkbox = elements(form).find(element => element.type === "checkbox");
  checkbox.checked = true;
  form.events.submit({preventDefault() {}});
  await new Promise(setImmediate);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/api/runs/synthetic-run/regression/policies");
  assert.deepEqual(calls[0].body, {expectedVersion: 1, evidenceDigest: "a".repeat(64), profile: {
    ...profile, name: "Reviewed profile", databases: ["Example", "Other"], workloadComparable: true
  }});
  let evaluate = elements(refreshed).find(element => element.tag === "button" && text(element).startsWith("Evaluate"));
  assert.equal(evaluate.disabled, false);
  const changedEvidence = render({...run, databaseRegression: {...run.databaseRegression, evidenceDigest: "b".repeat(64)}}, options);
  const resetConfirmation = elements(changedEvidence).find(element => element.type === "checkbox");
  assert.equal(resetConfirmation.checked, false);
  evaluate.events.click();
  await new Promise(setImmediate);
  assert.equal(calls[1].path, "/api/runs/synthetic-run/regression/evaluations");
  assert.deepEqual(calls[1].body, {policyId: policy.id, evidenceDigest: "a".repeat(64)});
  assert.match(text(refreshed), /Engine checks and Signoff were not changed/);
  root = render({...run, id: "failed-submission"}, {
    api: async () => { throw new Error("Policy changed"); }
  });
  evaluate = elements(root).find(element => element.tag === "button" && text(element).startsWith("Evaluate"));
  evaluate.events.click();
  await new Promise(setImmediate);
  assert.match(text(root), /Submission not confirmed; reload retained records before retrying: Policy changed/);
  assert.equal(evaluate.disabled, false);
  console.log("Regression policy rendering, safe text, stale evidence and submission tests passed.");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
