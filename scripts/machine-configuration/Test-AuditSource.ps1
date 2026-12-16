using module .\SqlUpgradeAudit\SqlUpgradeAudit.psd1
$ErrorActionPreference = 'Stop'
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('sql-audit-source-' + [guid]::NewGuid())
$originalProgramFiles = $env:ProgramFiles
function Assert-Audit($Condition, [string] $Message) {
    if (-not $Condition) { throw $Message }
}
function Write-Manifest([string] $Root, [string] $Name, [string] $Version) {
    $path = Join-Path $Root "$Name\$Version"
    $null = New-Item -ItemType Directory -Path $path -Force
    Set-Content -LiteralPath (Join-Path $path "$Name.psd1") -Value "@{ ModuleVersion = '$Version' }"
}
try {
    $env:ProgramFiles = $fixture
    $root = Join-Path $fixture 'PowerShell\Modules'
    $null = New-Item -ItemType Directory -Path $root -Force
    $resource = [DbatoolsPresence]::new()
    $resource.Name = 'DbatoolsPresence'
    $payload = $resource.Get().Reasons[0].Phrase | ConvertFrom-Json
    Assert-Audit ($payload.complete -and $payload.versions.Count -eq 0) 'Missing modules must be absent only in assessed scope.'
    Assert-Audit (-not $resource.Test()) 'Absence cannot pass.'
    Write-Manifest $root 'dbatools' '2.1.0'
    Write-Manifest $root 'dbatools' '2.5.0'
    Write-Manifest $root 'dbatools.library' '2025.1.1'
    $resource.ApprovedVersions = '2.5.0'
    $payload = $resource.Get().Reasons[0].Phrase | ConvertFrom-Json
    Assert-Audit ($payload.versions.Count -eq 2 -and $resource.Test()) 'Multiple versions and approved intersection must be reported.'
    Assert-Audit ($payload.roots.Count -eq 2 -and $payload.architecture -eq 'x64') 'Assessment scope must be explicit.'
    $resource.ApprovedVersions = '9.0.0'
    Assert-Audit (-not $resource.Test()) 'Unqualified version cannot pass.'
    $resource.ApprovedVersions = ''
    $badManifest = Join-Path $root 'dbatools\2.1.0\dbatools.psd1'
    Set-Content -LiteralPath $badManifest -Value "@{ ModuleVersion = (throw 'manifest executed') }"
    $payload = $resource.Get().Reasons[0].Phrase | ConvertFrom-Json
    Assert-Audit (-not $payload.complete -and -not $resource.Test()) 'Invalid/executable metadata must fail explicitly.'
    Set-Content -LiteralPath $badManifest -Value "@{ ModuleVersion = '2.1.0' }"
    for ($i = 0; $i -lt 32; $i++) { Write-Manifest $root 'dbatools' "3.0.$i" }
    $payload = $resource.Get().Reasons[0].Phrase | ConvertFrom-Json
    Assert-Audit (-not $payload.complete) 'Directory budget must reject incomplete coverage.'
    $blocked = $false
    try { $resource.Set() } catch { $blocked = $_.Exception.Message -match 'mutation is prohibited' }
    Assert-Audit $blocked 'Set must be prohibited.'
    Assert-Audit (-not (Get-Module dbatools)) 'Audit must not import dbatools.'
    'PASS: source-only metadata audit, versions, scope, invalid data, directory bound and prohibited Set.'
} finally {
    $env:ProgramFiles = $originalProgramFiles
    if (Test-Path -LiteralPath $fixture) { Remove-Item -LiteralPath $fixture -Recurse -Force }
}
