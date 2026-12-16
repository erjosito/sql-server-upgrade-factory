[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $OutputPath,
    [string] $ApprovedVersions = ''
)
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This source targets Windows x64 only.' }
if (-not (Get-Module -ListAvailable PSDesiredStateConfiguration | Where-Object Version -eq '2.0.7')) {
    throw 'Missing supported authoring dependency PSDesiredStateConfiguration 2.0.7. No dependencies installed.'
}
if (-not (Get-Module -ListAvailable GuestConfiguration)) {
    throw 'Missing GuestConfiguration authoring toolchain. No dependencies installed.'
}
Import-Module PSDesiredStateConfiguration -RequiredVersion 2.0.7
Import-Module GuestConfiguration
$originalPath = $env:PSModulePath
try {
    $env:PSModulePath = "$PSScriptRoot;$originalPath"
    # Define only after the supported DSC module is loaded.
    . (Join-Path $PSScriptRoot 'Configuration.ps1')
    SqlUpgradeDbatoolsAudit -OutputPath $OutputPath -ApprovedVersions $ApprovedVersions
    $mof = Join-Path $OutputPath 'localhost.mof'
    Rename-Item -LiteralPath $mof -NewName 'SqlUpgradeDbatoolsAudit.mof'
    New-GuestConfigurationPackage -Name 'SqlUpgradeDbatoolsAudit' `
        -Configuration (Join-Path $OutputPath 'SqlUpgradeDbatoolsAudit.mof') `
        -Path $OutputPath -Type Audit
} finally {
    $env:PSModulePath = $originalPath
}
