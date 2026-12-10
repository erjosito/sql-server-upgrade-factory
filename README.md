# SQL Server Upgrade Factory

An evidence-backed Flask application for Azure Arc SQL discovery, immutable
assessment/planning assignments, operator-supplied assessment reports and
approval-gated, narrowly bounded instance-upgrade rehearsals.

**App only:** this repository does not provision SQL servers, onboard machines
to Arc, create lab networks, change licensing or grant SQL permissions.
Customers supply and govern their existing infrastructure. Packaging and default
deployment do not execute SQL changes.

## What is supported

| Capability | Boundary |
|---|---|
| Discovery | Public Azure, one explicitly configured subscription or management group, optionally filtered to one resource-group name. Azure Arc machine and SQL extension inventory only. |
| Server assignment | Select 1-400 actual Engine resource IDs into independent immutable native target runs. Full Engine/machine IDs, default instance, discovery scope and collection time are retained. Historical planning records remain nonexecutable. |
| Assessment intake | Private, append-only UTF-8 JSON originals, SHA256 and operator-declared scope. Narrow recognition of one SSMS SQL Server 2022 export format is not general compatibility certification. |
| Planning | Read-only target references and persisted rollout waves. Waves do not execute upgrades; selected native runs use separately approved stages. |
| Expert | Optional customer-registered Foundry prompt agent with reviewed Markdown grounding and strict corpus/version/citation guards. No registration is shipped. |
| Native executor | Inventory-selected Arc machines or the existing fixed disposable pilot: Windows, standalone default instance `MSSQLSERVER`, SQL Server 2019 Developer to SQL Server 2022 Developer CU28, build `16.0.4325.4`. Every target executes independently with explicit approval. |

No production SQL edition, named-instance execution, AG/FCI, replication
orchestration, side-by-side migration, coordinated multi-server execution or on-premises
checkpoint/reset is certified. SSIS, SSAS, SSRS, CLR, linked providers and client
drivers require separate compatibility and recovery assessment. Reported
inventory and preserved metadata are not feature-support tests. The executor's
checks do not constitute a complete topology/support assessment.

The public template has been deployed to an existing maintainer lab, where
discovery, advisory inference and an operator-approved cold snapshot reset were
verified. This is not independent customer qualification or a completed
end-to-end SQL Server 2022 CU28 rehearsal. Offline tests do not establish native
Setup success, customer backup-restore success or production operational readiness.

## Local read-only setup

Use Python 3.12 and a dedicated environment, never a live controller environment.

```powershell
git clone https://github.com/erjosito/sql-server-upgrade-factory.git
Set-Location sql-server-upgrade-factory
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item customer-settings.example.json customer-settings.json
```

Replace the placeholder in `customer-settings.json` with the intended discovery
subscription UUID. This file must contain only non-secret configuration.

```powershell
$settings = Get-Content .\customer-settings.json -Raw | ConvertFrom-Json
$settings.PSObject.Properties | ForEach-Object {
    [Environment]::SetEnvironmentVariable($_.Name, [string]$_.Value, "Process")
}
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:8088`. `DefaultAzureCredential` uses the selected local
credential chain, including Azure CLI credentials where available. Authenticate
separately using your organization's approved method. The app does **not** infer
discovery scope from the CLI's active subscription. It fails startup without
explicit valid scope. No guest or Compute permissions are required for discovery.
Local unauthenticated access is loopback-only.

For management-group discovery replace, do not supplement, the subscription key:

```json
{
  "FACTORY_MANAGEMENT_GROUP_ID": "<management-group ID, not its ARM path>"
}
```

Set `FACTORY_ARC_RESOURCE_GROUP` only if you deliberately want an RG-name filter.
Without it, discovery searches the configured subscription or management group.
In an MG, the same RG name can exist in several subscriptions; resource identity
always uses full ARM IDs, never a hostname or RG name alone.

Both resource types are paginated in 1,000-row pages, capped at 100 pages per
type. Missing continuation, duplicate resources/tokens, inconsistent record
counts and failed later pages block collection rather than returning a
success-shaped partial inventory. Narrow scope if this bound is reached.
Resource Graph is eventually consistent; SQL and machine queries are not an
atomic snapshot. Completed pagination means only that the returned visible
scope was enumerated. It does not prove access to every descendant subscription,
complete Arc onboarding or current SQL engine state.

