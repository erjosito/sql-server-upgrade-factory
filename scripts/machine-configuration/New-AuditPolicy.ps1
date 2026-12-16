[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $PackagePath,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string] $ExpectedSha256,
    [Parameter(Mandatory)][uri] $ContentUri,
    [Parameter(Mandatory)][guid] $PolicyId,
    [Parameter(Mandatory)][string] $OutputPath
)
$ErrorActionPreference = 'Stop'
if ($ContentUri.Scheme -cne 'https' -or $ContentUri.UserInfo -or $ContentUri.Query -or $ContentUri.Fragment) {
    throw 'ContentUri must be HTTPS without credentials, SAS/query parameters or fragments.'
}
if ($ContentUri.AbsolutePath -notmatch ('/' + $ExpectedSha256.ToLowerInvariant() + '/SqlUpgradeDbatoolsAudit\.zip$')) {
    throw 'ContentUri must use a content-addressed SHA256/SqlUpgradeDbatoolsAudit.zip path.'
}
if (Test-Path -LiteralPath $OutputPath) { throw 'OutputPath must be a new directory.' }
$validationPath = Join-Path ([IO.Path]::GetTempPath()) ('sql-audit-structure-' + [guid]::NewGuid())
try {
    & (Join-Path $PSScriptRoot 'Test-AuditPackage.ps1') -PackagePath $PackagePath `
        -ExpectedSha256 $ExpectedSha256 -OutputPath $validationPath
} finally {
    if (Test-Path -LiteralPath $validationPath) { Remove-Item -LiteralPath $validationPath -Recurse -Force }
}
Import-Module GuestConfiguration -RequiredVersion 4.12.0
$policy = New-GuestConfigurationPolicy -DisplayName 'Audit dbatools metadata on selected Arc servers' `
    -Description 'Audit-only bounded module metadata. No imports, installation, SQL or remediation. Presence is not execution readiness.' `
    -PolicyId $PolicyId -PolicyVersion '1.0.0' -ContentVersion '1.0.0' `
    -ContentUri $ContentUri -LocalContentPath $PackagePath -UseSystemAssignedIdentity `
    -Path $OutputPath -Platform Windows -Mode Audit -IncludeVMSS:$false
$definition = Get-Content -LiteralPath $policy.Path -Raw | ConvertFrom-Json
$generatedApplicability = $definition.properties.policyRule.if
# Narrow applicability without discarding the tool's explicit Arc billing opt-in.
$definition.properties.policyRule.if = @{
    allOf = @(
        @{ field = 'type'; equals = 'Microsoft.HybridCompute/machines' },
        @{ field = 'Microsoft.HybridCompute/imageOffer'; like = 'windows*' },
        $generatedApplicability
    )
}
if ($definition.properties.policyRule.then.effect -cne 'auditIfNotExists' -or
    $definition.properties.metadata.guestConfiguration.contentManagedIdentity -cne 'system' -or
    $definition.properties.metadata.guestConfiguration.contentHash -ine $ExpectedSha256) {
    throw 'Generated policy has unexpected mode, identity or content hash.'
}
$definition | ConvertTo-Json -Depth 50 | Set-Content -LiteralPath $policy.Path -Encoding utf8
@{
    artifactType = 'offline-policy; not published or assigned'
    packageSha256 = $ExpectedSha256.ToLowerInvariant()
    policyId = $PolicyId.ToString()
    applicability = 'Arc Windows only; verify x64 and approved full machine ID before assignment'
    requiredPackageAccess = 'Arc machine system-assigned identity: Storage Blob Data Reader on the exact container'
    signatureQualification = 'Verify catalog/trust separately; policy generation does not establish signing or guest qualification'
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutputPath 'policy-manifest.json')
$policy
