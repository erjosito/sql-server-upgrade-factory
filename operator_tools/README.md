# External Azure VM operator example

`azure_vm.py` is **standalone operator tooling**, not a controller capability,
provider plugin, SQL executor, callback, or application recovery endpoint. The app
must neither package it as a callable runtime capability nor invoke it implicitly.
It imports no controller modules. Run it manually from a separately controlled
checkout using `python -m operator_tools.azure_vm`. Merely importing it does not
authenticate or contact Azure.

This example supports one conventional managed **OS-disk-only** Azure VM and one
explicitly associated Arc machine in the same subscription, in public Azure.
Owner checks use exact `factoryOwner` tag values on the VM, Arc machine and source
disk. The VM and Arc host resource names must also agree with each other and
their exact scoped IDs; matching names do not replace ID/tag validation.
Ephemeral/shared disks, data disks, extended locations, guest Azure Disk
Encryption, specialized/confidential security profiles and unconventional OS disk
SKUs are rejected. This is a deliberately narrow example, not generic disaster
recovery. VM configuration is not reconstructed: the VM must still exist.

## Responsibilities, scope and cost

- Have a DBA-approved application shutdown/protection plan before deallocation.
  The tool does **not** quiesce SQL, execute guest commands, install software,
  restore databases, restart services, or validate SQL. A cold disk copy alone
  establishes neither application consistency nor a database restore test.
- Resolve app work and leases through **normal application resolution**, including
  uncertain dispatches. Do not break leases, edit successful states into the app,
  or delete arbitrary Arc commands to obtain an empty queue. Pause new dispatch
  using the app's normal operational controls and keep all other infrastructure
  writers quiesced through cold capture and reset/start. These are operator responsibilities:
  the tool requires fresh, attributed clearance evidence but cannot independently
  prove the content of private evidence references.
- Arc Run Command is the app's infrastructure-independent guest execution
  capability. Resetting an older OS disk also restores older Arc agent state.
  Before capture deallocation, snapshot capture, reset deallocation, copy, swap and reset start, this tool
  requires a successful Arc command-list read proving `value: []` with no
  `nextLink`. **Every command blocks**, including terminal, unrecognized and
  non-app commands; unknown permissions, malformed responses or pagination block.
  The tool never deletes/cancels commands. Keep dispatch quiesced: a queue read is
  a point-in-time observation, not a distributed lock.
- Arc registration/connection and appropriate read authorization are prerequisites
  for that queue observation; the tool never registers a machine, installs an
  agent/extension, or enables an Azure feature. Azure Compute protection is
  supplementary to Arc and to separately approved SQL backup recovery readiness.
- Use an existing Python environment with `requests` and `azure.identity`.
  `DefaultAzureCredential` uses the operator's separately established identity;
  interactive browser authentication is disabled. No tools/dependencies are
  automatically installed. No app/service identity needs these Compute grants.
- Separately authorize the operator identity for the exact VM lifecycle/update
  operations, disk/snapshot reads and creates/deletes, and Arc machine/Run Command
  reads. Restrict resource creation to the approved resource group. Appropriate
  customer-managed key access may also be necessary. This tool assigns no roles.
  A full nonincremental snapshot and replacement managed disk incur Azure storage
  charges; deallocation/start causes downtime and may affect VM billing and
  ephemeral networking. Approval of a change is not implicit approval of cost or
  data loss; include both in the change review.
- Keep the journal, approval and clearance files private, access-controlled and
  on durable storage. They contain resource identities, evidence references and
  accepted operation URLs. Approvals are operator attestations, **not
  cryptographically signed authorization tokens**. A trusted operator, exclusive
  administrative scope, a protected journal and Azure RBAC are the trust boundary.
  Separate journals must never operate concurrently on the same VM/Arc machine.

## Initialize and approve

All commands require explicit scope arguments, even reconciliation. Example
PowerShell (placeholders must be replaced; these examples were **not** run against
Azure):

```powershell
$scope = @(
  "--journal", ".\private-operator-journal.json",
  "--owner", "EXACT-factoryOwner-value",
  "--vm", "/subscriptions/SUBSCRIPTION-GUID/resourceGroups/RG/providers/Microsoft.Compute/virtualMachines/VM",
  "--arc", "/subscriptions/SUBSCRIPTION-GUID/resourceGroups/RG/providers/Microsoft.HybridCompute/machines/VM",
  "--source-disk", "/subscriptions/SUBSCRIPTION-GUID/resourceGroups/RG/providers/Microsoft.Compute/disks/OS",
  "--change", "CHG-approved-reference"
)
python -m operator_tools.azure_vm init @scope
```

