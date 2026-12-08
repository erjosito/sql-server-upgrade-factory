"use strict";
(() => {
  const statuses = {
    captured: "Captured, representativeness not verified", collected: "Collected per database",
    disabled: "Disabled", empty: "Query Store is empty", empty_snapshot: "No active callers observed",
    no_workload_in_window: "No retained workload in window",
    window_too_short: "Window too short for a complete runtime interval",
    window_not_ready: "Post-upgrade window not ready",
    boundary_unavailable: "Upgrade completion boundary not proven",
    permission_denied: "Permission denied", error: "Collection error",
    unavailable: "Unavailable", unsupported: "Unsupported SQL version",
    no_scoped_databases: "No scoped user databases"
  };
  function node(parent, tag, text) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = String(text);
    parent.appendChild(element);
    return element;
  }
  function table(parent, rows, columns) {
    const grid = node(parent, "table");
    const head = node(node(grid, "thead"), "tr");
    columns.forEach(([label]) => node(head, "th", label));
    const body = node(grid, "tbody");
    rows.forEach(row => {
      const tr = node(body, "tr");
      columns.forEach(([, key]) => node(tr, "td", row[key] ?? "Not available"));
    });
  }
  function summary(parent, evidence) {
    node(parent, "p", evidence ? (statuses[evidence.status] || evidence.status || "Unavailable") : "Not captured");
    if (!evidence) return false;
    node(parent, "p", `Source: ${evidence.source || "Not recorded"}. Captured UTC: ${evidence.capturedAtUtc || "Not recorded"}. Completed UTC: ${evidence.completedAtUtc || "Not recorded"}.`);
    if (evidence.limitations) node(parent, "p", evidence.limitations);
    if (evidence.requiredPermission) node(parent, "p", `Required permission: ${evidence.requiredPermission}`);
    if (evidence.errorType) node(parent, "p", `Collection error: ${evidence.errorType}; SQL error: ${evidence.sqlErrorNumber ?? "not available"}`);
    return true;
  }
  function connectionOverview(parent, rows, target) {
    const groups = new Map();
    rows.forEach(row => {
      const key = JSON.stringify([row.clientAddress ?? null, row.hostName ?? null, row.transport ?? null, row.addressKind ?? null]);
      if (!groups.has(key)) groups.set(key, {
        rows: [], label: `${row.clientAddress || "Address not available"} | ${row.hostName || "Host not available"} | ${row.transport || "Transport not available"} | ${row.addressKind || "Address kind not recorded"}`
      });
      groups.get(key).rows.push(row);
    });
    const overview = node(parent, "div");
    overview.className = "connection-overview";
    node(overview, "h5", "Client-to-SQL overview");
    node(overview, "p", `${groups.size} observed endpoint groups -> ${target}. Host names are client supplied; groups are not verified applications or owners.`);
    const controls = node(overview, "div");
    controls.className = "connection-clients";
    const selection = node(parent, "p");
    selection.setAttribute("aria-live", "polite");
    const reference = node(parent, "div");
    const buttons = [];
    function show(selected, label, active) {
      selection.textContent = `${label}: ${selected.length} observed connection rows.`;
      buttons.forEach(button => button.setAttribute("aria-pressed", String(button === active)));
      reference.replaceChildren();
      table(reference, selected, [
        ["Session", "sessionId"], ["Connection ID", "connectionId"],
        ["Transport", "transport"], ["Address kind", "addressKind"],
        ["Client address", "clientAddress"], ["Client port", "clientPort"],
        ["Client host (unverified)", "hostName"], ["Program (unverified)", "programName"],
        ["Current database", "databaseName"]
      ]);
    }
    function control(label, selected) {
      const button = node(controls, "button");
      button.type = "button";
      button.className = "connection-client-button";
      node(button, "span", label);
      const badge = node(button, "strong", selected.length);
      badge.className = "connection-count";
      button.addEventListener("click", () => show(selected, label, button));
      buttons.push(button);
      return button;
    }
    const all = control("All observed clients", rows);
    groups.forEach(group => control(`${group.label} -> ${target}`, group.rows));
    show(rows, "All observed clients", all);
  }
  function callers(parent, evidence, title, target) {
    node(parent, "h4", title);
    if (!summary(parent, evidence)) return;
    if (!["captured", "empty_snapshot"].includes(evidence.status)) {
      node(parent, "p", "No successful active-connection inventory is available for this observation.");
      return;
    }
    if (!Array.isArray(evidence.rows)) {
      node(parent, "p", "Connection rows not recorded. No connection counts inferred.");
      return;
    }
    const rows = evidence.rows;
    node(parent, "p", `Returned ${rows.length} active connection rows at capture; limit ${evidence.limit ?? "not recorded"}. Truncated: ${evidence.truncated === undefined ? "not recorded" : evidence.truncated ? "yes" : "no"}. MARS can produce multiple connection rows per session. These are not connection attempts, unique users or hourly historical session counts. Not a complete dependency map.`);
    connectionOverview(parent, rows, target);
  }
  function queryComparison(parent, comparison) {
    node(parent, "h3", "Query duration before / after (Query Store)");
    node(parent, "p", "Informational comparison only. Not a performance pass/fail gate, p95, or end-to-end application latency.");
    if (!comparison) {
      node(parent, "p", "Not captured. Genuine before and after Query Store evidence is required.");
      return;
    }
    const labels = {
      not_captured: "Not captured", not_comparable: "Not comparable",
      partial: "Comparable subset only", comparable: "Comparable retained measurements (not performance acceptance)"
    };
    node(parent, "p", labels[comparison.status] || "Comparison unavailable");
    if (comparison.reason) node(parent, "p", comparison.reason);
    if (comparison.notice) node(parent, "p", comparison.notice);
    node(parent, "p", `Recorded Upgrade start UTC: ${comparison.upgradeStartedUtc || "not proven"}; completion UTC: ${comparison.upgradeCompletedUtc || "not proven"}. Windows must exclude upgrade-time activity.`);
    for (const [label, snapshot] of [["Before: Prepare", comparison.before], ["After: Validate", comparison.after]]) {
      node(parent, "h4", label);
      summary(parent, snapshot);
      if (!snapshot) continue;
      node(parent, "p", `Requested window UTC: ${snapshot.windowStartUtc || "not captured"} to ${snapshot.windowEndUtc || "not captured"}. Selected-query limit: ${snapshot.queryLimitPerDatabase ?? "not recorded"}; plan-ID limit per query: ${snapshot.planIdLimitPerQuery ?? "not recorded"}.`);
      if (snapshot.scope) node(parent, "p", `SQL instance: ${snapshot.scope.serverName || "not recorded"}; engine: ${snapshot.scope.engineVersion || "not recorded"}; recorded run: ${snapshot.scope.runId || "not recorded"}.`);
    }
    const number = value => typeof value === "number" && Number.isFinite(value)
      ? value.toLocaleString(undefined, {maximumSignificantDigits: 6}) : "Not comparable";
    const plans = query => query?.planIds
      ? `${query.planIds.join(", ")}${query.planIdsOmittedCount ? ` (${query.planIdsOmittedCount} omitted)` : ""}` : "Not captured";
    (comparison.databases || []).forEach(db => {
      node(parent, "h4", db.databaseName);
      node(parent, "p", labels[db.status] || "Not comparable");
      if (db.reason) node(parent, "p", db.reason);
      for (const [label, coverage, state] of [
        ["Before", db.beforeCoverage, db.beforeState], ["After", db.afterCoverage, db.afterState]
      ]) {
        node(parent, "p", `${label}: ${statuses[state] || state || "not captured"}. ${coverage?.executionCount ?? "Unknown"} executions, ${coverage?.queriesInWindow ?? "unknown"} queries, ${coverage?.plansInWindow ?? "unknown"} plans, ${coverage?.completeIntervalCount ?? "unknown"} complete intervals. Observed interval UTC: ${coverage?.firstIntervalUtc || "none"} to ${coverage?.lastIntervalUtc || "none"}.`);
      }
      node(parent, "p", `Queries omitted by top-N selection: before ${db.omittedBeforeQueries ?? "unknown"}, after ${db.omittedAfterQueries ?? "unknown"}. Selected queries without a matching identity: before ${db.unmatchedBeforeQueries ?? "unknown"}, after ${db.unmatchedAfterQueries ?? "unknown"}. Only complete selected-query aggregates across all their retained plans are compared.`);
      table(parent, (db.queries || []).map(query => ({
        queryId: query.queryId, queryHash: query.queryHash,
        beforeMean: number(query.before?.meanDurationMs), afterMean: number(query.after?.meanDurationMs),
        beforeExecutions: query.before?.executionCount, afterExecutions: query.after?.executionCount,
        changeMs: query.status === "comparable" ? number(query.changeMs) : "Not comparable",
        changePercent: query.status === "comparable" ? `${number(query.changePercent)}%` : "Not comparable",
        beforePlans: plans(query.before), afterPlans: plans(query.after),
        planChanged: query.planIdSetChanged === null ? "Unknown (plan-ID list truncated)"
          : query.planIdSetChanged ? "Observed plan ID set changed" : "Same observed plan ID set",
        status: query.status === "comparable" ? "Matched measurements only" : query.reason || "Not comparable"
      })), [
        ["Query ID", "queryId"], ["Query hash", "queryHash"],
        ["Before weighted mean (ms)", "beforeMean"], ["After weighted mean (ms)", "afterMean"],
        ["Before executions", "beforeExecutions"], ["After executions", "afterExecutions"],
        ["Change (ms)", "changeMs"], ["Change (%)", "changePercent"],
        ["Before plan IDs", "beforePlans"], ["After plan IDs", "afterPlans"],
        ["Plan evidence", "planChanged"], ["Comparability", "status"]
      ]);
    });
  }
  function render(container, run, stage) {
    container.replaceChildren();
    const stages = run?.stages || {};
    // Never use upgrade/validate observations to fill a missing pre-upgrade baseline.
    const baseline = run?.baseline || stages.prepare?.details?.baseline;
    const target = run?.source || "SQL instance (not recorded)";
    if (stage === "plan") {
      node(container, "h3", "Observed callers for impact planning");
      callers(container, stages.plan?.details?.callerSnapshot || stages.assess?.details?.observed?.callerSnapshot,
        "Assess snapshot", target);
      callers(container, baseline?.callerSnapshot, "Prepare refresh (frozen pre-upgrade)", target);
      const latest = run?.connectivityEvidence;
      node(container, "h4", "Latest connectivity observation (separate from frozen baseline)");
      if (!latest) node(container, "p", "Not captured");
      else {
        node(container, "p", `Snapshot request status: ${latest.status || "not recorded"}. Requested UTC: ${latest.requestedAtUtc || "not recorded"}. Finished UTC: ${latest.finishedAtUtc || "not recorded"}. Host: ${latest.sourceHost || target}; instance: ${latest.instance || "not recorded"}.`);
        if (latest.provenance) node(container, "p", `Retrieved UTC: ${latest.provenance.collectedAt || "not recorded"}. Arc command: ${latest.provenance.arcCommand || "not recorded"}. Artifact SHA-256: ${latest.provenance.sha256 || "not recorded"}.`);
        if (latest.message) node(container, "p", latest.message);
        if (latest.kind !== "active_session_snapshot") {
          summary(container, latest.callerSnapshot);
          node(container, "p", "Measurement type unverified. No active connection counts or connection attempts inferred.");
        } else if (["running", "failed", "uncertain"].includes(latest.status)) {
          node(container, "p", "No successful current connection snapshot is recorded for this request. Do not treat this as zero connections.");
        } else {
          const relation = {
            post_upgrade: "After upgrade", pre_upgrade: "Before upgrade", unknown: "Timing relative to upgrade not verified"
          }[latest.relationToUpgrade] || "Timing relative to upgrade not verified";
          callers(container, latest.callerSnapshot, relation, latest.sourceHost || target);
        }
      }
      node(container, "p", "Query Store contains no client IP inventory or trustworthy historical query-to-client correlation. Confirm owners and infrequent callers separately. Arc connection analysis, auditing and tracing are not enabled by this feature.");
    } else if (stage === "validate") {
      queryComparison(container, run?.queryLatencyComparison);
    } else if (stage === "prepare") {
      node(container, "h3", "Pre-upgrade Query Store baseline");
      const evidence = baseline?.queryStoreEvidence;
      if (!summary(container, evidence)) return;
      node(container, "p", `Requested UTC window: ${evidence.windowStartUtc} to ${evidence.windowEndUtc}. Representative workload: not verified. All duration and CPU values below are milliseconds, weighted by execution count.`);
      (evidence.databases || []).forEach(db => {
        node(container, "h4", db.databaseName);
        node(container, "p", `${statuses[db.status] || db.status}; database state: ${db.databaseState}.`);
        if (db.requiredPermission) node(container, "p", `Required permission: ${db.requiredPermission}`);
        if (db.errorType) node(container, "p", `Collection error: ${db.errorType}; SQL error: ${db.sqlErrorNumber ?? "not available"}`);
        if (db.options) node(container, "p", `Actual: ${db.options.actualState}; desired: ${db.options.desiredState}; capture mode: ${db.options.captureMode}; readonly reason: ${db.options.readonlyReason}; interval minutes: ${db.options.intervalMinutes}.`);
        if (db.coverage) node(container, "p", `Coverage: ${db.coverage.executionCount} regular executions, ${db.coverage.plansInWindow} plans. First interval UTC: ${db.coverage.firstIntervalUtc ?? "none"}; last interval UTC: ${db.coverage.lastIntervalUtc ?? "none"}. Top-plan list truncated: ${db.truncated ? "yes" : "no"}.`);
        table(container, db.plans || [], [
          ["Query ID", "queryId"], ["Plan ID", "planId"], ["Query hash", "queryHash"],
          ["Executions", "executionCount"], ["Total duration (ms)", "totalDurationMs"],
          ["Weighted duration (ms)", "avgDurationMs"], ["Total CPU (ms)", "totalCpuMs"],
          ["Weighted CPU (ms)", "avgCpuMs"]
        ]);
      });
    }
  }
  window.FactoryTelemetryEvidence = { render };
})();
