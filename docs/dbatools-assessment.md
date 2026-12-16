# Optional read-only dbatools assessment

An inventory-selected `target-instance-upgrade-v1` run can collect a supplemental
SQL identity observation from **Assess**, without first running any native stages.
This does not mark Assess passed, certify compatibility, or expand supported
native upgrade paths. Ordinary inventory and GET requests never dispatch it.

An operator must separately approve and install dbatools **2.5.5** and
dbatools.library **2025.8.5** in their exact versioned
`C:\Program Files\WindowsPowerShell\Modules` directories. The assessment action never installs,
updates, performs online build checks, changes execution policy, or persists dbatools
configuration. Missing/invalid packages are an explicit import failure, not success.

`GET /api/runs/{id}/dbatools-assessment` returns only saved observations, jobs,
eligibility and an unavailable reason. Authenticated, CSRF-protected
`POST /api/runs/{id}/dbatools-assessment` accepts exactly `{"approved":true}`.
It claims a durable one-shot job and returns **202** with `jobId` and the saved view.
Poll GET for `running`, `observed`, explicit failure, or `uncertain`; never repeat
the POST on a transport interruption. No caller-provided SQL, host, module version or path is accepted.
Execution must also be enabled in the controller.

A separate `POST /api/runs/{id}/dbatools/install` accepts exactly
`{"approved":true}` for the fixed, operator-approved package installation.
It uses the same durable job, command journal, machine lease and private artifact
pipeline and returns **202** after durable claim; its separate GET returns saved
results only (`running`, `installed`, `already-present`, `failed`, `uncertain`).
The installer cannot
accept URLs, versions or arbitrary code; it never runs the SQL consumer.

The guest requires Windows PowerShell 5.1 x64 LocalSystem, rechecks Arc metadata,
verifies module versions and Authenticode before exact-path imports, fingerprints
the installed source, and calls `Invoke-DbaQuery -EnableException` against `master`.
The fixed `SERVERPROPERTY` query captures server, machine, instance, version and
edition. Only the exact selected default instance is accepted. Connection is
local named pipe with integrated authentication, encryption and certificate trust
on the connection object only (certificate-chain identity is not established).
The execution account needs SQL access; permission/connectivity failure is
`sql_failed`, distinct from `import_failed`, `identity_failed` and `runtime_failed`.
The result includes actual account/runtime, loaded paths/versions, fingerprints,
command/query, timestamps, immutable private artifact and SHA256.

Global running-job, same-machine unresolved-work and machine-wide lease gates
apply. An uncertain command or unconfirmed cleanup retains the lease and job;
there is no automatic replay or retry on the same run. Inspect uncertainty before
creating new work. Archived/imported/closed/legacy runs are historical only.
Append-only saved observations and command evidence remain available; failed
observations never overwrite native stage outcomes. Read-only SQL and Arc Run
Command still use customer compute/control-plane resources; installation and any
separate Arc Machine Configuration enablement/licensing remain operator-managed.

## Live qualification status

The 2026-12-16 lab attempt exposed an unsupported SQL resource API version in
selected-target preflight. The supported stable `2024-01-01` GET was confirmed
against Azure and substituted. Optional operations now perform that read-only
preflight before acquiring a machine lease; a rejected read is a failed
observation, not uncertain guest execution. The fresh target is still rechecked
inside the protected guest path.

The first attempt's original uncertain job and retained control were not
rewritten or cleared. Another SQL host requires the app's existing Arc executor
role at that machine scope; permission was not silently granted. Offline tests
cover the implementation, but **a successful installation, runtime import and
actual SQL consumer execution have not yet been established in the live lab**.
Do not use the metadata-audit qualification as evidence of runtime execution.