`init` performs only Azure reads and writes a new local journal. It records source
disk unique creation identity, OS disk configuration, VM security profile, disk
SKU/properties, exact scope and a random task ID. It precomputes two exact resource
IDs in the VM's resource group. It cannot overwrite an existing journal.

Write an approval JSON file from the inspected journal, with the **exact** `scope`
object and `task` (not a different VM with a similar name):

```json
{
  "task": "<journal.task>",
  "scope": {
    "owner": "<exact tag>",
    "vm": "<exact VM ID>",
    "arc": "<exact Arc ID>",
    "sourceDisk": "<exact original OS disk ID>",
    "change": "<exact change reference>"
  },
  "approvedBy": "<attributed approver>",
  "expiresAt": "<ISO-8601 timezone-aware timestamp within the next day>",
  "steps": ["deallocate-capture"]
}
```

List only the individually reviewed steps; there is no wildcard approval. Each
mutation needs an unexpired approval and a clearance JSON file:

```json
{
  "task": "<journal.task>",
  "scopeDigest": "<journal.scopeDigest>",
  "change": "<exact change reference>",
  "observedAt": "<ISO-8601 timezone-aware timestamp, no older than 15 minutes>",
  "resolvedBy": "<attributed operator>",
  "appWorkCleared": true,
  "appLeasesCleared": true,
  "resolvedNormally": true,
  "dispatchQuiesced": true,
  "evidenceReferences": ["<private normal-resolution evidence reference and digest>"]
}
```

Refresh clearance after checking actual app work, leases and dispatch suspension;
do not simply update its timestamp. The original source disk, resource owner,
disk options/security and absence of data disks are rechecked before mutations.
The source disk ID in approvals remains the **original** disk throughout reset;
the journal tracks the sole allowed replacement explicitly.

## Individually invoked cold capture and reset

There is deliberately no command that runs the entire sequence.

| Step | Explicit effect and prerequisite |
|---|---|
| `deallocate-capture` | Require proven empty Arc queue, then deallocate only. No SQL or guest shutdown is performed. |
| `capture` | Recheck proven empty Arc queue and verified deallocation, then create a full OS disk snapshot. Verify coverage, source identity and provisioning before recording protection evidence. Leave VM off. |
| `start-capture` | Separately approved start after verified capture deallocation, including an aborted or terminally failed capture. Unresolved operations still block. Does not assert protection or verify guest/SQL readiness. |
| `deallocate-reset` | After reviewing data loss/backup/failback implications and normally clearing app work, require empty Arc queue and explicitly deallocate for reset. |
| `reset-copy` | Require cold VM, completed snapshot and empty queue; create a new disk copied from this task's snapshot. Leave VM off. |
| `reset-swap` | Recheck empty queue; conditionally patch this VM to the verified task-created, unattached replacement disk. Leave VM off. |
| `start-reset` | Recheck empty queue and task disk provenance, then explicitly start. No SQL/guest mutations or validation. |
| `cleanup-snapshot` | Separately approved deletion of this task's verified snapshot only. Mark its recorded protection availability deleted; retain historical capture evidence. |
| `cleanup-disk` | Separately approved deletion of this task's replacement only **if unattached**. Never detach it, remove the original disk, or delete an attached OS disk. |

For each chosen step, pass its separately reviewed approval/clearance files:

```powershell
python -m operator_tools.azure_vm deallocate-capture @scope --approval .\approval.json --clearance .\clearance.json
# Inspect output and journal; arrange approval for the next individual step.
python -m operator_tools.azure_vm capture @scope --approval .\approval.json --clearance .\clearance.json
# Do not start automatically after capture, especially after any failure.
```

You may omit `start-capture` if intentionally remaining cold until reset.
Deallocation for reset is still a separately authorized step. Once reset begins,
`start-capture` is blocked. After `start-reset`, use normal application/DBA
procedures to verify Arc identity/connectivity, guest health and SQL/database
state before resuming dispatch. A successful Azure start proves only VM power,
not safe SQL continuation or post-write failback acceptance.

