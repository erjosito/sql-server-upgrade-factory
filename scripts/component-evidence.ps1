function ComponentFailure($errorRecord) {
    $failure = $errorRecord.Exception
    while ($failure.InnerException) { $failure = $failure.InnerException }
    $status = if ($failure -is [UnauthorizedAccessException] -or $failure.Number -in @(229,297,300,916)) { 'permission_denied' } else { 'error' }
    return @{status=$status;errorType=$failure.GetType().Name;sqlErrorNumber=$failure.Number}
}
function ComponentSql([string]$sql) {
    $cmd = $connection.CreateCommand()
    $cmd.CommandTimeout = 5
    $cmd.CommandText = $sql
    $table = New-Object System.Data.DataTable
    $adapter = New-Object System.Data.SqlClient.SqlDataAdapter $cmd
    try {
        $null = $adapter.Fill($table)
        foreach ($row in $table.Rows) {
            $record = [ordered]@{}
            foreach ($column in $table.Columns) {
                $value = $row[$column.ColumnName]
                if ($value -is [DBNull]) { $value = $null }
                $record[$column.ColumnName] = $value
            }
            $record
        }
    } finally { $adapter.Dispose(); $cmd.Dispose() }
}
function ComponentSection([scriptblock]$Read, [int]$Limit=100) {
    $section = @{status='unavailable';limit=$Limit;truncated=$false;rows=@();errors=@()}
    if ([DateTime]::UtcNow -ge $script:ComponentDeadline) {
        $section.status='budget_exhausted'
        return $section
    }
    try {
        $rows = @(& $Read)
        $section.rows = @($rows | Select-Object -First $Limit)
        $section.truncated = ($rows.Count -gt $Limit)
        $section.status='captured'
    } catch {
        $failure = ComponentFailure $_
        foreach ($key in $failure.Keys) { $section[$key]=$failure[$key] }
    }
    return $section
}
function ComponentMerge($Into, $Part, [string]$Database) {
    if ($Part.status -ne 'captured') {
        $Into.status='partial'
        if ($Into.errors.Count -lt 25) {
            $Into.errors += @{databaseName=$Database;status=$Part.status;errorType=$Part.errorType;sqlErrorNumber=$Part.sqlErrorNumber}
        }
    }
    $combined = @($Into.rows) + @($Part.rows)
    if ($Part.truncated -or $combined.Count -gt $Into.limit) { $Into.truncated=$true }
    $Into.rows = @($combined | Select-Object -First $Into.limit)
}
function ComponentSetup([string]$Path) {
    $key = Get-Item -LiteralPath $Path -ErrorAction Stop
    try {
        return @{Version=$key.GetValue('Version',$null);PatchLevel=$key.GetValue('PatchLevel',$null);FeatureList=$key.GetValue('FeatureList',$null)}
    } finally { $key.Dispose() }
}
function ComponentInventory {
    $start = [DateTime]::UtcNow
    $script:ComponentDeadline = $start.AddSeconds(60)
    $instance = (ComponentSql "SELECT COALESCE(CONVERT(nvarchar(128),SERVERPROPERTY('InstanceName')),N'MSSQLSERVER') instanceName" | Select-Object -First 1).instanceName
    $sections = @{}
    $sections.services = ComponentSection {
        Get-CimInstance Win32_Service -Property Name,DisplayName,State,StartMode -OperationTimeoutSec 5 -ErrorAction Stop |
            Where-Object { $_.Name -match '^(MSSQL|SQL|MSOLAP|MSMD|MsDts|ReportServer|SSISScaleOut)' } |
            Select-Object -First 101 | ForEach-Object {
                @{name=$_.Name;displayName=$_.DisplayName;state=$_.State;startMode=$_.StartMode}
            }
    }
    $sections.installedFeatures = ComponentSection {
        foreach ($kind in @('SQL','OLAP','RS')) {
            $path = "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\$kind"
            if (-not (Test-Path -LiteralPath $path -ErrorAction Stop)) { continue }
            $map = Get-ItemProperty -LiteralPath $path -ErrorAction Stop
            foreach ($property in @($map.PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' } | Select-Object -First 101)) {
                $id = [string]$property.Value
                if ($id -notmatch '^[A-Za-z0-9_.-]{1,128}$') { throw 'Unsupported SQL registry instance identity.' }
                $setupPath = "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\$id\Setup"
                if (-not (Test-Path -LiteralPath $setupPath -ErrorAction Stop)) { throw 'Registered SQL instance Setup metadata is missing.' }
                $setup = ComponentSetup $setupPath
                @{kind=$kind;instance=$property.Name;instanceId=$id;version=[string]$setup.Version;patchLevel=[string]$setup.PatchLevel;features=(@($setup.FeatureList) -join ',')}
            }
        }
        foreach ($version in @('100','110','120','130','140','150','160','170')) {
            $path = "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\$version\SSIS\Setup\DTS"
            if (Test-Path -LiteralPath $path -ErrorAction Stop) {
                $setup = ComponentSetup $path
                @{kind='SSIS';instance='shared';instanceId=$version;version=$setup.Version;patchLevel=$null;features='SSIS runtime Setup metadata'}
            }
        }
    }
    $sections.odbcDrivers = ComponentSection {
        foreach ($platform in @('x64','x86')) {
            $base = if ($platform -eq 'x86') { 'HKLM:\SOFTWARE\WOW6432Node' } else { 'HKLM:\SOFTWARE' }
            $path = "$base\ODBC\ODBCINST.INI\ODBC Drivers"
            if (-not (Test-Path -LiteralPath $path -ErrorAction Stop)) { continue }
            $drivers = Get-ItemProperty -LiteralPath $path -ErrorAction Stop
            foreach ($property in @($drivers.PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' } | Select-Object -First 101)) {
                @{name=$property.Name;platform=$platform;versionStatus='Exact driver patch version not collected; owner evidence required'}
            }
        }
    }
    $sections.serverProperties = ComponentSection { ComponentSql @'
SELECT CONVERT(nvarchar(128),p.name) name,CONVERT(int,p.value) value
FROM (VALUES
 ('IsFullTextInstalled',SERVERPROPERTY('IsFullTextInstalled')),
 ('IsPolyBaseInstalled',SERVERPROPERTY('IsPolyBaseInstalled')),
 ('IsAdvancedAnalyticsInstalled',SERVERPROPERTY('IsAdvancedAnalyticsInstalled')),
 ('MetadataSysadmin',IS_SRVROLEMEMBER(N'sysadmin'))) p(name,value)
UNION ALL SELECT name,CONVERT(int,value_in_use) FROM sys.configurations
WHERE name IN ('clr enabled','external scripts enabled')
'@ }
    $sections.agentSteps = ComponentSection { ComponentSql @'
SELECT TOP(101) CONVERT(varchar(36),s.job_id) jobId,j.name jobName,CONVERT(int,j.enabled) jobEnabled,
s.step_id stepId,s.subsystem,s.database_name databaseName
FROM msdb.dbo.sysjobsteps s JOIN msdb.dbo.sysjobs j ON j.job_id=s.job_id
WHERE s.subsystem<>'TSQL' ORDER BY j.name,s.step_id
'@ }
    $sections.linkedServers = ComponentSection { ComponentSql "SELECT TOP(101) name,provider,product FROM sys.servers WHERE is_linked=1 ORDER BY name" }
    $sections.oledbProviders = ComponentSection {
        ComponentSql 'EXEC master.sys.sp_enum_oledb_providers' | Select-Object -First 101 | ForEach-Object {
            $provider = $_
            $name = $null; $description = $null
            foreach ($column in @('Provider Name','ProviderName','PROVIDER_NAME')) {
                if ($provider.Contains($column)) { $name=$provider[$column]; break }
            }
            foreach ($column in @('Provider Description','Description','PROVIDER_DESCRIPTION')) {
                if ($provider.Contains($column)) { $description=$provider[$column]; break }
            }
            if (-not $name) { throw 'OLE DB provider enumeration returned an unsupported metadata shape.' }
            @{name=$name;description=$description}
        }
    }
    $sections.loadedModules = ComponentSection {
        ComponentSql "SELECT TOP(101) name,company,file_version fileVersion,product_version productVersion FROM sys.dm_os_loaded_modules WHERE company IS NULL OR company NOT LIKE 'Microsoft%' ORDER BY name" |
            ForEach-Object { @{name=[IO.Path]::GetFileName($_.name);company=$_.company;fileVersion=$_.fileVersion;productVersion=$_.productVersion} }
    }
    $sections.databases = ComponentSection { ComponentSql @'
SELECT TOP(26) name,state_desc state,CONVERT(int,is_published) isPublished,CONVERT(int,is_subscribed) isSubscribed,
CONVERT(int,is_merge_published) isMergePublished,CONVERT(int,is_distributor) isDistributor
FROM sys.databases WHERE name<>N'tempdb' ORDER BY database_id
'@ } 25
    $sections.databaseFeatures = @{status='captured';limit=25;truncated=$sections.databases.truncated;rows=@();errors=@()}
    foreach ($name in @('externalSources','assemblies','externalLibraries','ssisPackages','ssisEnvironments','ssisReferences')) {
        $sections[$name] = @{status='captured';limit=100;truncated=$sections.databases.truncated;rows=@();errors=@()}
    }
    if ($sections.databases.status -ne 'captured') {
        foreach ($name in @('databaseFeatures','externalSources','assemblies','externalLibraries','ssisPackages','ssisEnvironments','ssisReferences')) {
            $sections[$name].status='unavailable'
        }
    }
    foreach ($db in $sections.databases.rows) {
        $quoted = $db.name.Replace(']',']]')
        $literal = $db.name.Replace("'","''")
        if ($db.state -ne 'ONLINE') {
            $sections.databaseFeatures.rows += @{databaseName=$db.name;status='unavailable'}
            $sections.databaseFeatures.status='partial'
            foreach ($name in @('externalSources','assemblies','externalLibraries','ssisPackages','ssisEnvironments','ssisReferences')) { $sections[$name].status='partial' }
            continue
        }
        $features = ComponentSection { ComponentSql @"
USE [$quoted];
SELECT N'$literal' databaseName,N'captured' status,
CONVERT(int,CASE WHEN DB_NAME()=N'SSISDB' AND OBJECT_ID(N'catalog.projects') IS NOT NULL THEN 1 ELSE 0 END) ssisCatalog,
CONVERT(int,CASE WHEN OBJECT_ID(N'dbo.Catalog') IS NOT NULL AND OBJECT_ID(N'dbo.ConfigurationInfo') IS NOT NULL THEN 1 ELSE 0 END) reportCatalog,
CONVERT(int,CASE WHEN SCHEMA_ID(N'mdm') IS NOT NULL AND OBJECT_ID(N'mdm.tblModel') IS NOT NULL THEN 1 ELSE 0 END) mdsCatalog,
CONVERT(int,CASE WHEN DB_NAME() IN (N'DQS_MAIN',N'DQS_PROJECTS',N'DQS_STAGING_DATA') THEN 1 ELSE 0 END) dqsCatalog,
(SELECT COUNT(*) FROM sys.fulltext_catalogs) fullTextCatalogs,
(SELECT COUNT(*) FROM sys.assemblies WHERE is_user_defined=1) clrAssemblies,
(SELECT COUNT(*) FROM sys.external_libraries) externalLibraries,
(SELECT COUNT(*) FROM sys.external_languages) externalLanguages
"@ } 25
        if ($features.status -eq 'captured') { ComponentMerge $sections.databaseFeatures $features $db.name }
        else {
            $sections.databaseFeatures.status='partial'
            $sections.databaseFeatures.rows += @{databaseName=$db.name;status=$features.status;sqlErrorNumber=$features.sqlErrorNumber}
            foreach ($name in @('ssisPackages','ssisEnvironments','ssisReferences')) { $sections[$name].status='partial' }
        }
        if ($features.status -eq 'captured' -and $features.rows[0].ssisCatalog -eq 1) {
            $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,f.name projectFolder,pr.name projectName,p.name packageName,pr.project_format_version projectFormatVersion,p.package_format_version packageFormatVersion,p.version_major versionMajor,p.version_minor versionMinor,p.version_build versionBuild FROM catalog.packages p JOIN catalog.projects pr ON pr.project_id=p.project_id JOIN catalog.folders f ON f.folder_id=pr.folder_id ORDER BY f.name,pr.name,p.name" }
            ComponentMerge $sections.ssisPackages $part $db.name
            $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,f.name folderName,e.name environmentName FROM catalog.environments e JOIN catalog.folders f ON f.folder_id=e.folder_id ORDER BY f.name,e.name" }
            ComponentMerge $sections.ssisEnvironments $part $db.name
            $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,f.name projectFolder,pr.name projectName,r.environment_folder_name environmentFolder,r.environment_name environmentName,r.reference_type referenceType,r.validation_status validationStatus FROM catalog.environment_references r JOIN catalog.projects pr ON pr.project_id=r.project_id JOIN catalog.folders f ON f.folder_id=pr.folder_id ORDER BY f.name,pr.name,r.reference_id" }
            ComponentMerge $sections.ssisReferences $part $db.name
        }
        $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,s.name,s.type_desc type,(SELECT COUNT(*) FROM sys.external_tables t WHERE t.data_source_id=s.data_source_id) externalTableCount FROM sys.external_data_sources s ORDER BY s.name" }
        ComponentMerge $sections.externalSources $part $db.name
        $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,name,permission_set_desc permissionSet FROM sys.assemblies WHERE is_user_defined=1 ORDER BY name" }
        ComponentMerge $sections.assemblies $part $db.name
        $part = ComponentSection { ComponentSql "USE [$quoted]; SELECT TOP(101) N'$literal' databaseName,name,language FROM sys.external_libraries ORDER BY name" }
        ComponentMerge $sections.externalLibraries $part $db.name
    }
    $visibility = @($sections.serverProperties.rows | Where-Object { $_.name -eq 'MetadataSysadmin' })
    if ($visibility.Count -ne 1 -or $visibility[0].value -ne 1) {
        foreach ($name in @('serverProperties','agentSteps','linkedServers','oledbProviders','loadedModules','databases',
                'databaseFeatures','externalSources','assemblies','externalLibraries','ssisPackages','ssisEnvironments','ssisReferences')) {
            if ($sections[$name].status -eq 'captured') { $sections[$name].status='partial' }
            if ($sections[$name].errors.Count -lt 25) {
                $sections[$name].errors += @{databaseName=$null;status='permission_denied';errorType='MetadataVisibilityNotProven';sqlErrorNumber=$null}
            }
        }
    }
    return @{
        schemaVersion=1;capturedAtUtc=$start.ToString('o');completedAtUtc=[DateTime]::UtcNow.ToString('o')
        scope=@{runId=$runId;sourceHost=$env:COMPUTERNAME;instanceName=$instance;engineVersion=$v.version}
        sections=$sections
        limitations='60-second cooperative collection budget; 5-second SQL/CIM request timeouts; at most 25 databases and 100 rows per other section. No package/report contents, full job commands, parameters, DSNs, credentials, uninstall strings or DLL execution. DQS catalog names and MDS/report object patterns are detection markers, not native failure proof. Exact ODBC patch versions, unloaded extensions and off-host installations are not established.'
    }
}
