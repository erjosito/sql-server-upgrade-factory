# Setup logs, failure evidence and servicing facts

Knowledge ID: FACTS-SETUP-LOGS-SERVICING
Reviewed: 2026-12-08
Scope: SQL Server Setup on Windows (2016 and later folder numbering; 2022 uses folder 160). Troubleshooting entries are limited to what the cited pages state.

## L1. Log location and layout
- Fact: default root is `%programfiles%\Microsoft SQL Server\<nnn>\Setup Bootstrap\Log`, with timestamped folders `yyyyMMdd_HHmmss`. `<nnn>` is 130 for 2016, 140 for 2017, and so on (160 follows for 2022 by the same pattern). Unattended runs write `%temp%\sqlsetup*.log`. Folder contents are archived into a `Log*.cab`.
- Evidence: `Get-ChildItem "$env:ProgramFiles\Microsoft SQL Server\160\Setup Bootstrap\Log" | Sort LastWriteTime -Descending`
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/view-and-read-sql-server-setup-log-files?view=sql-server-ver16
- Reviewed: 2026-12-08

## L2. Which file answers which question
- Summary.txt: components detected, OS environment, command line values, MSI/MSP result, global and scenario rules, failed rules. Search for "error" or "failed".
- Detail.txt: ordered action log. Errors and exceptions are logged at the end, so read the tail first then search "error" or "exception".
- MSI logs (`<Feature>_<Architecture>_...log`): look for "value 3" and read context. The end holds a success or failure summary.
- ConfigurationFile.ini: inputs used. Passwords, PID and some parameters are not saved.
- SystemConfigurationCheck_Report.htm: each rule and its status.
- Datastore folder: XML snapshots of configuration objects per execution phase, useful for configuration errors.
- Patching creates subfolders per instance and for shared features.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/view-and-read-sql-server-setup-log-files?view=sql-server-ver16
- Reviewed: 2026-12-08

## L3. Setup phases
- Fact: Setup runs Global Rules verification, component update check, then the requested action. A failed rule appears in Summary.txt and the rules report. For an upgrade, Upgrade Rules run again after setup files are installed.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/view-and-read-sql-server-setup-log-files?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16
- Reviewed: 2026-12-08

## L4. Product Update during Setup
- Fact: Setup can integrate a cumulative update, service pack, or both during the main install, from Microsoft Update, WSUS, a local folder or a network share. This means the resulting build can differ from the media build.
- Evidence: `SELECT SERVERPROPERTY('ProductVersion'), SERVERPROPERTY('ProductUpdateLevel');` after upgrade.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/install-sql-server-servicing-updates?view=sql-server-ver16
- Reviewed: 2026-12-08

## L5. Servicing model
- Fact: since SQL Server 2017 service packs are not released, and servicing consists of cumulative updates and GDRs when needed. Security and critical updates reach SQL Server through Microsoft Update only when opted in, and an update delivered that way updates all SQL Server features in unattended mode. Otherwise obtain updates from the Microsoft Download Center.
- Implication: the 2012 to 2016 source floors expressed as service packs apply to those sources. A 2017 or 2019 source has no SP floor.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/install-sql-server-servicing-updates?view=sql-server-ver16
- Reviewed: 2026-12-08

## L6. Rollback facts
- Fact: Microsoft states in-place upgrade overwrites the previous version, so backups are the protection. It rates in-place fallback as slow. This review did not find a documented uninstall path that returns a failed or completed engine upgrade to the prior major version.
- Caveat: CU uninstall behavior was not verified in this review. Do not claim it.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/choose-a-database-engine-upgrade-method?view=sql-server-ver16
- Reviewed: 2026-12-08

## L7. Restart facts
- Fact: pending restart blocks the upgrade (F3 in FACTS-SUPPORTED-PATHS-2022). Setup also restarts the SQL Server instance during pre-upgrade checks, and application connections can cause the upgrade to fail.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/choose-a-database-engine-upgrade-method?view=sql-server-ver16
- Reviewed: 2026-12-08

## Gaps
No Microsoft Learn page was verified for specific Setup error code catalogs, so none are listed.
