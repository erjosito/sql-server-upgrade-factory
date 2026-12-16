"use strict";
const tools = {
  inventory: {
    name: "Azure Arc inventory", status: "Live / read-only",
    role: "Discover registered servers and SQL resources through Azure Resource Manager and Resource Graph, then reconcile them with live instance facts.",
    output: "Resource IDs, reported versions/editions and registration metadata. Keep collection timestamps visible and distinguish Database Engine resources from other SQL services.",
    prerequisites: "Arc onboarding, the SQL extension for SQL-specific inventory, and scoped Azure read permissions.",
    limits: "Reported inventory can lag the actual engine. Arc registration is not an upgrade assessment or a complete application dependency map.",
    integration: "The Discover stage queries Azure Resource Graph and Azure Resource Manager for the connected environment. Refresh collects new inventory and displays the retrieval and Arc upload timestamps.",
    url: "https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/overview?view=sql-server-ver17"
  },
  connections: {
    name: "Arc SQL connection analysis", status: "Existing Arc history / not imported by factory",
    role: "Use the native SQL Server Connections summary to inform application discovery from observed client sessions.",
    output: "Program name, client interface, database, recent request time and sampled session activity. Feed these observations into an owner-validated dependency map.",
    prerequisites: "Windows, SQL Server 2016 SP1+, SQL extension v1.1.2986.256+, required network access, SA or PAYG licensing, and the Azure getTelemetry permission.",
    limits: "Hourly sys.dm_exec_sessions snapshots retained for 30 days can miss short or infrequent connections. They do not prove complete coverage or business ownership. Do not assume a Developer/Free pilot is eligible.",
    integration: "Existing hourly Arc SQL Server Connections history is available in the portal but has not been imported by the factory; it has no client IP column. Plan displays a separate point-in-time SQL DMV TCP/IP snapshot only when recorded, not Arc history or Query Store correlation. Missing factory snapshots show Not captured.",
    url: "https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/sql-connection-summary?view=sql-server-ver17"
  },
  ssms: {
    name: "SSMS Upgrade Assessment", status: "JSON intake / validation pending",
    role: "Run the native upgrade compatibility assessment for a selected target version and review breaking changes, behavior changes and deprecated features.",
    output: "The saved assessment JSON and remediation findings, intended to be attached as evidence to the Assess stage.",
    prerequisites: "SSMS 21+, the Hybrid and Migration workload, SQL connectivity and a sysadmin login for the assessment.",
    limits: "The documented workflow is interactive. An unattended fleet API has not been validated. Application and performance acceptance require their own evidence.",
    integration: "Private upload retains original bytes, digest and declared scope. One inspected compatibility-only SqlOnPrem-to-SQL-2022 JSON shape is recognized at summary/count level. Findings and target scope are not validated; intake cannot establish compatibility or complete stages.",
    url: "https://learn.microsoft.com/en-us/ssms/migrate/upgrade-sql-server"
  },
  bpa: {
    name: "Arc SQL best practices assessment", status: "Existing-report retrieval / conditional",
    role: "Evaluate SQL instance and database configuration against best-practice rules before and after the upgrade.",
    output: "Recommendations for SQL/database configuration, indexes, statistics, trace flags and deprecated features, available through the assessment/Log Analytics experience.",
    prerequisites: "An eligible Windows SQL instance with SA or PAYG licensing, a supported SQL extension, Azure Monitor Agent, a same-subscription Log Analytics workspace, TCP/IP and required SQL/Azure permissions.",
    limits: "BPA is not a target-version upgrade compatibility certificate. Runs consume resources and need scheduling. Developer/Free license declarations must not be changed simply to imply eligibility.",
    integration: "Explicit retrieval of existing reports into separate supplemental evidence, when the recorded target is eligible. No assessment run, service enablement or license change is performed. A result is claimed only when a report is actually returned.",
    url: "https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/assess?view=sql-server-ver17"
  },
  querystore: {
    name: "SQL Server Query Store", status: "Recorded metrics required / workload-specific",
    role: "Capture query plans and runtime metrics to compare representative workloads before and after the upgrade and a later compatibility-level change.",
    output: "Query/plan history and duration, CPU and I/O observations. Preserve observation windows and capture configuration with the evidence.",
    prerequisites: "Query Store enabled and appropriately configured on the relevant databases, sufficient storage, permissions and representative workload.",
    limits: "An empty or short synthetic capture does not establish performance acceptance. Keeping the old compatibility level initially separates engine upgrade from optimizer uplift; it does not eliminate all upgrade risk.",
    integration: "Future Prepare collections capture actual retained Query Store metrics from a bounded 24-hour observation window. Prepare displays only recorded state, coverage and metrics; representative workload and performance acceptance are not established. Older runs show Not captured, with no post-upgrade backfill presented as before-upgrade evidence. Query Store does not store client IP addresses.",
    url: "https://learn.microsoft.com/en-us/sql/relational-databases/performance/query-store-usage-scenarios?view=sql-server-ver16"
  },
  runcommand: {
    name: "Azure Arc Run Command", status: "Configured transport / preview service",
    role: "Deliver fixed, bounded PowerShell operations to the Arc-connected server without opening RDP or SSH from the orchestrator.",
    output: "Execution state, exit code and structured guest evidence. Check actual execution success, not provisioning state alone.",
    prerequisites: "A connected, supported Arc agent, narrowly scoped Run Command permissions, allowed scripts and the separate local Windows/SQL rights required by each operation.",
    limits: "The Azure feature is in preview. Azure Owner permissions do not automatically confer SQL sysadmin. Direct Azure VM onboarding to Arc in this lab is evaluation-only, not a production deployment model.",
    integration: "The hosted controller delivers fixed assessment, baseline, Setup, servicing and validation operations. Each operation records execution state, exit status and a SHA256-verified private evidence artifact.",
    url: "https://learn.microsoft.com/en-us/azure/azure-arc/servers/run-command"
  },
  setup: {
    name: "SQL Server Setup", status: "Approval-gated",
    role: "Perform the actual in-place Database Engine upgrade using /ACTION=Upgrade on the selected instance.",
    output: "Native prerequisite/rule results, process exit status, Summary/Detail logs and the independently observed post-upgrade engine build.",
    prerequisites: "Supported version/edition/OS path, approved Microsoft media and target servicing level, required Windows/SQL rights, verified recovery and explicit operator approval.",
    limits: "Setup stops/restarts services and overwrites the old engine. No automatic engine downgrade is promised. SSIS, SSAS, SSRS, clustering and HA topologies require their own scope and plans.",
    integration: "The Upgrade stage runs /ACTION=Upgrade and pinned CU servicing separately, with any required restart between them. The selected run shows its execution status and observed engine build.",
    url: "https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16"
  },
  recovery: {
    name: "SQL backups + DBA recovery runbook", status: "Backup evidence / manual restore not exercised",
    role: "Retain pre-upgrade SQL backups and a tested original-version rebuild/restore plan before changing the engine.",
    output: "Recorded backup files and verification facts, with separate evidence for an actual test restore.",
    prerequisites: "Database/system-object/key coverage, adequate storage, recovery permissions, consistency checks and an explicit outage/recovery plan.",
    limits: "RESTORE VERIFYONLY is not a full restore test. A SQL Server 2022 backup cannot be restored to SQL Server 2019. Off-host copies, retention, recovery capacity and key escrow are not established by this view.",
    integration: "Prepare records backup file paths and RESTORE VERIFYONLY results. A DBA must provision an original-version compatible instance, restore pre-upgrade backups and required instance artifacts, and validate before cutover. This restore is not implemented or exercised by the prototype.",
    url: "https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16"
  },
  foundry: {
    name: "SQL Upgrade expert / Microsoft Foundry", status: "Registered prompt agent",
    role: "Explain stage evidence and recommend next actions using curated, versioned Microsoft SQL Server guidance.",
    output: "An evidence-grounded explanation, cited knowledge documents, missing evidence and suggested next steps, clearly separated from actual results.",
    prerequisites: "A registered Foundry prompt agent, an available model, access controls and the reviewed Markdown knowledge pack. A small corpus can be supplied directly; retrieval can be added as it grows.",
    limits: "No Setup execution, permission grants, approvals or gate overrides. Retrieved text and logs are untrusted reference data. Unsupported conclusions must be labelled unknown.",
    integration: "The registered prompt agent uses the versioned Markdown pack. Ask it about an executed stage; the controller rejects unknown evidence references, changed agent versions and stale knowledge packs.",
    url: "https://learn.microsoft.com/en-us/azure/foundry/agents/overview"
  }
};
const stageTools = {
  discover: ["inventory", "connections"],
  assess: ["ssms", "bpa"],
  plan: ["foundry", "ssms"],
  prepare: ["runcommand", "recovery", "querystore"],
  upgrade: ["runcommand", "setup"],
  validate: ["runcommand", "querystore", "bpa"],
  signoff: ["foundry", "recovery"]
};
const stages = {
  discover: {
    title: "Discover the SQL Server estate", state: "Connecting to Azure",
    description: "Establish what is installed, how it is configured and which applications depend on it. Arc registration is a starting point, not a complete dependency map.",
    action: "Collect Arc inventory", actionCopy: "Read registered SQL instances, installed SQL services and Arc server connection status. Inventory upload timestamps show the age of the reported facts."
  },
  assess: {
    title: "SQL Server Upgrade Assessment", state: "Evidence required",
    description: "Compare observed instance facts with target-specific guidance. Native Setup rules remain authoritative; custom checks do not replace a compatibility assessment.",
    action: "Collect readiness evidence", actionCopy: "Check the actual build, edition, OS, permissions, topology, disk space, restart state and external-source dependencies."
  },
  plan: {
    title: "Plan the instance upgrade", state: "Draft plan",
    description: "Select an in-place Database Engine upgrade on an isolated instance. Make the outage, servicing level, recovery approach and acceptance boundaries explicit.",
    action: "Record the upgrade plan", actionCopy: "Confirm the selected release/build, retain existing database compatibility levels and define outage, recovery and acceptance boundaries."
  },
  prepare: {
    title: "Prepare recovery and execution", state: "Recovery required",
    description: "Capture the instance baseline and pre-upgrade backup verification, then stage trusted SQL Server media. A database test restore remains a separate requirement.",
    action: "Capture baseline and verified backups", actionCopy: "Explicit approval starts baseline collection, backup verification and signed media staging. The backup-based recovery runbook requires a separate DBA test restore; this prototype does not perform it."
  },
  upgrade: {
    title: "Upgrade the SQL Server instance", state: "Operator approval",
    description: "Execute SQL Server Setup /ACTION=Upgrade on the dedicated instance, within the approved maintenance window.",
    action: "Approve the engine upgrade", actionCopy: "A completed preparation gate and explicit approval are required. CU servicing runs only for a patched target, with any required restart after each installer."
  },
  validate: {
    title: "Validate the upgraded instance", state: "Not run",
    description: "Prove the engine version changed and that required instance artifacts survived. Keep application and performance acceptance visible as separate gates.",
    action: "Compare before and after evidence", actionCopy: "Check the observed engine build, instance artifacts, service health, fixture hash, database integrity and smoke transaction against the captured baseline."
  },
  signoff: {
    title: "Accept the change with explicit scope", state: "Not approved",
    description: "Record the operator's decision alongside evidence and unresolved risks. The AI expert advises, but cannot accept its own recommendation.",
    action: "Accept demonstrated outcomes", actionCopy: "Explicit operator approval accepts the recorded engine and preservation outcomes. Application, performance and component acceptance require separate evidence."
  }
};
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}
let selectedStage;
let discovery;
let discoveryError;
let discoveryLoading = false;
let currentRun;
let controller;
let knowledgeCatalog;
let knowledgeBusy = false;
const inventoryViews = new Map();
const expertAnswers = new Map();
const expertDrafts = new Map();
const discoveryScopes = new Map();
let expertRendered;
let waveNames = [];
let waveRows = [];
let wavePlans = [];
let waveSaving = false;
const collectedViews = new Map();
const planOptions = new Map();
const bpaEvidence = new Map();
const assessmentIntake = new Map();
const connectivityViews = new Map();
const diagnosticViews = new Map();
const recoveryReadinessViews = new Map();
let renderedStageContext;
let lifecycleBusy = false;
function stageViewKey() {
  return `${currentRun?.id || "live"}:${selectedStage}`;
}
function isAssessmentCase(run) {
  return run?.kind === "read-only-assessment-case";
}
function captureCollectedView() {
  const intake = document.getElementById("upgrade-assessment-intake");
  if (intake && renderedStageContext)
    collectedViews.set(renderedStageContext + ":intake", {open: intake.open});
  const diagnostics = document.getElementById("upgrade-diagnostics");
  if (diagnostics && renderedStageContext)
    collectedViews.set(renderedStageContext + ":diagnostics", {open: diagnostics.open});
  const demoPlan = document.getElementById("demo-change-plan");
  if (demoPlan && renderedStageContext)
    collectedViews.set(renderedStageContext + ":demo-plan", {open: demoPlan.open});
  const bpa = document.getElementById("bpa-evidence");
  if (bpa && renderedStageContext)
    collectedViews.set(renderedStageContext + ":bpa", {open: bpa.open});
  const coverage = document.getElementById("assessment-coverage");
  if (coverage && renderedStageContext)
    collectedViews.set(renderedStageContext + ":coverage", {open: coverage.open});
  const assessmentChecks = document.getElementById("plan-assessment-checks");
  if (assessmentChecks && renderedStageContext)
    collectedViews.set(renderedStageContext + ":assessment-checks", {open: assessmentChecks.open});
  const details = document.getElementById("stage-collected-details");
  if (!details || !renderedStageContext) return;
  const raw = details.children[1];
  collectedViews.set(renderedStageContext, {open: details.open, top: raw.scrollTop, left: raw.scrollLeft});
}

function discoveryScope() {
  return currentRun ? discoveryScopes.get(currentRun.id) || "run" : "estate";
}
function scopedInventory(inventory) {
  if (!currentRun || discoveryScope() === "estate") return inventory;
  const targets = currentRun.targets?.length ? currentRun.targets : [{server: currentRun.source}];
  const resources = new Set(targets.map(target => target.resourceId?.toLowerCase()).filter(Boolean));
  const machines = new Set(targets.map(target => target.serverResourceId?.toLowerCase()).filter(Boolean));
  if (!resources.size && inventory.scope && controller?.executorMachineResourceId)
    machines.add(controller.executorMachineResourceId.toLowerCase());
  if (machines.size) return {...inventory,
    instances: inventory.instances.filter(item => resources.size ? resources.has(item.id?.toLowerCase()) :
      machines.has(item.machineResourceId?.toLowerCase())),
    services: inventory.services.filter(item => machines.has(item.machineResourceId?.toLowerCase())),
    machines: (inventory.machines || []).filter(item => machines.has(item.id?.toLowerCase()))};
  const servers = new Set(targets.map(target => target.server?.toLowerCase()).filter(Boolean));
  const belongs = item => servers.has((item.host || item.name || "").toLowerCase());
  return {...inventory, instances: inventory.instances.filter(belongs), services: inventory.services.filter(belongs),
    machines: (inventory.machines || []).filter(belongs)};
}
function renderDiscovery() {
  if (currentRun) return;
  const badge = document.getElementById("discovery-state");
  const status = discoveryError ? "failed" : discoveryLoading ? "running" : discovery ? "passed" : undefined;
  setBadge(badge, discoveryLoading ? "Collecting inventory" : discoveryError ? "Collection failed" : discovery ? "Live Arc inventory" : "Not collected", status);
  if (selectedStage !== "discover") return;
  setBadge(document.getElementById("stage-state"), badge.textContent, status);
  const button = document.getElementById("execution-button");
  button.disabled = discoveryLoading;
  button.textContent = discoveryLoading ? "Collecting..." : "Refresh Arc inventory";
  const evidence = document.getElementById("stage-evidence");
  evidence.replaceChildren();
  if (discoveryError) {
    evidence.append(element("p", discoveryError, "inventory-error"));
    if (discovery) evidence.append(element("p", "The last collection is retained below; refresh failed.", "inventory-caption"));
  }
  if (!discovery) {
    if (!discoveryError) evidence.append(element("p", "Reading Azure Arc server and SQL resource inventory...", "inventory-caption"));
    return;
  }
  appendInventory(evidence, discovery);
}

function appendInventory(evidence, inventory) {
  const scope = element("div", "", "discovery-scope");
  if (currentRun) {
    const label = element("label", "Discover scope");
    label.htmlFor = "discovery-scope";
    const select = element("select");
    select.id = label.htmlFor;
    const options = inventory.selectionOnly ? [["run", "Recorded selected instances"]] :
      [["run", "This run's scope"], ["estate", "Whole estate (recorded snapshot)"]];
    for (const [value, text] of options) {
      const option = element("option", text);
      option.value = value;
      select.append(option);
    }
    select.value = discoveryScope();
    select.addEventListener("change", () => {
      discoveryScopes.set(currentRun.id, select.value);
      selectStage("discover");
    });
    scope.append(label, select, element("span", "Recorded snapshot, not a fresh collection."));
  } else scope.append(element("b", "Configured visible estate"), element("span", "Live Azure Arc collection"));
  evidence.append(scope);
  inventory = scopedInventory(inventory);
  if (window.FactoryArcFeatures) window.FactoryArcFeatures.render(evidence, inventory);
  const formatTime = value => value ? new Date(value).toLocaleString() : "Not reported";
  const engineHosts = new Set(inventory.instances.map(item => item.machineResourceId || item.host).filter(Boolean));
  evidence.append(element("p", `${inventory.instances.length} Database Engine instances on ${engineHosts.size} servers, plus ${inventory.services.length} SQL service resources.`, "inventory-summary"));
  if (inventory.machines) evidence.append(element("p", `${inventory.machines.length} Arc-enabled machines in this view.`, "inventory-caption"));
  evidence.append(element("p", `Collected ${formatTime(inventory.collectedAt)} | ${JSON.stringify(inventory.scope || {resourceGroup: inventory.resourceGroup})}`, "inventory-caption"));
  if (inventory.notice) evidence.append(element("p", inventory.notice, "inventory-caption"));
  if (inventory.instances.length) {
    appendVersionChart(evidence, inventory.instances);
    appendInventoryTable(evidence, inventory.instances, "engine", formatTime);
  } else evidence.append(element("p", currentRun && discoveryScope() === "run" ?
    "No Database Engine resources in the recorded snapshot match this run's server scope." :
    "No Database Engine resources were returned in the selected Arc resource group.", "inventory-caption"));
  if (inventory.services.length) {
    const services = element("details", "", "scope-details");
    services.append(element("summary", `Additional installed SQL services (${inventory.services.length})`));
    appendInventoryTable(services, inventory.services, "service", formatTime);
    evidence.append(services);
  }
}