The replacement managed disk's creation source is `Copy` from the exact snapshot.
The VM's existing OS disk `createOption` (`FromImage` or `Attach`) is recorded and
verified unchanged before and after the swap, but this immutable creation field
is **omitted from the PATCH** rather than resent or rewritten as Attach.
Caching, delete option, managed disk settings, other OS disk options and VM
security profile are preserved.
The existing VM image reference is not patched. Source SKU, zone, size,
generation, encryption/security, disk access/performance properties and other
explicitly supported disk options are carried forward and compared with Azure's
completed disk. Unsupported or normalized-away settings fail closed rather than
silently downgrade protection. Live qualification remains required.

## Persistence, reconciliation and partial failures

Intent, scope-bound approval/clearance and client request ID are durably persisted
**before** dispatch. Accepted HTTP status, server request ID and asynchronous
operation/Location identity are persisted before polling. Polling is bounded
(`--attempts` 1–120, default 60; five-second intervals; each HTTP request has a
30-second timeout). Only public ARM endpoints in this subscription can be polled;
redirects and automatic mutation retries are disabled.

Any attempted step is single-use, including failed steps. Accepted-but-unresolved,
unknown status, transport loss, persistence failure or timeout never authorizes
replay. An unresolved operation blocks subsequent mutations, including cleanup.
There is no automatic start in any failure handler. Capture and start errors
remain independent evidence.

```powershell
python -m operator_tools.azure_vm reconcile @scope --operation capture --attempts 12
```

Reconciliation makes **GET requests only** and appends local evidence. It requires
the recorded accepted response/operation identity, checks terminal success and
the actual postcondition, and never redispatches/cancels an operation. A missing
accepted identity or a dispatch crash cannot be inferred successful just because
the VM happens to be off or a resource exists. Preserve evidence and investigate
Azure Activity Log/accepted request IDs under a separately reviewed manual
procedure. This example has no force-success, adopt-resource, retry, lease-break
or arbitrary-resource-delete switch. A terminal failed operation requires a new
reviewed recovery plan, not journal editing or reinitializing to evade a gate.

A local exclusive `.lock` serializes CLI invocations for that journal. A crash
can leave `.lock` or `.pending` evidence; the tool never breaks/removes someone
else's lock or overwrites pending evidence automatically. Investigate the
recorded PID, preserve these files and resolve the local journal under operator
review before proceeding. This local lock is not an application/Azure lease.

Creation requires an absent resource, an unpredictable exact task name and a
conditional `If-None-Match: *` PUT. The verified manifest records its exact ID,
task/scope tags and immutable Azure `uniqueId`. Cleanup accepts no resource-ID
argument: only those two task resources are eligible, with matching creation
identity/tags and a fresh conditional `If-Match` ETag. Pre-existing resources
cannot be adopted; the original disk is never a cleanup candidate. If creation
was uncertain before ownership could be verified, automated cleanup stays blocked.
If an operator separately restores the exact original disk and its recorded
options, cleanup alone may verify that state and delete the now-unattached
task-created disk. This does not authorize another reset or rewrite swap history.
Use exclusive Azure administrative scope; local files/ETags are not protection
against another privileged actor concurrently rewriting the estate.

The journal's `protection` object is an immutable historical capture statement
with scope, snapshot/creation identity, time, coverage, consistency limitations,
procedure and SHA-256 evidence digest (hash the object without `evidenceDigest`).
Check current `protectionStatus`, manifest `deletedAt` and live resource state
before relying on availability. Preserve the journal and normal-resolution
evidence in approved private evidence storage. A capture does **not** prove SQL
backup restorability, off-host protection, current coverage or acceptable
post-upgrade data loss.

## Other platforms and qualification

Customers using VMware, other clouds, physical servers or real on-premises hosts
provide their own independently approved protection procedure: exact Arc/SQL
target and change binding, attributed approvals, protected scope and excluded
disks, capture/verification times and provenance/digests, consistency limitations,
backup restore-test evidence, recovery/failback steps, queue/app-work clearance
and data-loss acceptance. Run that procedure outside the app; do not add arbitrary
infrastructure callbacks or treat a VM snapshot as database restore acceptance.

Only mocked tests were run for this example. The historical completed end-to-end
rehearsal used the **Azure-hosted pilot**, not genuinely external on-premises
infrastructure. Live Azure operator-tool qualification or non-Azure-host
qualification requires a separately approved, protected test. No live Azure
mutation is authorized by implementation of this example.

```powershell
python -m unittest test_operator_tools -v
python -m operator_tools.azure_vm --help
```