See the [Resource Graph scope and pagination contract](https://learn.microsoft.com/en-us/rest/api/azureresourcegraph/resourcegraph/resources/resources?view=rest-azureresourcegraph-resourcegraph-2022-10-01).

## Create target-bound upgrade runs

Choose **New upgrade run**, select discovered Engine rows and create a record.
Alternatively, in the Discover inventory, combine text search with **SQL version**
and **Physical location** filters, select individual instances or all shown
eligible instances, then choose **New upgrade run for selected instances**.
Selections persist across filter changes; the count explicitly includes hidden
selections. Use **Clear selection** to start over. Review the preselected instances
in the new-run dialog before creating the record (1 to 400 Engine instances).
Physical location comes from the Arc machine's `locationData` (name, city,
district, country/region), not the Azure resource region or resource group.
Missing metadata is shown as **Not reported**.
The server refreshes inventory and re-resolves all full IDs before saving.
Unresolved machines/instances, stale selections and incomplete pagination are
rejected. Equal host/instance names in different subscriptions remain distinct.
Each selected instance creates an independent `target-instance-upgrade-v1` run.
Creating a run does not execute guest commands. Select the run and execute
Discover, Assess and subsequent stages explicitly. Discover records Arc
observations; it is not a guest assessment. Native execution requires
`FACTORY_EXECUTION_ENABLED=true`, the documented Azure/SQL access and
stage-specific prerequisites and approvals.

Historical `assessment-planning-v1` records remain nonexecutable; create new
target-bound runs instead of changing their scope or evidence. There is no
target-rebinding endpoint. Native pilot records retain their separate, fixed
executor guards.

Use **Rename run** for a display name of up to 120 printable, single-line
characters, or leave it blank to restore the automatic label. Names do not
change identity, assignment, stage outcomes, evidence, execution eligibility or
leases. They are preserved across older worker saves and require authenticated,
CSRF-protected requests. Naming a record does not make it executable or
evidence-bearing records deletable.

In Assess, explicitly load report intake. For selected-resource records, select
the bound Engine in the intake form. Its full ID, host and instance must match
the immutable assignment. Originals and declared coverage are retained in a
private SQLite sidecar; upload does not complete Assess, establish CU coverage
or authorize Setup. Source builds reported by Arc are not substituted for
independently verified guest build evidence.

Recognized SSMS exports show reported completed, partial and failed database
rows alongside the operator declaration, including declared databases without
results and reported databases outside that declaration. Missing rows are not
classified as skipped. The observed export does not establish tool version or
schema-only versus supplied-workload coverage; these remain explicitly unknown.
Interpretations identify the original SHA256 and recognizer, and are derived
without changing retained bytes, declarations or run outcomes. Recommendation
items remain count-only until sanitized real exports support an inspected
adapter; severity, affected objects and remediation are not guessed. Zero
reported findings do not prove complete application, component or query coverage.

## Hosting and deployment

Supply an existing Linux Python Web App with system-assigned managed identity,
persistent `/home` storage and outbound connectivity. Use one App Service
instance and one controller process, as configured by `startup.sh`. SQLite is
the journal, not a distributed database. Do not autoscale this controller.

Required customer-managed prerequisites:

- Apply HTTPS-only access, approved ingress restrictions and private access or
  an appropriate organizational access gateway. Preserve access to SCM for
  deployment. Do not expose a bare Basic Auth application publicly.
- Store `FACTORY_PASSWORD` and `FACTORY_SESSION_SECRET` in a customer Key Vault
  or approved secret store. Use strong independent values, at least 32
  characters, and persistent App Service Key Vault references where possible.
  The identity resolving those references needs narrowly scoped secret-read
  rights. Never put secrets in `customer-settings.json` or source control.
- Grant the runtime identity Reader, or an equivalent reviewed custom read
  role, on the intended discovery scope. Inherited MG access is optional and
  must be deliberate. Resource Graph never elevates the identity's visibility.
- Keep state storage access restricted and backed up. Retain the journal and
  uploaded originals according to customer policy. Configure retention and
  legal/privacy handling outside this app.

Packaging alone makes no Azure calls:

```powershell
.\.venv\Scripts\python.exe deploy.py --settings-file .\customer-settings.json --package .\controller.zip
```

The package allowlists app modules/assets, fixed guest scripts, reviewed
knowledge and the explicitly synthetic example. It does not recursively include
the checkout, `.git`, `.env`, tests, databases, logs, backups, access files or
arbitrary JSON. Review the ZIP before deploying.

Ignore rules also exclude local database journals, backups, logs, private-key
containers and customer-specific settings files. They are an accident-prevention
measure, not a secret scanner: review staged files before every commit.

To deploy, set the two secret environment variables securely, then explicitly:

