# Upgrade tooling roles and eligibility

Knowledge ID: TOOLING
Reviewed: 2026-12-08
Scope: proposed Arc-backed SQL Server upgrade factory, not evidence that integrations have been implemented.

## Arc inventory and Run Command

Arc/Resource Graph inventory identifies registered resources and reported engine metadata. Preserve collection timestamps and validate critical facts with live instance queries. Do not count SSIS/SSAS/SSRS inventory entries as additional Database Engine instances.

Arc Run Command is a preview execution transport. It requires a connected, supported Arc agent and scoped Azure permissions. The Windows/SQL execution identity still needs its own permissions: subscription Owner is not SQL sysadmin. Require execution state, exit code and expected structured evidence. A resource's provisioning success alone is insufficient.

The direct-Azure-VM Arc lab is evaluation-only. Do not present it as a production Arc deployment model.

## SSMS Upgrade Assessment

The documented native UI requires SSMS 21+, the Hybrid and Migration workload and a SQL sysadmin login. It identifies upgrade/compatibility findings including breaking changes, behavioral changes and deprecations, and can save an assessment JSON report.

Treat the initial factory workflow as operator-assisted report import, not a proven unattended fleet API. The same SSMS component's backup/copy/restore migration workflow is distinct from SQL Server Setup's in-place engine upgrade.

## Arc SQL best practices assessment

BPA evaluates instance/database configuration and provides recommendations. It is not a complete target-version upgrade assessment.

The documented service requires eligible SA or PAYG licensing, Windows, supported SQL extension versions, Azure Monitor Agent, a Log Analytics workspace in the same subscription, TCP/IP and relevant SQL/Azure permissions. Assess eligibility before enabling it. Do not relabel a Developer/Free lab as paid merely to unlock features.

Assessment runs have resource impact; schedule them and observe the workload rather than assuming zero overhead.

## Arc SQL connection analysis

The native feature is named SQL Server Connections. It summarizes hourly snapshots of sys.dm_exec_sessions and retains 30 days of observations. Available fields include program/client interface, database, request end time and sampled session activity.

The documented prerequisites include Windows, SQL Server 2016 SP1+, SQL extension v1.1.2986.256+, required regional connectivity, SA or PAYG licensing, and an Azure role with the getTelemetry action.

Hourly snapshots can miss short-lived or infrequent connections. Client observations are useful application-discovery evidence, not proof of complete dependency coverage or business ownership.

## Query Store

Query Store captures query plans and runtime statistics. It requires explicit workload-appropriate configuration and a representative capture window. Do not claim a performance baseline from an empty store or a few synthetic transactions.

Separate engine upgrade from database compatibility-level uplift and compare representative workloads at the relevant compatibility levels.

## SQL Server Setup and expert boundaries

SQL Server Setup /ACTION=Upgrade performs the actual in-place engine change. Retain native rule results and logs and verify the resulting engine build independently.

The SQL Upgrade expert is a read-only adviser. It may explain tool output and missing eligibility, but cannot execute tools, grant permissions, approve the change or override gates.

## Sources

- [Microsoft: SQL Server enabled by Azure Arc](https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/overview?view=sql-server-ver17)
- [Microsoft: Arc Run Command, preview](https://learn.microsoft.com/en-us/azure/azure-arc/servers/run-command)
- [Microsoft: SSMS upgrade assessment](https://learn.microsoft.com/en-us/ssms/migrate/upgrade-sql-server)
- [Microsoft: Arc best practices assessment](https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/assess?view=sql-server-ver17)
- [Microsoft: Arc SQL Server connection summary](https://learn.microsoft.com/en-us/sql/sql-server/azure-arc/sql-connection-summary?view=sql-server-ver17)
- [Microsoft: Query Store usage scenarios](https://learn.microsoft.com/en-us/sql/relational-databases/performance/query-store-usage-scenarios?view=sql-server-ver16)
- [Microsoft: SQL Server Setup upgrade](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16)
