[CmdletBinding()]
param([Parameter(Mandatory)][string] $OutputPath)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $OutputPath) { throw 'OutputPath must be a new directory.' }
$null = New-Item -ItemType Directory -Path $OutputPath
function Assert-Build($Condition, [string] $Message) {
    if (-not $Condition) { throw $Message }
}
function Assert-Rejected([scriptblock] $Action, [string] $Message) {
    $rejected = $false
    try { & $Action } catch { $rejected = $_.Exception.Message -like "*$Message*" }
    Assert-Build $rejected "Expected explicit rejection: $Message"
}
$build = Join-Path $OutputPath 'build'
& (Join-Path $PSScriptRoot 'Build-Audit.ps1') -OutputPath $build
$manifest = Get-Content -LiteralPath (Join-Path $build 'build-manifest.json') -Raw | ConvertFrom-Json
$package = Join-Path $build $manifest.package
$hash = $manifest.sha256
& (Join-Path $PSScriptRoot 'Test-AuditPackage.ps1') -PackagePath $package -ExpectedSha256 $hash `
    -OutputPath (Join-Path $OutputPath 'structure')
Assert-Rejected { & (Join-Path $PSScriptRoot 'Build-Audit.ps1') -OutputPath $build } 'existing artifacts are not overwritten'
Assert-Rejected {
    & (Join-Path $PSScriptRoot 'Test-AuditPackage.ps1') -PackagePath $package -ExpectedSha256 ('0' * 64) `
        -OutputPath (Join-Path $OutputPath 'wrong-hash')
} 'SHA256 mismatch'
Assert-Rejected {
    & (Join-Path $PSScriptRoot 'Test-AuditPackage.ps1') -PackagePath $package -ExpectedSha256 $hash `
        -OutputPath (Join-Path $OutputPath 'wrong-machine') -IsolatedSystemTest -ExpectedComputerName 'not-this-host'
} 'host identity required'
$uri = "https://example.invalid/audit/$hash/SqlUpgradeDbatoolsAudit.zip"
$id = [guid]'22222222-2222-4222-8222-222222222222'
$policy = & (Join-Path $PSScriptRoot 'New-AuditPolicy.ps1') -PackagePath $package -ExpectedSha256 $hash `
    -ContentUri $uri -PolicyId $id -OutputPath (Join-Path $OutputPath 'policy')
$definition = Get-Content -LiteralPath $policy.Path -Raw | ConvertFrom-Json
Assert-Build ($definition.properties.policyRule.if.allOf[0].equals -ceq 'Microsoft.HybridCompute/machines') 'Policy must be Arc-only.'
Assert-Build ($definition.properties.policyRule.if.allOf.Count -eq 3) 'Unexpected applicability.'
$arcOptIn = $definition.properties.policyRule.if.allOf[2].anyOf[1].allOf[0]
Assert-Build ($arcOptIn.value -ceq "[parameters('IncludeArcMachines')]" -and $arcOptIn.equals -ceq 'true' -and
    $definition.properties.parameters.IncludeArcMachines.defaultValue -ceq 'false') 'Arc billing must remain explicitly opt-in.'
Assert-Build ($definition.properties.policyRule.then.effect -ceq 'auditIfNotExists') 'Policy must never remediate.'
Assert-Build ($definition.properties.policyRule.then.details.name -match '\$pid') 'Must preserve the supported policy-generated assignment identity.'
foreach ($invalid in @($uri.Replace('https:', 'http:'), "$uri`?sig=not-a-secret", $uri.Replace($hash, ('0' * 64)))) {
    Assert-Rejected {
        & (Join-Path $PSScriptRoot 'New-AuditPolicy.ps1') -PackagePath $package -ExpectedSha256 $hash `
            -ContentUri $invalid -PolicyId $id -OutputPath (Join-Path $OutputPath 'invalid-uri')
    } $(if ($invalid.Contains($hash)) { 'HTTPS without' } else { 'content-addressed' })
}
$altered = Join-Path $OutputPath 'apply-package.zip'
Copy-Item -LiteralPath $package -Destination $altered
$archive = [IO.Compression.ZipFile]::Open($altered, [IO.Compression.ZipArchiveMode]::Update)
try {
    $archive.GetEntry('SqlUpgradeDbatoolsAudit.metaconfig.json').Delete()
    $entry = $archive.CreateEntry('SqlUpgradeDbatoolsAudit.metaconfig.json')
    $writer = [IO.StreamWriter]::new($entry.Open())
    try { $writer.Write('{"Type":"AuditAndSet","Version":"1.0.0"}') } finally { $writer.Dispose() }
} finally { $archive.Dispose() }
Assert-Rejected {
    & (Join-Path $PSScriptRoot 'Test-AuditPackage.ps1') -PackagePath $altered `
        -ExpectedSha256 (Get-FileHash -LiteralPath $altered -Algorithm SHA256).Hash `
        -OutputPath (Join-Path $OutputPath 'rejected-apply')
} 'mode/version'
'PASS: real DSC build, module discovery, package integrity/mode, protected test guard and Arc-only policy generation.'
