# Supported source versions and edition paths for SQL Server 2022 on Windows

Knowledge ID: FACTS-SUPPORTED-PATHS-2022
Reviewed: 2026-12-08
Scope: in-place upgrade to SQL Server 2022 (16.x) on Windows. Facts describe Microsoft's documented support matrix. They do not claim that any factory tooling covers every row.

## F1. Minimum source servicing level
- Applicability: in-place upgrade to SQL Server 2022 (16.x).
- Fact: documented direct sources are SQL Server 2012 SP4 or later, 2014 SP3 or later, 2016 SP3 or later, 2017 and 2019 (no service pack floor stated for 2017 and 2019).
- Evidence: `SELECT SERVERPROPERTY('ProductVersion'), SERVERPROPERTY('ProductLevel'), SERVERPROPERTY('Edition'), SERVERPROPERTY('EngineEdition');`
- Implication: a source below the stated servicing floor needs patching first or a different method. SQL Server 2008 and 2008 R2 need side-by-side upgrade or migration because no mainstream OS overlaps.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08

## F2. Edition mapping from Standard and Enterprise sources
- Applicability: source 2012 SP4 to 2019, to 2022 target.
- Fact: Enterprise source maps to 2022 Enterprise only. Standard source maps to 2022 Standard or Enterprise. Web source maps to Web, Standard or Enterprise. Developer source maps to Developer, Standard, Web or Enterprise (2012 to 2019 rows as published). Express source maps to Express, Web, Standard, Enterprise, and Developer for 2014 and later rows.
- Implication: an Enterprise source cannot land on 2022 Standard with Setup. Moving to a lower edition is a migration decision, not an in-place one.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## F3. Setup blockers listed in the upgrade path article
- Applicability: any in-place upgrade to 2022.
- Fact: upgrade is blocked by a pending restart and by a stopped Windows Installer service. The SQL Server Agent service account is expected to be a member of sysadmin with Windows Authentication enabled for Agent. A separate Learn caution says to restart Windows first if a restart is pending when targeting 2022 or later on Windows Server 2022 or later.
- Evidence: Setup Upgrade Rules page, `SystemConfigurationCheck_Report.htm`, and `Get-Service msiserver`.
- Implication: pending restart is a documented hard block for this path, so record it as pre-upgrade state.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08

## F4. Unsupported scenarios
- Applicability: in-place upgrade to 2022.
- Fact: Database Engine components in one instance must share the same 2022 version (no cross-version instance). 2022 is 64-bit only, and a 32-bit instance cannot be upgraded by Setup (back up and restore or attach to a new 64-bit instance, if databases are not replication published). Features cannot be added during the upgrade, only afterwards with 2022 Setup. The feature set to upgrade cannot be changed in the wizard.
- Evidence: `SELECT SERVERPROPERTY('Edition');` (contains "(64-bit)" on 64-bit builds) and installed feature list in Setup Summary.txt.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16
- Reviewed: 2026-12-08

## F5. Edition changes inside 2022, including clusters
- Applicability: edition change after reaching 2022.
- Fact: Standard to Enterprise, Web to Standard or Enterprise, Express to higher editions, and Server+CAL to Core Enterprise (and back) are documented. Failover clustered instances have exclusions: 2022 Enterprise to Developer, Standard or Evaluation, Developer to Standard or Evaluation, and Standard to Evaluation or Evaluation to Standard. Evaluation to a paid edition is not supported for clustered installs.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## F6. Choosing in-place versus other methods
- Applicability: planning.
- Fact: in-place replaces the old engine bits, needs downtime, and has the slowest fallback. Microsoft states that new installation or rolling upgrade is often more appropriate for production. Setup stops and restarts the instance during pre-upgrade checks. The previous version no longer exists on the machine after in-place upgrade.
- Implication: rollback for in-place means restoring from backups or rebuilding, not an uninstall of 2022.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/choose-a-database-engine-upgrade-method?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server-using-the-installation-wizard-setup?view=sql-server-ver16
- Reviewed: 2026-12-08

## F7. SQL Server 2025 path difference (informational only)
- Applicability: a different target, not the fixed 2022 demo.
- Fact: Learn lists 2025 upgrade sources as 2014 SP3 or later, 2016 SP3 or later, 2017, 2019 and 2022, so 2012 is not a listed direct source. The page states the same pending restart and Windows Installer blocks. DQS, MDS and Reporting Services upgrades are noted as unsupported on 2025.
- Caveat: the 2025 edition mapping table was not reviewed in full, so make no edition claims for 2025 from this document.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2025?view=sql-server-ver17 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/upgrade-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08