```powershell
.\.venv\Scripts\python.exe deploy.py --settings-file .\customer-settings.json --package .\controller.zip --apply --controller-resource-group "<controller RG>" --app-name "<existing app>"
```

For MG discovery, also set `FACTORY_CONTROLLER_SUBSCRIPTION_ID` to the existing
Web App's subscription UUID. It can also override the deployment subscription
for subscription-scoped discovery. It does not change discovery scope.

The helper verifies Linux hosting and system-assigned identity, configures the
startup command and HTTPS, and submits a ZIP deployment. It does not create
infrastructure, grant/revoke RBAC, remove firewall rules or relax ingress.
It forces `FACTORY_EXECUTION_ENABLED`, `FACTORY_LAB_ENABLED` and
`FACTORY_EXAMPLES_ENABLED` to `false` on each deployment. Inspect the existing
controller and remote jobs before any deployment or restart. Never interrupt
active or uncertain work for an application update.

## Selected-target native API

`POST /api/runs` with `{"resourceIds":["<full Arc SQL Engine ARM ID>"],
"targetBuild":"16.0.4325.4"}` creates a `target-instance-upgrade-v1` run.
One selection returns the run; multiple selections return
`{"kind":"instance-upgrade-batch-v1","id":"<first run ID>","runs":[...]}`.
The entire selection is validated before an atomic insert. Each target has its
own stages, jobs, component reviews and evidence; there is no batch execution
or implicit approval. The run list retains the latest 1000 records.

Each run binds exactly one immutable `targets` entry containing `resourceId`,
`serverResourceId`, `server` and `instance`. Before each guest command the
controller repeats complete configured-scope discovery, verifies the live SQL
resource's machine/instance binding, and reads the exact connected Arc machine.
Commands use its full subscription-qualified path and actual Azure location,
never a short-name lookup or pilot fallback. In the guest, local Arc HIMDS
`compute.resourceId`, Windows host and connected SQL instance must match.
The signed evidence digest, run ID and full target identities are checked
before accepting evidence. Machine-wide Blob leases and local job protections
prevent overlapping work; uncertain transport retains the execution lease.
The configured pilot and a selected run for that same machine share its
existing lease name. Do not mix controller versions during execution.

Selected execution needs only discovery scope, `FACTORY_STORAGE_ACCOUNT` and
`FACTORY_EXECUTION_ENABLED=true` configuration, plus actual resource access.
`FACTORY_LAB_ENABLED`, ownership tags/markers, Compute VM permissions and
disposable checkpoints are **not** required for selected targets. Default
instance, Windows host, SQL sysadmin, standalone SQL 2019 Developer, readiness,
component-owner plan/recovery reviews and pinned Developer media restrictions
still apply. Named instances reject explicitly. Permissions are checked through
real Azure/SQL operations, not a pilot allowlist.

Prepare takes real COPY_ONLY/CHECKSUM backups and VERIFYONLY for every online
persistent database, checks integrity, and records the instance baseline and
signed media evidence without creating a demo database, login or Agent job.
Offline databases block preparation. The operator then records evidence using
the **Backup-based recovery readiness** form in Prepare or Upgrade. The same
operation is available through POST
`/api/runs/<id>/recovery-readiness` with exactly `approved:true` and nonempty
`backupEvidence`, `restoreTestEvidence`, `keyRecoveryEvidence`, `recoveryPlan`
strings (each at most 2000 characters). Provide references, never secrets:
off-host pre-upgrade backup copies, original-version restore rehearsal,
recoverable keys/credentials (or explicit nonapplicability), and a manual DBA
failback runbook including approved RPO/RTO and data-loss/reconciliation.
The immutable attestation records `recordedAt` and `baselineSha256` and is
required before Upgrade. It is not automated proof of a successful restore.
Upgrade rechecks readiness and component evidence before Setup. Local backups
alone are not disaster recovery. Selected runs cannot invoke lab reset:
recovery is the explicitly approved manual DBA restore boundary.

Historical `assessment-planning-v1` and imported snapshots remain
nonexecutable and are not migrated. The legacy empty-body pilot creation path
retains its lab ownership and checkpoint behavior. Standalone live-connectivity
and manual postmortem capture endpoints remain pilot-only; selected native
Assess/Validate capture their own scoped telemetry and automatic postmortems.
Engine smoke validation on selected machines is a metadata transaction, not
an application write test or business acceptance. This implementation was
validated offline only; it is not production certification.

## Evidence, networking and optional executor configuration

Discovery/planning requires no VM, SQL credentials or guest access. For the
existing experimental executor only, an authorized administrator must separately
configure and approve all of:

