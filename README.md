# SQL Server Upgrade Factory

An evidence-backed Flask application for Azure Arc SQL discovery, immutable
assessment/planning assignments, operator-supplied assessment reports and
approval-gated, narrowly bounded instance-upgrade rehearsals.

**App only:** this repository does not provision SQL servers, onboard machines
to Arc, create lab networks, change licensing or grant SQL permissions.
Customers supply and govern their existing infrastructure. Packaging and default
deployment do not execute SQL changes.

## See the workflow

From Arc inventory to an approved upgrade and evidence-backed validation, the
workspace keeps native SQL checks separate from application, performance and
recovery acceptance.

![SQL Server Upgrade Factory workspace showing the seven stages: Discover, Assess, Plan, Prepare, Upgrade, Validate and Sign off, with the recorded source and selected upgrade target.](docs/screenshots/workspace.png)

**One workflow, seven stages:** discover the estate, assess prerequisites, plan
the change, prepare recovery evidence, upgrade, validate and sign off with an
explicit acceptance scope.

<details>
<summary>Discover: browse Arc-reported inventory</summary>

![Discover workspace with a recorded Arc inventory snapshot, SQL version distribution, location filters and an instance-selection table.](docs/screenshots/discover.png)

Inventory includes its collection scope and freshness caveats. Reported builds
are not guest verification, and selecting a server does not authorize an upgrade.

</details>

<details>
<summary>Azure Arc: discover guest capabilities without per-refresh guest commands</summary>

![Live Discover workspace showing Azure-held dbatools Machine Configuration observations: four hosts without an assignment and one complete not-found-in-scope assessment.](docs/screenshots/arc-machine-configuration.png)

The approved non-SQL demo host reports genuine, scoped dbatools absence through
Arc Machine Configuration. Refresh reads Azure-held observations; it does not
launch fleet guest commands or install modules. Expand the feature view for
assessment context and Azure assignment/report links.

</details>

<details>
<summary>Upgrade: inspect installer and restart evidence</summary>

![Upgrade workspace showing successful SQL Setup with exit 3010, one verified restart, no cumulative update requested and observed build 16.0.1000.6.](docs/screenshots/upgrade.png)

The selected RTM target controls the installer path; its recorded result includes
the required restart and exact observed build rather than just a success badge.

</details>

<details>
<summary>Validate: distinguish native checks from workload acceptance</summary>

![Validation workspace showing 17 of 17 native checks passed, accepted component scope, and application, performance and restore evidence still outstanding.](docs/screenshots/validate.png)

The recorded SQL Server 2019 to 2022 RTM rehearsal passed its native checks and
resolved its component-owner gate. That does not establish application acceptance,
equivalent workload performance or a tested database restore.

</details>

Screenshots were captured read-only on 2026-12-16. The workflow images show the
deployed app's closed 2026-12-15 rehearsal, not the current engine of the
subsequently restored server. The Machine Configuration image is a separate
live snapshot of the retained non-SQL demo, not part of that SQL rehearsal.
UUID identifiers are masked in gray.

## Design principle: expose Azure Arc value

Prefer useful Arc/Azure capabilities over app-owned substitutes, including
features that require explicit enablement. Make their value, prerequisites,
enablement state and applicable cost/licensing clear; offer separately approved,
scoped onboarding rather than silently changing the estate. Discovery should
reuse Azure-held observations where possible, with provenance and freshness;
missing records are unknown, not evidence of absence. See [AGENTS.md](AGENTS.md)
for the repository-wide guidance that applies to all coding sessions.

## What is supported

| Capability | Boundary |
|---|---|
| Discovery | Public Azure, one explicitly configured subscription or management group, optionally filtered to one resource-group name. Arc machine/SQL inventory and existing Azure-held feature/audit observations; no discovery-time guest commands. |
| Server assignment | Select 1-400 actual Engine resource IDs into independent immutable native target runs. Full Engine/machine IDs, default instance, discovery scope and collection time are retained. Historical planning records remain nonexecutable. |
| Assessment intake | Private, append-only UTF-8 JSON originals, SHA256 and operator-declared scope. Narrow recognition of one SSMS SQL Server 2022 export format is not general compatibility certification. |
| Planning | Select an implemented target release/build when creating runs or rollout waves; read-only references identify unimplemented paths. Waves do not execute upgrades; selected native runs use separately approved stages. |
| Expert | Optional customer-registered Foundry prompt agent with reviewed Markdown grounding and strict corpus/version/citation guards. No registration is shipped. |
| Native executor | Inventory-selected Arc machines: Windows, standalone default instance `MSSQLSERVER`, SQL Server 2019 Developer to selected SQL Server 2022 Developer RTM (`16.0.1000.6`) or CU28 (`16.0.4325.4`). Every target executes independently with explicit approval. Legacy pilot runs are historical only. |
| [Optional dbatools](docs/dbatools-assessment.md) | Separate approved, pinned installation and an Assess-stage read-only SQL identity check through Arc. No discovery-time installation or SQL, no replacement of the native executor, and no implication of additional upgrade support. |