function appendVersionChart(container, instances) {
  const counts = new Map();
  for (const item of instances) {
    const version = item.version || "Version not reported";
    counts.set(version, (counts.get(version) || 0) + 1);
  }
  const groups = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const figure = element("figure", "", "version-distribution");
  const svgNode = (tag, attributes, text) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const chart = svgNode("svg", {viewBox: "0 0 160 160", role: "img", "aria-label":
    `Database Engine version distribution. ${groups.map(([version, count]) => `${version}: ${count}`).join(". ")}. Total: ${instances.length}.`});
  const circumference = 2 * Math.PI * 58;
  let offset = 0;
  const legend = element("ul", "", "version-legend");
  groups.forEach(([version, count], index) => {
    const length = count / instances.length * circumference;
    chart.append(svgNode("circle", {cx: 80, cy: 80, r: 58, fill: "none", "stroke-width": 23,
      "stroke-dasharray": `${length} ${circumference - length}`, "stroke-dashoffset": -offset,
      transform: "rotate(-90 80 80)", class: `version-color-${index % 8}`}));
    offset += length;
    const item = element("li");
    const swatch = element("span", "", `version-swatch version-color-${index % 8}`);
    swatch.setAttribute("aria-hidden", "true");
    item.append(swatch, element("span", version), element("b", `${count} (${Math.round(count / instances.length * 100)}%)`));
    legend.append(item);
  });
  chart.append(svgNode("text", {x: 80, y: 80, "text-anchor": "middle", class: "version-total"}, instances.length),
    svgNode("text", {x: 80, y: 98, "text-anchor": "middle", class: "version-total-label"}, "instances"));
  const caption = element("figcaption");
  caption.append(element("b", "Database Engine versions"), legend);
  figure.append(chart, caption);
  container.append(figure);
}

function physicalLocation(item) {
  return ["name", "city", "district", "countryOrRegion"]
    .map(field => item.locationData?.[field]).filter(Boolean).join(", ") || "Not reported";
}
function selectableEngine(item, inventory) {
  return Boolean(item.id && item.machineResourceId && item.host && item.instanceName &&
    item.instanceName.toUpperCase() === "MSSQLSERVER" && inventory?.paginationComplete === true);
}
function appendInventoryTable(container, items, kind, formatTime) {
  const key = `${currentRun?.id || "live"}:${discoveryScope()}:${kind}`;
  if (!inventoryViews.has(key)) inventoryViews.set(key, {search: "", top: 0, left: 0});
  const view = inventoryViews.get(key);
  const inventory = currentRun ? currentRun.stages?.discover?.details : discovery;
  const selectable = kind === "engine";
  if (!view.selected) view.selected = new Set();
  const eligibleIds = new Set(items.filter(item => selectableEngine(item, inventory)).map(item => item.id));
  for (const id of view.selected) if (!eligibleIds.has(id)) view.selected.delete(id);
  const label = element("label", kind === "engine" ? "Search Database Engine instances" : "Search SQL services", "inventory-search-label");
  label.htmlFor = `inventory-search-${kind}`;
  const search = element("input", "", "inventory-search");
  search.id = label.htmlFor;
  search.type = "search";
  search.placeholder = "Server, instance, version, status...";
  search.value = view.search;
  const filters = element("div", "", "inventory-filters");
  const selectors = [];
  if (selectable) {
    for (const [field, title, valueOf] of [
      ["version", "SQL version", item => item.version || "Not reported"],
      ["location", "Physical location", physicalLocation]
    ]) {
      const wrapper = element("div");
      const label = element("label", title, "inventory-search-label");
      label.htmlFor = `inventory-${field}-${kind}`;
      const select = element("select", "", "inventory-search");
      select.id = label.htmlFor;
      const all = element("option", `All ${title.toLowerCase()}s`);
      all.value = "";
      select.append(all);
      const values = [...new Set(items.map(valueOf))].sort((a, b) => a.localeCompare(b));
      for (const value of values) {
        const option = element("option", value);
        option.value = value;
        select.append(option);
      }
      select.value = values.includes(view[field]) ? view[field] : "";
      selectors.push({field, select, valueOf});
      wrapper.append(label, select);
      filters.append(wrapper);
    }
  }
  const count = element("p", "", "inventory-caption");
  count.setAttribute("role", "status");
  const scroll = element("div", "", "inventory-table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", kind === "engine" ? "Database Engine inventory, scroll for more rows and columns" : "SQL service inventory, scroll for more rows and columns");
  const table = element("table", "", "inventory-table");
  table.append(element("caption", kind === "engine" ? "Arc-reported Database Engine inventory" : "Additional SQL services, excluded from the engine version chart"));
  const columns = [
    ["Server", item => item.host || item.name],
    ["Instance", item => item.instanceName],
    ["Physical location", physicalLocation],
    ["Subscription", item => item.subscriptionId],
    ["Resource group", item => item.resourceGroup],
    [kind === "engine" ? "Engine version" : "Service type", item => kind === "engine" ? item.version : item.serviceType],
    ["Edition", item => item.edition],
    ["Reported base version", item => item.reportedVersion],
    ["Reported patch", item => item.reportedPatch],
    ["Host status", item => item.hostStatus],
    ["SQL resource status", item => item.status],
    ["Operating system", item => item.os],
    ["Inventory uploaded", item => formatTime(item.inventoryUploadedAt)]
  ];
  const head = element("thead");
  const headings = element("tr");
  const selectVisible = element("input");
  const selectionStatus = element("p", "", "inventory-caption");
  selectionStatus.setAttribute("role", "status");
  const createSelected = element("button", "New upgrade run for selected instances", "knowledge-button");
  createSelected.type = "button";
  const clearSelected = element("button", "Clear selection", "knowledge-button");
  clearSelected.type = "button";
  if (selectable) {
    const cell = element("th");
    cell.scope = "col";
    selectVisible.type = "checkbox";
    selectVisible.setAttribute("aria-label", "Select all shown eligible instances");
    cell.append(selectVisible);
    headings.append(cell);
  }
  for (const title of [...columns.map(([title]) => title), "Resource"]) {
    const cell = element("th", title);
    cell.scope = "col";
    headings.append(cell);
  }
  head.append(headings);
  const body = element("tbody");
  const rows = items.map(item => {
    const row = element("tr");
    const checkbox = element("input");
    if (selectable) {
      const cell = element("td");
      checkbox.type = "checkbox";
      checkbox.disabled = !eligibleIds.has(item.id);
      checkbox.checked = view.selected.has(item.id);
      checkbox.setAttribute("aria-label", `Select ${item.host || item.name} / ${item.instanceName || "unresolved instance"} / ${item.id || "unresolved resource"}`);
      if (checkbox.disabled) checkbox.title = "Complete discovery and a resolved Arc machine/default MSSQLSERVER instance are required. Named-instance execution is not implemented.";
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) view.selected.add(item.id);
        else view.selected.delete(item.id);
        updateSelection();
      });
      cell.append(checkbox);
      row.append(cell);
    }
    const values = columns.map(([, value]) => value(item));
    for (const value of values) row.append(element("td", value || "Not reported"));
    const resource = element("td");
    if (item.id) {
      const link = element("a", "Azure portal");
      link.href = "https://portal.azure.com/#resource" + item.id;
      link.target = "_blank";
      link.rel = "noopener";
      link.setAttribute("aria-label", `View ${item.host || item.name || "SQL resource"} ${item.instanceName || ""} in Azure portal`);
      resource.append(link);
    } else resource.textContent = "Not reported";
    row.append(resource);
    body.append(row);
    return {row, item, checkbox, text: [...values, item.id].filter(Boolean).join(" ").toLocaleLowerCase()};
  });
  const updateSelection = () => {
    const visible = rows.filter(entry => !entry.row.hidden && !entry.checkbox.disabled);
    const checked = visible.filter(entry => view.selected.has(entry.item.id)).length;
    selectVisible.disabled = !visible.length;
    selectVisible.checked = visible.length > 0 && checked === visible.length;
    selectVisible.indeterminate = checked > 0 && checked < visible.length;
    const hidden = rows.filter(entry => entry.row.hidden && view.selected.has(entry.item.id)).length;
    selectionStatus.textContent = `${view.selected.size} instances selected${hidden ? ` (${hidden} hidden by filters)` : ""}. Select 1 to 400. Each instance gets its own upgrade run; stages require explicit execution.`;
    createSelected.disabled = view.selected.size < 1 || view.selected.size > 400 || !controller?.targetBuild;
    clearSelected.disabled = !view.selected.size;
  };
  const filter = () => {
    const query = search.value.trim().toLocaleLowerCase();
    view.search = search.value;
    for (const {field, select} of selectors) view[field] = select.value;
    let visible = 0;
    for (const entry of rows) {
      entry.row.hidden = !entry.text.includes(query) || selectors.some(({select, valueOf}) =>
        select.value && valueOf(entry.item) !== select.value);
      if (!entry.row.hidden) visible++;
    }
    count.textContent = `${visible} of ${items.length} ${kind === "engine" ? "instances" : "services"} shown${visible ? "." : ". No matching resources."}`;
    if (selectable) updateSelection();
  };
  search.addEventListener("input", filter);
  for (const {select} of selectors) select.addEventListener("change", filter);
  selectVisible.addEventListener("change", () => {
    for (const entry of rows.filter(entry => !entry.row.hidden && !entry.checkbox.disabled)) {
      entry.checkbox.checked = selectVisible.checked;
      if (selectVisible.checked) view.selected.add(entry.item.id);
      else view.selected.delete(entry.item.id);
    }
    updateSelection();
  });
  clearSelected.addEventListener("click", () => {
    view.selected.clear();
    for (const entry of rows) entry.checkbox.checked = false;
    updateSelection();
  });
  createSelected.addEventListener("click", () => openNewRun([...view.selected]));
  scroll.addEventListener("scroll", () => { view.top = scroll.scrollTop; view.left = scroll.scrollLeft; });
  table.append(head, body);
  scroll.append(table);
  container.append(label, search);
  if (selectable) container.append(filters, element("p",
    "Physical location uses Arc machine location metadata, not the Azure resource region. Unreported locations remain unknown.", "inventory-caption"));
  container.append(count, scroll);
  if (selectable) {
    const actions = element("div", "", "inventory-selection-actions");
    actions.append(createSelected, clearSelected);
    container.append(selectionStatus, actions);
  }
  scroll.scrollTop = view.top;
  scroll.scrollLeft = view.left;
  filter();
}

async function refreshDiscovery() {
  if (discoveryLoading) return;
  discoveryLoading = true;
  discoveryError = undefined;
  renderDiscovery();
  try {
    const response = await fetch("/api/discovery");
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || `Inventory collection failed (${response.status}).`);
    discovery = body;
  } catch (error) {
    discoveryError = error.message;
  } finally {
    discoveryLoading = false;
    renderDiscovery();
    renderExpert();
  }
}