| Setting | Meaning |
|---|---|
| `FACTORY_SOURCE_HOST` | Exact Windows/Arc machine name, at most 15 characters. |
| `FACTORY_EXECUTOR_SUBSCRIPTION_ID` | Native VM/Arc subscription. Required with MG discovery; otherwise defaults to discovery subscription. |
| `FACTORY_ARC_RESOURCE_GROUP` | Native Arc machine RG; also an explicit discovery filter when set. |
| `FACTORY_COMPUTE_RESOURCE_GROUP` | Existing disposable Azure VM and checkpoint resource RG. |
| `FACTORY_OWNER_ID` | New customer-controlled nonzero UUID matching ARM `factoryOwner` tags and the guest ownership marker. |
| `FACTORY_LOCATION` | Azure region of the existing native resources. No region is assumed. |
| `FACTORY_STORAGE_ACCOUNT` | Customer private Blob evidence/control account. |
| `FACTORY_LAB_ENABLED` | Exact `true` explicitly opts into fixed guest/Compute operations on a disposable lab, including read-only diagnostics. Default `false`. |
| `FACTORY_EXECUTION_ENABLED` | Exact `true` enables native pipeline submission. Default `false`. Selected targets do not require lab opt-in; the legacy pilot still does. |

Do not tag an existing production server as disposable to bypass these guards.
The app does not create the guest ownership marker
`C:\ProgramData\SqlUpgradeFactory\owned-lab.json`. A customer-controlled
disposable image would need `machine` and `factoryOwner` matching configuration,
with ACLs preventing unprivileged replacement. Existing fixture ownership must
match too; a database is never adopted merely because it has the expected name.
No lab-creation or Arc-onboarding script is supplied here.

The controller's native identity needs source-only Arc machine/read and
Run Command read/write/delete permissions. Guest Run Command runs privileged
fixed PowerShell, not a sandbox: local Windows administration, SQL `sysadmin`,
Setup rights, permitted media downloads and Microsoft license acceptance are
separate prerequisites. Developer media is non-production only. The app does
not assume Software Assurance, Azure Hybrid Benefit or PAYG entitlements.

The native Prepare path also needs scoped VM read/start/deallocate/restart/write,
instanceView and Compute operation reads, plus disk/snapshot read/write within
the dedicated disposable RG. These are powerful lab-only rights, never required
for estate discovery. Its cold checkpoint supports OS-disk-only SQL state and
requires SQL stop plus VM deallocation. It is not a customer backup strategy.

Use a private `factory-evidence` Blob container, disable anonymous access,
shared keys and public storage networking, and arrange private endpoint/DNS and
App Service VNet integration separately. Both controller and guest must reach
the private Blob endpoint; they also need required Entra, ARM/Arc and approved
Microsoft media endpoints. The dashboard needs no inbound SQL/RDP connection.
Native storage access needs Blob data write/read, lease operations and
`generateUserDelegationKey` at account scope, for example a reviewed combination
of container-scoped Blob Data Contributor and account-scoped Blob Delegator.
Guest uploads use short-lived write/create-only user-delegation SAS protected
parameters. SAS and raw credentials must not appear in UI/logs.

Keep the existing per-controller journal, global job guards, infinite Blob
execution lease, digest checks, no-overwrite evidence writes and explicit
Prepare/Upgrade/signoff approvals. Uncertain remote work remains blocked.
Never delete the journal, break a lease or replay Setup to clear a dashboard.
Inspect exact Arc commands, guest processes and Compute operations first.

Customer recovery is a separately approved DBA rebuild/restore of pre-upgrade
backups onto an original-version-compatible instance. VERIFYONLY is not a
restore rehearsal, source-local backups are not off-host protection, and a
post-upgrade SQL 2022 backup cannot be restored to SQL 2019. Protect log chains,
instance artifacts, encryption certificates/private keys and approved RPO/RTO.
No automatic customer restore is implemented.

## Arc feature configuration in inventory

Live **Refresh Arc inventory** and newly executed **Discover** stages include
an **Arc feature configuration** panel. Recorded Discover snapshots retain
their observations; viewing old stages does not query Azure or rewrite history.
Execution-time identity rechecks are not expanded into feature scans.

Per Engine, read-only ARM GETs inspect BPA enablement/schedule, instance-level
Arc automated SQL backup retention/frequencies, SQL monitoring, client connection
history, Azure migration assessment and reported Defender status. Configuration
and licensing/prerequisite assessment are separate columns. A reported enabled
flag does not prove eligibility or successful operation. Free/LicenseOnly
instance declarations are not promoted to SA/PAYG by host extension settings.
The inventory never changes a license declaration.