Choose the release/build in **New upgrade run** before assessment. RTM runs only
the major-version installer (plus any required restart); CU28 also stages and
executes the CU. Preparation, Plan and exact-build validation use that run's
selected target, not a global final-build constant. RTM is for isolated workflow
testing, not a production servicing recommendation. Existing runs remain bound
to their original target; create a new run to choose differently.

`GET /api/config` publishes `upgradeTargets`; `POST /api/runs` and
`POST /api/wave-plans` accept a catalog `targetBuild`. Omitted run `targetBuild` values retain
the CU28 default for compatibility. Only these implemented, fixed-media profiles
are executable: arbitrary builds, download URLs, SQL Server 2025 execution and a
general compatibility matrix are not implemented. Target choice never waives
assessment, recovery, component review or operator-approval gates.

No production SQL edition, named-instance execution, AG/FCI, replication
orchestration, side-by-side migration, coordinated multi-server execution or on-premises
checkpoint/reset is certified. SSIS, SSAS, SSRS, CLR, linked providers and client
drivers require separate compatibility and recovery assessment. Reported
inventory and preserved metadata are not feature-support tests. The executor's
checks do not constitute a complete topology/support assessment.

The public template has been deployed to an existing maintainer lab. On
2026-12-15, protected pilot run `0d15d7a90c2344d6a5cecce4c06268c7` completed
Discover, Assess, Plan, Prepare, Upgrade and Signoff for SQL Server 2019 Developer
`15.0.4455.2` to SQL Server 2022 Developer RTM `16.0.1000.6`, including a verified
restart and no CU execution. Validate passed every native exact-build,
preservation, fixture, integrity and transaction check. Its component-acceptance
gate initially blocked; real scoped tests and recorded acceptance bound to the
exact pre/post inventories subsequently resolved that gate and enabled Signoff.
This is an isolated RTM workflow rehearsal, not independent customer qualification,
a completed CU28 rehearsal or production operational readiness.

Protected pilot attempts captured checksum/VERIFYONLY-verified database backups,
signed media and cold checkpoints. Early failures involved private evidence
transport and Arc command deletion sequencing. Later retries actually installed
SQL Server 2022 RTM (`16.0.1000.6`); Setup independently reported success with
reboot required (`3010`), but its wrapper timed out before recording evidence.
Postmortem found Windows PowerShell 5.1 expanding log strings into provider
metadata during JSON serialization. Installer waiting and plain-text evidence
handling now have Windows PowerShell regression coverage.
The next RTM attempt successfully recorded Setup's `3010` result and requested
the restart, but post-reboot Arc command deletion took roughly nine minutes and
exceeded the previous five-minute cleanup bound. Cleanup now waits up to fifteen
minutes without replaying DELETE or starting another guest command. This is an
upper bound, not a fixed delay: polling occurs every five seconds and stops as
soon as absence is confirmed. Exhaustion still retains uncertainty and the
machine lock; the visible error preserves its credential-redacted underlying
cause. The subsequent protected run completed Upgrade through this cleanup path.

The complete CU28 upgrade remains unverified. Historical uncertainties are
retained, with immutable reconciliation audits only after discarding each
upgraded guest and verifying a full SQL 2019 disk reset; Setup is never replayed
on a partially upgraded instance. After successful Signoff, the untouched
original OS disk and the VM's initial deallocated state were restored and
verified, preserving ReadWrite/Detach disk options, no data disks, and Trusted
Launch with Secure Boot/vTPM. Four task-created working disks and six protection
snapshots/checkpoints were then deleted after ownership checks; the affected runs
were archived to prevent execution against retired recovery assets. Historical
app records and private evidence remain. This final restoration used the
original disk, not the app's automatic recovery action or a database restore.
The simulation's Compute guest agent intentionally remains disabled/stopped.

