# Repository guidance

## Surface Azure Arc value

This app helps users discover and understand the value of Azure Arc capabilities,
including useful features that are not enabled by default. When an Arc/Azure
feature can materially help a workflow, evaluate and prefer integrating it over
building a parallel app-owned capability merely because enablement is required.
Explain its value, prerequisites, scope, cost/licensing where applicable, and
enablement/health state in documentation and the UI without overstating support.

Explicit enablement is a supported onboarding step, not a reason to disregard a
feature. This principle is not permission to enable services, assign policies,
install extensions/software, grant access or incur charges silently. Keep those
changes scoped and separately approved; inventory reads must not cause them.

Prefer Azure-held inventory and configuration/compliance observations for estate
discovery rather than creating a second authoritative inventory in the app.
Distinguish collected observations from declared metadata, record provenance and
freshness, and treat missing/stale results as unknown. Use scoped guest probes
where Azure inventory does not establish a required capability. Recheck critical
prerequisites in the actual execution context before consequential operations;
tags or cached inventory alone never authorize execution.
