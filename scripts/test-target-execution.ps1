$ErrorActionPreference = 'Stop'
if ($env:OS -eq 'Windows_NT' -and $PSVersionTable.PSVersion.Major -gt 5) {
    & (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -NoProfile -NonInteractive -File $PSCommandPath
    if ($LASTEXITCODE -ne 0) { throw 'Windows PowerShell guest regression tests failed.' }
    return
}
$template = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'instance-stage.ps1') -Raw
$machineId = '/subscriptions/33333333-3333-4333-8333-333333333333/resourceGroups/selected/providers/Microsoft.HybridCompute/machines/same-host'
$rendered = $template.Replace('__SELECTED_TARGET__','true').Replace('__SOURCE_HOST__','same-host').
    Replace('__TARGET_BUILD__','16.0.4325.4').Replace('__TARGET_REQUIRES_PATCH__','true').
    Replace('__MACHINE_RESOURCE_ID__',$machineId).Replace('__ENGINE_RESOURCE_ID__','selected-engine').
    Replace('__RUN_ID__',('a' * 32)).Replace('__OPERATION__','assess')
$guard = $rendered.Substring(0,$rendered.IndexOf('$connection ='))
$env:COMPUTERNAME = 'same-host'
$script:ObservedMachine = $machineId
$script:Created = 0
function Invoke-RestMethod { return @{compute=@{resourceId=$script:ObservedMachine}} }
function New-Item { $script:Created++ }
Invoke-Expression $guard
if ($script:Created -ne 1) { throw 'Matching full identity was not accepted.' }
$script:ObservedMachine = $machineId.Replace('33333333-3333-4333-8333-333333333333','11111111-1111-4111-8111-111111111111')
$blocked = $false
try { Invoke-Expression $guard } catch { $blocked = $true }
if (-not $blocked -or $script:Created -ne 1) { throw 'Same short host in another subscription bypassed the guest guard.' }
$script:ObservedMachine = $machineId
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($rendered,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
foreach ($name in @('Version','Baseline','Integrity','PublishEvidence','SetupProcess','SetupLogs')) {
    $definition = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    if (!$definition -or $definition.Parent -ne $ast.EndBlock) { throw "$name must be available at script scope." }
    Invoke-Expression $definition.Extent.Text
}
$script:SqlHost = 'same-host'
function Query {
    return @{Rows=@(@{version='15.0.4455.2';major=15;edition='Developer';collation='test';serverName=$script:SqlHost
        machineName=$script:SqlHost;instanceName='MSSQLSERVER'})}
}
$script:IntegrityNames = @()
function Records([string]$sql) {
    if ($sql -match 'FactoryUpgradeDemo|FactoryUpgradeSentinel') { throw 'Selected baseline accessed a disposable fixture.' }
    if ($sql -match "SELECT name,state_desc") { return ,@(@{name='UserDb';state_desc='ONLINE'},@{name='master';state_desc='ONLINE'}) }
    if ($sql -match 'DBCC CHECKDB') { $script:IntegrityNames += $sql }
    return ,@()
}
$selectedTarget = $true
$target = @{server='same-host';instance='MSSQLSERVER'}
$baseline = Baseline
if ($baseline.major -ne 15 -or $baseline.serverName -ne 'same-host') { throw 'Selected baseline identity was lost.' }
if (-not (Integrity) -or $script:IntegrityNames.Count -ne 2) { throw 'Selected integrity did not cover all persistent databases.' }
$script:SqlHost = 'wrong-host'
$blocked = $false
try { $null = Version } catch { $blocked = $true }
if (-not $blocked) { throw 'Connected SQL host mismatch was accepted.' }
$script:SqlHost = 'same-host'
$v = Version
$runId = 'a' * 32
$root = 'C:\ProgramData\SqlUpgradeFactory'
function CallerEvidence { return @{status='captured'} }
function QueryStoreEvidence { return @{status='captured'} }
function ComponentInventory { return @{status='captured'} }
function Get-CimInstance { return @{StartName='NT SERVICE\MSSQLSERVER'} }
function Get-Item { return @{Length=1024} }
function Test-Path { return $false }
function icacls.exe { $global:LASTEXITCODE = 0 }
function Set-Service { throw 'Selected preparation must not configure pilot services.' }
function Start-Service { throw 'Selected preparation must not start pilot services.' }
function Query([string]$sql) {
    if ($sql -match 'FactoryUpgradeDemo|FactoryUpgradeSentinel|CREATE DATABASE|CREATE LOGIN|sp_add_job') {
        throw 'Selected preparation attempted to create a disposable fixture.'
    }
    return @{Rows=@()}
}
function Records([string]$sql) {
    if ($sql -match 'SELECT database_id,name') { return ,@(@{database_id=5;name='UserDb'},@{database_id=1;name='master'}) }
    return ,@()
}
function Baseline { return @{version='15.0.4455.2';major=15} }
$switch = $ast.Find({param($node) $node -is [System.Management.Automation.Language.SwitchStatementAst]},$true)
$clause = $switch.Clauses | Where-Object {$_.Item1.Value -eq 'baseline'}
. ([scriptblock]::Create($clause.Item2.Extent.Text.Trim().Substring(1,$clause.Item2.Extent.Text.Trim().Length-2)))
if ($result.backups.Count -ne 2 -or -not $result.backups[0].verifyOnly) {
    throw 'Selected preparation did not retain real backup verification evidence.'
}
'Selected-target guest guards, fixture isolation and database integrity scope passed.'
$script:UploadAttempts = 0
function Start-Sleep {}
function Invoke-WebRequest {
    param($Headers)
    if ($Headers['If-None-Match'] -ne '*') { throw 'Evidence upload must not overwrite an existing blob.' }
    $script:UploadAttempts++
    if ($script:UploadAttempts -lt 3) { throw [Net.WebException]::new('Connection interrupted') }
}
PublishEvidence 'https://example.invalid/evidence' ([byte[]]@(1,2))
if ($script:UploadAttempts -ne 3) { throw 'Transient evidence upload did not retry within its bound.' }
$script:UploadAttempts = 0
function Invoke-WebRequest {
    $script:UploadAttempts++
    throw [Net.WebException]::new('Never log this URI or its credential')
}
$message = ''
try { PublishEvidence 'https://example.invalid/evidence?sig=private' ([byte[]]@(1,2)) } catch { $message = $_.Exception.Message }
if ($script:UploadAttempts -ne 3 -or $message -notmatch 'HTTP 0; attempts 3' -or $message -match 'sig=private|credential|example') {
    throw 'Upload exhaustion did not fail explicitly with a credential-safe bounded message.'
}
$script:UploadAttempts = 0
function Invoke-WebRequest {
    $script:UploadAttempts++
    $error = [Exception]::new('Never log response credentials')
    $error | Add-Member -NotePropertyName Response -NotePropertyValue @{StatusCode=403}
    throw $error
}
$message = ''
try { PublishEvidence 'https://example.invalid/evidence?sig=private' ([byte[]]@(1,2)) } catch { $message = $_.Exception.Message }
if ($script:UploadAttempts -ne 1 -or $message -notmatch 'HTTP 403; attempts 1' -or $message -match 'sig=private|credential|example') {
    throw 'Permanent evidence authorization failure must not retry or expose credentials.'
}
'Bounded evidence upload retries passed.'
$directory = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($directory)
$stdout = Join-Path $directory 'setup.out'
$stderr = Join-Path $directory 'setup.err'
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$childCode = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes('Start-Sleep -Seconds 60'))
$parentCode = "`$child=Start-Process '$powershell' -ArgumentList '-NoProfile -NonInteractive -EncodedCommand $childCode' -PassThru; [Console]::WriteLine(`$child.Id); exit 3010"
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($parentCode))
$childId = $null
try {
    $process = SetupProcess $powershell "-NoProfile -NonInteractive -EncodedCommand $encoded" $stdout $stderr
    $childId = [int]([IO.File]::ReadAllText($stdout).Trim())
    $child = Get-Process -Id $childId -ErrorAction SilentlyContinue
    if ($process.ExitCode -ne 3010 -or !$process.HasExited -or !$child -or $child.HasExited) {
        throw 'Setup must retain its real reboot exit and finish while a long-lived descendant remains running.'
    }
    $process.Dispose()
} finally {
    if ($childId) {
        $child = Get-Process -Id $childId -ErrorAction SilentlyContinue
        if ($child) { Stop-Process -Id $childId -Force; $child.WaitForExit(); $child.Dispose() }
    }
    foreach ($path in @($stdout,$stderr)) { if ([IO.File]::Exists($path)) { [IO.File]::Delete($path) } }
    [IO.Directory]::Delete($directory)
}
'Setup completion waits for the installer, not long-lived descendants.'
$script:SummaryPath = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($script:SummaryPath,'Final result: Passed')
    function Get-ChildItem { [IO.FileInfo]::new($script:SummaryPath) }
    $logs = @(SetupLogs)
    $json = ConvertTo-Json -InputObject $logs -Depth 15 -Compress
    $parsed = @($json | ConvertFrom-Json)
    if ($parsed.Count -ne 1 -or $parsed[0].summary -isnot [string] -or
        $parsed[0].summary -ne 'Final result: Passed' -or $json.Length -gt 1024) {
        throw 'Setup summaries must serialize as plain text, never PowerShell provider metadata.'
    }
} finally {
    [IO.File]::Delete($script:SummaryPath)
}
'Setup summary JSON remains plain text under Windows PowerShell.'
$script:Downloads = @()
function Download($url,$path) { $script:Downloads += $url }
function MediaSetup { return 'C:\Media\SQLServer2022-x64-ENU-Dev.iso' }
function SignedMicrosoft($path) {}
function Mount-DiskImage {}
function Dismount-DiskImage {}
function Get-DiskImage { return @{ImagePath='C:\Media\SQLServer2022-x64-ENU-Dev.iso'} }
function Get-Volume { return @{DriveLetter='D'} }
function Get-Item { return @{VersionInfo=@{ProductMajorPart=16}} }
function Get-FileHash { return @{Hash='verified-hash'} }
$mediaClause = $switch.Clauses | Where-Object {$_.Item1.Value -eq 'media'}
$serviceClause = $switch.Clauses | Where-Object {$_.Item1.Value -eq 'service'}
foreach ($build in @('16.0.1000.6','16.0.4325.4')) {
    $targetBuild = $build
    $requiresPatch = $build -eq '16.0.4325.4'
    $script:Downloads = @()
    . ([scriptblock]::Create($mediaClause.Item2.Extent.Text.Trim().Substring(1,$mediaClause.Item2.Extent.Text.Trim().Length-2)))
    $expectedDownloads = if ($requiresPatch) { 2 } else { 1 }
    if ($script:Downloads.Count -ne $expectedDownloads -or $result.targetBuild -ne $build -or
        $result.servicingRequired -ne $requiresPatch -or $result.ContainsKey('cuSha256') -ne $requiresPatch) {
        throw 'Media must stage only the selected target and report its exact servicing requirements.'
    }
    if (!$requiresPatch) {
        $message = ''
        try {
            . ([scriptblock]::Create($serviceClause.Item2.Extent.Text.Trim().Substring(1,$serviceClause.Item2.Extent.Text.Trim().Length-2)))
        } catch { $message = $_.Exception.Message }
        if ($message -notmatch 'RTM target does not permit CU servicing') {
            throw 'The guest must reject CU execution for an RTM target.'
        }
    }
}
'Selected RTM media excludes CU download and execution; patched media retains both artifacts.'