function selectStage(name) {
  captureCollectedView();
  const preservePage = renderedStageContext === `${currentRun?.id || "live"}:${name}`;
  const pagePosition = {x: window.scrollX, y: window.scrollY};
  const active = document.activeElement;
  const searchFocus = name === selectedStage && (active?.className === "inventory-search" ||
    active?.id?.startsWith("assessment-scope-")) ?
    {id: active.id, start: active.selectionStart, end: active.selectionEnd} : undefined;
  selectedStage = name;
  const stage = stages[name];
  document.querySelectorAll(".stage").forEach(button => {
    const active = button.dataset.stage === name;
    button.classList.toggle("selected", active);
    button.setAttribute("aria-pressed", String(active));
  });
  document.getElementById("stage-title").textContent = stage.title;
  document.getElementById("stage-state").textContent = stage.state;
  document.getElementById("stage-description").textContent = stage.description;
  document.getElementById("execution-title").textContent = stage.action;
  document.getElementById("execution-copy").textContent = stage.actionCopy;
  const execution = document.getElementById("execution-button");
  execution.disabled = true;
  execution.textContent = "Select an upgrade run";
  const toolRow = document.getElementById("stage-tools");
  toolRow.replaceChildren();
  for (const id of stageTools[name]) {
    const button = element("button", tools[id].name, "tool-chip");
    button.dataset.tool = id;
    button.setAttribute("aria-haspopup", "dialog");
    toolRow.append(button);
  }
  const evidence = document.getElementById("stage-evidence");
  evidence.replaceChildren();
  if (name === "discover") {
    renderDiscovery();
    if (!currentRun && !discovery && !discoveryError) refreshDiscovery();
  }
  renderRun();
  if (name === "plan" && currentRun && !isAssessmentCase(currentRun)) loadPlanOptions();
  if (searchFocus) {
    const search = document.getElementById(searchFocus.id);
    if (search) {
      search.focus({preventScroll: true});
      if (typeof searchFocus.start === "number") search.setSelectionRange(searchFocus.start, searchFocus.end);
    }
    if (preservePage) window.scrollTo(pagePosition.x, pagePosition.y);
  }
}
document.getElementById("execution-button").addEventListener("click", () => {
  if (currentRun) act(selectedStage);
  else if (selectedStage === "discover") refreshDiscovery();
});
document.querySelectorAll(".stage").forEach(button => button.addEventListener("click", () => selectStage(button.dataset.stage)));
document.addEventListener("click", event => {
  const button = event.target.closest("[data-tool]");
  if (!button) return;
  const tool = tools[button.dataset.tool];
  document.getElementById("tool-title").textContent = tool.name;
  document.getElementById("tool-status").textContent = tool.status;
  document.getElementById("tool-role").textContent = tool.role;
  const details = document.getElementById("tool-details");
  details.replaceChildren();
  for (const [label, value] of [["Evidence and outputs", tool.output], ["Prerequisites", tool.prerequisites], ["Important limits", tool.limits], ["Prototype integration", tool.integration]]) {
    details.append(element("dt", label), element("dd", value));
  }
  document.getElementById("tool-source").href = tool.url;
  document.getElementById("tool-dialog").showModal();
});
document.getElementById("knowledge-toggle").addEventListener("click", () => {
  const panel = document.getElementById("knowledge-panel");
  panel.hidden = !panel.hidden;
  document.getElementById("knowledge-toggle").setAttribute("aria-expanded", String(!panel.hidden));
  if (!panel.hidden) panel.scrollIntoView({behavior: "smooth", block: "nearest"});
});
async function api(path, body, method = body === undefined ? "GET" : "POST") {
  const response = await fetch(path, method === "GET" ? {} : {
    method, headers: {...(body === undefined ? {} : {"Content-Type": "application/json"}),
      "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content},
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
  return result;
}
function renderKnowledge() {
  const list = document.getElementById("knowledge-list");
  list.replaceChildren();
  const documents = knowledgeCatalog?.documents || controller?.knowledgeDocuments || [];
  document.getElementById("knowledge-upload").disabled = knowledgeBusy || !knowledgeCatalog;
  document.getElementById("knowledge-file").disabled = knowledgeBusy;
  document.getElementById("knowledge-overwrite").disabled = knowledgeBusy;
  document.getElementById("knowledge-refresh").disabled = knowledgeBusy;
  if (!documents.length) list.append(element("li", "The controller has not supplied a knowledge document catalog.", "inventory-caption"));
  for (const document of documents) {
    const row = element("li");
    const copy = element("div");
    copy.append(element("b", document.title || document.id), element("p", document.id + ".md"));
    if (document.summary) copy.append(element("p", document.summary));
    const link = element("a", "Read document");
    link.href = "/knowledge/" + encodeURIComponent(document.id);
    link.target = "_blank";
    link.rel = "noopener";
    link.setAttribute("aria-label", "Read " + (document.title || document.id));
    const remove = element("button", "Delete", "knowledge-button");
    remove.type = "button";
    remove.disabled = knowledgeBusy || !knowledgeCatalog || documents.length <= 1;
    remove.setAttribute("aria-label", "Delete " + document.id);
    remove.addEventListener("click", () => {
      if (window.confirm(`Delete ${document.id}.md and update the expert?`))
        changeKnowledge("/api/knowledge/" + encodeURIComponent(document.id), {
          revision: knowledgeCatalog.revision
        }, "DELETE");
    });
    row.append(copy, link, remove);
    list.append(row);
  }
}
async function refreshKnowledge() {
  const status = document.getElementById("knowledge-status");
  try {
    knowledgeCatalog = await api("/api/knowledge");
    status.textContent = knowledgeCatalog.agentVersion ?
      `Active knowledge / agent v${knowledgeCatalog.agentVersion}.` :
      "Packaged knowledge. Initial Foundry registration is required before changes can be saved.";
    renderKnowledge();
  } catch (error) {
    status.textContent = "Could not refresh knowledge: " + error.message;
  }
}
async function changeKnowledge(path, body, method) {
  if (knowledgeBusy) return;
  knowledgeBusy = true;
  renderKnowledge();
  const status = document.getElementById("knowledge-status");
  status.textContent = "Registering and verifying the Foundry version. Keep this page open...";
  try {
    if (body instanceof FormData) {
      const response = await fetch(path, {method, body,
        headers: {"X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content}});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
      knowledgeCatalog = result;
    } else {
      knowledgeCatalog = await api(path, body, method);
    }
    controller.knowledgeDocuments = knowledgeCatalog.documents;
    document.getElementById("knowledge-upload-form").reset();
    status.textContent = `Knowledge saved and expert updated to agent v${knowledgeCatalog.agentVersion}. Earlier advice retains its original version.`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    knowledgeBusy = false;
    renderKnowledge();
  }
}
document.getElementById("knowledge-refresh").addEventListener("click", refreshKnowledge);
document.getElementById("knowledge-upload-form").addEventListener("submit", event => {
  event.preventDefault();
  const file = document.getElementById("knowledge-file").files[0];
  if (!file || !knowledgeCatalog || knowledgeBusy) return;
  if (file.size > 64 * 1024) {
    document.getElementById("knowledge-status").textContent = "Upload a Markdown document of at most 64 KiB.";
    return;
  }
  const body = new FormData();
  body.append("file", file);
  body.append("revision", knowledgeCatalog.revision);
  body.append("overwrite", String(document.getElementById("knowledge-overwrite").checked));
  changeKnowledge("/api/knowledge", body, "POST");
});
const sqlReleaseMajors = {2008: 10, 2012: 11, 2014: 12, 2016: 13, 2017: 14, 2019: 15, 2022: 16, 2025: 17};
function sourceMajor(item) {
  const majors = [];
  for (const value of [item.reportedPatch, item.reportedVersion, item.version]) {
    const match = /^(\d{1,2})\./.exec(value || "");
    if (match) majors.push(Number(match[1]));
  }
  const year = /\b(2008|2012|2014|2016|2017|2019|2022|2025)\b/.exec(item.version || "");
  if (year) majors.push(sqlReleaseMajors[year[1]]);
  return majors.length ? Math.max(...majors) : undefined;
}
function sqlBuildLabel(build) {
  if (!build) return "Not recorded";
  const major = sourceMajor({version: build});
  const year = Object.keys(sqlReleaseMajors).find(year => sqlReleaseMajors[year] === major);
  return year ? `SQL Server ${year} (${build})` : build;
}
function populateUpgradeTargets(id) {
  const select = document.getElementById(id);
  select.replaceChildren();
  for (const profile of controller?.upgradeTargets || []) {
    const option = element("option", `${profile.label} (${profile.targetBuild})${profile.warning ? " - " + profile.warning : ""}`);
    option.value = profile.targetBuild;
    select.append(option);
  }
  select.value = controller?.targetBuild || "";
  if (!select.value || !select.children.length) throw new Error("No implemented target catalog is available. Reload configuration before creating a run.");
}
function updateWaveSelections() {
  const query = document.getElementById("wave-resource-search").value.trim().toLowerCase();
  let selected = 0;
  for (const entry of waveRows) {
    if (entry.select.value !== "") selected++;
    entry.row.hidden = !entry.search.includes(query);
    waveNames.forEach((input, index) => {
      entry.select.children[index + 1].textContent = `${index + 1}. ${input.value.trim() || "Unnamed wave"}`;
    });
  }
  document.getElementById("wave-selection-count").textContent =
    `${selected} actual engine instances selected across ${waveNames.length} ordered planning waves. Maximum 400 selected instances.`;
  document.getElementById("save-wave-plan").disabled = waveSaving || !controller?.targetBuild || !selected || selected > 400 ||
    !document.getElementById("wave-plan-name").value.trim() || waveNames.some(input => !input.value.trim());
}
function addPlanWave() {
  if (waveNames.length >= 20) return;
  const index = waveNames.length;
  const label = element("label", `Wave ${index + 1}`);
  const input = element("input", "", "inventory-search");
  input.value = `Wave ${index + 1}`;
  input.maxLength = 80;
  input.required = true;
  input.setAttribute("aria-label", `Name for wave ${index + 1}`);
  input.addEventListener("input", updateWaveSelections);
  label.append(input);
  document.getElementById("wave-name-list").append(label);
  waveNames.push(input);
  for (const entry of waveRows) {
    const option = element("option", `${index + 1}. ${input.value}`);
    option.value = String(index);
    entry.select.append(option);
  }
  document.getElementById("add-plan-wave").disabled = waveNames.length >= 20;
  updateWaveSelections();
}
async function openWavePlanner() {
  if (waveSaving) return;
  document.getElementById("wave-plan-dialog").showModal();
  document.getElementById("wave-plan-name").value = "";
  document.getElementById("wave-resource-search").value = "";
  document.getElementById("wave-plan-status").textContent = "Reading actual Azure Arc engine inventory...";
  document.getElementById("wave-name-list").replaceChildren();
  document.getElementById("wave-resource-list").replaceChildren();
  document.getElementById("save-wave-plan").disabled = true;
  waveNames = [];
  waveRows = [];
  try {
    populateUpgradeTargets("wave-plan-target");
    const inventory = discovery || await api("/api/discovery");
    discovery = inventory;
    const targetMajor = Number.parseInt(controller?.targetBuild, 10);
    for (const item of inventory.instances) {
      const major = sourceMajor(item);
      const newer = Boolean(major && targetMajor && major > targetMajor);
      const row = element("div", "", "wave-resource-row");
      const copy = element("div");
      const identity = `${item.host || item.name || "Server not reported"} / ${item.instanceName || "Instance not reported"}`;
      copy.append(element("b", identity), element("small", `${item.version || "Version not reported"} / ${item.reportedPatch || item.reportedVersion || "Build not reported"}`));
      if (newer) copy.append(element("small", "Newer source: a downgrade to this target cannot be planned."));
      else if (!major) copy.append(element("small", "Source version unknown. Server-side validation is required."));
      const select = element("select");
      select.setAttribute("aria-label", "Planning wave for " + identity);
      const unassigned = element("option", newer ? "Downgrade excluded" : "Not included");
      unassigned.value = "";
      select.append(unassigned);
      select.value = "";
      select.disabled = newer || !item.id || !controller?.targetBuild;
      select.addEventListener("change", updateWaveSelections);
      row.append(copy, select);
      waveRows.push({item, row, select, search: `${identity} ${item.version || ""} ${item.reportedVersion || ""} ${item.reportedPatch || ""}`.toLowerCase()});
      document.getElementById("wave-resource-list").append(row);
    }
    addPlanWave();
    addPlanWave();
    document.getElementById("wave-plan-status").textContent = inventory.instances.length ?
      `Inventory collected ${inventory.collectedAt ? new Date(inventory.collectedAt).toLocaleString() : "at an unreported time"}. Saving revalidates actual engine IDs and source versions. No execution is scheduled.` :
      "No Database Engine resources were returned. A plan needs actual selected instances.";
  } catch (error) { document.getElementById("wave-plan-status").textContent = error.message; }
}
function renderWavePlans() {
  const list = document.getElementById("wave-plan-list");
  list.replaceChildren();
  document.getElementById("wave-plans-status").textContent = wavePlans.length ?
    `${wavePlans.length} saved planning-only plans. No waves have been executed by this feature.` : "No rollout wave plans have been saved.";
  for (const plan of wavePlans) {
    const card = element("article", "", "wave-plan-card");
    card.append(element("h3", plan.name), element("p", `Planning only / target ${plan.targetBuild} / inventory ${plan.inventoryCollectedAt ? new Date(plan.inventoryCollectedAt).toLocaleString() : "time not reported"}`));
    const waves = element("ol");
    for (const wave of plan.waves) {
      const targets = wave.targets || [];
      const item = element("li");
      item.append(element("b", `${wave.name}: ${targets.length} selected engine instances`));
      const details = element("details", "", "scope-details");
      details.append(element("summary", "Inspect selected instances"));
      for (const target of targets) details.append(element("p",
        `${target.server || target.host || target.name || target.id} / ${target.instance || target.instanceName || "Instance not reported"}${target.version ? " / " + target.version : ""}`));
      item.append(details);
      waves.append(item);
    }
    const raw = element("details", "", "scope-details");
    raw.append(element("summary", "Saved planning record"), element("pre", JSON.stringify(plan, null, 2)));
    card.append(waves, raw);
    list.append(card);
  }
}
async function loadWavePlans() {
  try {
    const result = await api("/api/wave-plans");
    wavePlans = result.plans;
    renderWavePlans();
  } catch (error) { document.getElementById("wave-plans-status").textContent = "Could not load wave plans: " + error.message; }
}
function busy() {
  const observation = connectivityViews.get(currentRun?.id);
  return Boolean(currentRun?.jobs?.some(job => job.status === "running" || (job.status === "uncertain" &&
    !(currentRun.upgradeContinuationResolved && job.id === currentRun.upgradeContinuation?.originalJobId))) ||
    [...diagnosticViews.values()].some(view => view.capturing) ||
    observation?.capturing || (observation?.data?.captureAllowed === false &&
      ["running", "uncertain"].includes(observation.data.latest?.status)));
}
function emptyDraft(run) {
  return Boolean(run?.stages && run.analysis && Array.isArray(run.jobs) &&
    !assessmentIntake.get(run.id)?.data?.uploads?.length &&
    !Object.keys(run.stages).length && !Object.keys(run.analysis).length && !run.jobs.length &&
    !["baseline", "media", "checkpoint", "recovery"].some(key => run[key]));
}
function stateTone(status) {
  if (["pass", "passed", "ready", "completed"].includes(status)) return "passed";
  if (["fail", "failed", "blocked"].includes(status)) return "failed";
  if (["running", "uncertain", "preparing"].includes(status)) return "pending";
  return "neutral";
}
function setBadge(node, label, status) {
  node.textContent = label;
  node.dataset.state = stateTone(status);
}
function evidenceValue(value) {
  return value === undefined || value === null ? "Not reported" :
    typeof value === "string" ? value : JSON.stringify(value);
}
function isPresentedEvidence(id) {
  return selectedStage !== "discover" || !["owned-lab", "arc-connected"].includes(id);
}
function appendChecks(container, checks, prefix) {
  for (const check of checks || []) {
    const resolved = selectedStage === "validate" && currentRun?.componentValidationResolved === true &&
      check.id === "component-test-acceptance";
    const status = resolved ? "pass" : check.status;
    const row = element("div", "", "evidence-row");
    row.id = prefix + check.id;
    const dot = element("span", status === "pass" ? "+" :
      ["fail", "failed", "blocked"].includes(status) ? "!" : "i", "evidence-dot");
    dot.dataset.state = stateTone(status);
    const copy = element("div", "", "evidence-copy");
    copy.append(element("b", check.id === "supported-external-dependencies" ?
      "SQL Server 2022 Hadoop external-source rule" : check.id.replaceAll("-", " ")), element("p",
      `Observed: ${evidenceValue(check.observed)}. Expected: ${evidenceValue(check.expected)}`));
    const badge = element("span", "", "evidence-status");
    setBadge(badge, resolved ? "Resolved by acceptance" : check.status, status);
    if (resolved) copy.append(element("p", "Current digest-bound component acceptance resolves the original gate. The original blocked result is retained in collected evidence.", "acceptance-resolution"));
    row.append(dot, copy, badge);
    container.append(row);
  }
}
function planOptionKey() {
  const assessment = currentRun?.stages?.assess;
  return JSON.stringify([currentRun?.id, currentRun?.targetBuild, assessment?.status, assessment?.finished]);
}
async function loadPlanOptions(force = false) {
  if (!currentRun) return;
  const key = planOptionKey();
  if (planOptions.get(key)?.status === "loading" || (!force && planOptions.has(key))) return;
  const id = currentRun.id;
  planOptions.set(key, {status: "loading"});
  try {
    const result = await api(`/api/runs/${encodeURIComponent(id)}/plan-options`);
    planOptions.set(key, {status: "completed", result});
  } catch (error) { planOptions.set(key, {status: "failed", error: error.message}); }
  if (selectedStage === "plan" && planOptionKey() === key) selectStage("plan");
}
function appendDemoChangePlan(container) {
  const plan = element("details", "", "demo-change-plan");
  plan.id = "demo-change-plan";
  plan.open = collectedViews.get(stageViewKey() + ":demo-plan")?.open ?? true;
  plan.append(element("summary", "Demo change plan"),
    element("p", "Illustrative scheduling, ownership and planning assumptions only. These are not collected facts, execution results or approvals. This UI-only scenario is not sent to the expert; the expert uses recorded evidence.", "demo-plan-label"));
  const intent = currentRun?.stages?.plan?.details;
  const facts = element("dl", "", "inventory-facts");
  for (const [label, value] of [
    ["Selected target", `${currentRun?.targetBuild || "Not recorded"}. Chosen when the draft was created, before Assess, and immutable. Choosing an implemented target does not certify compatibility.`],
    ["Method", intent?.method ? `Recorded intent: ${intent.method}.` :
      "No method has been recorded. The configured demo path is an in-place Database Engine upgrade, not an observed execution."],
    ["Demo path and rationale", "In-place on the existing VM / default instance: SQL Setup, then CU servicing only for a patched target. Illustrative choice for a single disposable instance: preserve identity and avoid application repointing. Suitability for another workload is not established."],
    ["Alternative", "Side-by-side: a new instance plus data migration and application repointing. Requires a separate executor that is not implemented. Neither alternative comparison nor reference target options prove all paths are validated."],
    ["Execution and media", "Arc Run Command delivers the script. The VM downloads the ISO and any selected CU directly from Microsoft over HTTPS. Prepare verifies signatures and records hashes; Upgrade runs SQL Setup and, only when selected, CU servicing locally. This describes the workflow, not evidence that these steps completed."],
    ["Illustrative schedule", "Next maintenance window; reserve 2 hours for planning purposes. This is an estimate, not measured duration or a booked window."],
    ["Illustrative responsibilities", "DBA team: SQL checks, backup/recovery rehearsal and change execution. Infrastructure team: original-version recovery capacity and installation media. Application owner: application acceptance. Operator approval is still required; no CAB approval is claimed."],
    ["Preconditions", "Verified pre-upgrade backups, original-version recovery capacity, required keys, trusted installation media and a rehearsed restore plan. Missing evidence remains a recovery gap."],
    ["Actual backup record", `${(currentRun?.baseline?.backups || currentRun?.stages?.prepare?.details?.baseline?.backups || []).length} backup file records. Inspect verification, source version, paths and gaps in Backup-based recovery evidence. A test restore has not been exercised.`],
    ["Rollback intent", "Rebuild or provision an original-version compatible SQL instance and restore PRE-upgrade backups plus required logins, Agent jobs, configuration and TDE certificates/private keys where applicable. In-place major-version downgrade is unsupported. This manual procedure is not implemented or tested by the prototype."],
    ["Acceptance intent", "Verify the target engine build, integrity, row hashes and instance preservation. Application and performance acceptance remain separate and pending until their own evidence is supplied."],
    ["Approval boundary", "A historical Plan status of passed records configuration, not approval of a complete change plan. Recorded facts and raw Plan intent remain separate below."]
  ]) facts.append(element("dt", label), element("dd", value));
  plan.append(facts);
  container.append(plan);
}
function appendPlanSummary(container) {
  const summary = element("section", "", "plan-summary");
  appendDemoChangePlan(summary);
  summary.append(element("h3", "Plan inputs and intent"));
  const assessment = currentRun?.stages?.assess;
  const observed = assessment?.details?.observed || {};
  const path = assessment?.checks?.find(check => check.id === "supported-engine-path")?.observed;
  const intent = currentRun?.stages?.plan?.details;
  const facts = element("dl", "", "inventory-facts");
  for (const [label, value] of [
    ["Assessment status", assessment?.status],
    ["Assessment record time", assessment?.finished || assessment?.started],
    ["Observed source build", observed.version || path?.version],
    ["Observed source edition", observed.edition || path?.edition],
    ["Observed operating system", observed.os],
    ["Observed topology", observed.clustered !== undefined || observed.hadr !== undefined ?
      {clustered: observed.clustered, hadr: observed.hadr} : undefined],
    ["Collection provenance", observed.arcCommand || assessment?.details?.arcCommand ?
      `Arc Run Command (PowerShell / SQL): ${observed.arcCommand || assessment.details.arcCommand}` : "Not recorded"],
    ["Selected configured target", currentRun?.targetBuild]
  ]) facts.append(element("dt", label), element("dd", evidenceValue(value)));
  summary.append(facts, element("p", "The selected target and target-build check record configuration, not target compatibility approval. Factory readiness rules and native Setup prerequisites remain separate.", "inventory-caption"));
  summary.append(element("p", "A historical Plan status of passed means configuration was recorded, not that a complete change plan was approved. Missing ownership, risk or rollback evidence remains unknown.", "inventory-caption"));
  if (assessment?.checks?.length) {
    const checks = element("details", "", "scope-details");
    checks.id = "plan-assessment-checks";
    checks.open = collectedViews.get(stageViewKey() + ":assessment-checks")?.open || false;
    checks.append(element("summary", `Observed assessment checks (${assessment.checks.length})`));
    appendChecks(checks, assessment.checks, "plan-assess-check-");
    summary.append(checks);
  } else summary.append(element("p", "No observed assessment checks have been recorded for this run.", "inventory-caption"));
  summary.append(element("h3", "Recorded plan intent"));
  if (!intent) summary.append(element("p", "No Plan stage has been recorded. No method, outage or acceptance decision is assumed.", "inventory-caption"));
  else {
    const plan = element("dl", "", "inventory-facts");
    for (const [label, value] of [
      ["Method", intent.method], ["Instance", intent.instance], ["Compatibility intent", intent.compatibility],
      ["Outage intent", typeof intent.outage === "string" && /checkpoint|snapshot|disk|reset/i.test(intent.outage) ?
        "No customer maintenance window was recorded; internal executor settings are not a customer recovery plan." : intent.outage]
    ]) plan.append(element("dt", label), element("dd", evidenceValue(value)));
    for (const [label, value] of Object.entries(intent.acceptance || {}))
      plan.append(element("dt", "Acceptance: " + label), element("dd", evidenceValue(value)));
    summary.append(plan, element("p", "These are recorded intentions and acceptance boundaries, not successful execution or validation results.", "inventory-caption"));
  }
  summary.append(element("p", "Recovery requires pre-upgrade backups and an original-version rebuild/restore runbook. Inspect Backup-based recovery evidence above. RESTORE VERIFYONLY is not an exercised restore.", "inventory-caption"),
    element("p", "SSMS Upgrade Assessment: no validated report. Uploaded JSON awaits format-and-scope validation; SSMS execution and installation are not verified. TDE recoverability checks are factory policy, not SSMS or native Setup output.", "inventory-caption"));
  summary.append(element("h3", "Target reference options"));
  const options = currentRun ? planOptions.get(planOptionKey()) : undefined;
  if (options?.error) summary.append(element("p", options.error, "inventory-error"));
  if (options?.result) {
    const list = element("ul", "", "plan-reference-options");
    for (const candidate of options.result.candidates || []) {
      const item = element("li");
      item.append(element("b", candidate.label + (candidate.id === options.result.selectedCandidateId ? " / configured selection" : "")),
        element("p", `${candidate.targetBuild ? "Build " + candidate.targetBuild + ". " : ""}${candidate.executionAvailable ? "Native execution path available; readiness checks and approval still apply." : "Reference only; execution unavailable."}`));
      const eligibility = element("dl", "", "inventory-facts");
      for (const [label, value] of Object.entries(typeof candidate.eligibility === "object" && candidate.eligibility ?
        candidate.eligibility : {eligibility: candidate.eligibility}))
        eligibility.append(element("dt", label.replace(/([a-z])([A-Z])/g, "$1 $2")), element("dd", evidenceValue(value)));
      item.append(eligibility);
      for (const requirement of candidate.requirements || []) item.append(element("p", requirement, "inventory-caption"));
      for (const id of candidate.knowledgeIds || []) {
        const link = element("a", id, "source-link");
        link.href = "/knowledge/" + encodeURIComponent(id);
        link.target = "_blank";
        link.rel = "noopener";
        item.append(link);
      }
      list.append(item);
    }
    summary.append(list);
    if (options.result.notice) summary.append(element("p", options.result.notice, "inventory-caption"));
  } else if (!options?.error) summary.append(element("p", currentRun ?
    "Loading server-supplied reference options. No target choices are assumed." :
    "Select a recorded run to inspect its configured target and server-supplied reference options.", "inventory-caption"));
  summary.append(element("p", "Reference options are read-only. This view cannot edit a recorded target or make an unverified path executable.", "inventory-caption"));
  if (currentRun) {
    const refresh = element("button", "Refresh reference options", "knowledge-button");
    refresh.type = "button";
    refresh.disabled = options?.status === "loading";
    refresh.addEventListener("click", () => loadPlanOptions(true));
    summary.append(refresh);
  }
  const recommendation = expertAnswers.get(expertKey())?.result || currentRun?.analysis?.plan?.result;
  const adviceStatus = element("p", recommendation ?
    "Actual Plan expert advice is displayed in the SQL Upgrade expert panel with its supplied context and citations." :
    "No Plan expert recommendation has been collected. Tool names alone are not assessment output.", "inventory-caption");
  adviceStatus.id = "plan-advice-status";
  summary.append(adviceStatus);
  const recommend = element("button", "Recommend targets", "knowledge-button");
  recommend.id = "plan-recommend-targets";
  recommend.type = "button";
  recommend.addEventListener("click", () => askExpert("Recommend target versions using this run's actual assessment evidence, recorded plan intent and the knowledge pack. Distinguish the configured demo target from conditional reference options, explain missing target-specific checks, and do not infer SSMS execution or compatibility approval."));
  summary.append(recommend);
  container.append(summary);
}
function renderRecovery() {
  const panel = document.getElementById("recovery-panel");
  panel.hidden = !currentRun || isAssessmentCase(currentRun);
  const evidence = document.getElementById("recovery-evidence");
  evidence.replaceChildren();
  if (!currentRun || isAssessmentCase(currentRun)) return;
  const baseline = currentRun.baseline || currentRun.stages?.prepare?.details?.baseline || {};
  const backups = Array.isArray(baseline.backups) ? baseline.backups : [];
  const verified = backups.filter(backup => backup.verifyOnly === true).length;
  setBadge(document.getElementById("backup-state"), `Backups: ${backups.length} recorded / ${verified} VERIFYONLY`,
    backups.length && verified === backups.length ? "passed" : undefined);
  setBadge(document.getElementById("restore-test-state"), "Test restore: Not exercised", "uncertain");
  const facts = element("dl", "", "inventory-facts");
  for (const [label, value] of [
    ["Recorded baseline source", baseline.serverName || currentRun.source],
    ["Source engine build at baseline", baseline.version],
    ["Baseline evidence collected (UTC), not individual backup time", baseline.collectedAt],
    ["Baseline Arc command", baseline.arcCommand], ["Baseline artifact", baseline.artifact],
    ["Baseline artifact SHA256", baseline.sha256]
  ]) facts.append(element("dt", label), element("dd", String(value ?? "Not captured")));
  evidence.append(facts, element("p", "RESTORE VERIFYONLY checks are backup verification, not a database test restore. No actual backup-restore test is recorded by this prototype.", "inventory-caption"));
  if (!backups.length) evidence.append(element("p", "Pre-upgrade backup evidence: Not captured. No verified files, backup coverage or recovery readiness are assumed.", "inventory-caption"));
  else {
    const scroll = element("div", "", "inventory-table-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("aria-label", "Recorded pre-upgrade backup files");
    const table = element("table", "", "inventory-table");
    table.append(element("caption", "Actual recorded backup rows. Source build is baseline evidence, not a parsed backup-header version."));
    const head = element("thead");
    const headings = element("tr");
    for (const label of ["Database", "Source build (baseline)", "Backup header version", "Backup time (UTC)",
      "Recorded backup path", "Bytes", "RESTORE VERIFYONLY", "Per-file CHECKSUM result"])
      headings.append(element("th", label));
    head.append(headings); table.append(head);
    const rows = element("tbody");
    for (const backup of backups) {
      const row = element("tr");
      for (const value of [backup.database, baseline.version, "Not captured", "Not captured",
        backup.file, backup.bytes, backup.verifyOnly === true ? "Recorded successful" :
          backup.verifyOnly === false ? "Recorded failed" : "Not captured", "Not captured"])
        row.append(element("td", String(value ?? "Not captured")));
      rows.append(row);
    }
    table.append(rows); scroll.append(table); evidence.append(scroll);
    if (backups.some(backup => /^[cC]:\\/.test(backup.file || "")))
      evidence.append(element("p", "One or more recorded backup files are on source C:. These are not verified off-host copies.", "inventory-caption"));
  }
  evidence.append(element("p", "Recovery gaps: off-host copies, retention, complete differential/log chains, approved RPO/RTO, original-version recovery capacity/media and TDE certificate/private-key escrow are not verified. Per-file backup headers, capture times and CHECKSUM results are not separately recorded in the existing backup rows.", "inventory-caption"));
  const runbook = element("details", "", "scope-details");
  runbook.append(element("summary", "DBA manual recovery runbook / not implemented or tested"));
  const steps = element("ol");
  for (const step of [
    "In-place SQL Server major-version downgrade is unsupported. Provision or rebuild an ORIGINAL-version compatible instance; prefer the exact source build when restoring system databases.",
    "Restore PRE-upgrade full backups and the differential/log chain where available to the approved RPO. A post-upgrade SQL Server 2022 backup cannot restore to SQL Server 2019.",
    "Restore required logins/SIDs, SQL Agent jobs, instance configuration and TDE certificates/private keys where applicable. Verify key availability and database/system-database compatibility before restore.",
    "Run DBCC CHECKDB, application and reconnect/authentication validation before cutover. Obtain DBA/application-owner acceptance and measure recovery time.",
    "Rehearse this procedure before relying on it. Manual database restore is not implemented or exercised by this prototype; no automatic recovery action or successful restore is claimed."
  ]) steps.append(element("li", step));
  runbook.append(steps); evidence.append(runbook);
}
async function loadConnectivity(runId, capture = false) {
  const state = connectivityViews.get(runId) || {};
  if (state.loading) return;
  connectivityViews.set(runId, state);
  state.error = undefined;
  if (capture && (!state.data?.captureAllowed ||
      (currentRun?.id === runId && (busy() || isAssessmentCase(currentRun))))) {
    state.error = state.data?.unavailableReason || "Current connectivity capture is unavailable for this record.";
    if (currentRun?.id === runId && selectedStage === "plan") renderRun();
    return;
  }
  state.loading = true;
  state.capturing = capture;
  if (currentRun?.id === runId && selectedStage === "plan") renderRun();
  try {
    const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/connectivity${capture ? "/capture" : ""}`,
      capture ? {method: "POST", headers: {"Content-Type": "application/json",
        "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content}, body: "{}"} : {});
    const result = await response.json();
    const envelope = result && Object.hasOwn(result, "latest") && typeof result.captureAllowed === "boolean";
    if (envelope) state.data = result;
    if (!response.ok)
      throw new Error(result.error || result.latest?.message || `Connectivity request failed (${response.status}).`);
    if (!envelope) throw new Error("The controller did not return a connectivity evidence envelope.");
  } catch (error) { state.error = error.message; }
  finally {
    state.loading = false;
    state.capturing = false;
    if (currentRun?.id === runId && selectedStage === "plan") renderRun();
  }
}
function appendRecoveryReadiness(container) {
  if (currentRun?.kind !== "target-instance-upgrade-v1") return;
  const panel = element("section", "", "recovery-readiness inventory-card");
  panel.append(element("h3", "Backup-based recovery readiness"),
    element("p", "Selected-server runs do not create or restore a disposable VM checkpoint. Before upgrading, record evidence for off-host pre-upgrade backups, an original-version restore rehearsal, key recovery and an approved DBA failback plan. References are operator attestations, not automated verification.", "inventory-caption"));
  const protection = currentRun.infrastructureProtection;
  const infrastructure = element("details");
  infrastructure.append(element("summary", "Operator-provided infrastructure protection / supplementary only"),
    element("p", "Capture, power management and reset are external operator procedures, never controller actions. A snapshot is not SQL backup restoration, off-host protection or post-write failback acceptance. Missing or stale evidence is unknown; inspect freshness before use.", "inventory-caption"));
  if (protection) {
    const facts = element("dl", "", "inventory-facts");
    for (const field of ["actor", "changeReference", "capturedAt", "verifiedAt", "protectedScope",
      "evidenceReference", "evidenceSha256", "limitations", "recoveryProcedure", "verification"])
      facts.append(element("dt", field), element("dd", protection[field] || "Unknown"));
    infrastructure.append(facts);
  } else infrastructure.append(element("p", "Not recorded. Operators may attach exact-target evidence using the infrastructure-protection API; this does not replace the required SQL recovery readiness below.", "inventory-caption"));
  panel.append(infrastructure);
  const runId = currentRun.id;
  if (!recoveryReadinessViews.has(runId)) recoveryReadinessViews.set(runId, {values: {}});
  const state = recoveryReadinessViews.get(runId);
  if (currentRun.stages?.prepare?.status !== "passed") {
    panel.append(element("p", "Complete Prepare before recording recovery readiness.", "inventory-caption"));
    container.append(panel);
    return;
  }
  const fields = [
    ["backupEvidence", "Off-host pre-upgrade backup evidence"],
    ["restoreTestEvidence", "Original-version restore rehearsal evidence"],
    ["keyRecoveryEvidence", "Key/credential recovery evidence (or explicit not-applicable explanation)"],
    ["recoveryPlan", "Approved DBA failback runbook and RPO/RTO/data-loss acceptance"]
  ];
  if (currentRun.recoveryReadiness) {
    panel.append(element("p", "Recovery readiness recorded by the operator. This does not claim that the factory performed a restore.", "inventory-caption"));
    const facts = element("dl", "", "inventory-facts");
    for (const [field, title] of fields)
      facts.append(element("dt", title), element("dd", currentRun.recoveryReadiness[field] || "Not recorded"));
    panel.append(facts);
  } else if (currentRun.archived || currentRun.previewSnapshot || currentRun.stages?.upgrade) {
    panel.append(element("p", "Recovery readiness cannot be added to archived/snapshot runs or after an Upgrade attempt.", "inventory-caption"));
  } else {
    const form = element("form");
    for (const [field, title] of fields) {
      const label = element("label", title, "inventory-search-label");
      label.htmlFor = `recovery-${field}`;
      const input = element("textarea", "", "inventory-search");
      input.id = label.htmlFor;
      input.required = true;
      input.maxLength = 2000;
      input.rows = 2;
      input.value = state.values[field] || "";
      input.disabled = Boolean(state.saving);
      input.addEventListener("input", () => { state.values[field] = input.value; });
      form.append(label, input);
    }
    const label = element("label", "", "inventory-caption");
    const approved = element("input");
    approved.type = "checkbox";
    approved.required = true;
    approved.checked = Boolean(state.approved);
    approved.disabled = Boolean(state.saving);
    approved.addEventListener("change", () => { state.approved = approved.checked; });
    label.append(approved, element("span", " I confirm these references describe the selected server's recovery readiness. Do not enter credentials or secrets."));
    const feedback = element("p", state.error || "", state.error ? "inventory-error" : "inventory-caption");
    feedback.setAttribute("role", "status");
    const save = element("button", state.saving ? "Recording..." : "Record recovery readiness", "knowledge-button");
    save.type = "submit";
    save.disabled = Boolean(state.saving) || busy();
    form.append(label, feedback, save);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (state.saving || busy() || !approved.checked || fields.some(([field]) => !state.values[field]?.trim())) return;
      state.saving = true;
      state.error = undefined;
      save.disabled = true;
      try {
        const request = {approved: true};
        for (const [field] of fields) request[field] = state.values[field].trim();
        const updated = await api(`/api/runs/${encodeURIComponent(runId)}/recovery-readiness`, request);
        if (currentRun?.id === runId) currentRun = {...currentRun, ...updated};
      } catch (error) { state.error = error.message; }
      finally {
        state.saving = false;
        if (currentRun?.id === runId) selectStage(selectedStage);
      }
    });
    panel.append(form);
  }
  container.append(panel);
}
function appendConnectivityControls(container) {
  const panel = element("section", "", "plan-summary connectivity-controls");
  panel.id = "current-connectivity";
  panel.append(element("h3", "Current connectivity / separate observation"),
    element("p", "Explicit read-only SQL DMV snapshot of established connections, not failed attempts or hourly Arc history. It may be post-upgrade and never fills a missing pre-upgrade baseline. This separate snapshot is not supplied to the expert in this view.", "inventory-caption"));
  const runId = currentRun?.id;
  if (!runId || isAssessmentCase(currentRun)) {
    panel.append(element("p", isAssessmentCase(currentRun) ?
      "Imported assessment cases cannot capture live connections. No current snapshot is attached." :
      "Select a recorded pilot run to inspect separately saved observations.", "inventory-caption"));
    container.append(panel);
    return;
  }
  const state = connectivityViews.get(runId);
  const load = element("button", state?.loading ? "Processing connectivity request..." : "Load saved current observation", "knowledge-button");
  load.disabled = Boolean(state?.loading);
  load.addEventListener("click", () => loadConnectivity(runId));
  panel.append(load);
  if (state?.error) panel.append(element("p", state.error, "inventory-error"));
  if (state?.data) {
    if (state.data.notice) panel.append(element("p", state.data.notice, "inventory-caption"));
    const capture = element("button", "Capture current SQL connections", "knowledge-button");
    capture.id = "capture-connectivity";
    capture.disabled = state.loading || busy() || !state.data.captureAllowed;
    capture.addEventListener("click", () => loadConnectivity(runId, true));
    panel.append(capture);
    if (busy() || !state.data.captureAllowed) panel.append(element("p",
      state.data.unavailableReason || "Native work is running or uncertain; no current snapshot can be requested.", "inventory-caption"));
    const latest = state.data.latest;
    if (!latest) panel.append(element("p", "Not captured. No current snapshot is saved for this run.", "inventory-caption"));
    else {
      const facts = element("dl", "", "inventory-facts");
      for (const [label, value] of [["Capture status", latest.status], ["Source host", latest.sourceHost],
        ["Requested UTC", latest.requestedAtUtc], ["Finished UTC", latest.finishedAtUtc],
        ["Timing relation to upgrade", latest.relationToUpgrade]])
        facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
      panel.append(facts);
      if (latest.message) panel.append(element("p", latest.message,
        ["failed", "uncertain"].includes(latest.status) ? "inventory-error" : "inventory-caption"));
      if (latest.provenance) {
        const provenance = element("details", "", "scope-details");
        provenance.append(element("summary", "Current capture provenance"),
          element("pre", JSON.stringify(latest.provenance, null, 2), "collected-record"));
        panel.append(provenance);
      }
    }
  } else panel.append(element("p", "Not loaded in this view. No snapshot is captured automatically.", "inventory-caption"));
  container.append(panel);
}
async function loadDiagnostics(runId, capture = false) {
  const state = diagnosticViews.get(runId) || {};
  if (state.loading || (capture && !state.data?.captureAllowed)) return;
  state.loading = true;
  state.capturing = capture;
  state.error = undefined;
  diagnosticViews.set(runId, state);
  if (currentRun?.id === runId && selectedStage === "upgrade") renderRun();
  try {
    const path = `/api/runs/${encodeURIComponent(runId)}/diagnostics`;
    const response = capture ? await fetch(path + "/capture", {
      method: "POST", headers: {"Content-Type": "application/json",
        "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content},
      body: "{}"
    }) : undefined;
    const data = response ? await response.json() : await api(path);
    if (response && !response.ok && !data?.status)
      throw new Error(data?.error || `Read-only diagnostic capture failed (${response.status}).`);
    if (!data || !["available", "partial", "empty", "unavailable", "not_applicable"].includes(data.status) ||
        !Array.isArray(data.jobs) || data.jobs.some(job => !job || typeof job !== "object") ||
        !Array.isArray(data.artifacts) || !Array.isArray(data.errors) ||
        data.artifacts.some(artifact => !artifact || typeof artifact.id !== "string" ||
          typeof artifact.name !== "string" || typeof artifact.text !== "string"))
      throw new Error("The diagnostics response is not a recognized evidence record. Previously loaded evidence was not replaced.");
    state.data = data;
    state.loadedAt = new Date().toISOString();
    if (response && !response.ok)
      throw new Error(`Read-only diagnostic capture failed (${response.status}). Inspect the returned evidence and errors below; no retry was submitted.`);
  } catch (error) { state.error = error.message; }
  finally {
    state.loading = false;
    state.capturing = false;
    if (currentRun?.id === runId && selectedStage === "upgrade") renderRun();
  }
}
function appendUpgradeDiagnostics(container) {
  const panel = element("details", "", "assessment-intake scope-details");
  panel.id = "upgrade-diagnostics";
  panel.open = collectedViews.get(stageViewKey() + ":diagnostics")?.open ??
    (currentRun?.stages?.upgrade?.status !== "passed" && !currentRun?.upgradeContinuationResolved);
  panel.append(element("summary", "DBA diagnostics / recorded Upgrade evidence"),
    element("p", "Controller and Arc Run Command wrapper outcomes are separate from SQL Server Setup. A wrapper exit code is not a SQL Setup exit code. Setup exit 3010 means a restart is required; it does not by itself prove the controller succeeded, CU servicing completed or the target build was validated. Viewing evidence does not retry Setup or issue a VM command.", "inventory-caption"));
  if (isAssessmentCase(currentRun)) {
    panel.append(element("p", "Native Upgrade diagnostics are not applicable to this imported assessment case. No log collection or native execution controls are available.", "inventory-caption"));
    container.append(panel);
    return;
  }
  const runId = currentRun?.id;
  const state = diagnosticViews.get(runId);
  if (runId) {
    const load = element("button", state?.loading ? "Loading recorded diagnostics..." : "Load recorded diagnostics", "knowledge-button");
    load.disabled = Boolean(state?.loading);
    load.addEventListener("click", () => loadDiagnostics(runId));
    panel.append(load);
  }
  if (state?.error) panel.append(element("p", state.error, "inventory-error"));
  if (state?.data && state.error)
    panel.append(element("p", "The most recently available evidence is retained below; the latest request did not complete successfully.", "inventory-caption"));
  const data = state?.data;
  if (data) {
    const badge = element("span", "", "chip");
    setBadge(badge, `Diagnostic evidence: ${data.status}`,
      data.status === "partial" ? "uncertain" : data.status === "unavailable" ? "failed" : undefined);
    panel.append(badge);
    panel.append(element("p", `Loaded into this view (UTC): ${state.loadedAt}. Diagnostic controller rows are a manual snapshot, not automatically refreshed by run polling.`, "inventory-caption"));
    if (data.notice) panel.append(element("p", data.notice, "inventory-caption"));
    const capture = element("button", state.capturing ? "Collecting read-only postmortem..." : "Collect read-only postmortem", "knowledge-button");
    capture.disabled = state.loading || data.captureAllowed !== true;
    capture.addEventListener("click", () => loadDiagnostics(runId, true));
    panel.append(capture,
      element("p", "Manual capture requests a fixed read-only diagnostic collector. It does not retry SQL Setup, release execution leases or approve native continuation.", "inventory-caption"));
    if (data.captureAllowed !== true)
      panel.append(element("p", data.unavailableReason || "Read-only capture eligibility has not been supplied by this service.", "inventory-caption"));
    for (const error of data.errors || []) panel.append(element("p", String(error), "inventory-error"));
    if (data.truncated)
      panel.append(element("p", "The diagnostic evidence is bounded or incomplete. Missing output is not proof of clean logs.", "inventory-error"));
  } else panel.append(element("p", "Saved logs have not been loaded in this view. No logs are collected or loaded automatically.", "inventory-caption"));
  const upgrade = currentRun?.stages?.upgrade;
  const jobs = data?.jobs || (currentRun?.jobs || []).filter(job => job.action === "upgrade");
  const journal = element("details", "", "scope-details");
  const journalKey = stageViewKey() + ":diagnostic-journal";
  const journalView = collectedViews.get(journalKey) || {open: false};
  collectedViews.set(journalKey, journalView);
  journal.open = journalView.open;
  journal.append(element("summary", `Controller journal (${jobs.length} recorded actions, not SQL Setup statuses)`));
  journal.addEventListener("toggle", () => { journalView.open = journal.open; });
  for (const job of jobs) {
    const facts = element("dl", "", "inventory-facts");
    for (const [label, value] of [["Controller job", job.id], ["Controller action", job.action], ["Controller status", job.status],
      ["Controller started (UTC)", job.started], ["Controller finished (UTC)", job.finished]])
      facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
    journal.append(facts);
    if (data && job.error) journal.append(element("p", String(job.error), "inventory-error"));
  }
  if (jobs.length) panel.append(journal);
  for (const [label, result, exitField] of [
    ["Engine Setup", upgrade?.engineSetup || upgrade?.details?.engineSetup, "setupExit"],
    ["CU servicing", upgrade?.servicing || upgrade?.details?.servicing, "patchExit"]
  ]) {
    if (!result) continue;
    panel.append(element("h3", label));
    if (result.status === "not-required") {
      panel.append(element("p", "No CU was selected for this RTM target; no servicing command was required.", "inventory-caption"));
      continue;
    }
    const facts = element("dl", "", "inventory-facts");
    for (const [name, value] of [["Recorded exit code", result[exitField]],
      ["Recorded restart required", result.restartRequired], ["Source host", result.host],
      ["Arc command", result.arcCommand], ["Collected (UTC)", result.collectedAt],
      ["Artifact", result.artifact], ["SHA256", result.sha256]])
      facts.append(element("dt", name), element("dd", String(value ?? "Not recorded")));
    panel.append(facts);
  }
  const postmortems = currentRun?.postmortems || [];
  if (postmortems.length) {
    const decisions = element("details", "", "scope-details");
    const deferred = postmortems.filter(record => record.status === "deferred").length;
    decisions.append(element("summary", `Automatic postmortem collection decisions (${postmortems.length} recorded, ${deferred} deferred)`),
      element("p", "These are collection outcomes, not SQL Setup or Upgrade outcomes. Deferred collection means no competing diagnostic VM command was submitted when the original remote execution was unverified.", "inventory-caption"));
    for (const record of postmortems) {
      const badge = element("span", "", "chip");
      setBadge(badge, `Postmortem collection: ${record.status || "Not recorded"}`,
        record.status === "deferred" ? "uncertain" : record.status);
      decisions.append(badge);
      const facts = element("dl", "", "inventory-facts");
      for (const [label, value] of [["After operation", record.operation], ["Decision recorded (UTC)", record.recordedAt],
        ["Original Arc command", record.originalArcCommand], ["Original wrapper state", record.originalExecutionState],
        ["Postmortem Arc command", record.arcCommand], ["Retained artifact", record.artifact], ["SHA256", record.sha256]])
        facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
      decisions.append(facts);
      if (record.reason) decisions.append(element("p", String(record.reason), "inventory-caption"));
      if (record.error) decisions.append(element("p", evidenceValue(record.error), "inventory-error"));
    }
    panel.append(decisions);
  }
  if (!jobs.length && !upgrade?.engineSetup && !upgrade?.details?.engineSetup && !upgrade?.servicing &&
      !upgrade?.details?.servicing)
    panel.append(element("p", "No recorded controller Upgrade job or Setup/CU result is available for this run.", "inventory-caption"));
  const artifacts = data?.artifacts || [];
  if (data && !artifacts.length)
    panel.append(element("p", "No diagnostic log artifact was returned. Logs may be absent, unavailable or not captured; this is not a clean-log result.", "inventory-caption"));
  if (artifacts.length && !state.artifactViews) state.artifactViews = new Map();
  if (artifacts.length > 20)
    panel.append(element("p", `Showing the first 20 of ${artifacts.length} returned diagnostic artifacts. This view does not show the entire returned list.`, "inventory-caption"));
  for (const artifact of artifacts.slice(0, 20)) {
    const view = state.artifactViews.get(artifact.id) || {open: false, top: 0, left: 0};
    state.artifactViews.set(artifact.id, view);
    const details = element("details", "", "assessment-upload-record");
    details.open = view.open;
    const kind = artifact.kind === "run_command" ? "Arc wrapper / Run Command stdout and stderr" :
      artifact.kind === "sql_setup_diagnostic" ? "SQL Setup / Summary, Detail and process capture" : "Recorded diagnostic artifact";
    details.append(element("summary", `${kind}: ${artifact.name}`));
    const facts = element("dl", "", "inventory-facts");
    for (const [label, value] of [["Artifact ID", artifact.id], ["Source artifact", artifact.name],
      ["Artifact kind", artifact.kind], ["Retrieved original SHA256", artifact.originalSha256],
      ["Redacted text SHA256 (full supplied text)", artifact.sha256], ["Recorded bytes", artifact.bytes],
      ["Redaction applied", artifact.redacted]])
      facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
    const text = typeof artifact.text === "string" ? artifact.text : "";
    const raw = element("pre", text.slice(0, 65536), "collected-record");
    details.append(facts, element("p", "Read-only redacted evidence. Wrapper execution output is not the SQL Setup result; inspect each captured source and UTC timestamp separately.", "inventory-caption"), raw);
    if (!text) details.append(element("p", "No display text was supplied for this artifact.", "inventory-error"));
    if (text.length > 65536)
      details.append(element("p", "This view shows the first 65,536 characters. Download the available redacted text for the remaining supplied content.", "inventory-caption"));
    const url = artifact.downloadUrl;
    if (typeof url === "string" && url.startsWith(`/api/runs/${encodeURIComponent(runId)}/diagnostics/`) &&
        /^[A-Za-z0-9_./-]+$/.test(url) && !url.includes("..")) {
      const download = element("a", "Download redacted diagnostic text (private)", "source-link");
      download.href = url;
      details.append(download);
    } else details.append(element("p", "A protected download URL for this run was not supplied.", "inventory-error"));
    details.addEventListener("toggle", () => { view.open = details.open; });
    raw.addEventListener("scroll", () => { view.top = raw.scrollTop; view.left = raw.scrollLeft; });
    panel.append(details);
    raw.scrollTop = view.top;
    raw.scrollLeft = view.left;
  }
  container.append(panel);
}
function loadSavedAssessmentEvidence() {
  const runId = currentRun?.id;
  if (!runId || selectedStage !== "assess") return;
  if (!assessmentIntake.has(runId)) void loadAssessmentIntake(runId);
  if (!isAssessmentCase(currentRun) && !bpaEvidence.has(runId)) void loadBpaEvidence(runId);
}
async function loadAssessmentIntake(runId) {
  const state = assessmentIntake.get(runId) || {};
  if (state.loading) return;
  state.loading = true;
  state.error = undefined;
  assessmentIntake.set(runId, state);
  try {
    state.data = await api(`/api/runs/${encodeURIComponent(runId)}/upgrade-assessment`);
    const known = state.data.knownScope;
    state.scope ||= {source: known?.targets?.[0]?.source || "", instance: known?.targets?.[0]?.instance || "",
      resourceId: known?.targets?.[0]?.resourceId || "",
      sourceBuild: known?.sourceBuild || "", targetBuild: known?.targetBuild || "", databases: ""};
  } catch (error) { state.error = error.message; }
  finally {
    state.loading = false;
    if (currentRun?.id === runId && selectedStage === "assess") renderRun();
  }
}
async function uploadAssessment(runId) {
  const state = assessmentIntake.get(runId);
  if (!state?.data?.uploadAllowed || state.loading) return;
  state.error = undefined;
  if (!state.file) state.error = "Choose a JSON file to upload.";
  else if (state.file.size > state.data.maxReportBytes) state.error = "Assessment JSON must be at most 1 MiB.";
  if (state.error) {
    if (currentRun?.id === runId && selectedStage === "assess") renderRun();
    return;
  }
  const scope = {...state.scope, databases: state.scope.databases.split(/\r?\n/).map(name => name.trim()).filter(Boolean)};
  if (!scope.sourceBuild) delete scope.sourceBuild;
  if (!scope.resourceId) delete scope.resourceId;
  const form = new FormData();
  form.append("report", state.file);
  form.append("scope", JSON.stringify(scope));
  state.loading = true;
  if (currentRun?.id === runId && selectedStage === "assess") renderRun();
  try {
    const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/upgrade-assessment`, {
      method: "POST", headers: {"X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content},
      body: form
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Upload failed (${response.status}).`);
    state.data.uploads = [result, ...(state.data.uploads || [])];
    state.file = undefined;
  } catch (error) { state.error = error.message; }
  finally {
    state.loading = false;
    if (currentRun?.id === runId && selectedStage === "assess") renderRun();
  }
}
function appendAssessmentReport(container, validation) {
  if (!validation) return;
  const section = element("section", "", "ssms-report-view");
  section.append(element("p", validation.formatRecognized ?
    "Observed SSMS SQL Server 2022 report format recognized. Full source/instance/database scope is not validated. Version compatibility: Not assessed." :
    "Report format is not recognized or original integrity could not be established. Version compatibility: Not assessed.", "inventory-caption"));
  const report = validation.report;
  if (report) {
    const facts = element("dl", "", "inventory-facts");
    for (const [label, value] of [["Report name", report.name], ["Reported report status", report.status],
      ["Reported started (exported offset)", report.startedOn], ["Reported ended (exported offset)", report.endedOn],
      ["Reported source platform", report.sourcePlatform], ["Reported target", report.targetPlatform],
      ["Target build/CU coverage", "Not established; SQL Server 2022 major release only"],
      ["Compatibility issues selected", report.evaluateCompatibilityIssues],
      ["Feature recommendations selected", report.evaluateFeatureRecommendations],
      ["Feature parity selected", report.evaluateFeatureParity],
      ["SSMS / assessment-engine version", report.provenance?.toolVersion ?? "Unknown; not established by this export"],
      ["Interpreted original SHA256", report.provenance?.originalSha256],
      ["Format recognizer (not tool version)", validation.recognizer],
      ["Reported recommendation items", report.reportedRecommendationCount],
      ["Current recognition derived (UTC)", validation.derivedAt]])
      facts.append(element("dt", label), element("dd", String(value ?? "Not reported")));
    section.append(facts);
    if (report.emptyCompatibilityResult)
      section.append(element("p", `Reported completed with no reported compatibility findings for ${report.databases.length} captured database row(s) and the SQL Server 2022 major target. This is not a compatibility pass, full-instance coverage or CU28 certification.`, "inventory-summary"));
    else section.append(element("p", "No zero-finding compatibility conclusion is made. Inspect reported completion, selected modes, recommendation counts and recognition limits.", "inventory-caption"));
    section.append(element("p", report.currencyNotice, "inventory-caption"));
    const coverage = report.coverage;
    if (coverage) {
      section.append(element("h4", "Database and workload coverage"));
      const coverageFacts = element("dl", "", "inventory-facts");
      for (const [label, names] of [
        ["Operator-declared databases (not verified selection)", coverage.operatorDeclaredDatabases],
        ["Reported completed database rows", coverage.completedDatabases],
        ["Reported partial database rows", coverage.partialDatabases],
        ["Reported failed database rows", coverage.failedDatabases],
        ["Declared databases without a reported result", coverage.declaredNotReported],
        ["Reported databases outside the declaration", coverage.reportedNotDeclared]])
        coverageFacts.append(element("dt", label),
          element("dd", names?.length ? names.join(", ") : "None listed"));
      coverageFacts.append(element("dt", "Skipped databases"),
        element("dd", "Unknown; absent rows are not verified skips"),
        element("dt", "Schema-only versus supplied-workload coverage"),
        element("dd", "Unknown; not established by this export"),
        element("dt", "Recommendation details"),
        element("dd", coverage.recommendationDetails === "not-inspected" ?
          "Not inspected; severity, category, affected objects and remediation are unvalidated" :
          "No items reported; this is not proof of complete assessment"));
      section.append(coverageFacts, element("p",
        "Database outcomes are reported claims, not independently verified coverage. Empty findings do not establish application, component or query coverage, and do not approve an upgrade.",
        "inventory-caption"));
    }
    const tables = [
      ["Reported database results", ["Database", "Reported server", "Source build", "Edition", "Compatibility",
        "Size (MB)", "Reported status", "Recommendation count"], (report.databases || []).map(row => [
        row.name, row.serverName, row.sourceVersion, row.edition, row.compatibilityLevel, row.sizeMB,
        row.status, row.recommendationCount])],
      ["Reported server-instance results (endpoint aliases are not verified host/instance identity)",
        ["Reported endpoint", "Source build", "Reported status", "Recommendation count"],
        (report.serverInstances || []).map(row => [row.serverName, row.sourceVersion, row.status, row.recommendationCount])],
      ["Scope binding checks, not full scope validation", ["Field", "Binding status", "Reported", "Bound at upload"],
        (validation.bindings || []).map(row => [row.field, row.status, evidenceValue(row.reported), evidenceValue(row.bound)])]
    ];
    for (const [caption, labels, rows] of tables) {
      const scroll = element("div", "", "inventory-table-scroll");
      scroll.tabIndex = 0;
      scroll.setAttribute("aria-label", caption);
      const table = element("table", "", "inventory-table");
      table.append(element("caption", caption));
      const head = element("thead"), headings = element("tr"), body = element("tbody");
      for (const label of labels) headings.append(element("th", label));
      head.append(headings); table.append(head);
      for (const values of rows) {
        const row = element("tr");
        for (const value of values) row.append(element("td", String(value ?? "Not reported")));
        body.append(row);
      }
      table.append(body); scroll.append(table); section.append(scroll);
    }
  }
  const issues = element("ul", "", "report-validation-issues");
  for (const issue of validation.issues || []) issues.append(element("li", String(issue)));
  section.append(issues, element("p", "This read-derived interpretation does not rewrite the original upload, its declared coverage, the factory readiness policy/checks or the run verdict. Reported findings are not supplied as validated expert evidence.", "inventory-caption"));
  container.append(section);
}
function appendAssessmentIntake(container) {
  const panel = element("details", "", "assessment-intake scope-details");
  panel.id = "upgrade-assessment-intake";
  panel.open = collectedViews.get(stageViewKey() + ":intake")?.open ?? true;
  panel.append(element("summary", "SSMS Upgrade Assessment JSON intake"),
    element("p", "Version compatibility: Not assessed", "inventory-summary"),
    element("p", "Saved private uploads load automatically; no reupload is needed. One observed SSMS SQL Server 2022 export format is recognized conservatively. Well-formed JSON alone is not a recognized SSMS report. Reported completion or zero findings cannot complete stages, approve an upgrade or establish current configuration, full scope or target CU/build compatibility.", "inventory-caption"));
  const runId = currentRun?.id;
  if (isAssessmentCase(currentRun)) {
    panel.append(element("p", "Appended external evidence only. The synthetic example can retain a manually supplied SSMS report without changing its original readiness policy, recorded checks or verdict. This does not enable native execution, BPA collection or live capture.", "inventory-caption"));
  }
  if (!runId) {
    panel.append(element("p", "Select a run to bind an upload to its recorded source and target.", "inventory-caption"));
    container.append(panel);
    return;
  }
  const state = assessmentIntake.get(runId);
  if (state?.loading) panel.append(element("p", "Loading saved uploads / processing intake...", "inventory-caption"));
  if (state?.error) {
    const retry = element("button", "Retry loading saved uploads", "knowledge-button");
    retry.disabled = Boolean(state.loading);
    retry.addEventListener("click", () => { void loadAssessmentIntake(runId); renderRun(); });
    panel.append(element("p", state.error, "inventory-error"), retry);
  }
  if (state?.data?.uploadAllowed) {
    const form = element("form", "", "assessment-upload-form");
    const assigned = state.data.knownScope?.targets?.filter(target => target.resourceId) || [];
    if (assigned.length) {
      const targetLabel = element("label", "Immutable assigned Engine");
      const select = element("select");
      for (const target of assigned) {
        const option = element("option", `${target.source} / ${target.instance} / ${target.resourceId}`);
        option.value = target.resourceId;
        option.selected = state.scope.resourceId === target.resourceId;
        select.append(option);
      }
      select.addEventListener("change", () => {
        const target = assigned.find(item => item.resourceId === select.value);
        Object.assign(state.scope, {source: target.source, instance: target.instance, resourceId: target.resourceId});
        renderRun();
      });
      targetLabel.append(select);
      form.append(targetLabel);
    }
    form.append(element("p", "Operator-declared scope below is not parsed report provenance. Prefilled values bind this upload to recorded run facts; review and declare the actual report scope. A SQL Server 2022 assessment does not establish CU28 or other specific build coverage. The recorded target build is binding metadata, not parsed report coverage. Database coverage is unknown until validated.", "inventory-caption"));
    for (const [field, label] of [["source", "Declared SQL source"], ["instance", "Declared SQL instance"],
      ["resourceId", "Assigned Engine resource ID (required for selected-resource records)"],
      ["sourceBuild", "Declared source build (optional)"], ["targetBuild", "Recorded target build binding (not report CU coverage)"],
      ["databases", "Declared database scope (one name per line; empty means no database coverage declared)"]]) {
      const wrapper = element("label", label);
      const input = element(field === "databases" ? "textarea" : "input");
      input.id = "assessment-scope-" + field;
      input.value = state.scope[field];
      input.maxLength = field === "databases" ? 8192 : field === "resourceId" ? 2048 : 256;
      input.disabled = Boolean(state.loading);
      input.addEventListener("input", () => { state.scope[field] = input.value; });
      wrapper.append(input);
      form.append(wrapper);
    }
    const label = element("label", "Original JSON file (UTF-8, up to 1 MiB)");
    const file = element("input");
    file.id = "assessment-json-file";
    file.type = "file";
    file.accept = ".json,application/json";
    file.disabled = Boolean(state.loading);
    file.addEventListener("change", () => {
      state.file = file.files?.[0];
      const selected = document.getElementById("assessment-selected-file");
      if (selected) selected.textContent = state.file ? `Selected: ${state.file.name}` : "No file selected.";
    });
    label.append(file);
    const selected = element("p", state.file ? `Selected: ${state.file.name}` : "No file selected.", "inventory-caption");
    selected.id = "assessment-selected-file";
    const submit = element("button", "Upload JSON / validation pending", "knowledge-button");
    submit.type = "submit";
    submit.disabled = Boolean(state.loading);
    form.append(label, selected, submit);
    form.addEventListener("submit", event => { event.preventDefault(); return uploadAssessment(runId); });
    panel.append(form);
  } else if (state?.data) panel.append(element("p", state.data.unavailableReason, "inventory-caption"));
  const uploads = state?.data?.uploads || [];
  if (state?.data && !uploads.length) panel.append(element("p", "No JSON has been uploaded for this run.", "inventory-caption"));
  for (const upload of uploads) {
    const details = element("details", "", "assessment-upload-record");
    details.append(element("summary", `${upload.filename} / ${upload.validation?.formatRecognized ?
      "Recognized report / scope incomplete / Not assessed" : "Uploaded, awaiting format-and-scope validation"}`));
    const facts = element("dl", "", "inventory-facts");
    for (const [label, value] of [["Uploaded at", upload.createdAt], ["Bound run", upload.runId],
      ["SHA256", upload.sha256], ["Original bytes", upload.sizeBytes], ["Original intake status (retained)", upload.status],
      ["Operator-declared scope (not parsed provenance)", JSON.stringify(upload.operatorDeclaredScope)],
      ["Recorded scope at upload", JSON.stringify(upload.recordedScopeAtUpload)]])
      facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
    const download = element("a", "Download original JSON (private)", "source-link");
    download.href = `/api/runs/${encodeURIComponent(runId)}/upgrade-assessment/${encodeURIComponent(upload.id)}/download`;
    details.append(facts, element("p", "Version compatibility: Not assessed. Scope is not fully validated; no compatibility approval inferred.", "inventory-caption"));
    appendAssessmentReport(details, upload.validation);
    details.append(download);
    panel.append(details);
  }
  container.append(panel);
}
async function loadBpaEvidence(runId, resourceId, reportId) {
  const state = bpaEvidence.get(runId) || {};
  if (state.loading) return;
  state.loading = true;
  state.error = undefined;
  bpaEvidence.set(runId, state);
  if (resourceId && currentRun?.id === runId && selectedStage === "assess") renderRun();
  try {
    const result = await api(`/api/runs/${encodeURIComponent(runId)}/bpa`,
      resourceId ? {resourceId, ...(reportId?.trim() ? {reportId: reportId.trim()} : {})} : undefined);
    if (resourceId) state.data = {...state.data, reports: [...(state.data?.reports || []), result]};
    else state.data = result;
  } catch (error) {
    state.error = error.message;
  } finally {
    state.loading = false;
    if (currentRun?.id === runId && selectedStage === "assess") renderRun();
  }
}
function appendBpaEvidence(container) {
  const panel = element("details", "", "bpa-evidence scope-details");
  panel.id = "bpa-evidence";
  panel.open = collectedViews.get(stageViewKey() + ":bpa")?.open ?? true;
  panel.append(element("summary", "SQL best practices assessment / supplemental evidence"));
  panel.append(element("p", "Retrieve existing Azure Arc SQL BPA reports only. This does not start assessments, enable services or change licenses. BPA is not a full target-version upgrade assessment.", "inventory-caption"));
  const runId = currentRun?.id;
  if (isAssessmentCase(currentRun)) {
    panel.append(element("p", "No BPA report was attached to this imported read-only case. Retrieval is disabled; these checks are separate factory policy evidence.", "inventory-caption"));
    container.append(panel);
    return;
  }
  if (!runId) {
    panel.append(element("p", "No assessment available: select a run with recorded Assess and target Engine evidence.", "inventory-caption"));
    container.append(panel);
    return;
  }
  const state = bpaEvidence.get(runId);
  const data = state?.data;
  if (state?.loading) panel.append(element("p", "Loading saved evidence / retrieving BPA report...", "inventory-caption"));
  if (state?.error) {
    const retry = element("button", "Retry loading saved BPA evidence", "knowledge-button");
    retry.disabled = Boolean(state.loading);
    retry.addEventListener("click", () => { void loadBpaEvidence(runId); renderRun(); });
    panel.append(element("p", state.error, "inventory-error"), retry);
  }
  if (data) {
    if (data.notice) panel.append(element("p", data.notice, "inventory-caption"));
    const targets = data.targets || [];
    if (data.collectionAllowed && targets.length && !currentRun.archived && !currentRun.previewSnapshot) {
      const label = element("label", "Run target Database Engine", "inventory-search-label");
      label.setAttribute("for", "bpa-target");
      const select = element("select");
      select.id = "bpa-target";
      for (const target of targets) {
        const option = element("option", `${target.name || target.resourceId}${target.instanceName ? " / " + target.instanceName : ""}`);
        option.value = target.resourceId;
        select.append(option);
      }
      select.value = targets.some(target => target.resourceId === state.resourceId) ? state.resourceId : targets[0].resourceId;
      select.addEventListener("change", () => { state.resourceId = select.value; });
      const reportLabel = element("label", "Report ID (optional GUID from the report summary or portal)", "inventory-search-label");
      reportLabel.setAttribute("for", "bpa-report-id");
      const reportId = element("input", "", "inventory-search");
      reportId.id = "bpa-report-id";
      reportId.type = "text";
      reportId.maxLength = 36;
      reportId.placeholder = "Leave empty to retrieve the report summary";
      reportId.value = state.reportId || "";
      reportId.addEventListener("input", () => { state.reportId = reportId.value; });
      const collect = element("button", "Retrieve existing BPA report", "knowledge-button");
      collect.disabled = Boolean(state.loading);
      collect.addEventListener("click", () => loadBpaEvidence(runId, select.value, reportId.value));
      panel.append(label, select, reportLabel, reportId, collect);
    } else panel.append(element("p", data.unavailableReason || "Ineligible for retrieval: no eligible recorded target Engine is available.", "inventory-caption"));
    const reports = data.reports || [];
    if (!reports.length) panel.append(element("p", "No saved assessment report is available. This is not a healthy result.", "inventory-caption"));
    const labels = {"available": "Report available", "no-report": "No assessment available",
      "in-progress": "Assessment in progress / no completed result", "access-denied": "Access denied",
      "unsupported-api": "Unsupported report API", "unavailable": "Unavailable / not configured or eligible",
      "incomplete": "Incomplete report"};
    for (const report of [...reports].reverse()) {
      const details = element("details", "", "bpa-report");
      if (report.id) details.id = `bpa-${report.id}-report`;
      const complete = report.status === "available" && report.completeness?.complete === true;
      const label = complete ? "Completed report available" : labels[report.status] || report.status || "Status not supplied";
      details.append(element("summary", `${label} / ${report.resourceId || "Engine not recorded"}`));
      const facts = element("dl", "", "inventory-facts");
      for (const [name, value] of [["Assessment time", report.assessmentTime || "Not recorded"],
        ["Fetched at", report.fetchedAt || "Not recorded"], ["Source", report.source || "Not recorded"],
        ["Report ID", report.reportId || "Not recorded"], ["Evidence ID", report.id || "Not recorded"],
        ["Completeness", report.completeness ? JSON.stringify(report.completeness) : "Not established"]])
        facts.append(element("dt", name), element("dd", value));
      details.append(facts);
      if (report.notice) details.append(element("p", report.notice, "inventory-caption"));
      if (report.error) details.append(element("p", [report.error.code, report.error.message, report.error.requiredAction].filter(Boolean).join(": "), "inventory-error"));
      const findings = report.findings || [];
      details.append(element("p", `${findings.length} returned findings. ${complete ? "Completed, complete report; counts alone do not certify upgrade readiness." : "No complete assessment result established; zero findings must not be interpreted as healthy."}`, "inventory-caption"));
      const list = element("div", "", "bpa-findings");
      for (const [index, finding] of findings.entries()) {
        const row = element("div", "", "bpa-finding");
        if (report.id) row.id = `bpa-${report.id}-finding-${index + 1}`;
        row.append(element("b", [finding.severity, finding.ruleId, finding.category, finding.status].filter(Boolean).join(" / ") || "Reported finding"),
          element("p", finding.message || "No finding message supplied."));
        if (finding.recommendation) row.append(element("p", finding.recommendation));
        list.append(row);
      }
      details.append(list);
      const provenance = element("details");
      provenance.append(element("summary", "Report provenance and summary"),
        element("pre", JSON.stringify({source: report.source, apiVersion: report.apiVersion,
          provenance: report.provenance, summary: report.summary, completeness: report.completeness}, null, 2), "collected-record"));
      details.append(provenance);
      panel.append(details);
    }
  }
  container.append(panel);
}
function appendAssessmentCase(container) {
  const record = currentRun.assessmentCase;
  const panel = element("details", "", "imported-assessment-case scope-details");
  panel.append(element("summary", `Imported assessment provenance / ${record.counts.passed} passed, ${record.counts.blocked} blocked / non-executable`),
    element("p", record.limitation, "inventory-caption"));
  const facts = element("dl", "", "inventory-facts");
  for (const [label, value] of [["Source VM (not an Arc Engine ID)", record.sourceResourceId],
    ["Collector", record.collector], ["Guest evidence captured", record.capturedAt],
    ["Evidence retrieved", record.retrieval?.observedAt], ["Policy verified", record.verifiedAt],
    ["Imported into this controller", record.importedAt], ["Policy revision", record.policyRevision],
    ["Policy SHA256", record.policySha256], ["Verified artifact SHA256", record.artifactSha256],
    ["Referenced raw facts SHA256", record.rawFactsSha256], ["Referenced raw facts bytes", record.rawFactsBytes]])
    facts.append(element("dt", label), element("dd", String(value ?? "Not recorded")));
  panel.append(facts, element("p", "Only the synthetic Assess example is imported. No guest collection occurred. Discover, Plan, Prepare, Setup, Upgrade and reset were not executed by this case. No hosted job or Arc inventory is claimed.", "inventory-caption"));
  container.append(panel);
}
function renderRun() {
  captureCollectedView();
  loadSavedAssessmentEvidence();
  const stage = currentRun?.stages?.[selectedStage];
  const running = busy();
  const enabled = Boolean(controller?.executionEnabled);
  const baseline = currentRun?.baseline;
  const assessment = currentRun?.stages?.assess?.details?.observed;
  const version = baseline?.version || assessment?.version;
  const edition = baseline?.edition || assessment?.edition;
  const source = currentRun?.source;
  const observed = currentRun?.upgradeContinuation?.verification?.observed ||
    currentRun?.stages?.upgrade?.details?.observed || currentRun?.stages?.validate?.details;
  const targets = currentRun?.targets || [];
  document.getElementById("selected-run-details").hidden = !currentRun;
  document.getElementById("source-host").textContent = baseline?.serverName || assessment?.serverName ||
    targets.map(target => target.server).filter(Boolean).join(", ") ||
    (typeof source === "string" ? source : source?.host || source?.name) || "Source not recorded";
  document.getElementById("source-instance").textContent = currentRun?.instanceName || baseline?.instanceName ||
    assessment?.instanceName || targets.map(target => target.instance).filter(Boolean).join(", ") ||
    source?.instanceName || "Instance not recorded";
  document.getElementById("source-build").textContent = version ?
    `${sqlBuildLabel(version)}${edition ? " / " + edition : " / edition not recorded"}` : "Awaiting assessment";
  const profile = controller?.upgradeTargets?.find(target => target.targetBuild === currentRun?.targetBuild);
  document.getElementById("target-build").textContent = profile ? `${profile.label} (${profile.targetBuild})` :
    currentRun?.targetBuild ? sqlBuildLabel(currentRun.targetBuild) : "Target not configured";
  document.getElementById("observed-build").textContent = observed?.version ? sqlBuildLabel(observed.version) : "Not yet observed";
  document.getElementById("run-outcome").textContent = currentRun?.closeout ?
    "Closed rehearsal. The operator recorded source restoration and recovery-asset retirement; the upgrade results below are historical." :
    currentRun?.stages?.signoff?.status === "passed" ?
    "Recorded engine and instance-preservation outcomes accepted. Component, application, performance and recovery acceptance retain their explicit scopes." :
    currentRun?.componentValidationResolved ? "Native validation passed; subsequent component-owner acceptance resolved the original gate. Sign off remains a separate approval." :
    currentRun?.upgradeContinuationResolved ? "Upgrade verified without replaying Setup. Original uncertainty is retained; run native validation next." :
    "The selected target is a plan. Only collected post-upgrade evidence establishes the observed result.";
  const snapshot = currentRun?.previewSnapshot;
  const importedCase = isAssessmentCase(currentRun);
  const snapshotNotice = document.getElementById("run-snapshot");
  snapshotNotice.hidden = !snapshot;
  snapshotNotice.textContent = snapshot ?
    `${snapshot.notice || "Recorded evidence snapshot, not live controller state."} Retrieved ${snapshot.retrievedAt ? new Date(snapshot.retrievedAt).toLocaleString() : "at an unreported time"}.` : "";
  const recovery = currentRun?.recovery;
  const draft = emptyDraft(currentRun);
  document.getElementById("rename-run").disabled = !currentRun || lifecycleBusy;
  const deleteDraft = document.getElementById("delete-draft");
  deleteDraft.hidden = !draft;
  deleteDraft.disabled = lifecycleBusy;
  const archive = document.getElementById("archive-run");
  archive.textContent = currentRun?.archived ? "Restore from archive" : "Archive run";
  archive.disabled = !currentRun?.stages || lifecycleBusy || (running && !snapshot);
  archive.title = running && !snapshot ? "Live running or uncertain work cannot be archived." : "Changes history visibility only. Evidence is retained.";
  setBadge(document.getElementById("pilot-status"), recovery ?
    "Historical run / later environment change" : currentRun?.closeout ? "Closed rehearsal / historical evidence" :
    currentRun?.archived ? "Archived run / evidence retained" :
    importedCase ? "Synthetic assessment example / non-executable" :
    currentRun?.kind === "assessment-planning-v1" ? "Assessment/planning record / non-executable" :
    draft ? "Draft run / no execution" : "Recorded upgrade run",
    recovery?.status);
  const history = document.getElementById("run-history");
  history.hidden = !recovery;
  history.textContent = recovery ?
    "Historical run. A later environment change means these Upgrade results do not describe the current source. Fresh verification is required. Internal executor audit is retained in the private evidence download; it is not proof of backup-based recovery." : "";
  history.dataset.state = "neutral";
  renderRecovery();
  document.getElementById("new-run").disabled = !controller?.targetBuild;
  const download = document.getElementById("download-evidence");
  download.hidden = !currentRun;
  if (currentRun) download.href = `/api/runs/${encodeURIComponent(currentRun.id)}/evidence`;
  const permalink = document.getElementById("run-permalink");
  permalink.hidden = !currentRun;
  if (currentRun) permalink.href = `?run=${encodeURIComponent(currentRun.id)}&stage=${encodeURIComponent(selectedStage)}${currentRun.archived ? "&archived=1" : ""}`;
  if (window.FactoryRunOperations) window.FactoryRunOperations.render(document.getElementById("run-operations"), currentRun,
    {api, executionEnabled: enabled, onSaved: async id => { if (currentRun?.id === id) { await refreshRun(); await loadRuns(id); } }});
  for (const button of document.querySelectorAll(".stage")) {
    const saved = currentRun?.stages?.[button.dataset.stage];
    const badge = button.querySelector("em");
    if (button.dataset.stage === "validate" && currentRun?.componentValidationResolved)
      setBadge(badge, "Accepted after review", "passed");
    else if (button.dataset.stage === "upgrade" && currentRun?.upgradeContinuationResolved)
      setBadge(badge, "Verified continuation", "passed");
    else if (saved) setBadge(badge, saved.status, saved.status);
    else if (currentRun || button.dataset.stage !== "discover") setBadge(badge, "Not run");
    else renderDiscovery();
  }
  const job = currentRun?.jobs?.find(job => job.action !== "recover");
  document.getElementById("job-status").textContent = job ?
    `${snapshot ? "Recorded snapshot / " : ""}${job.action}: ${job.status}` : "";
  const execution = document.getElementById("execution-button");
  const planningOnly = currentRun?.kind === "assessment-planning-v1";
  execution.hidden = importedCase || planningOnly;
  if (planningOnly) {
    document.getElementById("execution-title").textContent = "Assessment and planning only";
    document.getElementById("execution-copy").textContent = "Engine and machine resource IDs are immutable. External report intake and planning references do not authorize native execution.";
  }
  if (importedCase) {
    document.getElementById("execution-title").textContent = "Synthetic assessment example / non-executable";
    document.getElementById("execution-copy").textContent = "Only synthetic Assess data is available. No guest collection occurred and the executor cannot run this example.";
  }
  if (currentRun) {
    const order = Object.keys(stages);
    const index = order.indexOf(selectedStage);
    const previousPassed = !index || currentRun.stages?.[order[index - 1]]?.status === "passed" ||
      (selectedStage === "validate" && currentRun.upgradeContinuationResolved === true) ||
      (selectedStage === "signoff" && currentRun.componentValidationResolved === true);
    execution.disabled = currentRun.kind !== "target-instance-upgrade-v1" || !enabled || running || !previousPassed || Boolean(currentRun.closeout) || Boolean(currentRun.recovery) || Boolean(snapshot) || Boolean(currentRun.archived) ||
      (stage?.status === "passed" && !(selectedStage === "validate" && currentRun.applicationTestDesign?.requiresValidation)) ||
      (["prepare", "upgrade"].includes(selectedStage) && Boolean(stage));
    if ((selectedStage === "upgrade" && currentRun.componentCoverage?.upgradeAllowed !== true) ||
        (selectedStage === "signoff" && currentRun.componentCoverage?.validationAccepted !== true)) execution.disabled = true;
    if (selectedStage === "upgrade" && currentRun.kind === "target-instance-upgrade-v1" &&
        currentRun.recoveryReadiness?.approved !== true) execution.disabled = true;
    if (selectedStage === "signoff" && currentRun.applicationTestDesign?.signoffAllowed === false) execution.disabled = true;
    execution.textContent = currentRun.kind === "instance-upgrade-v1" ? "Historical pilot / create an inventory-selected run" : currentRun.closeout ? "Closed rehearsal / native actions disabled" :
      snapshot ? "Recorded snapshot / execution disabled" : currentRun.archived ? "Archived run / restore before execution" : recovery ? "Historical run / create a new run" :
      stage?.status === "running" ? "Running..." : `Run ${selectedStage === "signoff" ? "sign off" : selectedStage}`;
  }
  if (selectedStage !== "discover" || currentRun) {
    const evidence = document.getElementById("stage-evidence");
    evidence.replaceChildren();
    setBadge(document.getElementById("stage-state"), stage?.status || "Not run", stage?.status);
    if (selectedStage === "validate" && currentRun?.componentValidationResolved)
      setBadge(document.getElementById("stage-state"), "Accepted after owner review", "passed");
    if (selectedStage === "upgrade" && currentRun?.upgradeContinuationResolved)
      setBadge(document.getElementById("stage-state"), "Verified by continuation", "passed");
    if (!stage) evidence.append(element("p", importedCase ?
      `No ${selectedStage} stage was collected for this imported assessment case.` :
      "Create or select an upgrade run to collect this stage's evidence.", "inventory-caption"));
    if (stage?.status === "running" && !snapshot) {
      let progress = "Collecting and checking stage evidence.";
      if (selectedStage === "prepare") progress = currentRun.media ?
        "Trusted media and baseline recorded. Completing internal executor preparation and service checks; no database restore is being tested." : currentRun.baseline ?
        "Baseline and backups captured. Downloading and validating Microsoft installation media." :
        "Capturing instance artifacts, integrity checks and verified backups.";
      if (selectedStage === "upgrade") progress = stage.servicing ?
        "Verifying the serviced engine and any required restart." : stage.engineSetup ?
        "Engine Setup completed. Restarting as required; CU servicing runs only for a patched target." : "Running native SQL Server Setup.";
      evidence.append(element("p", progress, "inventory-caption"));
    }
    if (stage?.error) {
      if (selectedStage === "upgrade" && currentRun?.upgradeContinuationResolved) {
        const original = element("details", "", "scope-details");
        original.append(element("summary", "Original interrupted Upgrade result (unchanged)"), element("p", stage.error));
        evidence.append(original);
      } else evidence.append(element("p", stage.error, "inventory-error"));
    }
    if (window.FactoryRunOperations) window.FactoryRunOperations.renderStageSummary(evidence, currentRun, selectedStage);
    if (selectedStage === "assess" && window.FactoryRunOperations)
      window.FactoryRunOperations.renderDbatools(evidence, currentRun,
        {api, executionEnabled: enabled, onSaved: async id => { if (currentRun?.id === id) await refreshRun(); }});
    if (selectedStage !== "discover") {
      const checks = stage?.checks?.filter(check => check.id !== "cold-checkpoint") || [];
      if (checks.length > 8) {
        const key = stageViewKey() + ":checks";
        const unresolved = checks.filter(check => check.status !== "pass" &&
          !(check.id === "component-test-acceptance" && currentRun?.componentValidationResolved));
        if (!collectedViews.has(key)) collectedViews.set(key, {open: unresolved.length > 0});
        const details = element("details", "", "scope-details native-checks");
        details.open = collectedViews.get(key).open;
        details.append(element("summary", `${checks.length} recorded checks / ${unresolved.length ? unresolved.length + " unresolved" :
          currentRun?.componentValidationResolved && selectedStage === "validate" ? "native checks passed, owner gate resolved" : "all passed"}`));
        appendChecks(details, checks, "check-");
        details.addEventListener("toggle", () => { collectedViews.get(key).open = details.open; });
        evidence.append(details);
      } else appendChecks(evidence, checks, "check-");
    }
    if (["prepare", "upgrade"].includes(selectedStage)) appendRecoveryReadiness(evidence);
    if (selectedStage === "assess" && stage) {
      if (importedCase) appendAssessmentCase(evidence);
      const provenance = element("div", "", "assessment-provenance");
      provenance.append(element("p", importedCase ? "SYNTHETIC EXAMPLE. Not genuine evidence; no guest collection occurred." : stage.details?.arcCommand || stage.details?.observed?.arcCommand ?
        "Collected via Arc Run Command (PowerShell / SQL)." : "Collection provenance: not recorded."),
        element("p", "Evaluated by factory readiness rules. TDE recoverability is a factory policy, not a native Setup or SSMS assessment."),
        element("p", "SSMS Upgrade Assessment: no validated report; any uploaded JSON awaits format-and-scope validation. SSMS execution and installation have not been verified."));
      const coverage = element("details", "", "scope-details");
      coverage.id = "assessment-coverage";
      coverage.open = collectedViews.get(stageViewKey() + ":coverage")?.open || false;
      coverage.append(element("summary", "Coverage limits: custom readiness, not complete dependency certification"),
        element("p", "The Hadoop check is one implemented SQL Server 2022 target-specific external-source rule. A pass does not certify all external dependencies."),
        element("p", "Bounded component observations, where actually captured, appear in the component evidence panel. Runtime/package compatibility, application drivers, TLS, remote authentication/networking, HA and complete integration topology still require target-specific owner evidence. Metadata detection is not package testing or certification."),
        element("p", "Captured linked-server, job or service metadata and preservation checks, where present, are not target-version compatibility validation."));
      provenance.append(coverage);
      evidence.append(provenance);
    }
    if (typeof window.FactoryMonitoring?.render === "function") {
      window.FactoryMonitoring.render(evidence, currentRun, selectedStage, {api});
    }
    if (selectedStage === "assess") {
      appendAssessmentIntake(evidence);
      appendBpaEvidence(evidence);
    }
    if (selectedStage === "upgrade") appendUpgradeDiagnostics(evidence);
    if (selectedStage === "plan") {
      if (importedCase) evidence.append(element("p", "No Plan was collected for this imported assessment case. Native execution is unavailable.", "inventory-caption"));
      else appendPlanSummary(evidence);
      appendConnectivityControls(evidence);
    }
    if (["plan", "prepare", "validate"].includes(selectedStage)) {
      if (typeof window.FactoryApplicationValidation?.render === "function") {
        window.FactoryApplicationValidation.render(evidence, currentRun, {api, onSaved: async runId => {
          if (currentRun?.id === runId) await refreshRun();
        }});
      }
      if (typeof window.FactoryRegression?.render === "function") {
        window.FactoryRegression.render(evidence, currentRun, {api, onSaved: async runId => {
          if (currentRun?.id === runId) await refreshRun();
        }});
      }
      if (typeof window.FactoryTelemetryEvidence?.render === "function") {
        const key = stageViewKey() + ":telemetry";
        const disclosure = element("details", "", "scope-details");
        disclosure.open = collectedViews.get(key)?.open || false;
        disclosure.append(element("summary", "Detailed workload and connection telemetry"));
        disclosure.addEventListener("toggle", () => { collectedViews.set(key, {open: disclosure.open}); });
        const telemetry = element("section", "", "telemetry-evidence");
        disclosure.append(telemetry);
        evidence.append(disclosure);
        const latest = selectedStage === "plan" ? connectivityViews.get(currentRun?.id)?.data?.latest : undefined;
        const view = latest ? {...currentRun, connectivityEvidence: latest} : currentRun;
        window.FactoryTelemetryEvidence.render(telemetry, view, selectedStage);
      } else evidence.append(element("p", "Detailed telemetry evidence view is unavailable; collection status cannot be inferred.", "inventory-error"));
    }
    if (selectedStage === "discover" && stage?.details?.instances) {
      evidence.append(element("p", "Arc inventory recorded for this run", "inventory-caption"));
      appendInventory(evidence, stage.details);
    }
    if (stage?.details) {
      const key = stageViewKey();
      if (!collectedViews.has(key)) collectedViews.set(key, {open: false, top: 0, left: 0});
      const view = collectedViews.get(key);
      const details = element("details", "", "scope-details");
      details.id = "stage-collected-details";
      details.open = view.open;
      const recordedDiscovery = selectedStage === "discover";
      const customerDetails = {...stage.details};
      for (const field of ["checkpoint", "recoveryCheckpoint", "recoveryPlan", "recovery", "recoveryValidation"])
        delete customerDetails[field];
      if (selectedStage === "plan" && typeof customerDetails.outage === "string" &&
          /checkpoint|snapshot|disk|reset/i.test(customerDetails.outage)) delete customerDetails.outage;
      const raw = element("pre", JSON.stringify(recordedDiscovery ? stage : customerDetails, null, 2), "collected-record");
      details.append(element("summary", recordedDiscovery ? "Raw recorded Discover evidence" : "Collected evidence and execution details"),
        raw);
      if (!recordedDiscovery)
        details.append(element("p", "Internal executor recovery settings are excluded from this customer-stage view. Full historical audit is preserved in the private evidence download, not presented as a backup-restore capability.", "inventory-caption"));
      details.addEventListener("toggle", () => { view.open = details.open; });
      raw.addEventListener("scroll", () => { view.top = raw.scrollTop; view.left = raw.scrollLeft; });
      evidence.append(details);
      raw.scrollTop = view.top;
      raw.scrollLeft = view.left;
    }
  }
  const componentContainer = document.getElementById("stage-evidence");
  if (typeof window.FactoryComponentEvidence?.render === "function") {
    window.FactoryComponentEvidence.render(componentContainer, currentRun, selectedStage, {api,
      nativeRunning: Boolean(currentRun?.jobs?.some(job => job.status === "running")),
      onSaved: async id => {
        const updated = await api(`/api/runs/${encodeURIComponent(id)}`);
        if (currentRun?.id === id) { currentRun = updated; renderRun(); }
      }});
  } else componentContainer.append(element("p", "Component evidence renderer unavailable. Missing observations and owner acceptance cannot be inferred; native component gates still apply.", "inventory-error"));
  renderExpert();
  renderedStageContext = stageViewKey();
}
function expertKey() {
  return `${currentRun?.id || "live"}:${selectedStage}${selectedStage === "discover" ? ":" + discoveryScope() : ""}`;
}
function expertContextAvailable() {
  const stage = currentRun?.stages?.[selectedStage];
  return currentRun ? Boolean(selectedStage === "plan" ?
    currentRun.stages?.assess?.checks?.length : stage?.checks?.length) :
    selectedStage === "discover" && Boolean(discovery);
}
function appendExpertAnalysis(container, references, analysis, prefix) {
  if (analysis?.error) container.append(element("p", analysis.error, "inventory-error"));
  if (!analysis?.result) return;
  if (analysis.context?.notice) container.append(element("p", analysis.context.notice, "inventory-caption"));
  const checks = (analysis.checks || []).filter(check => isPresentedEvidence(check.id));
  const supplied = element("details", "", "expert-context scope-details");
  supplied.id = prefix + "context";
  supplied.append(element("summary", "Evidence context supplied to the expert"));
  if (analysis.context) {
    const facts = element("dl", "", "inventory-facts");
    for (const [label, value] of [
      ["Source", analysis.context.source],
      ["Discovery scope", analysis.context.discoveryScope],
      ["Selected servers", analysis.context.selectedServers],
      ["Collected", analysis.context.collectedAt ? new Date(analysis.context.collectedAt).toLocaleString() : undefined],
      ["Context limits", analysis.context.limits]
    ]) if (value !== undefined) facts.append(element("dt", label), element("dd", evidenceValue(value)));
    supplied.append(facts);
  }
  const suppliedIds = new Set(checks.map(check => check.id));
  appendChecks(supplied, checks, prefix + "check-");
  if (analysis.context) {
    const raw = element("details", "", "scope-details");
    raw.append(element("summary", "Full supplied context"), element("pre", JSON.stringify(analysis.context, null, 2)));
    supplied.append(raw);
  }
  if (checks.length || analysis.context) references.append(supplied);
  container.append(element("p", analysis.result.summary));
  const cited = new Set();
  const evidenceCited = new Set();
  for (const finding of analysis.result.findings || []) {
    if (finding.evidenceIds?.length && !finding.evidenceIds.some(isPresentedEvidence)) continue;
    const p = element("p");
    p.append(element("span", finding.evidenceIds?.length ?
      "Evidence-linked interpretation" : "Documented guidance, no instance evidence cited", "expert-finding-kind"),
      element("b", finding.explanation), document.createTextNode(" " + finding.recommendation));
    container.append(p);
    for (const id of finding.evidenceIds || []) {
      if (!isPresentedEvidence(id)) continue;
      if (evidenceCited.has(id)) continue;
      evidenceCited.add(id);
      const target = id.startsWith("bpa-") && document.getElementById(id) ? id :
        suppliedIds.has(id) ? prefix + "check-" + id :
        document.getElementById("check-" + id) ? "check-" + id : undefined;
      if (target) {
        const link = element("a", "Evidence: " + id, "source-link");
        link.href = "#" + target;
        link.addEventListener("click", () => {
          if (suppliedIds.has(id)) supplied.open = true;
          let parent = document.getElementById(target);
          while (parent) {
            if (parent.tagName === "DETAILS") parent.open = true;
            parent = parent.parentElement;
          }
        });
        references.append(link);
      } else references.append(element("p", `Evidence reference: ${id}. Supporting detail was not supplied in this response.`, "inventory-caption"));
    }
    for (const id of finding.knowledgeIds || []) cited.add(id);
  }
  for (const unknown of analysis.result.unknowns || []) container.append(element("p", "Unknown: " + unknown));
  for (const id of cited) {
    const link = element("a", id, "source-link");
    link.href = "/knowledge/" + encodeURIComponent(id);
    link.target = "_blank";
    link.rel = "noopener";
    references.append(link);
  }
  references.append(element("p", `Response ${analysis.responseId || "not reported"} | ${analysis.created ? new Date(analysis.created).toLocaleString() : "Time not reported"}`, "inventory-caption"));
}
function renderExpert() {
  const key = expertKey();
  const questionAnswer = expertAnswers.get(key);
  const recorded = selectedStage === "discover" && discoveryScope() === "run" ? undefined :
    currentRun?.analysis?.[selectedStage];
  const analysis = questionAnswer || recorded;
  const planAdvice = document.getElementById("plan-advice-status");
  if (planAdvice) planAdvice.textContent = analysis?.result || recorded?.result ?
    "Actual Plan expert advice is displayed in the SQL Upgrade expert panel with its supplied context and citations." :
    "No Plan expert recommendation has been collected. Tool names alone are not assessment output.";
  const available = expertContextAvailable();
  const asking = questionAnswer?.status === "running";
  const recommend = document.getElementById("plan-recommend-targets");
  if (recommend) recommend.disabled = asking;
  const question = document.getElementById("expert-question");
  question.value = expertDrafts.get(key) || "";
  question.disabled = asking;
  document.getElementById("ask-expert").disabled = asking || !question.value.trim();
  document.getElementById("explain-evidence").disabled = !available || asking;
  document.getElementById("expert-availability").textContent = asking ?
    `${available ? "Asking about the selected evidence" : "Asking for general guidance"}. Native execution is unaffected.` : available ?
    (currentRun ? `Uses ${selectedStage === "discover" && discoveryScope() === "run" ? "this run's server scope" : "the recorded snapshot"}. Advisory questions do not execute or approve changes.` :
      "Uses a fresh live Discover collection. Advisory questions are available on this read-only dashboard.") :
    "General guidance: no collected stage evidence. Questions use the knowledge pack, not instance-specific findings.";
  document.getElementById("expert-status").textContent = analysis?.status === "completed" ?
    `FOUNDRY RESPONSE / AGENT v${analysis.agentVersion}` : asking ? "ASKING SQL UPGRADE EXPERT" : analysis?.status || "AWAITING A QUESTION";
  const revision = JSON.stringify([key, analysis, questionAnswer ? recorded : null,
    currentRun?.stages?.[selectedStage]?.checks?.map(check => check.id)]);
  if (expertRendered === revision) return;
  expertRendered = revision;
  const answer = document.getElementById("expert-answer");
  const references = document.getElementById("expert-sources");
  answer.replaceChildren();
  references.replaceChildren();
  if (questionAnswer?.question) answer.append(element("p", "Question: " + questionAnswer.question, "expert-asked"));
  if (asking) answer.append(element("p", "Reading the supplied context and curated SQL Server guidance..."));
  if (!analysis) answer.append(element("p", available ?
    "Ask a question about the selected evidence, or request an explanation of the observed checks and next steps." :
    "Ask a SQL Server upgrade question. Guidance is general until instance-specific stage evidence is collected."));
  appendExpertAnalysis(answer, references, analysis, "expert-");
  if (questionAnswer && recorded) {
    const previous = element("details", "", "scope-details");
    previous.append(element("summary", "Recorded stage explanation"));
    const copy = element("div");
    const sources = element("div");
    previous.append(copy, sources);
    appendExpertAnalysis(copy, sources, recorded, "recorded-expert-");
    answer.append(previous);
  }
}
async function askExpert(question, intent) {
  const key = expertKey();
  if (expertAnswers.get(key)?.status === "running") return;
  const request = {question, stage: selectedStage};
  if (intent) request.intent = intent;
  if (currentRun) request.runId = currentRun.id;
  if (selectedStage === "discover") request.discoveryScope = discoveryScope();
  expertAnswers.set(key, {status: "running", question});
  renderExpert();
  try {
    const analysis = await api("/api/expert", request);
    expertAnswers.set(key, {...analysis, question});
  } catch (error) {
    expertAnswers.set(key, {status: "failed", error: error.message, question});
  }
  if (expertKey() === key) renderExpert();
}
async function loadRuns(selectedId) {
  const runs = await api("/api/runs" + (document.getElementById("show-archived").checked ? "?includeArchived=true" : ""));
  const selector = document.getElementById("run-select");
  selector.replaceChildren(element("option", "Select a recorded run"));
  selector.firstChild.value = "";
  for (const run of runs) {
    const stopped = Object.entries(run.stages).find(([, value]) => ["blocked", "failed", "uncertain"].includes(value.status));
    const outcome = !Object.keys(run.stages).length ? "Draft / no stages recorded" : run.stages.signoff?.status === "passed" ? "Accepted" : stopped ?
      `${stopped[0]} ${stopped[1].status}` : run.stages.validate?.status === "passed" ? "Upgrade verified" : "In progress";
    const reset = run.closeout ? " / rehearsal closed / source restoration recorded" :
      run.recovery ? " / historical / later environment change" : "";
    const canonicalCase = isAssessmentCase(run) && run.id === "synthetic-blocked-assessment";
    const label = canonicalCase ? `SYNTHETIC blocked example | ${new Date(run.created).toLocaleString()} | ${run.id.slice(0, 8)}` :
      `${run.archived ? "Archived / " : ""}${run.kind === "assessment-planning-v1" ? "Assessment/planning record / non-executable / " : ""}${isAssessmentCase(run) ? "Synthetic assessment example / non-executable / " + run.source + " / " : ""}${outcome}${reset} | ${new Date(run.created).toLocaleString()} | ${run.id.slice(0, 8)}`;
    const targetLabel = (run.targets || []).map(target => `${target.server} / ${target.instance}`).join(", ");
    const scopedLabel = targetLabel ? `${targetLabel} | ${label}` : label;
    const option = element("option", run.displayName ? `${run.displayName} / ${scopedLabel}` : scopedLabel);
    option.title = (run.targets || []).map(target => target.resourceId || `${target.server} / ${target.instance}`).join("\n");
    if (canonicalCase) option.title = `${run.archived ? "Archived / " : ""}Synthetic assessment example / non-executable / ${run.source} / ${outcome}`;
    option.value = run.id;
    selector.append(option);
  }
  if (selectedId) selector.value = selectedId;
}
async function renameCurrentRun() {
  if (!currentRun || lifecycleBusy) return;
  const id = currentRun.id;
  const name = window.prompt("Run name (up to 120 characters). Leave blank to restore the automatic label.",
    currentRun.displayName || "");
  if (name === null) return;
  lifecycleBusy = true;
  renderRun();
  const feedback = document.getElementById("run-feedback");
  feedback.hidden = false;
  try {
    const updated = await api(`/api/runs/${encodeURIComponent(id)}/rename`, {displayName: name});
    if (currentRun?.id === id) {
      if (updated.displayName) currentRun.displayName = updated.displayName;
      else delete currentRun.displayName;
      currentRun.displayNameUpdatedAt = updated.displayNameUpdatedAt;
    }
    feedback.textContent = updated.displayName ? "Run renamed. Identity and evidence are unchanged." :
      "Custom name cleared. The automatic run label is restored.";
    try { await loadRuns(currentRun?.id); }
    catch (error) { feedback.textContent += " Could not refresh run history: " + error.message; }
  } catch (error) { feedback.textContent = error.message; }
  finally {
    lifecycleBusy = false;
    renderRun();
  }
}
async function updateRunLifecycle(removeDraft) {
  if (!currentRun || lifecycleBusy || (removeDraft && !emptyDraft(currentRun))) return;
  if (!removeDraft && busy() && !currentRun.previewSnapshot) return;
  const id = currentRun.id;
  const archived = !currentRun.archived;
  if (removeDraft && !window.confirm(`Delete empty draft ${id.slice(0, 8)}? No stages have executed and no execution evidence will be removed. This cannot be undone.`)) return;
  lifecycleBusy = true;
  renderRun();
  const feedback = document.getElementById("run-feedback");
  feedback.hidden = false;
  try {
    if (removeDraft) await api("/api/runs/" + encodeURIComponent(id), undefined, "DELETE");
    else {
      const updated = await api(`/api/runs/${encodeURIComponent(id)}/archive`, {archived});
      if (currentRun?.id === id) currentRun = updated;
    }
    if (currentRun?.id === id && (removeDraft || (archived && !document.getElementById("show-archived").checked))) currentRun = undefined;
    selectStage(selectedStage);
    feedback.textContent = removeDraft ? "Empty draft deleted. No execution evidence was removed." :
      archived ? "Run archived. Evidence retained. Show archived to restore it." : "Run restored from archive. Evidence retained.";
    try { await loadRuns(currentRun?.id); }
    catch (error) { feedback.textContent += " Could not refresh run history: " + error.message; }
  } catch (error) { feedback.textContent = error.message; }
  finally {
    lifecycleBusy = false;
    renderRun();
  }
}
async function refreshRun() {
  if (!currentRun) return;
  const id = currentRun.id;
  const wasRunning = busy();
  const result = await api("/api/runs/" + encodeURIComponent(id));
  if (currentRun?.id !== id) return;
  currentRun = result;
  selectStage(selectedStage);
  if (wasRunning && !busy()) await loadRuns(id);
}
async function act(action) {
  if (!currentRun) return;
  if (action === "recover") {
    document.getElementById("job-status").textContent = "Database recovery requires the manual DBA rebuild/restore runbook. No recovery action was submitted.";
    return;
  }
  if (isAssessmentCase(currentRun)) {
    document.getElementById("job-status").textContent = "Imported assessment cases are non-executable. No action was submitted.";
    return;
  }
  const approved = ["prepare", "upgrade", "signoff"].includes(action);
  const profile = controller?.upgradeTargets?.find(target => target.targetBuild === currentRun.targetBuild);
  const servicingCopy = profile ? profile.requiresPatch ? " followed by the selected CU" : ", without CU servicing" :
    " with servicing determined by the recorded target";
  const messages = {
    prepare: `Prepare ${currentRun?.source || "the selected server"}: capture the baseline, verify pre-upgrade backups and stage Microsoft media? Legacy pilot preparation can stop SQL services and interrupt VM availability. This does not test a database restore.`,
    upgrade: `Upgrade ${currentRun?.source || "the configured source"} to ${sqlBuildLabel(currentRun.targetBuild)} using native SQL Server Setup${servicingCopy}? This replaces the SQL 2019 engine and requires an outage.`,
    signoff: "Accept the recorded engine and preservation outcomes? Application, performance and backup-restore acceptance remain separate."
  };
  if (approved && !window.confirm(messages[action])) return;
  try {
    await api(`/api/runs/${encodeURIComponent(currentRun.id)}/actions/${action}`, {approved, stage: selectedStage});
    document.getElementById("run-feedback").hidden = true;
    await refreshRun();
  } catch (error) {
    document.getElementById("job-status").textContent = error.message;
  }
}
async function openNewRun(resourceIds = []) {
  const dialog = document.getElementById("new-run-dialog");
  const choices = document.getElementById("new-run-targets");
  const status = document.getElementById("new-run-status");
  const create = document.getElementById("create-run");
  choices.replaceChildren(element("legend", "Arc Database Engine instances"));
  status.textContent = "Reading actual Azure Arc engine choices...";
  create.disabled = true;
  dialog.showModal();
  try {
    populateUpgradeTargets("new-run-target-build");
    const inventory = await api("/api/discovery");
    discovery = inventory;
    const requested = new Set(resourceIds.map(id => id.toLowerCase()));
    const eligible = new Set(inventory.instances.filter(item => selectableEngine(item, inventory))
      .map(item => item.id.toLowerCase()));
    if ([...requested].some(id => !eligible.has(id)))
      throw new Error("Some selected instances are no longer available or resolved in fresh discovery. Refresh the inventory and review your selection; no run was created.");
    choices.append(element("p", `Inventory collected: ${inventory.collectedAt ? new Date(inventory.collectedAt).toLocaleString() : "not reported"}.`, "inventory-caption"));
    let supported = false;
    for (const item of inventory.instances) {
      const host = item.host || item.name;
      const eligible = selectableEngine(item, inventory);
      const label = element("label", "", "new-run-choice");
      const radio = element("input");
      radio.type = "checkbox";
      radio.name = "new-run-target";
      radio.value = item.id;
      radio.disabled = !eligible;
      radio.checked = eligible && requested.has(item.id.toLowerCase());
      radio.addEventListener("change", () => {
        const count = choices.querySelectorAll('input:checked').length;
        create.disabled = count < 1 || count > 400;
      });
      if (eligible) supported = true;
      label.append(radio, element("span", `${host || "Server not reported"} / ${item.instanceName || "Instance not reported"}`),
        element("small", eligible ? item.id : "Requires a resolved Arc machine/default MSSQLSERVER instance; named-instance execution is not implemented"));
      choices.append(label);
    }
    status.textContent = !inventory.instances.length ? "No Arc Database Engine instances were returned." :
      !supported ? "No Engine resolves to an observed Arc machine and supported default instance. Selection is unavailable." :
      "Select 1 to 400 Engines. Each instance gets an independent upgrade run. IDs are checked against fresh discovery at creation. No guest operation starts until you execute a stage.";
    create.disabled = requested.size < 1 || requested.size > 400;
  } catch (error) { status.textContent = error.message; }
}
document.getElementById("new-run").addEventListener("click", () => openNewRun());
document.getElementById("rename-run").addEventListener("click", renameCurrentRun);
document.getElementById("delete-draft").addEventListener("click", () => updateRunLifecycle(true));
document.getElementById("archive-run").addEventListener("click", () => updateRunLifecycle(false));
document.getElementById("show-archived").addEventListener("change", async () => {
  if (currentRun?.archived && !document.getElementById("show-archived").checked) {
    currentRun = undefined;
    selectStage(selectedStage);
  }
  try { await loadRuns(currentRun?.id); }
  catch (error) { document.getElementById("job-status").textContent = error.message; }
});
document.getElementById("plan-waves").addEventListener("click", openWavePlanner);
document.getElementById("add-plan-wave").addEventListener("click", addPlanWave);
document.getElementById("wave-plan-name").addEventListener("input", updateWaveSelections);
document.getElementById("wave-plan-target").addEventListener("change", updateWaveSelections);
document.getElementById("wave-resource-search").addEventListener("input", updateWaveSelections);
document.getElementById("wave-plan-form").addEventListener("submit", async event => {
  event.preventDefault();
  const save = document.getElementById("save-wave-plan");
  if (save.disabled) return;
  const waves = waveNames.map((input, index) => ({name: input.value.trim(),
    resourceIds: waveRows.filter(entry => entry.select.value === String(index)).map(entry => entry.item.id)}))
    .filter(wave => wave.resourceIds.length);
  save.disabled = true;
  waveSaving = true;
  try {
    const plan = await api("/api/wave-plans", {name: document.getElementById("wave-plan-name").value.trim(),
      targetBuild: document.getElementById("wave-plan-target").value, waves});
    wavePlans = [plan, ...wavePlans];
    renderWavePlans();
    document.getElementById("wave-plan-dialog").close();
    waveSaving = false;
  } catch (error) {
    waveSaving = false;
    document.getElementById("wave-plan-status").textContent = error.message;
    updateWaveSelections();
  }
});
document.getElementById("new-run-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = document.getElementById("create-run");
  if (button.disabled) return;
  button.disabled = true;
  let createdRuns;
  try {
    const result = await api("/api/runs", {resourceIds: Array.from(
      document.querySelectorAll('#new-run-targets input:checked'), input => input.value),
      targetBuild: document.getElementById("new-run-target-build").value});
    createdRuns = result.kind === "instance-upgrade-batch-v1" ? result.runs : [result];
    if (!Array.isArray(createdRuns) || !createdRuns.length || !createdRuns.every(run => run?.id))
      throw new Error("Run creation returned an invalid response. Reload run history before retrying.");
    currentRun = createdRuns[0];
  } catch (error) {
    document.getElementById("new-run-status").textContent = error.message;
    button.disabled = false;
    return;
  }
  discoveryScopes.delete(currentRun.id);
  document.getElementById("new-run-dialog").close();
  selectStage("discover");
  const feedback = document.getElementById("run-feedback");
  feedback.hidden = false;
  feedback.textContent = `${createdRuns.length === 1 ? "Upgrade run created" : `${createdRuns.length} independent upgrade runs created; the first is selected`}. Engine and machine identities are fixed. No guest or SQL operation has started. Execute stages for each run from the upgrade-run selector.`;
  try { await loadRuns(currentRun.id); }
  catch (error) { feedback.textContent += " Could not refresh run history: " + error.message; }
});
document.getElementById("run-select").addEventListener("change", async event => {
  document.getElementById("run-feedback").hidden = true;
  currentRun = event.target.value ? {id: event.target.value} : undefined;
  try {
    if (currentRun) {
      await refreshRun();
      if (isAssessmentCase(currentRun)) selectStage("assess");
    }
    else selectStage(selectedStage);
  } catch (error) { document.getElementById("job-status").textContent = error.message; }
});
document.getElementById("expert-question").addEventListener("input", event => {
  expertDrafts.set(expertKey(), event.target.value);
  document.getElementById("ask-expert").disabled =
    expertAnswers.get(expertKey())?.status === "running" || !event.target.value.trim();
});
document.getElementById("expert-question-form").addEventListener("submit", event => {
  event.preventDefault();
  const question = document.getElementById("expert-question").value.trim();
  if (question) askExpert(question);
});
document.getElementById("explain-evidence").addEventListener("click", () =>
  askExpert("Explain the observed evidence, identify missing checks and recommend the next safe steps.", "explain"));
selectStage("discover");
(async () => {
  try {
    controller = await api("/api/config");
    renderKnowledge();
    refreshKnowledge();
    loadWavePlans();
    document.getElementById("controller-notice").textContent = controller.executionEnabled ?
      "Live Arc inventory. Target-bound runs, explicit approvals and retained evidence. Technical preview; not production qualification." :
      "Read-only execution mode. Inventory, planning and retained evidence are available; native stages are disabled.";
    const query = new URLSearchParams(window.location.search);
    if (query.get("archived") === "1") document.getElementById("show-archived").checked = true;
    const runId = query.get("run");
    await loadRuns(runId);
    if (runId && document.getElementById("run-select").value === runId) {
      currentRun = await api(`/api/runs/${encodeURIComponent(runId)}`);
      const requestedStage = query.get("stage");
      selectStage(Object.hasOwn(stages, requestedStage) ? requestedStage : "discover");
    }
    renderRun();
  } catch (error) { document.getElementById("controller-notice").textContent = error.message; }
})();
setInterval(async () => {
  if (!currentRun?.previewSnapshot && currentRun?.jobs?.some(job => job.status === "running")) {
    try { await refreshRun(); }
    catch (error) { document.getElementById("job-status").textContent = error.message; }
  }
}, 4000);
