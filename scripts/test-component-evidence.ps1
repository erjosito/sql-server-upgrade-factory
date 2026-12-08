param([switch]$Json, [string]$SourceHost = 'example-source')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'component-evidence.ps1')
$runId = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
$v = @{version='15.0.4455.2'}
$env:COMPUTERNAME = $SourceHost
$script:Case = 'normal'
function Get-CimInstance {
    param($ClassName,$Property,$OperationTimeoutSec,$ErrorAction)
    if ($script:Case -eq 'denied') { throw (New-Object UnauthorizedAccessException 'Synthetic exception content must not be published') }
    return @{Name='MsDtsServer150';DisplayName='Synthetic SSIS';State='Running';StartMode='Auto'}
}
function Test-Path {
    param($LiteralPath,$ErrorAction)
    return $LiteralPath -in @(
        'HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL',
        'HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL15.MSSQLSERVER\Setup')
}
function Get-ItemProperty {
    param($LiteralPath,$ErrorAction)
    if ($LiteralPath -like '*Instance Names\SQL') { return [pscustomobject]@{MSSQLSERVER='MSSQL15.MSSQLSERVER'} }
    return [pscustomobject]@{Version='15.0.4455.2';PatchLevel='15.0.4455.2';FeatureList='SQL_ENGINE_CORE_INST'}
}
function Get-Item {
    param($LiteralPath,$ErrorAction)
    $key = New-Object PSObject
    $key | Add-Member ScriptMethod GetValue {
        param($name,$default)
        switch ($name) {
            'Version' { return '15.0.4455.2' }
            'PatchLevel' { return '15.0.4455.2' }
            'FeatureList' { return 'SQL_ENGINE_CORE_INST' }
            default { throw 'Only the three whitelisted Setup values may be read.' }
        }
    }
    $key | Add-Member ScriptMethod Dispose {}
    return $key
}
function ComponentSql([string]$sql) {
    if ($sql -match "SERVERPROPERTY\('InstanceName'\)") {
        if ($script:Case -eq 'budget') { $script:ComponentDeadline=[DateTime]::UtcNow.AddSeconds(-1) }
        return @{instanceName='MSSQLSERVER'}
    }
    if ($sql -match 'IsFullTextInstalled') {
        foreach ($name in @('IsFullTextInstalled','IsPolyBaseInstalled','IsAdvancedAnalyticsInstalled','clr enabled','external scripts enabled')) {
            @{name=$name;value=0}
        }
        @{name='MetadataSysadmin';value=$(if ($script:Case -eq 'limited') { 0 } else { 1 })}
        return
    }
    if ($sql -match 'msdb.dbo.sysjobsteps') {
        if ($sql -match '(?i)\bcommand\b') { throw 'Job command text must not be selected.' }
        $count = if ($script:Case -eq 'truncated') { 101 } else { 1 }
        foreach ($index in 1..$count) {
            @{jobId=[string]$index;jobName='Synthetic package job';jobEnabled=0;stepId=$index;subsystem='SSIS';databaseName='master'}
        }
        return
    }
    if ($sql -match 'FROM sys.databases WHERE') {
        @{name='master';state='ONLINE';isPublished=0;isSubscribed=0;isMergePublished=0;isDistributor=0}
        if ($script:Case -eq 'ssisdb') { @{name='SSISDB';state='ONLINE';isPublished=0;isSubscribed=0;isMergePublished=0;isDistributor=0} }
        return
    }
    if ($sql -match 'fullTextCatalogs') {
        $catalog = $sql -match 'USE \[SSISDB\]'
        return @{databaseName=$(if ($catalog) {'SSISDB'} else {'master'});status='captured';ssisCatalog=[int]$catalog;reportCatalog=0;mdsCatalog=0;dqsCatalog=0;
            fullTextCatalogs=0;clrAssemblies=0;externalLibraries=0;externalLanguages=0}
    }
    if ($sql -match 'FROM catalog.packages') {
        return @{databaseName='SSISDB';projectFolder='SyntheticFolder';projectName='SyntheticProject';packageName='SyntheticPackage';projectFormatVersion=8;
            packageFormatVersion=8;versionMajor=1;versionMinor=2;versionBuild=3}
    }
    if ($sql -match 'FROM catalog.environments') {
        return @{databaseName='SSISDB';folderName='SyntheticFolder';environmentName='SyntheticEnvironment'}
    }
    if ($sql -match 'FROM catalog.environment_references') {
        return @{databaseName='SSISDB';projectFolder='SyntheticFolder';projectName='SyntheticProject';environmentFolder=$null;environmentName='SyntheticEnvironment';
            referenceType='R';validationStatus='C'}
    }
    if ($sql -match 'sp_enum_oledb_providers') {
        return [ordered]@{'Provider Name'='Synthetic OLE DB';'Provider Description'='Synthetic metadata only'}
    }
    if ($sql -match 'sys.servers|sys.dm_os_loaded_modules|sys.external_data_sources|sys.assemblies|sys.external_libraries') { return }
    throw 'The mock did not recognize a fixed metadata query.'
}
function Assert($condition,[string]$message) {
    if (-not $condition) { throw $message }
}
$normal = ComponentInventory
Assert ($normal.scope.runId -eq $runId) 'Run identity was not bound.'
Assert ($normal.sections.installedFeatures.rows[0].features -eq 'SQL_ENGINE_CORE_INST') 'Feature metadata mapping failed.'
Assert ($normal.sections.oledbProviders.rows[0].name -eq 'Synthetic OLE DB') 'Provider columns were not whitelisted correctly.'
foreach ($section in $normal.sections.Values) {
    Assert ($section.status -eq 'captured') 'Normal mock collection had an unsuccessful section.'
    Assert ($section.rows.Count -le $section.limit) 'Collection exceeded a recorded limit.'
}
$script:Case='truncated'
$bounded = ComponentInventory
Assert ($bounded.sections.agentSteps.truncated -and $bounded.sections.agentSteps.rows.Count -eq 100) 'Agent rows were not capped with explicit truncation.'
$script:Case='ssisdb'
$catalog = ComponentInventory
Assert ($catalog.sections.ssisPackages.rows[0].packageName -eq 'SyntheticPackage') 'SSISDB package format/version metadata was not captured.'
Assert ($catalog.sections.ssisEnvironments.rows[0].environmentName -eq 'SyntheticEnvironment') 'SSIS environment names were not captured.'
Assert ($catalog.sections.ssisReferences.rows[0].referenceType -eq 'R') 'SSIS project/environment references were not captured.'
$script:Case='limited'
$limited = ComponentInventory
Assert ($limited.sections.ssisPackages.status -eq 'partial' -and $limited.sections.agentSteps.status -eq 'partial') 'Row-filtered SQL metadata was represented as complete absence.'
$script:Case='denied'
$denied = ComponentInventory
Assert ($denied.sections.services.status -eq 'permission_denied' -and $denied.sections.services.rows.Count -eq 0) 'Denied metadata was represented as absence.'
Assert (($denied | ConvertTo-Json -Depth 15 -Compress) -notmatch 'Synthetic exception content') 'Raw error content leaked.'
$script:Case='budget'
$budget = ComponentInventory
Assert ($budget.sections.services.status -eq 'budget_exhausted') 'Collection did not stop at its cooperative time budget.'
if ($Json) { $normal | ConvertTo-Json -Depth 15 -Compress }
else { 'PASS: mocked fixed component collector, binding, caps, SSISDB versions/references, row visibility, provider columns, errors and time budget.' }