Per machine, checks cover SQL/AMA/CTI/Defender extensions, associated DCR streams
and Log Analytics versus Azure Monitor workspace destinations, periodic patch
assessment, Arc agent automatic upgrades, ESU metadata, guest configuration
including native machine inventory, and the subscription Defender for SQL plan.
CTI is not native machine inventory. Subscription security coverage is not
proof that a particular SQL instance is protected.

Null, omitted, disabled and unreadable settings remain distinct. API omissions
never inherit portal defaults. The checks do not run BPA, backup, patching,
vulnerability assessment, guest commands, workspace queries or feature setup.
An absent Arc backup policy does not rule out SQL Agent/third-party/Azure Backup
protection. Database-specific overrides, backup history, TDE keys and an actual
restore rehearsal still require separate evidence and existing recovery gates.

The controller needs scoped read access to SQL instances, machines/extensions,
DCR associations/rules, guest configuration assignments and subscription SQL
Defender pricing. Denied/unsupported/malformed resources remain explicitly
unknown without discarding the base estate inventory. Configuration collection
is supplemental and does not change stage pass/fail or native authorization.
Each attempt has a cooperative 45-second budget, 30 Engine/20 machine limits,
80 resource reads (four pages/32 rows per list), four DCRs per machine and
1 MiB per response. Rows beyond limits remain unknown.

