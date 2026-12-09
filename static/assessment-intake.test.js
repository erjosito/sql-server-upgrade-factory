const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag, text = "") { this.tag = tag; this.textContent = text; this.children = []; }
  append(...children) { this.children.push(...children); }
  setAttribute() {}
}
const source = fs.readFileSync(path.join(__dirname, "preview.js"), "utf8");
const start = source.indexOf("function appendAssessmentReport(");
const end = source.indexOf("\nfunction ", start + 1);
assert.ok(start >= 0 && end > start);
const context = vm.createContext({
  element: (tag, text) => new Element(tag, text),
  evidenceValue: value => JSON.stringify(value)
});
vm.runInContext(source.slice(start, end), context);
const nodes = node => [node, ...node.children.flatMap(nodes)];
const text = node => nodes(node).map(item => item.textContent).join(" ");
const validation = {
  formatRecognized: true, recognizer: "observed-ssms-2022-v1", issues: [],
  report: {
    name: "<img src=x onerror=alert(1)>", status: "Partial", reportedRecommendationCount: 1,
    emptyCompatibilityResult: false, databases: [], serverInstances: [],
    provenance: {originalSha256: "a".repeat(64), toolVersion: null},
    coverage: {
      operatorDeclaredDatabases: ["CompletedDb", "MissingDb"],
      completedDatabases: ["CompletedDb"], partialDatabases: ["PartialDb"],
      failedDatabases: ["<script>FailedDb</script>"],
      declaredNotReported: ["MissingDb"], reportedNotDeclared: ["PartialDb", "<script>FailedDb</script>"],
      skippedDatabases: null, workloadCoverage: "unknown", recommendationDetails: "not-inspected"
    }
  }
};
const before = JSON.stringify(validation);
const root = new Element("div");
context.appendAssessmentReport(root, validation);
const rendered = text(root);
assert.match(rendered, /Interpreted original SHA256 a{64}/);
assert.match(rendered, /Format recognizer \(not tool version\) observed-ssms-2022-v1/);
assert.match(rendered, /SSMS \/ assessment-engine version Unknown/);
assert.match(rendered, /Reported completed database rows CompletedDb/);
assert.match(rendered, /Reported partial database rows PartialDb/);
assert.match(rendered, /Reported failed database rows <script>FailedDb<\/script>/);
assert.match(rendered, /Declared databases without a reported result MissingDb/);
assert.match(rendered, /Skipped databases Unknown; absent rows are not verified skips/);
assert.match(rendered, /Schema-only versus supplied-workload coverage Unknown/);
assert.match(rendered, /severity, category, affected objects and remediation are unvalidated/);
assert.match(rendered, /No zero-finding compatibility conclusion/);
assert.ok(!nodes(root).some(node => ["script", "img", "button", "form"].includes(node.tag)));
assert.equal(JSON.stringify(validation), before, "Read-only rendering must not rewrite evidence");

validation.report.status = "Completed";
validation.report.emptyCompatibilityResult = true;
validation.report.reportedRecommendationCount = 0;
validation.report.coverage.recommendationDetails = "no-items-reported";
validation.report.coverage.operatorDeclaredDatabases = [];
validation.report.coverage.partialDatabases = [];
const empty = new Element("div");
context.appendAssessmentReport(empty, validation);
assert.match(text(empty), /Operator-declared databases \(not verified selection\) None listed/);
assert.match(text(empty), /Reported partial database rows None listed/);
assert.match(text(empty), /No items reported; this is not proof of complete assessment/);
assert.match(text(empty), /not a compatibility pass/);
assert.match(text(empty), /Empty findings do not establish application, component or query coverage/);

for (const status of ["unrecognized", "integrity-error"]) {
  const unknown = new Element("div");
  context.appendAssessmentReport(unknown, {formatRecognized: false, status, report: null, issues: ["blocked"]});
  assert.match(text(unknown), /not recognized or original integrity/);
  assert.doesNotMatch(text(unknown), /Database and workload coverage|Reported completed/);
}
delete validation.report.coverage;
delete validation.report.provenance;
context.appendAssessmentReport(new Element("div"), validation);
console.log("Assessment coverage, unknown provenance, read-only and text-only DOM tests passed.");
