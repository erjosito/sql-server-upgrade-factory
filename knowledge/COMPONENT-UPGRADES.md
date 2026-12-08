# SQL Server components and integration dependencies

Knowledge ID: COMPONENT-UPGRADES
Reviewed: 2026-12-08
Scope: component discovery, target-specific review, recovery and acceptance alongside a Database Engine upgrade. Guidance is not proof of installed software, compatibility, a completed component upgrade or a successful test.

An engine upgrade is not an upgrade of the whole data platform. SSIS, SSRS, SSAS, external runtimes, providers and third-party extensions have their own versions, prerequisites, security identities and recovery requirements. A passing engine check cannot certify these dependencies.

## Evidence and gate rules

- Separate installed, configured, used, compatible, upgraded and tested. A service name or database name is a discovery signal, not all six.
- Record the host, SQL instance, databases, source component versions, approved engine target and independently selected component targets. An engine CU number does not identify an SSRS, SSAS, driver or third-party package version.
- Windows services, registry metadata, SQL catalog views and Agent subsystem metadata provide complementary, incomplete views. Components can run remotely, store packages outside SQL Server or be invoked by an external scheduler.
- Missing permissions, failed probes, truncation and omitted hosts/databases mean unknown coverage, not absence. Successful collection of one probe does not make every other probe complete.
- Native SQL Setup rules remain authoritative for native installer checks. A factory policy requiring a review is not an observed native Setup failure. Installed components must not be removed merely to clear a readiness indicator.
- A known unsupported target requires remediation or a supported alternative design. An operator note cannot make an unsupported version supported.
- A manual review is an operator attestation, not automatic compatibility verification. Bind it to the exact run, engine target and inventory fingerprint. A changed target or changed inventory invalidates its applicability.
- Post-upgrade test attestations must bind both the pre-upgrade and actual post-upgrade inventory fingerprints. Preserve append-only owner records; do not rewrite collected checks or historical stage outcomes when a later test is recorded.
- Component plan/recovery approval is different from post-upgrade component acceptance. Keep the two separate and preserve outstanding work at Sign off.
- A later scoped test record may satisfy only its matching outstanding component-test requirement. It cannot waive missing/partial observations, unsupported targets, failed engine/integrity checks or unrelated acceptance failures.
- Do not collect package/report source, job command text, connection strings, sensitive parameter values, stored credentials or encryption-key contents for an AI explanation. Retain protected evidence references and bounded metadata instead.
- The AI adviser may explain collected facts and missing evidence, but cannot approve a review, override a blocker, install software, grant rights or run a workload.

## What belongs in each factory stage

### Discover

Inventory relevant local SQL services and installed features, catalog databases, external integrations and Agent job subsystems. Reconcile this with application owners and remote component hosts. Include package/report/model locations and responsible owners without exposing their contents or secrets. Explicitly record anything the available probes do not cover.

### Assess

Evaluate the exact source-to-target combination and component support matrices. Review catalog/runtime relationships, edition/OS requirements, provider architecture, deprecated/removed features and vendor support. Classify observed incompatibility separately from required review or unknown scope. Do not equate no findings with a complete assessment.

### Plan

Record whether each component remains on its current supported version, changes version through its own runbook or moves to a separate host. Specify sequencing, service identities, ports, drivers, downtime, decision owners, stop conditions and component-specific tests. An in-place engine plan does not authorize an SSIS, SSRS or SSAS migration.

### Prepare

Preserve the component configuration and recovery material listed below, with off-host custody, access controls and an actual recovery rehearsal where required. Record references rather than keys/passwords. Verify that required compatible runtimes, installers and providers are available, without silently installing them or changing security settings.

### Upgrade

Require the applicable component reviews and recovery prerequisites before native engine execution. Follow separate approved component runbooks when a component change is necessary. A transport timeout is not permission to replay Setup or a component installer. Preserve uncertainty and the execution lease until the original outcome is established.

### Validate

Compare actual post-change observations with the approved plan and captured baseline. Run component-owner tests against the correct runtime, identity and dependencies. A preserved database, running service, successful sample query or unchanged job name does not prove a package, report, model or external integration works.

### Sign off

Retain technical engine acceptance, component-owner acceptance, application acceptance, performance acceptance and tested recovery as distinct outcomes. Record unresolved components and manual steps explicitly. No single readiness badge should hide missing acceptance.

## SSIS: Integration Services

An SSIS installation, SSISDB catalog, package deployment and runtime executable are related but different evidence. Packages can also reside in MSDB or the file system, or run on another server. The absence of a local SSIS Windows service or SSISDB is not proof that no SSIS workload depends on the engine.

Review:

- Installed SSIS runtime versions, the runtime actually used by each job, package/project target version and deployment model.
- SSISDB catalog schema and Integration Services binaries. Microsoft's catalog guidance describes `catalog.check_schema_version` for a DBA's catalog/runtime compatibility check; the factory must not claim this ran unless it has an actual recorded result.
- Agent SSIS steps, explicit `dtexec` paths and external schedulers. Microsoft documents that upgrade does not automatically rewrite direct `dtexec` executable paths in job steps.
- Connection managers, provider/driver versions and 32-bit/64-bit requirements, third-party tasks, script components, external endpoints, proxies/service identities and protected environment references.
- Package format and application behavior. Installing or upgrading an SSIS runtime does not mean every package has been converted or tested.

Prepare recovery for SSISDB and its database master key, protected passwords, package/project artifacts, environment configuration and relevant instance objects. Do not put secret environment values or master-key material in the controller journal or AI context. A database backup without usable key material is not a tested catalog recovery.

