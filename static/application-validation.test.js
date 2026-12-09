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
require("./application-validation.js");
const text = item => [item.textContent, ...item.children.map(text)].join(" ");
const elements = item => [item, ...item.children.flatMap(elements)];
function render(run, options) {
  const root = new Element("div");
  window.FactoryApplicationValidation.render(root, run, options);
  return root;
}
const run = {id: "application-example", applicationTestDesign: {
  notice: "Draft proposals are not executed tests.", files: [{path: "app.py", lineCount: 20, sha256: "source-file"}],
  sourceDigest: "source-a", endpoint: "http://127.0.0.1:8090", writeAllowed: true, catalog: {"list-contract": "Bounded list."},
  latestProposal: {id: "proposal-a", sourceDigest: "source-a", proposalDigest: "proposal-hash", createdAt: "synthetic-time",
    advisory: {agent: "agent-a", agentVersion: "1", result: {summary: "<img onerror=alert(1)>", findings: [],
      unknowns: ["No write tests."], tests: [{caseId: "list-contract", rationale: "<script>not executable</script>",
        evidenceIds: ["app-L1-L20"]}]}}},
  latestApproval: {id: "approval-a", decision: "approve", caseIds: ["list-contract"]},
  latestResult: {id: "result-a", approvalId: "approval-a", status: "passed", finishedAt: "synthetic-time",
    cases: [{caseId: "list-contract", status: "passed", reason: "Fixed contract passed."}]},
  proposalHistory: [{id: "proposal-a", created: "synthetic-time", sourceDigest: "source-a"}]
}};
const button = (root, prefix) => elements(root).find(item => item.tag === "button" && text(item).startsWith(prefix));
assert.match(text(render({id: "old-record"})), /records unavailable/);
let root = render(run);
assert.match(text(root), /app-L1-L20/);
assert.match(text(root), /No write tests/);
assert.match(text(root), /Recorded application execution: passed/);
assert(elements(root).every(item => !["script", "img"].includes(item.tag)));
assert(elements(root).some(item => item.href === "/api/runs/application-example/application-tests/journal/download"));
root = render({...run, applicationTestDesign: {...run.applicationTestDesign, approvalStale: true}});
assert.match(text(root), /STALE \/ revoked/);
assert.match(text(root), /Historical application execution: passed/);
root = render({...run, applicationTestDesign: {...run.applicationTestDesign, writeAllowed: false,
  unavailableReason: "Archived record."}});
assert.equal(elements(root).filter(item => item.tag === "button").length, 0);

async function main() {
  const calls = [];
  root = render(run, {api: async (path, body) => calls.push({path, body}), onSaved: async () => {}});
  const [consent, selected] = elements(root).filter(item => item.type === "checkbox");
  const propose = button(root, "Draft");
  const approve = button(root, "Approve");
  assert.equal(propose.disabled, true);
  propose.events.click();
  assert.equal(calls.length, 0);
  assert.equal(approve.disabled, true);
  selected.checked = true; selected.events.change();
  assert.equal(approve.disabled, false);
  approve.events.click();
  await new Promise(setImmediate);
  assert.deepEqual(calls[0], {path: "/api/runs/application-example/application-tests/approvals", body: {
    proposalId: "proposal-a", proposalDigest: "proposal-hash", sourceDigest: "source-a",
    endpoint: "http://127.0.0.1:8090", decision: "approve", expectedApprovalId: "approval-a", caseIds: ["list-contract"]
  }});
  assert.equal(propose.disabled, true, "Completing approval must not bypass source consent.");
  consent.checked = true; consent.events.change(); propose.events.click();
  await new Promise(setImmediate);
  assert.deepEqual(calls[1].body, {sourceDigest: "source-a", consent: true});
  button(root, "Revoke").events.click();
  await new Promise(setImmediate);
  assert.equal(calls[2].body.decision, "revoke");
  assert.deepEqual(calls[2].body.caseIds, []);
  root = render({...run, id: "stale-source", applicationTestDesign: {...run.applicationTestDesign, sourceDigest: "source-b"}},
    {api: async () => { throw new Error("Must not approve"); }});
  const staleSelection = elements(root).filter(item => item.type === "checkbox")[1];
  staleSelection.checked = true; staleSelection.events.change();
  assert.equal(button(root, "Approve").disabled, true);
  root = render({...run, id: "submission-failure"}, {api: async () => { throw new Error("Approval changed"); }});
  button(root, "Revoke").events.click();
  await new Promise(setImmediate);
  assert.match(text(root), /Submission not confirmed; reload records before retrying: Approval changed/);
  console.log("Application validation consent, exact approval, safe rendering and stale-result tests passed.");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
