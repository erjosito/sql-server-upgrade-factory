"use strict";
(() => {
  const memories = new Map();
  function node(parent, tag, text) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = String(text);
    parent.appendChild(item);
    return item;
  }
  function render(container, run, options = {}) {
    if (!run?.id) return;
    const view = run.applicationTestDesign;
    const panel = node(container, "details");
    panel.className = "scope-details";
    node(panel, "summary", "Application example: source-guided proposals, approval and tests");
    if (!view) {
      node(panel, "p", "Application test records unavailable; no result is inferred.");
      return;
    }
    if (!memories.has(run.id)) memories.set(run.id, {});
    const memory = memories.get(run.id);
    panel.open = memory.open ?? false;
    panel.addEventListener("toggle", () => { memory.open = panel.open; });
    node(panel, "p", view.notice);
    node(panel, "p", `Configured application endpoint: ${view.endpoint || "not configured"}. ${view.endpointError || ""}`);
    node(panel, "p", "This example selects reviewed read-only cases, not arbitrary generated programs. It does not prove real application/business acceptance.");
    const source = node(panel, "a", "Review the exact bundled source, line references and catalog (JSON)");
    source.href = "/api/application-example/source"; source.target = "_blank"; source.rel = "noopener";
    for (const file of view.files) node(panel, "p", `${file.path}: ${file.lineCount} lines; SHA-256 ${file.sha256}`);
    const feedback = node(panel, "p", memory.feedback || "");
    feedback.setAttribute("role", "status");
    const controls = new Map();
    async function submit(action, body) {
      if (memory.saving) return;
      memory.saving = true;
      controls.forEach((canUse, control) => { control.disabled = true; });
      let retained = false;
      try {
        await options.api(`/api/runs/${encodeURIComponent(run.id)}/application-tests/${action}`, body);
        retained = true; memory.saving = false;
        memory.feedback = "Record retained. Approval is not execution; approved cases run only when Validate is requested.";
        await options.onSaved(run.id);
      } catch (error) {
        memory.feedback = `${retained ? "Record retained; refresh failed" : "Submission not confirmed; reload records before retrying"}: ${error.message}`;
      } finally {
        memory.saving = false; controls.forEach((canUse, control) => { control.disabled = !canUse(); });
        feedback.textContent = memory.feedback;
      }
    }
    if (view.writeAllowed && options.api) {
      const label = node(panel, "label", "I authorize sending only this bundled example source/contract to the configured Foundry agent. ");
      const consent = node(label, "input"); consent.type = "checkbox"; consent.checked = false;
      const propose = node(panel, "button", "Draft source-guided test proposal");
      propose.type = "button"; propose.disabled = true; controls.set(propose, () => consent.checked);
      consent.addEventListener("change", () => { propose.disabled = !consent.checked || Boolean(memory.saving); });
      propose.addEventListener("click", () => {
        if (consent.checked && !propose.disabled)
          submit("proposals", {sourceDigest: view.sourceDigest, consent: true});
      });
    } else node(panel, "p", view.unavailableReason || "Proposal actions unavailable.");
    const proposal = view.latestProposal;
    const selected = new Map();
    if (proposal) {
      node(panel, "h4", `Draft proposal ${proposal.id} - not executed`);
      node(panel, "p", `${proposal.createdAt}; agent ${proposal.advisory.agent} / ${proposal.advisory.agentVersion}; source ${proposal.sourceDigest}`);
      node(panel, "p", proposal.advisory.result.summary);
      for (const test of proposal.advisory.result.tests) {
        const label = node(panel, "label", `${test.caseId}: ${view.catalog[test.caseId]}. Rationale: ${test.rationale}. Source citations: ${test.evidenceIds.join(", ")} `);
        const checkbox = node(label, "input"); checkbox.type = "checkbox"; checkbox.checked = false;
        selected.set(test.caseId, checkbox);
      }
      for (const finding of proposal.advisory.result.findings)
        node(panel, "p", `${finding.explanation} ${finding.recommendation} Source: ${finding.evidenceIds.join(", ")}. Guidance: ${finding.knowledgeIds.join(", ")}.`);
      for (const unknown of proposal.advisory.result.unknowns) node(panel, "p", `Unknown / not covered: ${unknown}`);
      const link = node(panel, "a", "Download proposal and its exact source references");
      link.href = `/api/runs/${encodeURIComponent(run.id)}/application-tests/proposals/${encodeURIComponent(proposal.id)}/download`;
      if (view.writeAllowed && options.api) {
        function approval(decision) {
          return {proposalId: proposal.id, proposalDigest: proposal.proposalDigest,
            sourceDigest: view.sourceDigest, endpoint: view.endpoint, decision,
            expectedApprovalId: view.latestApproval?.id || null,
            caseIds: decision === "approve" ? [...selected].filter(([, checkbox]) => checkbox.checked).map(([id]) => id) : []};
        }
        const approve = node(panel, "button", "Approve selected cases for this run and endpoint");
        approve.type = "button";
        const canApprove = () => Boolean(view.endpoint && proposal.sourceDigest === view.sourceDigest &&
          [...selected.values()].some(checkbox => checkbox.checked));
        approve.disabled = !canApprove() || Boolean(memory.saving);
        controls.set(approve, canApprove);
        selected.forEach(checkbox => checkbox.addEventListener("change", () => {
          approve.disabled = !canApprove() || Boolean(memory.saving);
        }));
        approve.addEventListener("click", () => { if (!approve.disabled) submit("approvals", approval("approve")); });
        if (view.latestApproval) {
          const revoke = node(panel, "button", "Revoke application test approval");
          revoke.type = "button"; controls.set(revoke, () => true);
          revoke.addEventListener("click", () => { if (!revoke.disabled) submit("approvals", approval("revoke")); });
        }
      }
    } else node(panel, "p", "No proposal recorded. Generating suggestions does not execute SQL or call the example application.");
    if (view.latestApproval) {
      node(panel, "h4", `Approval: ${view.latestApproval.decision}${view.approvalStale ? " - STALE / revoked" : ""}`);
      node(panel, "p", `Cases: ${view.latestApproval.caseIds.join(", ") || "none"}. Approval ${view.latestApproval.id}.`);
    }
    const result = view.latestResult;
    if (result) {
      const current = !view.approvalStale && result.approvalId === view.latestApproval?.id;
      node(panel, "h4", `${current ? "Recorded" : "Historical"} application execution: ${result.status}`);
      node(panel, "p", `${result.finishedAt}; result ${result.id}; approval ${result.approvalId}. ${result.reason || ""}`);
      for (const test of result.cases) node(panel, "p", `${test.caseId}: ${test.status}. ${test.reason}`);
    } else node(panel, "p", "Application tests have not executed. The existing Validate action uses the approved set, if any.");
    const journal = node(panel, "a", "Download all retained approval decisions and execution results");
    journal.href = `/api/runs/${encodeURIComponent(run.id)}/application-tests/journal/download`;
    const history = node(panel, "details");
    node(history, "summary", `Retained proposal history: ${view.proposalHistory.length}`);
    for (const record of view.proposalHistory) {
      const link = node(history, "a", `${record.created} / ${record.id} / ${record.sourceDigest}`);
      link.href = `/api/runs/${encodeURIComponent(run.id)}/application-tests/proposals/${encodeURIComponent(record.id)}/download`;
    }
  }
  window.FactoryApplicationValidation = Object.freeze({render});
})();