Validate catalog/runtime compatibility and representative package executions under the scheduled identity, including sensitive environment resolution, data movement outcomes, retries and external connections. A package test must account for its side effects; never run it automatically merely to populate a demo.

SSISDB in an availability group has additional upgrade requirements documented by Microsoft. AG/FCI upgrade is outside a standalone engine-only execution path and requires a separately reviewed topology-specific runbook.

## SSRS: Reporting Services

SSRS is a standalone installer from SQL Server 2017 onward. Upgrading the Database Engine does not establish that the report server binaries were upgraded or that the report server deployment is supported against the new database platform.

Review:

- Report server version/edition, deployment mode/topology and the actual report server host, including remote installations.
- ReportServer and ReportServerTempDB relationships, configuration, URLs, TLS certificates and service identities. Names alone do not prove a database is an active report server catalog.
- Data source providers and authentication, custom extensions/assemblies, scheduled subscriptions and generated Agent jobs.
- The applicable SSRS version and database-platform support requirements. A component target is not automatically the engine target version.

Preserve the report server databases, configuration/customizations and a usable backup of the SSRS symmetric encryption key, with the password held separately in an approved secret store. Microsoft explicitly warns that missing key/configuration backups cannot be recreated by support. Do not extract encrypted credentials or publish key material as evidence.

Validate representative report data retrieval, processing, rendering, exports, subscriptions, data-source authentication and access controls with the report owner. A responsive portal or online catalog database is not sufficient.

## Other components and packages

| Component | Required review and evidence |
|---|---|
| Analysis Services (SSAS) | Separate instance/version and server mode; model compatibility levels, providers, identities/roles, backup/restore, processing and representative DAX/MDX/report tests. An engine upgrade does not prove SSAS changed. Model compatibility uplift is a separate decision. |
| Data Quality Services (DQS) and Master Data Services (MDS) | Inventory installed binaries and relevant catalogs, clients/add-ins, web components and integrations. Microsoft documents their removal in SQL Server 2025, while continuing support in SQL Server 2022 and earlier. Do not apply a SQL 2025 removal rule to a SQL 2022 target or call a documented/custom block an executed native failure. |
| PolyBase and external data sources | Inventory external data-source types, relevant services, drivers, external tables and remote systems. SQL Server 2022 removed Hadoop connectivity; target-specific connector/format changes require review. Other connectors are not automatically certified by passing the Hadoop check. |
| Machine Learning Services and external languages | Review Launchpad/external-language configuration, the required target runtimes, Python/R/other package versions, permissions and external dependencies. Verify the exact target installation instructions. A database backup does not preserve every external runtime/library. Do not enable external scripts or install packages automatically to clear a check. |
| Full-Text Search | Review feature installation, populated catalogs, language resources, custom filters/word breakers and target upgrade/rebuild behavior. Test representative full-text queries and account for population time and availability. |
| Replication | Review publisher/distributor/subscriber versions, upgrade sequence, topology, agent jobs and credentials. Retained jobs or online databases do not prove synchronization or replication compatibility. Use a separate supported runbook. |
| CLR, extended integrations and providers | Review user-defined assemblies, trust/signing/permission requirements, linked-server and OLE DB/ODBC providers, runtime architecture and vendor support. Retained metadata is not proof of binary compatibility or connectivity. Do not load arbitrary DLLs, relax security or reveal credentials during inventory. |
| Third-party backup, monitoring and application agents | Obtain vendor support for the exact engine/OS/runtime combination and validate the integration under its service identity. SQL-specific metadata probes are not an exhaustive installed-software inventory. |

## Performance evidence for component workloads

Query Store measures retained SQL query execution statistics, not total package or report latency. A query can be invoked by multiple clients; Query Store alone does not establish a package/report-to-query ownership mapping.

Use SSISDB execution/operation history, when available, for actual package execution outcomes and elapsed times. Use SSRS `ExecutionLog3`, when enabled and retained, for report retrieval, processing and rendering timings. Application telemetry or an approved workload harness supplies end-to-end business latency. State the source, retention, workload and time window for every comparison.

These are potential data sources and acceptance objectives, not a claim that the factory currently imports every component's execution history. Missing history must remain missing.

## Sources

- [Microsoft: plan and test the Database Engine upgrade](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16)
- [Microsoft: upgrade Integration Services, including package and dtexec limitations](https://learn.microsoft.com/en-us/sql/integration-services/install-windows/upgrade-integration-services?view=sql-server-ver17)
- [Microsoft: SSIS catalog, backup/recovery, runtime/schema checks and AG considerations](https://learn.microsoft.com/en-us/sql/integration-services/catalog/ssis-catalog?view=sql-server-ver17)
- [Microsoft: upgrade and migrate Reporting Services](https://learn.microsoft.com/en-us/sql/reporting-services/install-windows/upgrade-and-migrate-reporting-services?view=sql-server-ver17)
- [Microsoft: SSRS ExecutionLog3](https://learn.microsoft.com/en-us/sql/reporting-services/report-server/report-server-executionlog-and-the-executionlog3-view?view=sql-server-ver17)
- [Microsoft: upgrade Analysis Services](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-analysis-services?view=sql-server-ver17)
- [Microsoft: discontinued features, including SQL Server 2025 DQS/MDS removal](https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver17)
- [Microsoft: SQL Server 2022 feature changes](https://learn.microsoft.com/en-us/sql/sql-server/what-s-new-in-sql-server-2022?view=sql-server-ver16)
- [Microsoft: SQL Server 2022 Machine Learning Services installation](https://learn.microsoft.com/en-us/sql/machine-learning/install/sql-machine-learning-services-windows-install-sql-2022?view=sql-server-ver16)
