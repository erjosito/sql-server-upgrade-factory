# Compatibility level and in-place upgrade configuration facts for 2022

Knowledge ID: FACTS-UPGRADE-COMPATIBILITY-2022
Reviewed: 2026-12-08
Scope: in-place upgrade to SQL Server 2022 (16.x) on Windows, plus database compatibility behavior.

## C1. Compatibility levels supported by 2022
- Fact: 2022 default level is 160 and it supports 160, 150, 140, 130, 120, 110 and 100. Level 90 is not supported, and a database at 90 is set to 100 on attach, restore or upgrade.
- Evidence: `SELECT name, compatibility_level FROM sys.databases;`
- Source: https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-compatibility-level?view=sql-server-ver16
- Reviewed: 2026-12-08

## C2. In-place upgrade keeps user database levels
- Fact: user databases at 100 or higher keep their level after an in-place upgrade. tempdb, model, msdb and the Resource database move to the engine default, while master keeps its previous level (documented in the 2017 behavior text on the same page). Changing a database level is a separate step and many ALTER DATABASE operations, including level changes, invalidate the plan cache.
- Implication: compatibility level changes carry performance risk. Microsoft points to Query Store and Query Tuning Assistant for a controlled change. Staying on a lower level is documented as valid when new features are not needed.
- Source: https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-compatibility-level?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-database-engine?view=sql-server-ver16
- Reviewed: 2026-12-08

## C3. Post-upgrade tasks documented by Microsoft
- Fact: take a full backup of each database, review compatibility level for new features, repopulate full-text catalogs, migrate Integration Services packages, restore SSRS encryption keys (new installation upgrade), and upgrade MDS and DQS schemas where those are in use.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/complete-the-database-engine-upgrade?view=sql-server-ver16
- Reviewed: 2026-12-08

## C4. Pre-upgrade conditions that can make Setup fail or stall
- Fact: Setup documentation lists these: system databases master, model, msdb and tempdb should autogrow with enough disk; disable startup stored procedures; quit applications connected to the instance; upgrade SQL Agent MSX/TSX target servers before master servers; stop and quiesce replication; run DBCC consistency checks and keep verified backups.
- Evidence: `SELECT DB_NAME(database_id) AS database_name, name, size, growth, is_percent_growth FROM sys.master_files WHERE database_id <= 4;` shows system file growth configuration; verify free disk space separately. Startup procedures: `SELECT name FROM master.sys.procedures WHERE OBJECTPROPERTY(object_id,'ExecIsStartup') = 1;`
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16
- Reviewed: 2026-12-08

## C5. Client provider and encryption considerations
- Fact: an engine upgrade does not automatically require changing every client provider. Newer features such as Always Encrypted and applicable TLS security requirements can require updated providers. Validate the actual application driver, connection string and required features separately. This gives no statement about changed default encryption behavior, which was not verified.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16
- Reviewed: 2026-12-08

## C6. Memory-optimized tables from a 2014 source
- Fact: moving from 2014 to 2016 or later converts the on-disk format with the database offline. Duration depends on table size and I/O, and insufficient disk makes recovery fail. Free space equal to the current MEMORY_OPTIMIZED_DATA container size is needed beyond existing data.
- Detection: `SELECT CAST(SUM(size) AS FLOAT) * 8 / 1024 / 1024 AS size_gb FROM sys.database_files WHERE data_space_id IN (SELECT data_space_id FROM sys.filegroups WHERE type = N'FX');`
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16
- Reviewed: 2026-12-08

## C7. Assessment and checking tools named by Microsoft
- Fact: the Learn planning page names the SSMS migration component for finding blocking or breaking issues and the System Configuration Checker for Setup blockers, and says to read release notes and the discontinued features article first.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16
- Reviewed: 2026-12-08
