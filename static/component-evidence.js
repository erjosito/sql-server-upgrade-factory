"use strict";
(() => {
  const memories = new Map();
  const fields = {
    plan: ["scopeRef", "planRef", "outageRef", "versionSupportRef"],
    recovery: ["scopeRef", "backupRef", "recoveryRef", "artifactProtectionRef"],
    validation: ["scopeRef", "testRef", "acceptanceRef"]
  };
  function node(parent, tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = String(text);
    if (className) item.className = className;
    parent.appendChild(item);
    return item;
  }
  function grid(parent, rows, columns, caption) {
    const scroll = node(parent, "div", undefined, "inventory-table-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("aria-label", caption);
    const table = node(scroll, "table", undefined, "inventory-table");
    node(table, "caption", caption);
    const head = node(node(table, "thead"), "tr");
    columns.forEach(([label]) => node(head, "th", label));
    const body = node(table, "tbody");
    rows.forEach(row => {
      const tr = node(body, "tr");
      columns.forEach(([, key]) => node(tr, "td", row[key] ?? "Not recorded"));
    });
  }
  function facts(parent, values) {
    const list = node(parent, "dl", undefined, "inventory-facts");
    values.forEach(([label, value]) => {
      node(list, "dt", label); node(list, "dd", value ?? "Not captured");
    });
  }
  function reasons(parent, title, values) {
    if (!values?.length) return;
    node(parent, "h4", title);
    const list = node(parent, "ul");
    values.forEach(value => node(list, "li", value));
  }
  function ownerForm(parent, run, stage, view, memory, options) {
    if (!view.reviewAllowed) {
      node(parent, "p", view.reviewUnavailableReason || "This record cannot append component owner evidence.", "inventory-caption");
      return;
    }
    const eligible = view.components.filter(item => item.detection === "detected" || item.postSignals?.length);
    if (!view.inventoryDigest || !eligible.length) {
      node(parent, "p", "Owner records require genuine recorded detection and a pre-upgrade inventory digest. Missing observations cannot be replaced with a declaration. Collection occurs only in normal future staged calls, not by opening this panel.", "inventory-caption");
      return;
    }
    const form = node(parent, "form", undefined, "component-owner-form");
    node(form, "h4", "Append one component-owner evidence record");
    node(form, "p", "Operator attestation only, not an automated verification, AI approval, compatibility override or native Setup result. Enter secret-safe evidence/document references, never credentials, package/report contents or job commands.", "inventory-caption");
    const componentLabel = node(form, "label", "Component ");
    const component = node(componentLabel, "select");
    component.setAttribute("aria-label", "Reviewed component");
    eligible.forEach(item => {
      const option = node(component, "option", item.name); option.value = item.id;
    });
    component.value = memory.component || eligible[0].id;
    const phaseLabel = node(form, "label", " Evidence phase ");
    const phase = node(phaseLabel, "select");
    phase.setAttribute("aria-label", "Component evidence phase");
    Object.keys(fields).forEach(name => { const option = node(phase, "option", name); option.value = name; });
    phase.value = memory.phase || (["validate", "signoff"].includes(stage) ? "validation" : stage === "prepare" ? "recovery" : "plan");
    const ownerLabel = node(form, "label", " Responsible owner ");
    const owner = node(ownerLabel, "input"); owner.required = true; owner.maxLength = 128;
    owner.value = memory.owner || ""; owner.setAttribute("aria-label", "Responsible component owner");
    owner.addEventListener("input", () => { memory.owner = owner.value; });
    const decisionLabel = node(form, "label", " Explicit decision ");
    const decision = node(decisionLabel, "select");
    decision.setAttribute("aria-label", "Component owner decision");
    const references = node(form, "fieldset");
    const submit = node(form, "button", "Append operator record"); submit.type = "submit";
    const feedback = node(form, "p", memory.feedback || "", "inventory-caption");
    feedback.setAttribute("role", "status");
    let inputs = {};
    function update() {
      memory.component = component.value; memory.phase = phase.value;
      decision.replaceChildren();
      const choices = phase.value === "validation" ? ["tested", "blocked"] : ["reviewed", "blocked"];
      choices.forEach(value => { const option = node(decision, "option", value); option.value = value; });
      decision.value = choices[0];
      references.replaceChildren(); node(references, "legend", "Required secret-safe references");
      inputs = {};
      fields[phase.value].forEach(field => {
        const label = node(references, "label", `${field} `), input = node(label, "input");
        input.required = true; input.maxLength = 256; input.setAttribute("aria-label", field);
        const key = `${component.value}:${phase.value}:${field}`;
        input.value = memory[key] || "";
        input.addEventListener("input", () => { memory[key] = input.value; });
        inputs[field] = input;
      });
      const noPair = phase.value === "validation" && !view.postInventoryDigest;
      submit.disabled = Boolean(options.nativeRunning || memory.saving || noPair);
      if (noPair) feedback.textContent = "Validation references require a recorded post-upgrade inventory; none is available.";
      else if (options.nativeRunning) feedback.textContent = "A controller job is running. Wait for a stable recorded boundary.";
      else feedback.textContent = memory.feedback || "";
    }
    component.addEventListener("change", update); phase.addEventListener("change", update); update();
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      memory.saving = true; submit.disabled = true;
      let stored = false;
      try {
        const body = {componentId: component.value, phase: phase.value, inventoryDigest: view.inventoryDigest,
          targetBuild: view.targetBuild, owner: owner.value, decision: decision.value,
          evidence: Object.fromEntries(Object.entries(inputs).map(([field, input]) => [field, input.value]))};
        if (phase.value === "validation") body.postInventoryDigest = view.postInventoryDigest;
        await options.api(`/api/runs/${encodeURIComponent(run.id)}/components/reviews`, body);
        stored = true;
        memory.saving = false;
        memory.feedback = "Operator record retained. Original run checks and inventory were not rewritten.";
        await options.onSaved(run.id);
      } catch (error) {
        memory.feedback = `${stored ? "Record retained, but refreshing failed" : "Submission not confirmed; inspect retained records before retrying"}: ${error.message}`;
      } finally {
        memory.saving = false; update(); feedback.textContent = memory.feedback;
      }
    });
  }
  function render(container, run, stage, options = {}) {
    const panel = node(container, "details", undefined, "scope-details component-evidence");
    panel.id = "component-evidence";
    const key = `${run?.id || "estate"}:${stage}`;
    if (!memories.has(key)) memories.set(key, {});
    let memory = memories.get(key);
    const binding = `${run?.componentCoverage?.inventoryDigest}:${run?.componentCoverage?.postInventoryDigest}:${run?.targetBuild}`;
    if (memory.binding !== binding) {
      memory = {open: memory.open, binding};
      memories.set(key, memory);
    }
    panel.open = memory.open ?? (["plan", "prepare", "validate", "signoff"].includes(stage) &&
      !run.componentCoverage?.validationAccepted);
    panel.addEventListener("toggle", () => { memory.open = panel.open; });
    node(panel, "summary", "SQL components and integration dependencies");
    const view = run?.componentCoverage;
    if (!view) {
      node(panel, "p", "Host/component inventory is not captured in Arc resource discovery alone. SSIS runtimes/SSISDB/jobs, SSRS, SSAS, DQS/MDS, PolyBase, external scripts, Full-Text, replication, CLR, providers and third-party extensions remain unknown until bounded metadata is genuinely collected. No component compatibility or package tests are inferred.", "inventory-caption");
      return;
    }
    node(panel, "p", view.notice, "inventory-caption");
    facts(panel, [["Recorded target build", view.targetBuild],
      ["Pre-upgrade captured UTC", view.inventory?.capturedAtUtc],
      ["Pre-upgrade normalized inventory SHA256", view.inventoryDigest],
      ["Required pre-upgrade scope", view.scopeComplete ? "Captured within stated bounds, not exhaustive software discovery" : "Incomplete / unknown"],
      ["Post-upgrade captured UTC", view.postInventory?.capturedAtUtc],
      ["Post-upgrade normalized inventory SHA256", view.postInventoryDigest],
      ["Upgrade component gate", view.upgradeAllowed ? "Recorded prerequisites satisfied; other native gates still apply" : "Blocked"],
      ["Component test/acceptance gate", view.validationAccepted ? "Reference-backed operator attestations recorded, not automated certification" : "Pending / blocked"]]);
    if (view.inventoryError) node(panel, "p", view.inventoryError, "inventory-caption");
    if (view.postInventoryError) node(panel, "p", view.postInventoryError, "inventory-caption");
    if (run.componentValidationResolved)
      node(panel, "p", "The historical Validate record still shows its original component-test block. Subsequent exact-inventory-pair owner attestations resolve only that acceptance item for Signoff; original native checks are not rewritten.", "inventory-caption");
    reasons(panel, "Upgrade requirements still open", view.upgradeReasons);
    if (["validate", "signoff"].includes(stage)) reasons(panel, "Component acceptance still open", view.acceptanceReasons);
    for (const item of view.components || []) {
      const detail = node(panel, "details", undefined, "scope-details");
      node(detail, "summary", `${item.name}: ${item.detection} / ${item.assessment}`);
      facts(detail, [["Plan / supported path and outage", item.plan], ["Prepare / recovery artifacts", item.recovery],
        ["Validate / required actual tests", item.validation], ["Observed pre/post metadata comparison", item.comparison],
        ["Compared signal counts (pre / post)", `${item.preSignalCount ?? "Not recorded"} / ${item.postSignalCount ?? "Not recorded"}`],
        ["Different bounded metadata rows (pre / post)", `${item.differentPreRows ?? "Not recorded"} / ${item.differentPostRows ?? "Not recorded"}`]]);
      node(detail, "p", "Detection markers or unchanged metadata do not prove package execution, matching versions, successful migration or functional compatibility. Different rows may reflect changed versions/flags, not an installed or removed component. Comparison covers collected bounded metadata only.", "inventory-caption");
      for (const [label, signals] of [["Pre-upgrade", item.signals], ["Post-upgrade", item.postSignals]]) {
        if (!signals?.length) continue;
        const rows = signals.map(signal => ({section: signal.section, metadata: JSON.stringify(signal.row)}));
        grid(detail, rows, [["Section", "section"], ["Observed metadata", "metadata"]],
          `${label}: at most ${item.observationLimit} signals shown; bounded sections below retain the collected rows`);
      }
      for (const [phase, record] of Object.entries(item.ownerRecords || {}))
        node(detail, "p", record ? `${phase}: operator-attested ${record.decision}; owner ${record.owner}; UTC ${record.createdAt}; record ${record.id}. References: ${JSON.stringify(record.evidence)}` : `${phase}: No current-bound owner record.`);
    }
    const inventories = node(panel, "details", undefined, "scope-details");
    node(inventories, "summary", "Collected metadata sections, limits and errors");
    for (const [label, inventory] of [["Pre-upgrade", view.inventory], ["Post-upgrade", view.postInventory]]) {
      if (!inventory) continue;
      for (const [name, section] of Object.entries(inventory.sections)) {
        const detail = node(inventories, "details", undefined, "scope-details");
        node(detail, "summary", `${label} ${name}: ${section.status}; ${section.rows.length}/${section.limit} rows; truncated ${section.truncated}`);
        if (section.errorType) node(detail, "p", `Collection error ${section.errorType}; SQL error ${section.sqlErrorNumber ?? "not reported"}`);
        for (const error of section.errors || []) node(detail, "p", JSON.stringify(error));
        if (section.rows.length) grid(detail, section.rows.map(row => ({metadata: JSON.stringify(row)})),
          [["Observed metadata", "metadata"]], `${label} ${name}, bounded metadata only`);
      }
    }
    ownerForm(panel, run, stage, view, memory, options);
    const history = node(panel, "details", undefined, "scope-details");
    node(history, "summary", `Append-only owner record history: ${view.reviewHistoryCount || 0} records${view.reviewHistoryTruncated ? ", last 100 shown" : ""}`);
    for (const record of view.reviewHistory || [])
      node(history, "p", `${record.createdAt} / ${record.componentId} / ${record.phase} / ${record.decision} / ${record.id} / ${record.recordType}. Inventory ${record.inventoryDigest}; post ${record.postInventoryDigest || "not applicable"}; target ${record.targetBuild}. Owner ${record.owner}. References ${JSON.stringify(record.evidence)}`);
  }
  window.FactoryComponentEvidence = Object.freeze({render});
})();