Scoped component tests exercised an empty SSIS package, authenticated SSAS
catalog discovery, Full-Text population/query, local OLE DB/ODBC queries and a
SQL Agent maintenance job including its PowerShell step. Disabled external
scripts and absent replication topology were verified as unused, not runtime
or topology certifications. These checks do not certify customer packages,
models, R/Python runtimes, off-host integrations or production workloads.

### Reviewing a rehearsal

The workspace puts collected outcomes first. The estate view identifies Arc
inventory and its collection scope; the run summary separates the source
baseline, immutable selected target and observed upgraded build. Native checks,
component acceptance, application tests, database performance and backup recovery
are displayed separately. Missing workload evidence stays unassessed or
inconclusive, not green because Setup succeeded. Advisory, rollout planning and
raw records unfold on demand.

Use **Show archived** to find the accepted RTM rehearsal. **Run options > Link to
this view** retains the run, selected stage and archive visibility without
executing anything. A walkthrough can start with Discover and Arc feature
configuration, then show Prepare's backup boundary, Upgrade's native installer
and restart evidence, Validate's resolved owner gate and Signoff's exact scope.
The source was subsequently restored: historical upgraded builds must not be
presented as its current engine. Do not boot or upgrade the restored source
merely to review this evidence.

The evidence-first workspace, durable execution journal, verification-only
continuation and immutable rehearsal closeout were deployed to the maintainer
app on 2026-12-15; App Service reported `RuntimeSuccessful`.
The accepted rehearsal now has an operator-declared closeout bound to freshly
fingerprinted source-restoration and ten-asset retirement records. Desktop and
mobile review used the deployed app without submitting guest work. Narrow
continuation failure cases have offline coverage; no new live crash/reboot or
general recovery qualification is claimed. Production reconciliation and
controller evidence-lifecycle requirements remain open in #7 and #9.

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
  legal/privacy handling outside this app. The private execution-control table
  contains retained lease capabilities; protect database copies accordingly.
  These capabilities are never included in the UI or evidence export.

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
ZIP deployment already replaces the application container; avoid a redundant
restart immediately afterward. Wait for requested container replacements to
settle before submitting stages. A successful health response can still come
from a draining instance while another instance initializes interrupted-job
protection against the shared state database.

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
nonexecutable and are not migrated. Legacy `instance-upgrade-v1` runs are also
historical: native stages, diagnostics and continuation are blocked, including
prepared or partly upgraded runs. Retain their jobs, checkpoints and exports;
create a fresh inventory-selected run rather than changing old kinds or outcomes.
The empty-body compatibility creation path creates only a nonexecutable historical
pilot draft. Standalone live-connectivity and manual postmortem capture endpoints
require an inventory-selected target and do not grant legacy execution authority; selected native
Assess/Validate capture their own scoped telemetry and automatic postmortems.
Engine smoke validation on selected machines is a metadata transaction, not
an application write test or business acceptance. This implementation was
validated offline only; it is not production certification.

## Evidence, networking and optional executor configuration

Discovery/planning requires no VM, SQL credentials or guest access. The supported
inventory-selected executor needs private evidence/control storage and explicit
execution enablement. Target subscription, Arc location and exact machine/Engine
identities come from revalidated Azure inventory, not Compute configuration.

| Setting | Meaning |
|---|---|
| `FACTORY_SOURCE_HOST` | Optional historical pilot identity, retained for same-host lock aliasing. Not selected execution authorization. |
| `FACTORY_EXECUTOR_SUBSCRIPTION_ID` | Optional historical pilot subscription/lock identity; not needed for inventory-selected execution. |
| `FACTORY_ARC_RESOURCE_GROUP` | Optional discovery filter and historical pilot identity. |
| `FACTORY_STORAGE_ACCOUNT` | Customer private Blob evidence/control account. |
| `FACTORY_LAB_ENABLED` | Legacy bootstrap flag, default `false`; cannot enable pilot execution or controller Compute operations. |
| `FACTORY_EXECUTION_ENABLED` | Exact `true` enables selected-target pipeline submission. Default `false`. |

`FACTORY_COMPUTE_RESOURCE_GROUP`, `FACTORY_OWNER_ID` and `FACTORY_LOCATION`
are deprecated legacy inputs, not prerequisites; deployment settings reject them.
Keep historical pilot identity settings until old uncertain work is resolved so
cross-controller lock aliases still match. No tagging or ownership marker can
re-enable the retired pilot path. No lab-creation or Arc-onboarding script is supplied.

