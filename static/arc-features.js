/* Render recorded configuration only; viewing a snapshot never starts collection. */
(() => {
  function node(tag, text) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    return result;
  }
  function render(container, inventory) {
    const panel = node("details");
    panel.className = "scope-details";
    panel.append(node("summary", "Arc feature configuration: BPA, backups and supporting services"));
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
