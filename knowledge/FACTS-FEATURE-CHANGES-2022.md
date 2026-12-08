# Discontinued and changed features relevant to a 2022 target

Knowledge ID: FACTS-FEATURE-CHANGES-2022
Reviewed: 2026-12-08
Scope: SQL Server 2022 (16.x) as target. Items come from Microsoft's discontinued features article. A feature appearing here is a candidate finding, not proof the source instance uses it.

## X1. PolyBase and Hadoop external data sources
- Applicability: sources that have PolyBase installed or external objects.
- Fact: Hadoop (HDFS) external data sources are not supported in 2022 and later. Objects created with `TYPE = HADOOP`, and any external tables using them, must be recreated manually. Azure Storage connectors change prefix: `wasb[s]` becomes `abs` for Blob Storage and `abfs[s]` becomes `adls` for ADLS Gen2. PolyBase scale-out groups are removed in 2022, while scale-up data virtualization remains supported.
- Detection: `SELECT name, type_desc, location FROM sys.external_data_sources;` and `SELECT SERVERPROPERTY('IsPolyBaseInstalled');`
- Implication: a hit on type HADOOP is a functional breaking change requiring redesign and testing, not a Setup toggle.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08

## X2. PolyBase operational constraints
- Applicability: instances with PolyBase.
- Fact: PolyBase databases DWConfiguration, DWDiagnostics and DWQueue must be read-write for PolyBase to work and for Cumulative Update installs to succeed, and they are not supported in an availability group. Scale-out groups are not supported with Always On. Server names above 15 characters stop the Data Movement service.
- Detection: `SELECT name, state_desc, is_read_only FROM sys.databases WHERE name IN ('DWConfiguration','DWDiagnostics','DWQueue');`
- Source: https://learn.microsoft.com/en-us/sql/relational-databases/polybase/polybase-versioned-feature-summary?view=sql-server-ver16
- Reviewed: 2026-12-08

## X3. Machine Learning Services packages
- Applicability: sources using SQL Server ML Services.
- Fact: Microsoft states these packages are no longer included with a 2022 installation: Python `microsoftml`, and R `olapR`, `sqlrutils`, `MicrosoftML`. Custom packages can be installed separately. Nothing is claimed here about runtime or version behavior beyond this list.
- Detection: `SELECT * FROM sys.configurations WHERE name = 'external scripts enabled';` plus a package inventory from the R or Python runtime.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08

## X4. Big Data Clusters and Stretch Database
- Applicability: sources 2016 to 2019.
- Fact: Big Data Clusters retired on 2025-02-28. Stretch Database was discontinued in July 2024 in all supported versions, and the 2022 planning page says it is deprecated and to plan application changes.
- Detection: `SELECT name, is_remote_data_archive_enabled FROM sys.tables WHERE is_remote_data_archive_enabled = 1;`
- Source: https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16
- Reviewed: 2026-12-08

## X5. SQL Server Native Client no longer shipped
- Applicability: applications and linked servers using SQLNCLI, SQLNCLI11 or SQLOLEDB.
- Fact: SNAC is not shipped with SQL Server 2022 or later, nor with SSMS 19 or later. The legacy SQLOLEDB provider and SNAC are not recommended for new work. Replacements are Microsoft ODBC Driver for SQL Server and Microsoft OLE DB Driver for SQL Server. Setup for 2022 installs ODBC 17 and the OLE DB driver (see FACTS-HOST-REQUIREMENTS-2022).
- Detection: `SELECT name, provider FROM sys.servers WHERE provider LIKE 'SQLNCLI%' OR provider = 'SQLOLEDB';` and client side registry or ODBC administrator driver lists.
- Implication: provider names in connection strings and linked servers need review and testing, as they can no longer rely on the engine installer.
- Source: https://learn.microsoft.com/en-us/sql/relational-databases/native-client/sql-server-native-client?view=sql-server-ver15
- Reviewed: 2026-12-08

## X6. Older discontinued items that still matter for very old sources
- Applicability: sources migrating from 2012 or older content.
- Fact: compat level 90 is discontinued (databases at 90 move to 100 on a newer engine); the ActiveX Agent subsystem, startup parameters `-h` and `-g`, and SSL encryption (TLS replaces it) were discontinued in 2016. Compat level 90 databases restore or attach at level 100 on 2022.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/database-engine/install-windows/supported-version-and-edition-upgrades-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## X7. Items removed in SQL Server 2025 (informational, not 2022)
- Fact: DQS and MDS are removed in 2025 but still supported in 2022 and earlier. Synapse Link is discontinued, and Purview access policies are discontinued in 2025.
- Source: https://learn.microsoft.com/en-us/sql/database-engine/discontinued-database-engine-functionality-in-sql-server?view=sql-server-ver16
- Reviewed: 2026-12-08

## Gap
The dedicated 2022 breaking and behavior change articles were not retrievable at the URLs tried (404), so this document makes no claims beyond the discontinued features page.
