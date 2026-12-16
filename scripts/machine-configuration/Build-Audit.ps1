[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $OutputPath,
    [string] $ApprovedVersions = '',
    [System.Security.Cryptography.X509Certificates.X509Certificate2] $SigningCertificate
)
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This source targets Windows x64 only.' }
if (-not (Get-Module -ListAvailable PSDesiredStateConfiguration | Where-Object Version -eq '2.0.7')) {
    throw 'Missing supported authoring dependency PSDesiredStateConfiguration 2.0.7. No dependencies installed.'
}
if (-not (Get-Module -ListAvailable GuestConfiguration | Where-Object Version -eq '4.12.0')) {
    throw 'Missing supported authoring dependency GuestConfiguration 4.12.0. No dependencies installed.'
}
if (Test-Path -LiteralPath $OutputPath) { throw 'OutputPath must be a new directory; existing artifacts are not overwritten.' }
Import-Module PSDesiredStateConfiguration -RequiredVersion 2.0.7
Import-Module GuestConfiguration -RequiredVersion 4.12.0
$originalPath = $env:PSModulePath
try {
    $env:PSModulePath = "$PSScriptRoot;$originalPath"
    # Define only after the supported DSC module is loaded.
    . (Join-Path $PSScriptRoot 'Configuration.ps1')
    SqlUpgradeDbatoolsAudit -OutputPath $OutputPath -ApprovedVersions $ApprovedVersions
    $mof = Join-Path $OutputPath 'localhost.mof'
    Rename-Item -LiteralPath $mof -NewName 'SqlUpgradeDbatoolsAudit.mof'
    $mof = Join-Path $OutputPath 'SqlUpgradeDbatoolsAudit.mof'
    # Compiler diagnostics contain authoring-host identities and absolute source paths.
    $content = [IO.File]::ReadAllText($mof)
    $content = $content -replace '(?s)/\*.*?\*/', ''
    $content = $content -replace '(?m)^\s*(SourceInfo|Author|GenerationDate|GenerationHost)\s*=.*?;\s*$', ''
    [IO.File]::WriteAllText($mof, $content)
    $package = New-GuestConfigurationPackage -Name 'SqlUpgradeDbatoolsAudit' -Version '1.0.0' `
        -Configuration (Join-Path $OutputPath 'SqlUpgradeDbatoolsAudit.mof') `
        -Path $OutputPath -Type Audit
    if ($SigningCertificate) {
        $package = Protect-GuestConfigurationPackage -Path $package.Path -Certificate $SigningCertificate
    }
    $manifest = @{
        schemaVersion = 1
        configuration = 'SqlUpgradeDbatoolsAudit'
        packageVersion = '1.0.0'
        type = 'Audit'
        package = [IO.Path]::GetFileName($package.Path)
        sha256 = (Get-FileHash -LiteralPath $package.Path -Algorithm SHA256).Hash.ToLowerInvariant()
        signed = [bool]$SigningCertificate
        signerThumbprint = if ($SigningCertificate) { $SigningCertificate.Thumbprint } else { $null }
        tools = @{ PSDesiredStateConfiguration = '2.0.7'; GuestConfiguration = '4.12.0'; PowerShell = $PSVersionTable.PSVersion.ToString() }
        qualification = 'build-only; isolated package tests and live Arc reporting are separate'
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $OutputPath 'build-manifest.json')
    $package
} finally {
    $env:PSModulePath = $originalPath
}