Schemas and limits: [SQL instance settings](https://learn.microsoft.com/azure/templates/microsoft.azurearcdata/2026-01-01/sqlserverinstances),
[BPA prerequisites](https://learn.microsoft.com/sql/sql-server/azure-arc/assess),
[Arc automated backup policies](https://learn.microsoft.com/sql/sql-server/azure-arc/backup-local).

## Azure Monitor evidence at each stage

The **Azure Monitor: configuration and stage evidence** panel reads saved
evidence without contacting Azure. For a finished, recorded stage, choose
**Check configuration and retrieve stage monitoring** to inspect the selected
Arc machine's Azure Monitor Agent extension, associated data collection rules
(DCRs), direct Log Analytics destinations and workspace query access. The
collector verifies the current Engine-to-machine relationship against the
recorded full resource IDs. Ambiguous legacy host-only matches are rejected.
Extension provisioning is not proof of working ingestion or complete coverage.

Native stage workers automatically attempt the same supplemental collection
after recording each stage outcome, including a failed or uncertain outcome.
They do not backfill old stages on startup. Collection never installs/enables
AMA, modifies DCRs, grants access, starts a guest command, runs BPA, enables
Query Store or changes an upgrade/validation/signoff result. Missing monitoring
does not block or approve native work. Planning-only records can retrieve
monitoring for their recorded discovery stage without becoming executable.

Discover, Assess, Plan and Prepare retrieve an existing 24-hour host baseline
ending at the recorded stage start. Upgrade uses its recorded start/finish.
Validate and Sign off use the recorded successful Upgrade finish through their
own finish, capped to the last 24 hours with truncation explicitly identified.
Without a successful Upgrade, only the stage's own window is used. These are
host observation windows, not comparable-workload or successful-build proof.
Refreshing reuses these timestamps to pick up delayed ingestion, rather than
silently shifting the evidence window to now.

Supported datasets are Heartbeat, Perf, InsightsMetrics, Event and Syslog,
where the associated DCR directly routes supported sources to Log Analytics.
Performance output includes bounded whole-window CPU/memory/disk summaries
with sample counts, observed extrema and first/last sample times;
InsightsMetrics summaries combine dimensions at the namespace/name level
without retaining potentially sensitive tags, so they do not prove per-disk
or per-process health. Perf retains the counter instance name.
Windows/Linux events contain provider/facility, ID/severity and occurrence
counts/times, **not message bodies, command lines or SQL text**. Only the exact
Arc machine `_ResourceId` is queried; there is no hostname-only query fallback.
No arbitrary KQL, workspace, target or time-window input is accepted.

The controller needs read access to that Engine, machine/extensions, DCR
associations, DCRs and destination workspaces, plus permission to query the
required Log Analytics tables. It needs outbound ARM, Entra and Log Analytics
query connectivity. Guest AMA ingestion connectivity, private-link/DCE setup,
agent health, selected counters/events, retention and representative workload
still need operator review. Only direct, untransformed supported streams are
interpreted; other flows are identified as outside coverage. A configured
workspace with no samples is **not** healthy, empty findings or a passing test.
Azure Monitor workspace/OpenTelemetry metric destinations are identified
separately from Log Analytics. If AMA is provisioned but only this unsupported
destination is observed, the result is **unsupported**, not missing monitoring.
The collector does not query that metrics backend or certify its ingestion.
Declared flows without an observed source are also outside interpreted coverage.

Each attempt appends a timestamped, SHA256-digested sidecar record without
rewriting stage evidence or jobs. Reads return the latest ten attempts per
stage, each bound to its recorded Engine, machine and window. Denied queries,
missing tables, partial responses, row/size/time bounds and unsupported flows
remain explicit. Retrieval is bounded to eight rules, four workspaces, four
list pages, 200 rows per dataset, 1 MiB per response, 2 MiB of retained query
results per attempt and a cooperative 60-second
collection budget. A run retaining monitoring evidence cannot be deleted as an
empty draft. Historical/reset/imported and archived records cannot collect.
The deployment package includes this collector and its dashboard module;
existing Foundry registration/corpus files are not changed by this feature.

See [Azure Monitor Agent and DCRs](https://learn.microsoft.com/azure/azure-monitor/agents/azure-monitor-agent-overview)
and [SQL BPA prerequisites](https://learn.microsoft.com/sql/sql-server/azure-arc/assess).
AMA host monitoring does not require the separate SQL BPA feature. BPA's
Windows and SQL SA/PAYG eligibility requirements still apply if it is enabled.

## SQL component coverage

The optional native lab Assess, Prepare and Validate stages collect bounded
component metadata using `scripts\component-evidence.ps1`. This is not guest
collection for planning-only assignments. Coverage includes observed SQL
services, SSIS metadata, report/catalog indicators, SSAS and other add-ons,
subject to 25 databases, 100 rows per other section and a cooperative 60-second
budget. Missing permissions, partial scope and caps remain explicit blockers.
Complete bounded SQL scope requires proven sysadmin visibility, not automatic
permission grants.

Component Plan, recovery and test references are append-only operator
attestations, not automatic tests or AI approvals. They bind the run, target
build and exact normalized inventories. Unsupported target rules and incomplete
scope cannot be approved away. Upgrade rechecks readiness at submission and
worker dispatch. Separate components are never automatically installed or
migrated. Unchanged metadata is not workload compatibility; existing records
are not retroactively collected or certified. See
`knowledge\COMPONENT-UPGRADES.md` for review and recovery requirements.

## Optional Foundry expert

Create and govern your own Foundry project and compatible structured-output
model deployment outside this repository. Grant narrowly scoped Foundry project
access to the registering operator and runtime managed identity, and model
inference access to the agent identity. Review organization-specific quotas,
networking, model/data residency and content-handling policies. No model
capacity, regional availability, agent identity or successful response is
assumed.

```powershell
.\.venv\Scripts\python.exe provision_expert.py --register-only --project-endpoint "https://<account>.services.ai.azure.com/api/projects/<project>" --model-deployment "<existing deployment>"
.\.venv\Scripts\python.exe deploy.py --settings-file .\customer-settings.json --package .\controller.zip --require-expert
```

The registration helper only registers an advisory prompt agent/version in that
existing project. It does not create infrastructure, models or RBAC.
`agents\deployment.json` is a generated, ignored customer deployment record,
not a committed example. It must travel with the exact reviewed `knowledge\`
corpus in the deployment artifact. Re-register after knowledge changes; never
copy a new hash into an old registration. Packaging rejects stale registrations.
Runtime also rejects changed versions and invented knowledge/evidence citations.

### Customer-managed knowledge

Open **Explore the knowledge pack** to upload, explicitly overwrite or delete
documents. This first version accepts UTF-8 `.md` files only; edit documents
outside the app and upload replacements with the exact same filename. Filenames
become citation IDs (1-80 letters, numbers, underscores or hyphens, starting with
a letter or number). Limits are 64 KiB per upload, 100 documents and 256 KiB for
the whole prompt corpus. At least one document must remain. These are app bounds,
not a guarantee that every model accepts a corpus of that size.

The authenticated operator can manage the shared deployment's knowledge; there
are no separate per-user or per-customer document ACLs. Use separate deployments
for isolation. Review documents before uploading: their content is sent to the
configured Foundry project and can influence advice. Uploaded text is treated as
untrusted reference data, not permission to execute commands.

Each change updates the corpus, citation schema and agent version together.
It preserves the registered model deployment and does not create tools or grant
execution rights. The controller checks the catalog revision to reject stale
changes, serializes updates with advice, verifies Foundry's latest version, then
atomically activates the documents and registration in
`FACTORY_STATE_DIR\knowledge.json` (local default: `state\knowledge.json`).
The first successful change copies the packaged corpus into that snapshot.
Subsequent restarts and ZIP deployments preserve it; packaged documents no longer
override customer changes or resurrect deleted documents. Back up this snapshot
with the journal. Keep the supported single-process hosting configuration.

Failed registration does not activate local changes. If a timeout or disk error
occurs after Foundry created a version, retry the **same change** from the same
catalog revision: the controller can adopt the exact matching remote definition.
Unrelated external agent changes block updates and advice until an administrator
reconciles them. Existing saved advice retains its original version and citations;
deleted citations return not found, and overwritten links show current content,
not a historical document archive.
Deletion removes a document from the active knowledge pack, but older immutable
Foundry agent versions still contain their previous corpora. Govern retention
and removal of those versions separately; this app does not purge remote history.
The registration CLI remains a packaged-corpus bootstrap tool, not a way to
overwrite or reset an existing customer snapshot.

The Web App's managed identity needs agent read/write data-plane access on the
existing Foundry project, in addition to its existing inference access.
**Foundry User** (formerly **Azure AI User**) at **project scope** is a built-in
option; if already assigned, no additional role may be needed. An inference-only
role is insufficient. A reviewed custom role can narrow this to the required
agent operations; do not grant subscription Contributor/Owner or role-assignment
rights to the runtime. An authorized administrator must assign permissions
separately; the app and deployment helper do not modify RBAC. See
[Foundry RBAC](https://learn.microsoft.com/azure/foundry/concepts/rbac-foundry).
Verify permissions and an actual update in the customer's project before claiming
readiness; no live Azure permissions are changed by these code changes.

Without registration the app remains usable for discovery/planning, and expert
requests explicitly report a setup prerequisite. `/health` confirms process
health only. Before claiming expert readiness, exercise authenticated general
advice and an explanation using genuine recorded checks. A registration response
or unit test alone does not establish inference access. Only bounded context is
sent, not raw logs, SQL text, report originals or database rows; review those
bounds and identifiers with the customer's data owner.

## Synthetic examples and validation

Default startup is empty. `FACTORY_EXAMPLES_ENABLED=true` explicitly imports the
digest-pinned `synthetic-blocked-assessment.json` example once. It is labelled
synthetic, never executable, and claims no guest collection times, raw-facts
hashes, real report findings or successful upgrades. Genuine demo artifacts and
the former lab's Foundry registration are excluded, not relabelled.

```powershell
.\.venv\Scripts\python.exe -W error run_tests.py
node --check .\static\preview.js
node .\static\assessment-evidence.test.js
node .\static\planning-selection.test.js
node .\static\telemetry-evidence.test.js
.\scripts\Test-TelemetryEvidence.ps1
.\scripts\test-component-evidence.ps1
```

`run_tests.py` uses synthetic configuration, temporary SQLite state and mocked
Azure/SQL transport. It clears inherited factory scope/settings and rejects
unmocked HTTP requests. It does not deploy or execute guest scripts. The unmocked
agent release test explicitly skips when customer registration is missing; a
skip means the expert is not configured, not ready. An existing stale
registration still fails that test, and `--require-expert` fails packaging
without a registration. Run the separate PowerShell collector tests only in an
appropriate isolated test process; they use mocked SQL data.

Opening Assess automatically loads saved BPA evidence and SSMS uploads for the
selected run; no manual load or reupload is required. This only reads stored
evidence, not Azure. Failed reads show an error and a retry action.

BPA collection from Azure remains an explicitly requested, bounded retrieval of existing assessment
records, not an installer or licensing switch. SA/PAYG eligibility, enabled
assessment and workspace query access must be independently established.
Permission errors, missing completion records and empty results remain unknown,
not passing assessments. Connection snapshots are point-in-time observations,
not complete historical ownership. Query Store evidence depends on retained,
representative workload and the configured capture window; it does not invent
missing pre-upgrade measurements.

For eligible native records, Validate retains a separate post-upgrade Query
Store snapshot. Its comparison uses retained fully contained regular intervals
after the recorded successful upgrade boundary, matching query/database
identity and compatible capture policies. Missing windows, identity changes,
disabled collection and insufficient workload remain unavailable, not zero
latency. Weighted mean SQL execution duration is not p95, application
end-to-end latency, causal attribution or performance acceptance. Read-only
assignment records cannot fabricate these native observations.

### DBA database regression policies

The Plan, Prepare and Validate views include an advisory **DBA database
regression policy** panel. Append a policy with exact database names, a minimum
execution count on each side, and absolute/percentage mean-duration increase
limits. A query regresses only when its increase strictly exceeds **both**
limits. Thresholds are customer decisions, not built-in recommendations.

Explicitly evaluate the retained observations to save a report. Evaluation
performs no SQL or Azure calls. Every baseline-selected query in the selected
databases is required; a missing post-upgrade match is inconclusive, not a query
that silently disappears from the outcome. A missing database cohort also
makes the result inconclusive. A confirmed regression remains visible even
when other required evidence is inconclusive. A pass covers only the selected
baseline cohort, never the entire workload, newly appearing queries or
application correctness. The current collector still independently selects
the top 20 queries on each side; unmatched and omitted workload remain visible.

Passing or regressing a query requires sufficient executions, comparable
identity/windows, equal recorded compatibility levels, healthy recorded Query
Store capture settings, and explicit DBA confirmation of comparable workload
windows. That declaration is bound to the exact evidence present when the
policy version is saved; new observations require a new confirmation/version.
It is an operator declaration, not independent workload verification. Older
snapshots without compatibility/capture metadata remain inconclusive and are
never backfilled. `CUSTOM` capture mode is also inconclusive until its additional
capture-policy settings can be compared. Only regular-execution duration is evaluated; CPU, abnormal
executions, p95/p99 and business outcomes are not acceptance criteria here.

Policies and evaluations are append-only sidecar records (up to 100 of each per
run). Each report retains its exact policy, raw pre/post snapshots, relevant
run/build/upgrade-boundary context, comparison and evidence SHA-256. Changes to
the current evidence or latest policy mark the previous evaluation stale
without rewriting it. Private JSON downloads preserve historical reports.
Evidence-bearing drafts cannot be deleted; archive them instead. Archived,
imported, reset and read-only records cannot append records; running/uncertain
controller jobs block submissions. Existing authentication and CSRF protections
apply. Engine validation, component gates and Signoff are unchanged.

This is the first evaluation increment, not general customer-instance
collection. Policies can be recorded on assessment/planning assignments, but
without comparable native observations their evaluations remain inconclusive.
Current live collection still belongs to the ownership-checked disposable
in-place path. Follow-on work tracks separately authorized least-privilege
customer collection (#17), independent baseline/later observations and frozen
collection cohorts (#18), and side-by-side validation (#19). These do not grant
upgrade authority. Direct Query Store query replay and write acceptance tests
are not implemented.

### Source-guided example application validation

The [read-only Orders example](examples/orders/README.md) uses the existing
`FactoryUpgradeDemo.dbo.Orders` fixture without initializing or changing it.
Run it separately with a SELECT-only SQL identity, and configure
`FACTORY_ORDERS_APP_URL=http://127.0.0.1:8090` in the controller. It is a local
example, not a general customer-source ingestion or application connector.

In Plan, Prepare or Validate, review the bundled source and explicitly consent
before submitting it to the configured, registered Foundry agent. The model
selects and explains source-cited cases from six reviewed read-only algorithms;
it never supplies runnable SQL, Python or arbitrary assertions. Review the
proposal, select its cases and approve them for that exact run and endpoint.
Drafting or approval alone does not execute tests.

Native Validate runs the approved cases after its existing SQL checks.
Approved failures, blocked operations and inconclusive coverage block Validate
and cannot be cleared with component-owner attestations. Source, catalog,
runner, endpoint, run or approval changes invalidate the old acceptance;
reapprove and rerun Validate before Signoff. Revocation also blocks Signoff,
even if the previous execution passed. No enrollment means application tests
are explicitly not assessed. Signed-off runs cannot append new proposals or
decisions.

Proposals, approvals/revocations and results are append-only SQLite sidecars
linked to the run, not editable stage definitions. The stage references its
exact result and approval digest. Proposal downloads retain source contents,
line references, hashes and agent metadata; the journal download retains all
approval decisions and execution results. Evidence-bearing drafts cannot be
deleted. Existing authentication, CSRF, read-only and running-job guards apply.
The journal is bounded to 50 proposals and 100 approvals/results per run.

These are illustrative functional checks, not latency benchmarks or a complete
business acceptance suite. Empty/insufficient test data and reconciliation
above 500 records remain inconclusive. The runner checks application-reported
source and SQL identity; that is not independent guest attestation. Live SQL
connectivity and Foundry qualification require separate customer setup.

## License

[MIT](LICENSE), copyright (c) 2026 erjosito. Third-party dependencies and
Microsoft software retain their own licenses. This license does not grant
SQL Server, Windows, Azure or assessment-feature entitlements.
