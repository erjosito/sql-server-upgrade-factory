"use strict";
(() => {
  const memories = new Map();
  function node(parent, tag, text) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = String(text);
    parent.appendChild(item);
    return item;
  }
  function download(parent, runId, record, label) {
    const link = node(parent, "a", label);
    link.href = `/api/runs/${encodeURIComponent(runId)}/regression/evaluations/${encodeURIComponent(record.id)}/download`;
    link.className = "source-link";
  }
  function render(container, run, options = {}) {
    if (!run?.id) return;
    const view = run.databaseRegression;
    const panel = node(container, "details");
    panel.className = "scope-details";
    node(panel, "summary", "DBA database regression policy and retained evaluations");
    if (!view) {
      node(panel, "p", "Regression records unavailable. Reload the selected run; no policy outcome is inferred.");
      return;
    }
    if (!memories.has(run.id)) memories.set(run.id, {});
    const memory = memories.get(run.id);
    panel.open = memory.open ?? false;
    panel.addEventListener("toggle", () => { memory.open = panel.open; });
    node(panel, "p", view.notice);
    node(panel, "p", "This first increment evaluates existing Prepare/Validate observations. It does not collect SQL independently or enable customer-instance execution. Windows and the top-query sample come from the retained observations.");
    const current = view.currentPolicy;
    node(panel, "p", current ? `Current policy: ${current.profile.name}, version ${current.version}, recorded ${current.createdAt}.` : "No regression policy recorded.");
    if (current) {
      node(panel, "p", `Required databases: ${current.profile.databases.join(", ")}. Minimum executions per query on EACH side: ${current.profile.minimumExecutions}. Regression requires an increase strictly greater than BOTH ${current.profile.maxIncreaseMs} ms AND ${current.profile.maxIncreasePercent}%. DBA confirms comparable workload windows: ${current.profile.workloadComparable ? "yes (operator declaration, not independently verified)" : "no"}.`);
    }
    const latest = view.latestEvaluation;
    if (latest) {
      node(panel, "h4", view.stale ? "Historical evaluation - STALE for current evidence or policy" : "Latest retained evaluation");
      node(panel, "p", `${latest.status}; policy version ${latest.policy.version}; recorded ${latest.createdAt}. Passed queries: ${latest.counts.passed}; regressed queries: ${latest.counts.regressed}; inconclusive queries or missing database cohorts: ${latest.counts.inconclusive}.`);
      if (view.stale) node(panel, "p", "Do not use this historical result as the current outcome. Explicitly evaluate the current evidence and policy.");
      for (const [label, window] of Object.entries(latest.windows || {}))
        node(panel, "p", `${label} UTC: ${window.windowStartUtc || "not recorded"} to ${window.windowEndUtc || "not recorded"}.`);
      node(panel, "p", `Evidence SHA-256: ${latest.evidenceDigest}.`);
      for (const database of latest.databases) {
        node(panel, "h5", `${database.databaseName}: ${database.status}`);
        if (database.reason) node(panel, "p", database.reason);
        node(panel, "p", `Queries outside the compared top-query sample: before ${database.omittedBeforeQueries ?? "unknown"}, after ${database.omittedAfterQueries ?? "unknown"}. They are not covered by this policy result.`);
        for (const query of database.queries) {
          const measurement = query.measurement;
          node(panel, "p", `Query ${query.queryId ?? "identity unavailable"} (${query.queryHash ?? "hash unavailable"}): ${query.status}. ${query.reason}${measurement ? ` Before ${measurement.before.meanDurationMs} ms / ${measurement.before.executionCount} executions; after ${measurement.after.meanDurationMs} ms / ${measurement.after.executionCount} executions; change ${measurement.changeMs} ms (${measurement.changePercent}%).` : ""}`);
        }
      }
      download(panel, run.id, latest, "Download exact retained regression report (private)");
    } else node(panel, "p", "Not evaluated. A saved policy does not constitute a passed test.");
    const feedback = node(panel, "p", memory.feedback || "");
    feedback.setAttribute("role", "status");
    const controls = [];
    async function submit(path, body) {
      if (memory.saving) return;
      memory.saving = true;
      controls.forEach(control => { control.disabled = true; });
      let retained = false;
      try {
        await options.api(`/api/runs/${encodeURIComponent(run.id)}/regression/${path}`, body);
        retained = true;
        memory.saving = false;
        memory.feedback = "Regression record retained. Engine checks and Signoff were not changed.";
        await options.onSaved(run.id);
      } catch (error) {
        memory.feedback = `${retained ? "Record retained, but refreshing failed" : "Submission not confirmed; reload retained records before retrying"}: ${error.message}`;
      } finally {
        memory.saving = false;
        controls.forEach(control => { control.disabled = false; });
        feedback.textContent = memory.feedback;
      }
    }
    if (view.policyAllowed && options.api) {
      const form = node(panel, "form");
      form.className = "component-owner-form";
      node(form, "h4", "Append a policy version");
      node(form, "p", "Thresholds are operator-selected, not Microsoft recommendations. New versions retain prior policies and invalidate their current-result status.");
      node(form, "p", "Workload confirmation applies only to the exact observations currently recorded. New observations require a new confirmation/policy version.");
      const initial = current?.profile || {};
      function input(key, label, value, type = "text") {
        const field = node(node(form, "label", label), key === "databases" ? "textarea" : "input");
        field.type = type;
        field.required = true;
        field.setAttribute("aria-label", label);
        field.value = memory[key] ?? value;
        field.addEventListener("input", () => { memory[key] = field.value; });
        if (type === "number") { field.min = key === "minimumExecutions" ? "1" : "0"; field.max = "1000000000"; field.step = key === "minimumExecutions" ? "1" : "any"; }
        return field;
      }
      const name = input("name", "Policy name", initial.name || "");
      name.maxLength = 120;
      const databases = input("databases", "Exact database names, one per line", initial.databases?.join("\n") || "");
      const minimum = input("minimumExecutions", "Minimum executions per query on each side", initial.minimumExecutions ?? "", "number");
      const absolute = input("maxIncreaseMs", "Allowed mean duration increase (ms)", initial.maxIncreaseMs ?? "", "number");
      const relative = input("maxIncreasePercent", "Allowed mean duration increase (%)", initial.maxIncreasePercent ?? "", "number");
      const confirmation = node(node(form, "label", "I confirm comparable workload windows, including workload mix, business activity and concurrency."), "input");
      confirmation.type = "checkbox";
      if (memory.confirmationDigest !== view.evidenceDigest) {
        memory.workloadComparable = Boolean(initial.workloadComparable && current?.workloadEvidenceDigest === view.evidenceDigest);
        memory.confirmationDigest = view.evidenceDigest;
      }
      confirmation.checked = memory.workloadComparable;
      confirmation.addEventListener("change", () => { memory.workloadComparable = confirmation.checked; });
      const save = node(form, "button", "Append policy version");
      save.type = "submit"; save.disabled = Boolean(memory.saving); controls.push(save);
      form.addEventListener("submit", event => {
        event.preventDefault();
        if (save.disabled) return;
        submit("policies", {expectedVersion: current?.version || 0, evidenceDigest: view.evidenceDigest, profile: {
          name: name.value, databases: databases.value.split(/\r?\n/).filter(value => value.length),
          minimumExecutions: Number(minimum.value), maxIncreaseMs: Number(absolute.value),
          maxIncreasePercent: Number(relative.value), workloadComparable: confirmation.checked
        }});
      });
    } else node(panel, "p", view.unavailableReason || "Policy editing unavailable.");
    if (view.evaluationAllowed && options.api) {
      const evaluate = node(panel, "button", "Evaluate recorded observations (no SQL execution)");
      evaluate.type = "button"; evaluate.disabled = Boolean(memory.saving); controls.push(evaluate);
      evaluate.addEventListener("click", () => {
        if (!evaluate.disabled) submit("evaluations", {policyId: current.id, evidenceDigest: view.evidenceDigest});
      });
    }
    const history = node(panel, "details");
    node(history, "summary", `Retained history: ${view.policies.length} policies, ${view.evaluations.length} evaluations`);
    for (const policy of view.policies)
      node(history, "p", `Policy ${policy.version}: ${policy.profile.name}, ${policy.createdAt}. ${JSON.stringify(policy.profile)}`);
    for (const record of view.evaluations) {
      node(history, "p", `${record.created}: ${record.status}; policy version ${record.policyVersion}. Historical outcome at evaluation time, not necessarily current.`);
      download(history, run.id, record, "Download historical report");
    }
  }
  window.FactoryRegression = Object.freeze({render});
})();
