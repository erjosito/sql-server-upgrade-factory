"use strict";
const assert = require("node:assert/strict");
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ""; this.attributes = {}; this.events = {}; }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren() { this.children = []; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
}
global.document = { createElement: tag => new Element(tag) };
global.window = {};
require("./telemetry-evidence.js");
const root = new Element("div");
const text = element => [element.textContent, ...element.children.map(text)].join(" ");
const render = (run, stage) => { window.FactoryTelemetryEvidence.render(root, run, stage); return text(root); };
assert.match(render({}, "prepare"), /Not captured/);
assert.match(render({ baseline: { queryStore: [{ actual_state_desc: "READ_WRITE" }] } }, "prepare"), /Not captured/);
assert.doesNotMatch(render({ stages: { validate: { details: { queryStoreEvidence: { status: "captured" } } } } }, "prepare"), /representativeness/);
const run = {
  stages: { assess: { details: { observed: { callerSnapshot: {
    status: "captured", rows: [{ clientAddress: "192.0.2.1", hostName: "<img onerror=alert(1)>", addressKind: "tcp_ip" }]
  } } } } },
  baseline: { queryStoreEvidence: { status: "collected", databases: [
    { databaseName: "<script>alert(1)</script>", status: "disabled" },
    { databaseName: "Empty", status: "empty" }, { databaseName: "Denied", status: "permission_denied" }
  ] } }
};
assert.match(render(run, "plan"), /192\.0\.2\.1/);
assert.match(text(root), /<img onerror=alert\(1\)>/);
assert.match(render(run, "prepare"), /Disabled/);
assert.match(text(root), /Query Store is empty/);
assert.match(text(root), /Permission denied/);
assert.match(text(root), /<script>alert\(1\)<\/script>/);
function tags(element) { return [element.tag, ...element.children.flatMap(tags)]; }
assert(!tags(root).includes("script"));
assert(!tags(root).includes("img"));
const latestRun = {
  source: "sql-demo",
  connectivityEvidence: {
    kind: "active_session_snapshot", relationToUpgrade: "post_upgrade",
    callerSnapshot: {
      status: "captured", source: "sys.dm_exec_connections + sys.dm_exec_sessions",
      capturedAtUtc: "2026-12-08T15:00:00Z", completedAtUtc: "2026-12-08T15:00:01Z",
      rows: [
        { sessionId: 51, connectionId: "a", clientAddress: "192.0.2.1", hostName: "client-a", transport: "TCP" },
        { sessionId: 52, connectionId: "b", clientAddress: "192.0.2.1", hostName: "client-a", transport: "TCP" },
        { sessionId: 53, connectionId: "c", clientAddress: "<local machine>", hostName: "sql-demo", transport: "Shared memory" }
      ]
    }
  }
};
const before = JSON.stringify(latestRun);
assert.match(render(latestRun, "plan"), /After upgrade/);
assert.match(text(root), /2 observed endpoint groups -> sql-demo/);
assert.match(text(root), /MARS can produce multiple connection rows per session/);
assert.match(text(root), /2026-12-08T15:00:00Z/);
function elements(element) { return [element, ...element.children.flatMap(elements)]; }
const clientButton = elements(root).find(element => element.tag === "button" && text(element).includes("client-a"));
assert.equal(clientButton.children[1].textContent, "2");
clientButton.events.click();
assert.equal(clientButton.attributes["aria-pressed"], "true");
const latestSectionTables = elements(root).filter(element => element.tag === "tbody");
const filteredBody = latestSectionTables[latestSectionTables.length - 1];
assert.equal(filteredBody.children.length, 2);
assert.doesNotMatch(text(filteredBody), /Shared memory/);
const allButton = elements(root).filter(element => element.tag === "button" && text(element).includes("All observed clients")).pop();
allButton.events.click();
assert.equal(clientButton.attributes["aria-pressed"], "false");
assert.equal(JSON.stringify(latestRun), before);
assert.match(render(latestRun, "prepare"), /Not captured/);
latestRun.connectivityEvidence.kind = "hourly_connection_summary";
assert.match(render(latestRun, "plan"), /Measurement type unverified/);
assert.doesNotMatch(text(root), /2 observed endpoint groups/);
latestRun.connectivityEvidence.kind = "active_session_snapshot";
latestRun.connectivityEvidence.status = "uncertain";
latestRun.connectivityEvidence.message = "<img onerror=alert(2)> capture uncertain";
assert.match(render(latestRun, "plan"), /Do not treat this as zero connections/);
assert.match(text(root), /capture uncertain/);
assert.doesNotMatch(text(root), /2 observed endpoint groups/);
assert(!tags(root).includes("img"));
latestRun.connectivityEvidence.status = "unavailable";
latestRun.connectivityEvidence.callerSnapshot = { status: "permission_denied", rows: [] };
assert.match(render(latestRun, "plan"), /Permission denied/);
assert.match(text(root), /No successful active-connection inventory/);
assert.doesNotMatch(text(root), /0 observed endpoint groups/);
assert.match(render({}, "validate"), /Not captured/);
const latency = {
  schemaVersion: 1, status: "partial", informationalOnly: true,
  reason: "Only the displayed matched queries have comparable retained measurements.",
  upgradeStartedUtc: "2026-12-08T11:00:00Z", upgradeCompletedUtc: "2026-12-08T12:00:00Z",
  before: {status: "collected", windowStartUtc: "2026-12-08T08:00:00Z", windowEndUtc: "2026-12-08T10:00:00Z", queryLimitPerDatabase: 20},
  after: {status: "collected", windowStartUtc: "2026-12-08T12:00:00Z", windowEndUtc: "2026-12-08T14:00:00Z", queryLimitPerDatabase: 20},
  databases: [{
    databaseName: "<img onerror=alert(3)>", status: "partial", omittedBeforeQueries: 900, omittedAfterQueries: 800,
    unmatchedBeforeQueries: 1, unmatchedAfterQueries: 2,
    queries: [{
      queryId: 1, queryHash: "0x0000000000000001", status: "comparable",
      before: {meanDurationMs: 19, executionCount: 10, planIds: [1, 2]},
      after: {meanDurationMs: 38, executionCount: 4, planIds: [3]},
      changeMs: 19, changePercent: 100, planIdSetChanged: true
    }]
  }]
};
const originalLatency = JSON.stringify(latency);
assert.match(render({queryLatencyComparison: latency}, "validate"), /Comparable subset only/);
assert.match(text(root), /Before weighted mean \(ms\)/);
assert.match(text(root), /19/);
assert.match(text(root), /38/);
assert.match(text(root), /100%/);
assert.match(text(root), /Observed plan ID set changed/);
assert.match(text(root), /before 900, after 800/);
assert.match(text(root), /2026-12-08T12:00:00Z/);
assert(!tags(root).includes("img"));
assert.equal(JSON.stringify(latency), originalLatency);
latency.status = "not_comparable";
latency.reason = "Post-upgrade window too short";
latency.databases = [];
assert.match(render({queryLatencyComparison: latency}, "validate"), /Post-upgrade window too short/);
assert.doesNotMatch(text(root), /100%/);
console.log("Telemetry renderer old-run, status, overview, filter, timing and text-only DOM tests passed.");
