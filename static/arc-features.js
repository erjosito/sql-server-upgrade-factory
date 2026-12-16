/* Render recorded configuration only; viewing a snapshot never starts collection. */
(() => {
  function node(tag, text) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    return result;
  }
  function render(container, inventory) {
    const audits = new Map();
    for (const item of inventory.instances || []) {
      const audit = item.dbatoolsAudit;
      if (audit?.facts?.machineResourceId) audits.set(audit.facts.machineResourceId.toLowerCase(), audit);
    }
    for (const item of inventory.machines || []) {
      const audit = item.arcFeatures?.features?.find(feature => feature.id === "dbatools-audit");
      if (audit && item.id) audits.set(item.id.toLowerCase(), audit);
    }
    if (audits.size) {
      const summary = node("details");
      summary.className = "scope-details";
      const counts = new Map();
      for (const audit of audits.values()) counts.set(audit.state, (counts.get(audit.state) || 0) + 1);
      summary.append(node("summary", `dbatools host audit: ${[...counts].map(([state, count]) => `${count} ${state}`).join(", ")}`));
      summary.append(node("p", "Azure-held custom Audit observations, not execution readiness. Expand Arc feature configuration for assignment/report provenance and enablement prerequisites."));
      const enablement = node("a", "Audit scope, prerequisites, licensing and approval-gated enablement");
      enablement.href = "/knowledge/machine-configuration-dbatools";
      summary.append(enablement);
      for (const [identity, audit] of audits) {
        summary.append(node("p", `${identity}: ${audit.state}; versions ${(audit.facts?.versions || []).join(", ") || "not reported"}; evaluated ${audit.facts?.evaluatedAt || "unknown"}`));
      }
      container.append(summary);
    }
    const panel = node("details");
    panel.className = "scope-details";
    panel.append(node("summary", "Arc feature configuration: BPA, backups, dbatools audit and supporting services"));
    container.append(panel);
    const collection = inventory.arcFeatureCollection;
    if (!collection) {
      panel.append(node("p", "Arc feature configuration was not collected in this snapshot. Refresh live inventory or collect a new Discover stage; historical evidence is unchanged."));
      return;
    }
    panel.append(node("p", `${collection.collectedAt}: ${collection.status}. ${collection.notice}`));
    for (const [kind, items] of [["SQL instance", inventory.instances || []], ["Arc server", inventory.machines || []]]) {
      for (const item of items) {
        const group = node("details");
        group.append(node("summary", `${kind}: ${item.name || item.instanceName || item.id}`));
        group.append(node("p", item.id));
        if (item.dbatoolsAudit) {
          group.append(node("p", `dbatools: ${item.dbatoolsAudit.state} (exact Arc host observation; not execution readiness)`));
        }
        panel.append(group);
        const report = item.arcFeatures;
        if (!report) {
          group.append(node("p", "Feature configuration not collected for this resource."));
          continue;
        }
        for (const error of report.errors || []) group.append(node("p", error));
        const scroll = node("div");
        scroll.className = "inventory-table-scroll";
        const table = node("table");
        table.className = "inventory-table";
        const head = node("tr");
        for (const title of ["Feature", "Configuration", "Eligibility", "Observed facts and limits"]) head.append(node("th", title));
        table.append(head);
        for (const feature of report.features) {
          const row = node("tr");
          row.append(node("td", feature.title), node("td", feature.state),
            node("td", `${feature.eligibility?.state || "not-evaluated"}: ${(feature.eligibility?.reasons || []).join(" ")}`));
          const details = node("td");
          details.append(node("pre", JSON.stringify(feature.facts, null, 2)), node("p", feature.limitations));
          if (feature.id === "dbatools-audit") {
            for (const [label, value] of [["Azure guest assignment", feature.facts?.assignmentLink],
              ["Azure audit report", feature.facts?.reportLink]]) {
              if (typeof value !== "string" || !value.startsWith("https://portal.azure.com/#resource/")) continue;
              const link = node("a", label);
              link.href = value;
              link.target = "_blank";
              link.rel = "noopener noreferrer";
              details.append(link);
            }
          }
          row.append(details);
          table.append(row);
        }
        scroll.append(table);
        group.append(scroll);
      }
    }
  }
  window.FactoryArcFeatures = {render};
})();
