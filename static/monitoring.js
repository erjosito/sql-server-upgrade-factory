/* Supplemental monitoring is separate from stage outcomes and never initiates guest work. */
(() => {
  const views = new Map();
  function node(tag, text) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    return result;
  }
  function render(container, run, stage, {api, onSaved}) {
    if (!run?.id) return;
    const panel = node("details");
    panel.className = "scope-details";
    panel.append(node("summary", "Azure Monitor: configuration and stage evidence"));
    container.append(panel);
    panel.append(node("p", "Read-only AMA, DCR and workspace checks. Existing host metrics and event summaries only; no installation, configuration changes or native approval."));
    const key = `${run.id}:${stage}`;
    const state = views.get(key) || {};
    views.set(key, state);
    const body = node("div");
    panel.append(body);
    function paint() {
      body.replaceChildren();
      if (state.error) body.append(node("p", state.error));
      const load = node("button", state.loading ? "Loading monitoring evidence..." : "Load saved monitoring evidence");
      load.disabled = !!state.loading;
      load.addEventListener("click", () => update(false));
      body.append(load);
      if (!state.data) return;
      body.append(node("p", state.data.notice));
      if (state.data.unavailableReason) body.append(node("p", state.data.unavailableReason));
      const select = node("select");
      select.setAttribute("aria-label", "Recorded monitoring target");
      for (const target of state.data.targets) {
        const option = node("option", `${target.server} / ${target.instance} / ${target.resourceId}`);
        option.value = target.resourceId;
        select.append(option);
      }
      const collect = node("button", state.loading ? "Retrieving..." : "Check configuration and retrieve stage monitoring");
      collect.disabled = !!state.loading || !state.data.collectionAllowed;
      collect.addEventListener("click", () => update(true, select.value));
      body.append(select, collect);
      if (state.data.window) body.append(node("p",
        `${state.data.window.purpose}: ${state.data.window.startUtc} to ${state.data.window.endUtc}`));
      if (!state.data.records.length) body.append(node("p", "No monitoring evidence retained for this stage. No health or compatibility conclusion."));
      for (const record of state.data.records.slice(0, 3)) {
        const evidence = node("details");
        evidence.append(node("summary", `${record.createdAt}: ${record.status} / configuration ${record.configuration.status}`));
        if (record.error) evidence.append(node("p", record.error));
        evidence.append(node("p", "Ingestion verified for recorded window: " +
          (record.configuration.ingestionVerifiedForWindow ? "yes, for queried datasets only" : "no")));
        const pre = node("pre", JSON.stringify(record, null, 2));
        evidence.append(pre);
        body.append(evidence);
      }
    }
    async function update(collect, resourceId) {
      if (state.loading) return;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const path = `/api/runs/${encodeURIComponent(run.id)}/monitoring/${encodeURIComponent(stage)}`;
        if (collect) await api(path, {resourceId});
        state.data = await api(path);
        if (collect && onSaved) await onSaved(run.id);
      } catch (error) {
        state.error = error.message;
      } finally {
        state.loading = false;
        paint();
      }
    }
    paint();
  }
  window.FactoryMonitoring = {render};
})();