The controller's native identity needs exact selected Arc SQL Engine/read, Arc machine/read and
Run Command read/write/delete permissions. Guest Run Command runs privileged
fixed PowerShell, not a sandbox: local Windows administration, SQL `sysadmin`,
Setup rights, permitted media downloads and Microsoft license acceptance are
separate prerequisites. Developer media is non-production only. The app does
not assume Software Assurance, Azure Hybrid Benefit or PAYG entitlements.
Expanded fixed guest scripts are gzip-compressed into an inline PowerShell
bootstrap when needed to keep the transmitted script below 28 KiB. The guest
expands it in memory; evidence URLs remain protected parameters, not script
text. Scripts still exceeding that bound are rejected before submission.

The controller requires **no Azure Compute permissions** for any supported SQL
stage. Azure VM ownership checks, cold snapshot, deallocation/start, disk-copy/reset,
operation reconciliation and narrowly scoped cleanup are standalone operator tools
in [`operator_tools`](operator_tools/README.md), excluded from the deployment
allowlist. The controller never imports, invokes or exposes them. Infrastructure
permissions belong only to a separately approved operator identity, never an app
prerequisite. Arc-native guest-OS restart and SQL service verification remain in
the app; they do not depend on Azure VM power management.

Operators on other clouds, hypervisors or physical servers supply an equivalent
protection runbook without changing the SQL executor. Optional supplementary
evidence can be recorded via authenticated, CSRF-protected
`POST /api/runs/<id>/infrastructure-protection`. Supply exactly `approved:true`,
`target` (the unchanged complete assigned target object), `actor`, `changeReference`,
timezone-aware `capturedAt`/`verifiedAt`, `protectedScope`, `evidenceReference`,
`evidenceSha256` (64 lowercase hex characters), `limitations` and `recoveryProcedure`.
Times must be ordered and not future-dated; references are immutable operator
attestations, not independently fetched or verified. Record complete protected
disks/state, consistency and coverage exclusions, provenance/digests, capacity and
recovery steps. Inspect freshness again before execution; absent/stale observations
remain unknown. This does not satisfy or bypass digest-bound SQL backup recovery
readiness, off-host protection, test restoration or post-write failback acceptance.
The prior completed live rehearsal used an Azure-hosted pilot, not genuinely
external on-premises infrastructure. External scripts and non-Azure-host execution
remain offline/mock-qualified only; a live protected test needs separate approval.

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
Evidence uploads use fresh connections, a 30-second request timeout and at most
three attempts for transport interruptions, throttling or transient HTTP
failures. Authorization and other permanent HTTP failures do not retry.
Conditional writes prevent overwriting evidence; exhausted uploads report only
HTTP/transport status and attempt count, never the protected URL.

Keep the existing per-controller journal, global job guards, infinite Blob
execution lease, digest checks, no-overwrite evidence writes and explicit
Prepare/Upgrade/signoff approvals. Uncertain remote work remains blocked.
Running jobs still serialize the entire controller. An uncertain native job
blocks new native stages on the same full Arc machine identity (including
selected-target/pilot aliases); it does not block a provably different native
machine. Unknown or invalid identities remain globally blocking. This does not
clear the historical job, release its machine lease or permit its replay.
Optional application/regression/connectivity workflows retain their more
conservative global stable-boundary checks.
Never delete the journal, break a lease or replay Setup to clear a dashboard.
Inspect exact Arc commands, guest processes and Compute operations first.
After a terminal Arc command, the controller waits up to fifteen minutes for its
deletion to return 404 before continuing. An accepted DELETE is not completed
cleanup; a deletion that remains pending blocks further guest execution.
Controller read-only ARM requests make at most
four attempts for connection/timeouts and HTTP 408/429/500/502/503/504 failures.
Authorization/not-found errors and all ARM mutations are never automatically
retried; an exhausted read remains an explicit failure.
SQL Setup and CU servicing wait for the installer process's own exit and retain
its exit code, not for long-lived descendants that can survive a successful
installation. Reboot-required exits remain explicit controller reboot gates.
Setup summaries are read as plain .NET strings so Windows PowerShell 5.1 cannot
expand filesystem/provider metadata into the evidence JSON. Guest regression
tests run under Windows PowerShell on Windows to cover that serialization.
The existing Arc-managed on-premises simulation intentionally keeps
`WindowsAzureGuestAgent` disabled/stopped; do not enable it to shorten Compute
operations or use its extension channel to work around Arc execution.

### Durable phases, bounded continuation and closeout

