(function () {
  "use strict";
  const views = new Map();
  const names = {upgrade: "SQL Server Setup", service: "Selected CU", assess: "Engine readiness",
    baseline: "Baseline + backups", media: "Installation media", validate: "Native validation",
    postmortem: "Read-only diagnostics", "request-reboot": "Guest restart request",
    "boot-state": "Boot verification", "resume-services": "SQL service readiness"};
  const phases = {dispatching: "Submitting through Arc", accepted: "Accepted by Arc",
    terminal: "Remote command finished", "evidence-verified": "Private evidence verified",
    "cleanup-pending": "Waiting for Arc command cleanup", "command-removed": "Arc command removed",
    "stage-finished": "Stage checks recorded", "stage-interrupted": "Controller interrupted",
    "reboot-requesting": "Requesting guest restart", "reboot-waiting": "Waiting for a new boot",
    "reboot-verified": "Restart and SQL services verified", "compute-dispatching": "Submitting lab Compute operation",
    "compute-accepted": "Lab Compute operation accepted", "compute-finished": "Lab Compute operation confirmed"};
  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text) result.textContent = text;
    if (className) result.className = className;
    return result;
  }
  function phaseLabel(event) {
    return `${names[event.operation] || event.operation || event.stage}: ${phases[event.phase] || event.phase}`;
  }
  function renderDbatools(container, run, options) {
    if (!run) return;
    const view = run.dbatoolsAssessment;
    const section = node("section", "", "scope-details");
    section.append(node("h3", "Optional read-only dbatools assessment"),
      node("p", view?.notice || "Saved evidence only. This check is not native Assess readiness or upgrade support.", "inventory-caption"));
    section.append(node("p", `Observation: ${view?.status || "not_collected"}`, "inventory-caption"));
    if (view?.unavailableReason) section.append(node("p", view.unavailableReason, "inventory-caption"));
    for (const record of view?.observations || []) {
      section.append(node("p", `${record.status} / ${record.finishedAt || record.startedAt}`, "inventory-caption"));
      if (record.error) section.append(node("p", record.error, "inventory-error"));
      if (record.evidence) {
        const details = node("details");
        details.append(node("summary", "Actual SQL identity, runtime, module fingerprints and retained artifact"),
          node("pre", JSON.stringify(record.evidence, null, 2)));
        section.append(details);
      }
    }
    const button = node("button", "Run optional read-only dbatools identity query", "knowledge-button");
    button.type = "button";
    button.disabled = !options.executionEnabled || view?.captureAllowed !== true;
    const status = node("p", "", "inventory-caption");
    status.setAttribute("role", "status");
    button.addEventListener("click", async () => {
      if (!window.confirm("Run the fixed read-only SQL identity query using the separately installed pinned dbatools modules? No installation or SQL changes; LocalSystem integrated authentication and local named-pipe connection-only encryption/certificate trust.")) return;
      button.disabled = true;
      status.textContent = "Collecting the one-shot supplemental observation. Do not retry if interrupted.";
      try {
        await options.api(`/api/runs/${encodeURIComponent(run.id)}/dbatools-assessment`, {approved: true});
      } catch (error) {
        status.textContent = error.message;
      }
      await options.onSaved(run.id);
    });
    section.append(button, status);
    container.append(section);
  }
  function renderStageSummary(container, run, stage) {
    if (stage === "upgrade" && run.stages?.upgrade) {
      const upgrade = run.stages.upgrade;
      const setup = upgrade.engineSetup || upgrade.details?.engineSetup;
      const patch = upgrade.servicing || upgrade.details?.servicing;
      const observed = run.upgradeContinuation?.verification?.observed || upgrade.details?.observed;
      const required = [["engine-setup", setup], ["cu-servicing", patch]].filter(([, result]) => result?.restartRequired);
      const verified = required.filter(([label]) => run.reboots?.[label]?.state === "verified").length;
      const summary = node("section", "", "validation-outcome");
      for (const [label, value] of [
        ["Native Setup", setup?.setupExit !== undefined ? `Exit ${setup.setupExit}${setup.restartRequired ? " / reboot required" : ""}` : "Not recorded"],
        ["Required restarts", required.length ? `${verified} / ${required.length} verified` : setup ? "Not required by recorded installers" : "Not recorded"],
        ["Selected servicing", patch?.status === "not-required" ? "No CU requested" : patch?.patchExit !== undefined ? `CU exit ${patch.patchExit}` : "Not recorded"],
        ["Observed build", observed?.version || "Not recorded"]
      ]) {
        const item = node("div");
        item.append(node("span", label), node("b", value));
        summary.append(item);
      }
      container.append(summary);
      return;
    }
    if (!["validate", "signoff"].includes(stage) || !run.stages?.validate) return;
    const checks = (run.stages.validate.checks || []).filter(check =>
      !["component-test-acceptance", "approved-application-tests"].includes(check.id));
    const nativePassed = checks.filter(check => check.status === "pass").length;
    const application = run.stages.validate.details?.applicationTests;
    const regression = run.databaseRegression;
    const summary = node("section", "", "validation-outcome");
    summary.setAttribute("aria-label", "Validation outcomes and acceptance scope");
    const items = [
      ["Native checks", checks.length ? `${nativePassed} / ${checks.length} passed` : "Not recorded"],
      ["Components", run.componentCoverage?.validationAccepted ? "Bound scope accepted" : "Owner acceptance required"],
      ["Application tests", run.applicationTestDesign?.requiresValidation ? "Current validation required" :
        application?.status === "passed" ? "Approved cases passed" : application?.status === "not-approved" || !application ? "Not assessed" : application.status],
      ["Database performance", regression?.stale ? "Retained evaluation stale" : regression?.latestEvaluation?.status || "Not evaluated"],
      ["Backup recovery", "Restore test not established"]
    ];
    for (const [label, value] of items) {
      const item = node("div");
      item.append(node("span", label), node("b", value));
      summary.append(item);
    }
    container.append(summary);
  }
  function form(details, run, options, view, kind) {
    const closeout = kind === "closeout";
    const form = node("form", "", "operations-form");
    const fields = {actor: "Declared operator / owner", changeReference: "Change or review reference", reason: "Reason"};
    if (closeout) Object.assign(fields, {restorationMethod: "How the original source was restored",
      restorationEvidence: "Retained source-restoration evidence reference", restorationSha256: "Restoration evidence SHA256",
      assetsEvidence: "Retired recovery-assets evidence reference", assetsSha256: "Asset-retirement evidence SHA256"});
    const inputs = {};
    for (const [key, title] of Object.entries(fields)) {
      const label = node("label", title);
      const input = node("input");
      input.id = `operations-${kind}-${key}`;
      label.htmlFor = input.id;
      input.required = true;
      input.maxLength = key.endsWith("Sha256") ? 64 : 2000;
      if (key.endsWith("Sha256")) input.pattern = "[a-fA-F0-9]{64}";
      input.value = view[`${kind}:${key}`] || "";
      input.addEventListener("input", () => { view[`${kind}:${key}`] = input.value; });
      label.append(input);
      inputs[key] = input;
      form.append(label);
    }
    form.append(node("p", closeout ?
      "This records an operator attestation, not automatic restoration, resource deletion or independent recovery verification. Closing permanently disables native actions on this run, even if it is unarchived." :
      "Verification only: no Setup, CU, reboot or service-start replay. The controller must prove the original lease, every selected installer, an idle command queue, installer absence, required boots, services and exact target build. Failure retains uncertainty.",
      "inventory-caption"));
    form.append(node("p", "Attribution is declared under the shared operator account, not independently authenticated individual identity.", "inventory-caption"));
    const submit = node("button", closeout ? "Record rehearsal closeout" : "Verify without replaying Setup", "knowledge-button");
    submit.type = "submit";
    const status = node("p", "", "inventory-caption");
    status.setAttribute("role", "status");
    form.append(submit, status);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!window.confirm(closeout ? "Record this immutable closeout and permanently disable native actions for this run?" :
        "Perform evidence-backed read-only verification and terminal-command cleanup under the exact retained lease? No installer or restart will be replayed.")) return;
      submit.disabled = true;
      const body = {approved: true, ...Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]))};
      try {
        await options.api(`/api/runs/${encodeURIComponent(run.id)}/${closeout ? "closeout" : "upgrade-continuation"}`, body);
        await options.onSaved(run.id);
      } catch (error) {
        status.textContent = error.message;
        submit.disabled = false;
      }
    });
    details.append(form);
  }
  function render(container, run, options) {
    container.replaceChildren();
    container.hidden = !run;
    if (!run) return;
    if (!views.has(run.id)) views.set(run.id, {});
    const view = views.get(run.id);
    const audit = run.executionAudit;
    const events = audit?.events || [];
    const latest = events.at(-1);
    if (run.closeout) {
      const closeout = node("div", "", "closeout-summary");
      closeout.append(node("b", "Rehearsal closed / source restoration and recovery-asset retirement recorded"),
        node("p", `Operator-declared by ${run.closeout.actor}, ${new Date(run.closeout.recordedAt).toLocaleString()}. These are historical outcomes, not the current source state.`, "inventory-caption"));
      container.append(closeout);
    }
    const details = node("details", "", "execution-journal");
    details.open = Boolean(view.journal);
    details.addEventListener("toggle", () => { view.journal = details.open; });
    details.append(node("summary", latest ? phaseLabel(latest) : "Execution history and rehearsal closeout"));
    if (latest) details.append(node("p", `Last controller observation ${new Date(latest.recorded_at).toLocaleString()}. A running job may be waiting for cleanup after native Setup has already finished.`, "inventory-caption"));
    details.append(node("p", audit?.notice || "Detailed command phases were not recorded by this controller for this historical run. Saved native evidence remains available.", "inventory-caption"));
    details.append(node("p", `Run ${run.id}${latest ? ` / job ${latest.job_id} / stage ${latest.stage}` : ""}`, "inventory-caption"));
    if (events.length) {
      const list = node("ol", "", "execution-timeline");
      for (const event of events.slice(-30)) {
        const row = node("li");
        row.append(node("b", phaseLabel(event)),
          node("span", new Date(event.recorded_at).toLocaleTimeString()));
        if (event.command) row.append(node("code", event.command));
        if (event.executionState) row.append(node("span", `${event.executionState}; wrapper exit ${event.wrapperExitCode ?? "not reported"}`));
        if (event.nativeExitCode !== undefined && event.nativeExitCode !== null)
          row.append(node("span", `Native installer exit ${event.nativeExitCode}; restart ${event.restartRequired ? "required" : "not required"}`));
        if (event.artifact) row.append(node("span", `Artifact ${event.artifact}; SHA256 ${event.sha256}`));
        if (event.operationIdentity) row.append(node("code", event.operationIdentity));
        list.append(row);
      }
      details.append(list);
      if (audit.totalEvents > 30) details.append(node("p", `Showing the latest ${Math.min(30, events.length)} of ${audit.totalEvents} observations. Download evidence for the complete retained journal.`, "inventory-caption"));
    }
    if (run.jobs?.length) {
      const jobs = node("details", "", "scope-details");
      jobs.append(node("summary", `Controller jobs (${run.jobs.length}; original outcomes retained)`));
      for (const job of run.jobs.slice(0, 20)) {
        jobs.append(node("p", `${job.action}: ${job.status} / ${job.id} / ${job.started || "time not recorded"}`, "inventory-caption"));
        if (job.error) jobs.append(node("p", job.error, "inventory-caption"));
      }
      if (run.jobs.length > 20) jobs.append(node("p", "Latest 20 jobs displayed. The evidence download retains all jobs.", "inventory-caption"));
      details.append(jobs);
    }
    if (run.upgradeContinuation) details.append(node("p",
      "Upgrade verified by an attributed continuation. The original uncertain stage and job are retained unchanged; subsequent native validation is a separate step.", "acceptance-resolution"));
    if (run.closeout) {
      const record = node("dl", "", "closeout-record");
      for (const [key, label] of Object.entries({restorationMethod: "Restoration method", restorationEvidence: "Restoration proof",
        restorationSha256: "Proof SHA256", assetsEvidence: "Recovery-asset retirement proof", assetsSha256: "Proof SHA256",
        changeReference: "Change reference", reason: "Reason", verification: "Verification boundary"})) {
        record.append(node("dt", label), node("dd", run.closeout[key] || "Not recorded"));
      }
      details.append(record);
    }
    if (audit?.continuationAllowed && options.executionEnabled)
      form(details, run, options, view, "continue");
    else if (run.stages?.upgrade?.status === "uncertain" && !run.upgradeContinuation)
      details.append(node("p", "Automatic continuation unavailable: " + (audit?.continuationReason || "Required durable proof is missing."), "inventory-caption"));
    if (!run.closeout && run.stages?.prepare && !run.previewSnapshot &&
        ["instance-upgrade-v1", "target-instance-upgrade-v1"].includes(run.kind) &&
        !run.jobs?.some(job => job.status === "running" || (job.status === "uncertain" &&
          !(run.upgradeContinuationResolved && job.id === run.upgradeContinuation?.originalJobId)))) {
      const close = node("details", "", "scope-details");
      close.open = Boolean(view.closeout);
      close.addEventListener("toggle", () => { view.closeout = close.open; });
      close.append(node("summary", "Record source restoration and retire this rehearsal's recovery assets"));
      form(close, run, options, view, "closeout");
      details.append(close);
    }
    container.append(details);
  }
  window.FactoryRunOperations = {render, phaseLabel, renderStageSummary, renderDbatools};
})();
