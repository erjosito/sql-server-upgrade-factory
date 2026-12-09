$ErrorActionPreference = 'Stop'
$template = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'instance-stage.ps1') -Raw
$machineId = '/subscriptions/33333333-3333-4333-8333-333333333333/resourceGroups/selected/providers/Microsoft.HybridCompute/machines/same-host'
$rendered = $template.Replace('__SELECTED_TARGET__','true').Replace('__SOURCE_HOST__','same-host').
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
foreach ($name in @('Version','Baseline','Integrity')) {
    $definition = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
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
