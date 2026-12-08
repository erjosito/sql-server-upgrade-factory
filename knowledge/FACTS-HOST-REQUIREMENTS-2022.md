# Host requirements and sizing facts for SQL Server 2022 on Windows

Knowledge ID: FACTS-HOST-REQUIREMENTS-2022
Reviewed: 2026-12-08
Scope: SQL Server 2022 (16.x) Setup on Windows. Values are Microsoft setup minima or Setup guidance. They are not workload sizing and must not be presented as capacity targets.

## H1. Operating system matrix
- Applicability: target 2022 on Windows.
- Fact: base requirement is Windows 10 1607 or later or Windows Server 2016 or later. Server editions listed: 2016, 2019, 2022, 2025 (Datacenter, Standard, Essentials, plus Azure Edition for 2022 and 2025). Server Core is supported on 2016, 2019, 2022 and 2025 Core. Windows 10 and 11 client editions support Developer, Standard and Express only (not Enterprise or Web).
- Evidence: `Get-ComputerInfo | Select OsName, OsVersion, WindowsInstallationType`
- Implication: a Windows Server 2012 R2 or older host is outside the stated matrix, so an in-place engine upgrade there would also need an OS decision.
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## H2. Setup minimum CPU and memory (not sizing)
- Applicability: all editions, 2022.
- Fact: x64 only, minimum 1.4 GHz (2.0 GHz or faster recommended). Minimum RAM is 512 MB for Express and 1 GB for other editions. Microsoft's recommendation is at least 4 GB for non-Express editions, increased as database size grows. Data Quality Server needs 2 GB.
- Caveat: these figures only describe what Setup accepts. Production memory and core counts come from workload measurement.
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## H3. Disk space
- Applicability: install or upgrade, 2022.
- Fact: at least 6 GB free on the system drive for Windows Installer temp files, even when features go to another drive. This minimum does not include workload data, backup capacity or all upgrade staging requirements. Data file sector sizes of 512 B and 4 KB are supported, and larger sectors can cause errors.
- Evidence: `Get-PSDrive C`; `fsutil fsinfo sectorinfo <drive>:` for sector sizes.
- Implication: upgrade also needs room for system database growth and, for databases with memory-optimized tables from 2014, extra space (see C6 in FACTS-UPGRADE-COMPATIBILITY-2022).
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2022?view=sql-server-ver16
- Reviewed: 2026-12-08

## H4. .NET Framework and bundled drivers
- Applicability: 2022 Setup.
- Fact: requires .NET Framework 4.7.2. Setup installs Microsoft ODBC Driver 17 for SQL Server, Microsoft OLE DB Driver for SQL Server, and Setup support files. For 2025, the matching page lists ODBC 17 and 18 and OLE DB 18 and 19, so bundled drivers differ by target.
- Evidence: `Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' | Select Release`. Compare the result with Microsoft's installed .NET version table rather than treating an installed registry key as proof of the required version.
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2025?view=sql-server-ver17
- Reviewed: 2026-12-08

## H5. Network protocols
- Applicability: Database Engine, 2022.
- Fact: supported protocols are Shared Memory, Named Pipes and TCP/IP. PolyBase adds its own requirements: its services need TCP/IP and Shared Memory enabled, and if Listen All is No, the listener port must also appear under IPAll with the needed IP addresses enabled.
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2022?view=sql-server-ver16 and https://learn.microsoft.com/en-us/sql/relational-databases/polybase/polybase-versioned-feature-summary?view=sql-server-ver16
- Reviewed: 2026-12-08

## H6. SQL Server 2025 host differences (informational)
- Applicability: target 2025, not the fixed 2022 demo.
- Fact: Learn lists Windows 10 or later and Windows Server 2019 or later for 2025, so Windows Server 2016 is not in that matrix. 2025 has Enterprise, Standard and Express, with separate Enterprise Developer and Standard Developer editions. CPU, RAM and the 6 GB system drive figures match the 2022 page.
- Source: https://learn.microsoft.com/en-us/sql/sql-server/install/hardware-and-software-requirements-for-installing-sql-server-2025?view=sql-server-ver17
- Reviewed: 2026-12-08
