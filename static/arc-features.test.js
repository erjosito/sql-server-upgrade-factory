"use strict";
const assert = require("node:assert/strict");
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ""; }
  append(...children) { this.children.push(...children); }
}
global.document = {createElement: tag => new Element(tag)};
global.window = {};
require("./arc-features.js");
const nodes = element => [element, ...element.children.flatMap(nodes)];
const text = element => nodes(element).map(item => item.textContent).join(" ");
const root = new Element("div");
const snapshot = {
  arcFeatureCollection: {collectedAt: "recorded-time", status: "incomplete", notice: "No defaults or health inferred."},
  instances: [{id: "/full/engine", name: "<script>unsafe</script>", arcFeatures: {
    errors: ["Read denied"], features: [
      {title: "BPA", state: "not-reported", eligibility: {state: "ineligible", reasons: ["Free"]},
        facts: {enabled: null}, limitations: "Not proof of assessment."},
      {title: "Backup", state: "disabled", facts: {retentionPeriodDays: 0}, limitations: "Not restore proof."}
    ]}}],
  machines: [{id: "/full/machine", name: "same-host", arcFeatures: {
    errors: [], features: [{title: "AMA", state: "provisioned", facts: {}, limitations: "Not ingestion."}]}}]
};
const before = JSON.stringify(snapshot);
window.FactoryArcFeatures.render(root, snapshot);
assert.match(text(root), /BPA.*not-reported.*ineligible.*Backup.*disabled.*AMA.*provisioned/s);
assert.match(text(root), /Read denied/);
assert.match(text(root), /<script>unsafe<\/script>/);
assert.equal(nodes(root).some(item => item.tag === "script"), false);
assert.equal(JSON.stringify(snapshot), before);
const historical = new Element("div");
window.FactoryArcFeatures.render(historical, {instances: [], machines: []});
assert.match(text(historical), /not collected in this snapshot/);
console.log("PASS: actual Arc feature renderer, unknown/disabled/eligibility, exact IDs, history and XSS safety");
const audits = new Element("div");
const audit = {id: "dbatools-audit", state: "stale", title: "dbatools audit", facts: {
  machineResourceId: "/full/machine", versions: ["2.5.0"], evaluatedAt: "2026-12-01",
  assignmentLink: "https://portal.azure.com/#resource/full/assignment",
  reportLink: "javascript:alert(1)"
}, limitations: "Not execution readiness."};
window.FactoryArcFeatures.render(audits, {
  ...snapshot,
  instances: [1, 2].map(value => ({id: `/full/engine${value}`, dbatoolsAudit: audit,
    arcFeatures: {features: []}})),
  machines: [{id: "/full/machine", arcFeatures: {features: [audit]}}]
});
assert.match(text(audits), /dbatools host audit: 1 stale/);
assert.match(text(audits), /versions 2.5.0/);
const links = nodes(audits).filter(item => item.tag === "a" && item.href?.startsWith("https:"));
assert.equal(links.length, 1, "Unsafe/nonportal links must never be rendered.");
assert.equal(links[0].href, audit.facts.assignmentLink);
assert.equal(links[0].rel, "noopener noreferrer");
console.log("PASS: deduplicated exact-host audit summary, genuine versions, freshness and safe provenance links");
