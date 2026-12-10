"use strict";
const assert = require("node:assert/strict");
class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.textContent = ""; this.events = {}; this.value = "";
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = [...children]; }
  setAttribute() {}
  addEventListener(event, handler) { this.events[event] = handler; }
}
global.document = {createElement: tag => new Element(tag)};
global.window = {};
require("./monitoring.js");
const nodes = element => [element, ...element.children.flatMap(nodes)];
const text = element => nodes(element).map(item => item.textContent).join(" ");
const find = (root, label) => nodes(root).find(item => item.tag === "button" && item.textContent === label);
async function main() {
  const root = new Element("div");
  const run = {id: "synthetic-run", stages: {}};
  const before = JSON.stringify(run);
  const calls = [];
  let result = {notice: "Missing data is not health.", targets: [{
    resourceId: "/recorded-resource", server: "<img onerror=alert(1)>", instance: "MSSQLSERVER"}],
    records: [], collectionAllowed: true, window: {purpose: "Baseline", startUtc: "recorded-start", endUtc: "recorded-end"}};
  const api = async (path, body) => {
    calls.push({path, body});
    return JSON.parse(JSON.stringify(result));
  };
  window.FactoryMonitoring.render(root, run, "assess", {api});
  assert.equal(calls.length, 0, "rendering never performs an Azure request or an automatic POST");
  await find(root, "Load saved monitoring evidence").events.click();
  assert.deepEqual(calls, [{path: "/api/runs/synthetic-run/monitoring/assess", body: undefined}]);
  assert.match(text(root), /No monitoring evidence retained/);
  assert.match(text(root), /<img onerror=alert\(1\)>/);
  assert.equal(nodes(root).some(item => item.tag === "img"), false);
  nodes(root).find(item => item.tag === "select").value = "/recorded-resource";
  result.records = [{createdAt: "recorded-time", status: "incomplete", configuration: {status: "configured"},
    error: "<script>denied</script>"}];
  await find(root, "Check configuration and retrieve stage monitoring").events.click();
  assert.deepEqual(calls[1].body, {resourceId: "/recorded-resource"});
  assert.equal(calls[2].body, undefined, "refresh only loads the append-only evidence");
  assert.match(text(root), /incomplete \/ configuration configured/);
  assert.match(text(root), /Ingestion verified for recorded window: no/);
  assert.equal(nodes(root).some(item => item.tag === "script"), false);
  assert.equal(JSON.stringify(run), before);
  const denied = new Element("div");
  window.FactoryMonitoring.render(denied, {id: "denied"}, "validate", {
    api: async () => { throw new Error("Access denied"); }
  });
  await find(denied, "Load saved monitoring evidence").events.click();
  assert.match(text(denied), /Access denied/);
  assert.equal(find(denied, "Load saved monitoring evidence").disabled, false);
  const archived = new Element("div");
  window.FactoryMonitoring.render(archived, {id: "archived"}, "discover", {
    api: async () => ({notice: "No mutation", targets: [], records: [], collectionAllowed: false,
                      unavailableReason: "Archived record"})
  });
  await find(archived, "Load saved monitoring evidence").events.click();
  assert.equal(find(archived, "Check configuration and retrieve stage monitoring").disabled, true);
  console.log("PASS: monitoring saved reads, scoped POST, refresh, XSS-safe rendering, errors and unavailable records");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