New native jobs append command dispatch, acceptance, terminal wrapper state,
digest-verified private evidence and confirmed command removal to SQLite.
Verified guest results are persisted **before** waiting for Arc deletion, so a
cleanup timeout cannot discard a successful native installer result. Setup/CU
exit codes remain distinct from the Run Command wrapper's exit. The UI shows
the last proven controller observation, not an invented progress percentage.
Historical runs without this journal say so; their timelines are not fabricated.

`POST /api/runs/<id>/upgrade-continuation` is a deliberately narrow
**verification-only** path for an uncertain Upgrade whose selected installers
already have successful, digest-verified journal results and an exact retained
lease identity. It requires `approved: true`, `actor`, `changeReference` and
`reason`. Under the single-controller job guard it renews only that original
lease, verifies its run/job owner, removes only succeeded commands with verified
owned evidence, and collects fresh read-only diagnostics and readiness. It
requires no installers running, both SQL services running, exact target build,
no pending restart and proof of every required reboot. The disposable pilot must
still have the exact OS disk recorded at preparation; a restored or swapped
guest cannot inherit old installer evidence. It never runs Setup,
installs a missing CU, requests a missing reboot, starts services or breaks a
lease. Missing proof, a foreign/active command, changed ownership or a failed
probe leaves uncertainty and the lease in place. A failed intervention is not
automatically retried.

Successful verification appends an attributed intervention and permits a
separate native Validate; the original uncertain stage, job and error remain
unchanged. Only that exact reconciled job stops blocking subsequent work.
Comparison windows begin at the later verification boundary. Other uncertain
work remains blocking. Actor attribution is **operator-declared under the shared
operator account**, not independently authenticated human identity. Legacy
uncertainties without captured control identity require manual investigation.
Offline failure tests do not qualify general crash recovery or production
reconciliation; issue #7 remains a production gate.

`POST /api/runs/<id>/closeout`, also available in execution history, records an
immutable operator attestation of source restoration and recovery-asset
retirement. In addition to approval/attribution, it requires
`restorationMethod`, `restorationEvidence`, `restorationSha256`, `assetsEvidence`
and `assetsSha256`. These are secret-safe references and SHA256 fingerprints of
retained evidence, **not app-verified restoration or resource deletion**.
Unresolved work cannot be closed out. Closeout permanently prevents native
actions and live collection for that run, even after unarchiving; it is not
production backup-restore acceptance. Archive alone still only changes history
visibility.

Run GETs include a bounded 200-observation execution view; the UI presents the
latest 30 and states omissions. The private evidence download retains all
controller jobs, complete execution observations including verified guest
results, interventions and current component/regression/application/assessment
views. It excludes lease capabilities. It is **not** a controller-state backup,
a complete sidecar database export or a copy of every private Blob/uploaded
original. References retain their original storage and retention requirements;
full recovery, portability and retention qualification remain open in issue #9.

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

When the named custom dbatools Audit assignment already exists, Discover can
read its latest Machine Configuration report and show bounded module-version
metadata, assessment time, scope and provenance. Missing, stale or unreadable
reports never establish module absence or execution readiness. The
[custom audit guide](docs/machine-configuration-dbatools.md) includes source
and real pinned-toolchain build, signing and policy-generation procedures.
A Windows CI workflow exercises the package with Microsoft's validator under
LocalSystem on a disposable hosted runner; its test signing certificate is
lab-only. A separately approved live Arc audit on the non-SQL `arc-demo-win`
host produced a genuine complete `not-found-in-scope` report on 2026-12-16,
using LocalSystem/PowerShell 7.6.9. Its signed Audit package downloads through
Private Link using the Arc identity, without enabling the Compute guest agent.
The one-machine policy, private hosting, demo-only signing trust and cold disk
snapshot are retained for future demos; temporary upload grants were removed.
See the guide's retained-demo runbook and ongoing cost/production-signing limits.
Discovery installs nothing, assigns no policy and does not change SQL.

Null, omitted, disabled and unreadable settings remain distinct. API omissions
never inherit portal defaults. The checks do not run BPA, backup, patching,
vulnerability assessment, guest commands, workspace queries or feature setup.
An absent Arc backup policy does not rule out SQL Agent/third-party/Azure Backup
protection. Database-specific overrides, backup history, TDE keys and an actual
restore rehearsal still require separate evidence and existing recovery gates.

The controller needs scoped read access to SQL instances, machines/extensions,
DCR associations/rules, guest configuration assignments/reports and subscription SQL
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
