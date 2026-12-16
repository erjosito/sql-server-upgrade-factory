# dbatools discovery through Azure Machine Configuration

This operator/build guide is served separately from the registered SQL expert
corpus, so deploying inventory support does not change an existing agent's
reviewed knowledge or require an unrelated Foundry version update.

## Delivery and qualification boundary

This is a **custom Audit**, not a built-in Machine Inventory feature. The real
Microsoft toolchain can now compile the MOF, build the Audit ZIP and generate
an Arc-only policy offline. `Test-AuditBuild.ps1` exercises those actual tools,
including integrity/mode checks and fail-closed boundaries. Generated artifacts
are not committed. The retained maintainer demo below also completes a real
Arc assignment/report round-trip. This is not a qualified/deployable package
release for customer servers; production signing and customer-specific
qualification remain separate gates.

The Windows CI workflow builds and signs with a disposable lab-only certificate
and runs the real Microsoft package validator under LocalSystem on a
GitHub-hosted disposable Windows runner. Its artifacts retain actual results,
not proof that any Azure machine was assigned or assessed. Never trust its
short-lived test certificate on customer servers or reuse it for release signing.

The [isolated qualification run](https://github.com/erjosito/sql-server-upgrade-factory/actions/runs/49813920627)
passed all six real-agent scenarios on 2026-12-16. The bundled engine reported
PowerShell 7.4.13; this is observed runtime evidence, not an assumption from
older documentation. The catalog signature and disposable trust chain verified.
The same real Reasons also passed through the controller reader using explicitly
synthetic ARM envelopes; that test alone is not an Azure reporting test.
The separately approved live Azure qualification is recorded below.
The workflow retains its signed lab package and raw scenario results for seven
days. Download important evidence before artifact expiration.

Machine Configuration supplies Azure-held periodic guest observations, avoiding
fleet Run Command fanout on inventory refresh. Discovery only reads existing
assignments/reports; it does not enable features, install software, write tags,
assign policy, grant permissions, run SQL or introduce a second fleet inventory.
The native executor remains independent of dbatools.

## Optional explicit installation and Assess use

Machine Configuration's metadata audit is separate from executing dbatools.
The app also supports an explicitly approved installation and a separately
approved optional read-only Assess check on an inventory-selected Windows x64
default-instance SQL host. Neither discovery nor installation runs SQL.
Ordinary native assessment, Setup, restart and validation remain independent
of dbatools; this optional check cannot pass an upgrade gate.

The fixed installation pins dbatools **2.5.5** and dbatools.library
**2025.8.5** alongside existing versions under
`C:\Program Files\WindowsPowerShell\Modules`. It does not update the PowerShell
repository, trust policy, execution policy, SQL permissions, firewall or Azure
Compute guest agent. Signed entry points and exact package digests are checked
before installation; differing existing same-version directories fail closed
rather than being overwritten. A separate Windows PowerShell process proves
the exact pinned imports without connecting to SQL.

The installer fetches the two fixed releases from the official Microsoft
PowerShell package feed. Its embedded SHA256 digests were independently checked
against the Gallery SHA512 metadata; both entry-point signatures verified with
the dbatools publisher during preparation. The library package is approximately
242 MB compressed and 765 MB expanded. Allow at least 4 GiB free system-disk
space and outbound HTTPS to the fixed feed and certificate-validation services.
An offline import/installation path is not implemented. Both packages declare
MIT licensing; Azure Arc transport, storage and optional Machine Configuration
billing remain subject to their own terms.

The optional consumer uses the exact pinned modules under Windows PowerShell
5.1 Desktop/x64 as LocalSystem and a fixed `Invoke-DbaQuery -EnableException`
identity query against the local default Engine using integrated authentication.
The selected target is checked against Arc HIMDS and live Engine identity.
Existing LocalSystem SQL access is required; the app never grants it. Missing
modules, invalid signatures, unsupported runtime or denied SQL access are
visible failures, not permission to change configuration or fall back silently.
The confirmation explicitly identifies the local named-pipe connection's
connection-only encryption/certificate-trust settings; no global TLS or
certificate-trust policy is changed.
The command, actual module versions, target/context and query results are
retained as private run evidence.

Both actions use the selected run's job claim, exact-machine lease, durable
dispatch journal and fingerprinted private evidence transport. An unsettled
job/lease is not cleared to make installation succeed; uncertain dispatch is
never replayed automatically. Installation does not assign the separately
billed Machine Configuration audit to additional hosts. Runtime evidence and
Azure-held periodic inventory therefore remain distinct, timestamped
observations; a host without an audit assignment can have successful runtime
evidence while Discover correctly still says not-assigned.

The [dbatools installation guidance](https://dbatools.io/install/) generally
recommends a management workstation/server. Installation on these Arc-managed
SQL lab hosts is an explicit choice for this local-execution demo, not a
requirement or general recommendation to install on every SQL server.

Runtime integration has offline regression coverage, but its first live
installation attempt stopped at a rejected Azure preflight read. Successful
live installation/import and SQL use remain unqualified pending scoped Arc
execution permission and retained-control review. The genuine Machine
Configuration metadata-audit results below do not establish runtime execution.

## Source contract and assessed scope

`scripts\machine-configuration\SqlUpgradeAudit` exports class-based DSC resource
`DbatoolsPresence` version 1.0.0. Configuration/assignment/package name is
`SqlUpgradeDbatoolsAudit`. `Set()` throws; package mode must be **Audit**.

The audit parses data-only `dbatools.psd1` and `dbatools.library.psd1` manifests
using `Import-PowerShellDataFile`, without importing dbatools, loading its
assemblies or evaluating manifest expressions. It checks only these two roots:

| Report label | Windows path |
| --- | --- |
| ProgramFiles-WindowsPowerShell | `%ProgramFiles%\WindowsPowerShell\Modules` |
| ProgramFiles-PowerShell | `%ProgramFiles%\PowerShell\Modules` |

It reads root manifests and at most 32 immediate version directories per
module/root, with a 1 MiB limit per manifest and 32 distinct returned versions.
Reparse roots/modules/version directories/manifests, denied reads, malformed
metadata and exceeded bounds produce incomplete evidence, never absence.
There is no recursive host scan, user-profile enumeration, network module
lookup, Windows PowerShell subprocess or dbatools installation.

Presence means dbatools version metadata and dbatools.library metadata were
found in this scope. Library presence does **not** establish a required/minimum
dependency match, binary completeness, importability or functionality.
`ApprovedVersions` is an optional reviewed comma-separated exact-version list,
fixed at build time. Any intersection qualifies only the version metadata;
other installed versions are still reported. Empty means no approved-version
requirement, not all versions approved for execution.

The custom DSC `Reasons` message has code
`DbatoolsPresence:DbatoolsPresence:ObservationV1`. Its JSON phrase carries
`schemaVersion: "1"`, `packageVersion: "1.0.0"` (audit source contract version),
`complete`, `versions`, `approvedVersions`, `dependencyVersions`, the two `roots`
labels, `runtimeVersion`, `architecture` and `account` (`LocalSystem` or `other`,
never an account name). These are **custom fields in a reason string**, not
invented ARM properties. Machine Configuration uses a package-isolated module
path; the source deliberately does not use that path as host inventory.

## Azure reporting and Discover semantics

The reader reuses the existing cached, budgeted Arc assignment-list GET:

```text
{fullArcMachineId}/providers/Microsoft.GuestConfiguration/guestConfigurationAssignments?api-version=2024-04-05
```

It selects the direct or supported policy-generated assignment and validates its full machine-scoped
resource ID and `properties.guestConfiguration.assignmentType == "Audit"`.
For custom content Azure's `guestConfiguration.version` is not an authoritative
package version; this reader uses the versioned reason contract instead.
Null assignmentType is pending (Microsoft documents a temporary null during
custom policy onboarding). Declared content hash is displayed when returned,
not cryptographically verified by this reader.

Detailed observations come from a separate supported **HCRP report GET** at
`properties.latestReportId` with API version `2024-04-05`. It must be beneath
that exact assignment. The report's `id`, `properties.vm.id` and
`properties.assignment` names must match. The reader uses
`properties.details.resources[].reasons[].code/phrase` and `properties.endTime`.
It does not assume the assignment's inline `latestAssignmentReport` has the
same wrapper as the report GET. Generic Compliant/NonCompliant is not a module
version or proof of absence. A completed report's compliance and detailed custom
observation must agree.
Both UUID-only report names and Arc's observed
`UUID_lowercase-assignment-name` report names are supported. The optional
suffix must match the complete selected assignment name, including `$pid`;
unrelated suffixes, query strings and extra path segments are rejected before GET.

| Discover state | Meaning |
| --- | --- |
| not-assigned | Named guest assignment not observed; enablement, applicability and policy exemption unknown |
| pending | Assignment created/not provisioned, temporary missing mode, or no latest report with Pending |
| present | Complete in-scope metadata; version requirement, if any, met; library metadata observed |
| not-found-in-scope | Complete custom report explicitly returned no dbatools versions in the two roots |
| version-not-qualified | Existing versions reported, none in the reviewed exact-version list |
| dependencies-not-qualified | dbatools found but library metadata not observed; no import attempted |
| failed-assessment | Failed/canceled provisioning or incomplete custom audit |
| agent-unavailable | Arc reports Disconnected/Error; no current capability inferred |
| stale | Report older than 24 hours; last reported outcome and versions retained as historical observations |
| unknown | Missing, denied, malformed, inconsistent, unsupported or otherwise unavailable evidence |

The 24-hour freshness threshold is an app display rule, not an Azure SLA.
Future timestamps over five minutes and missing/invalid/timezone-free end times
are unknown. Inventory refresh time never makes an old assessment fresh.
Arc connection health is separately reported; missing connection metadata is
unknown. Guest-policy exemption and policy-assignment health are not queried
by this slice: an exempt/missing assignment never means module absent.

Results join by **full Arc machine ID**, not hostname. All Engine rows on that
host receive the same host observation without additional report reads. The UI
shows a concise deduplicated host-state summary and expandable genuine versions,
freshness, exact IDs, source limitations and Azure guest assignment/report links.
It renders metadata as text and permits only Azure portal provenance links.

Existing bounds remain: 20 hosts, 30 Engines, 80 logical cached resource reads,
45-second collection budget, four list pages, 32 list rows and 1 MiB per
response. One additional latest-report GET is used only for an observed custom
assignment. Azure supports up to 50 assignments/host; this app's smaller list
bound intentionally leaves over-limit hosts unknown. HTTP 429 is surfaced
explicitly, without retry storms. Resource caps, denied reads and partial
coverage leave hosts visible with errors; scope must be narrowed for larger
estates. Discovery scope is the existing configured Resource Graph scope,
including its subscription/resource-group or management-group selection,
followed by exact visible-host ARM reads, not a new global subscription scan.

Azure assessment/upload/policy propagation is asynchronous; no immediate-report
guarantee is made. This slice reads only the latest referenced report, not a
report-history crawl, and promises no Azure report-retention period. A missing
or expired latest report is unknown. Explicitly executing Discover persists
the observation/provenance through the existing stage-details record. A later
live `/api/discovery` refresh does not rewrite previous run evidence. The
per-collection cache is disposable and no authoritative inventory database is
added.

## Package and policy preparation (not executed automatically)

Use an isolated, approved Windows x64 authoring/test machine. Follow Microsoft's
authoring prerequisites: PowerShell 7, PSDesiredStateConfiguration **2.0.7** for
Windows and GuestConfiguration **4.12.0**. Restore modules into a task-specific
directory and prepend it to the process's `PSModulePath`; no global module or
repository changes are required.
Do not install these onto the pilot or a shared controller as part of discovery.

Run local source tests without these authoring modules:

```powershell
pwsh -NoProfile -File .\scripts\machine-configuration\Test-AuditSource.ps1
```

After separately preparing the supported authoring toolchain, build into a new,
explicit output directory (do not use the repository root):

```powershell
.\scripts\machine-configuration\Build-Audit.ps1 -OutputPath C:\AuditBuild\SqlUpgradeDbatoolsAudit
# Optional reviewed exact versions:
.\scripts\machine-configuration\Build-Audit.ps1 -OutputPath C:\AuditBuild\ReviewedAudit -ApprovedVersions '2.5.0'
# Exercise real compilation, ZIP validation, policy generation and rejection guards:
.\scripts\machine-configuration\Test-AuditBuild.ps1 -OutputPath C:\AuditBuild\BuildTests
```

The script does not restore dependencies, contact Azure or test/install the
guest agent. It refuses to overwrite an existing output directory, compiles the DSC configuration, renames `localhost.mof` to
`SqlUpgradeDbatoolsAudit.mof`, and calls the actual
`New-GuestConfigurationPackage -Type Audit` tool. Authoring-host identities and
absolute source paths are removed from the generated MOF before packaging.
The exported-helper wildcard in the module manifest is intentional: explicit-only
exports suppress DSC class discovery during PowerShell's module analysis.
`build-manifest.json` records actual tool versions and the package SHA256.
Inspect its generated
metaconfig, MOF, modules, mode and name; do not hand-construct a ZIP or assume
this source's version proves the tool's generated artifact version.
The official package limit is 100 MiB uncompressed.

`Test-AuditPackage.ps1` defaults to **structural validation only** and checks
the expected SHA256, safe ZIP layout, size, compiled resource, exact mode/version
and absence of authoring-host metadata. It installs no agent in that mode.

Microsoft's `Get-GuestConfigurationPackageComplianceStatus -Path <built.zip>`
installs a local Machine Configuration agent on first use and requires
elevation. Run it **only on the separately approved disposable test host**,
not this shared environment. To exercise it, run the following **as LocalSystem
on the approved isolated host**, using the real hash and expected computer name:

```powershell
.\scripts\machine-configuration\Test-AuditPackage.ps1 `
    -PackagePath C:\AuditBuild\Release\SqlUpgradeDbatoolsAudit_signed.zip `
    -ExpectedSha256 ACTUAL-64-HEX-SHA256 -OutputPath C:\AuditBuild\Results `
    -ExpectedComputerName APPROVED-HOST -ModulePath C:\AuditBuild\Modules -IsolatedSystemTest
```

The script refuses existing dbatools/library paths in either assessed root,
checks host identity and LocalSystem before installing the validator, and creates
only ownership-marked synthetic metadata fixtures. It removes its own fixtures
in `finally` and retains each real validator response. It tests absent, missing
library, multiple/approved versions, unqualified versions, invalid manifest and
directory-limit cases through the bundled engine. These fixtures are **not**
dbatools installations or evidence of actual runtime importability. Source tests
separately exercise the invoking account and prohibited `Set()`. Never invoke
`Start-GuestConfigurationPackageRemediation` for this Audit.

To recheck downloaded real-agent responses against the app's interpreter:

```powershell
python .\scripts\machine-configuration\test_report_reader.py C:\AuditBuild\Results
```

This test preserves genuine local-agent Reasons while using synthetic ARM
envelopes; it is deliberately not labelled as a live Azure report round-trip.

Before release, review/sign using Microsoft's custom-package signing procedure
and the approved certificate/process; record final artifact hash, signature
verification and exact tool/module versions. Pass an explicitly selected
`X509Certificate2` to `Build-Audit.ps1 -SigningCertificate $certificate` to use
the real `Protect-GuestConfigurationPackage` command. The script creates no
certificate, modifies no trust store, and never treats the existence of a
signature as proof that its chain is trusted.
Use PowerShell 7 for signing as well as building. Windows PowerShell 5.1's
legacy .NET ZIP writer can emit backslash entry names; structural validation
deliberately rejects those instead of weakening path-safety checks.
Host the final immutable package at an approved HTTPS location with reviewed
access (prefer approved system-assigned identity where supported); do not embed
secrets/SAS strings in source or app evidence.

Generate the policy definition with the real supported
`New-GuestConfigurationPolicy` command after package validation, using a stable
reviewed `PolicyId` GUID, actual `ContentUri`, `Platform Windows`, `Mode Audit`,
`PolicyVersion '1.0.0'`, display/description and a local output `Path`.
It emits the Guest Configuration metadata and AuditIfNotExists definition.
Review generated applicability: explicitly restrict to approved
`Microsoft.HybridCompute/machines`, Windows x64 hosts and the named
subscription/RG/machine scope. Do not accidentally include Azure Compute VMs.
`New-AuditPolicy.ps1` wraps the real generator with local-package hash validation,
HTTPS/content-addressed URI checks, system-assigned identity and Arc-Windows-only
applicability. It neither contacts Azure nor publishes/assigns anything:

```powershell
.\scripts\machine-configuration\New-AuditPolicy.ps1 -PackagePath $package `
    -ExpectedSha256 $hash -ContentUri "https://HOST/CONTAINER/$hash/SqlUpgradeDbatoolsAudit.zip" `
    -PolicyId $reviewedPolicyId -OutputPath C:\AuditBuild\Policy
```

The wrapper preserves the generator's full applicability condition, including
the default-false `IncludeArcMachines` billing opt-in. An approved Arc assignment
must explicitly set that parameter to the string `"true"`; narrowing to Arc
must not silently remove this consent gate.

SAS/query credentials are rejected. Give the exact Arc identity Blob Data Reader
only on the approved package container; do not weaken existing private storage.
Verify Windows **x64** from the actual machine response before assignment;
non-x64 execution is rejected by the resource, not claimed as supported.
Keep the generator's `$pid` suffix: inventory supports both the direct exact-name
assignment and `SqlUpgradeDbatoolsAudit$pid` plus Azure's 13-character
`uniqueString`. It validates the complete assignment ID, matching report name
and package configuration; ambiguous multiple assignments remain unknown.
Offline generation is not Azure Policy validation or a live reporting test.

## Explicit approval required for live qualification

Before any live step, obtain approval identifying exact Arc resource IDs,
subscription/RG, policy definition/assignment IDs and exemptions, immutable
package hash/signing identity, hosting/network access, any storage/role changes,
licensing/cost ceiling, test period, rollback and cleanup ownership.

For this pilot use the **Arc Connected Machine agent's Machine Configuration
path**, not Azure Compute guest-agent enablement or VM extensions. Preserve
the intentionally disabled Compute guest agent. Verify supported OS/agent,
Machine Configuration service health, package download and Azure reporting
connectivity. Inspect policy scope, exclusions/exemptions and assignment state;
an Arc registration alone does not prove assessment health.

Read-only controller access needs the relevant HybridCompute machine reads and
`Microsoft.GuestConfiguration/guestConfigurationAssignments/read` plus
`Microsoft.GuestConfiguration/guestConfigurationAssignments/reports/read` at
the selected scope; confirm current RBAC provider operations before granting
anything. Resource Graph discovery retains its existing scoped permissions.
Policy definition/assignment publication, package hosting and any identity/role
grants belong to a separately authorized operator, not the inventory reader.
Do not automatically grant Contributor or Owner.

Arc core inventory is free; Machine Configuration is an add-on with applicable
per-server charges unless an entitlement covers it. The official Arc pricing
page currently lists Azure Policy Guest Configuration and CTI at **USD 6/server/month**
(USD 0.009/server/hour), with inclusion under Defender for Servers Plan 2 and
eligible Windows Server licensing benefits. These are published estimates,
not a quote or proof of entitlement; verify agreement, region/currency, actual
benefits and hosting/storage charges before assignment. Inventory never enables
Defender or another paid service to obtain that benefit.

Freshness, disconnected/pending/error/exempt-like missing evidence, report
identity boundaries, two Engine rows sharing one host, and immutable Discover
history have focused offline regression coverage. The live demo below establishes
real Azure assignment, private package download and fresh complete absence on
one non-SQL host. It does not claim that every transition or two SQL instances
were exercised live, nor that customer production deployment is qualified.

## Retained maintainer demo

On 2026-12-16 the approved non-SQL `arc-demo-win` machine produced a genuine
custom Azure report at **14:38:20 UTC**. The report explicitly recorded complete
collection, empty dbatools/library versions, Windows x64, **LocalSystem** and
**PowerShell 7.6.9**. The canonical reader interpreted that unchanged report as
`not-found-in-scope`, not an invented version or a generic compliance inference.
The isolated CI engine's 7.4.13 version is separate evidence, not this live runtime.
No dbatools installation, synthetic module fixture or SQL operation was performed.

The deployed controller returned these genuine report facts through its existing
identity, and authenticated desktop/mobile browser checks confirmed the result,
Azure report link and served guide using GET-only traffic. Existing saved SQL
run records, controller configuration, reviewed expert registration/corpus and
app-setting fingerprints remained unchanged. The intentionally disabled Compute
guest-agent service was verified **Stopped / Disabled** after qualification.

The user approved retaining the following demo setup:

| Component | Retained scope |
| --- | --- |
| Arc target | `rg-arc-demo-services/arc-demo-win` only; no SQL rehearsal host assignment |
| Policy | Definition `cdf1cd0c-6eab-4b74-983b-7cae6a680821`; assignment `sqlmc21-69243aac` at that exact Arc machine, explicit `IncludeArcMachines=true` |
| Package | SHA256 `5be397c32bee737af6c63c21f4c65e7c77936aebc07462b4ce83b047143458de`; `Audit`, version 1.0.0, immutable hash-addressed blob |
| Hosting | `rg-sql-mc21-69243aac/stsqlmca2169243a`, private `audit` container; public endpoint, anonymous blobs and shared keys disabled |
| Private delivery | `pe-sqlmc21-blob` on the existing demo subnet, with only its account-specific record in the already-linked blob private DNS zone |
| Package permission | Arc machine identity has exact-container **Storage Blob Data Reader**; temporary operator/guest upload grants were removed |
| Signing | Demo-only non-exportable private key on the protected demo host; its public certificate trusted only there, expiring 2028-12-16 |
| Protection | Verified cold OS snapshot `sqlmc21-win-cold-20261216` in the task resource group; original disk identity/security retained |

The demo certificate is not a customer signing authority. Its catalog signature,
trust chain and payload integrity were verified on the demo host. No global
certificate-enforcement tag was changed, and signature verification is not
claimed as an independently enforced estate-wide policy. A legacy signing ZIP's
separators were normalized before publication; every signed catalog and payload
byte stayed identical, and structural/catalog checks passed locally and on the
guest. The published policy references only the final hash above.

For a future presentation:

1. Start the existing Compute VM `rg-arc-demo-onprem/arc-demo-win` using Azure
   Portal's **Start** action or separately scoped Azure CLI, not inventory.
   Do not weaken the optional infrastructure helper's ownership/security guards
   to adopt this pre-existing VM. Wait for the **Arc**
   connection and a fresh Machine Configuration report. Compute provisioning
   can lag while its intentionally disabled guest agent is unavailable; do not
   enable that agent to make the status look healthy.
2. Use **Refresh Arc inventory**, expand the custom dbatools audit and show its
   assessment time, bounded scope and Azure assignment/report links. This is
   periodic Azure-held evidence, not a Run Command launched by Refresh.
   A disconnected host shows `agent-unavailable`; an old report is not current
   capability evidence. Starting the VM does not itself make an old report fresh.
3. Deallocate the VM after the demo to stop idle compute charges. Keep the
   policy, private delivery, certificate and snapshot for the next demo.
   The original SQL rehearsal machine and intentionally disabled Compute
   guest-agent service remain untouched.

Retained Machine Configuration, Private Link, storage and snapshot resources
can continue to incur charges while the VM is deallocated. Licensing entitlement
was not established; no Defender plan was enabled to obtain a benefit.
Renew the demo certificate before expiry, publish a newly validated immutable
package and review the exact one-machine assignment before changing its hash.

Any future dbatools-dependent action must recheck exact module/dependency
requirements in its **actual** execution account, architecture and runtime,
retain private evidence and require separate operation approval. Audit
compliance grants no SQL access and bypasses no concurrency/lease/safety gate.
Installation and scoped on-demand fallback remain separate issue #20 work.

## Verified official references

- [Authoring environment](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/how-to/develop-custom-package/1-set-up-authoring-environment)
- [Create package](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/how-to/develop-custom-package/2-create-package)
- [Test package and local-agent installation](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/how-to/develop-custom-package/3-test-package)
- [DSC Reasons and isolated runtime](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/whats-new/psdsc-in-machine-configuration)
- [Custom policy generation](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/how-to/create-policy-definition)
- [Assignment lifecycle and custom version semantics](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/concepts/assignments)
- [HCRP assignment GET schema](https://learn.microsoft.com/en-us/rest/api/guestconfiguration/guest-configuration-hcrp-assignments/get?view=rest-guestconfiguration-2024-04-05)
- [HCRP report GET schema](https://learn.microsoft.com/en-us/rest/api/guestconfiguration/guest-configuration-hcrp-assignment-reports/get?view=rest-guestconfiguration-2024-04-05)
- [Service limits and supported OS](https://learn.microsoft.com/en-us/azure/governance/machine-configuration/overview/01-overview-concepts)
- [Arc pricing and entitlements](https://azure.microsoft.com/en-us/pricing/details/azure-arc/core-control-plane/)
