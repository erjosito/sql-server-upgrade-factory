[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $PackagePath,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string] $ExpectedSha256,
    [Parameter(Mandatory)][string] $OutputPath,
    [switch] $IsolatedSystemTest,
    [string] $ExpectedComputerName,
    [string] $ModulePath
)
$ErrorActionPreference = 'Stop'
function Assert-Package($Condition, [string] $Message) {
    if (-not $Condition) { throw $Message }
}
Assert-Package (-not (Test-Path -LiteralPath $OutputPath)) 'OutputPath must not already exist.'
$PackagePath = (Resolve-Path -LiteralPath $PackagePath).ProviderPath
Assert-Package ((Get-FileHash -LiteralPath $PackagePath -Algorithm SHA256).Hash -eq $ExpectedSha256) 'Package SHA256 mismatch.'
$zip = [IO.Compression.ZipFile]::OpenRead($PackagePath)
try {
    Assert-Package (($zip.Entries | Measure-Object Length -Sum).Sum -le 100MB) 'Package exceeds the uncompressed 100 MiB limit.'
    $names = @($zip.Entries.FullName)
    Assert-Package (@($names | Select-Object -Unique).Count -eq $names.Count) 'Duplicate ZIP entries.'
    foreach ($name in $names) {
        Assert-Package ($name -notmatch '(^[/\\]|(^|[/\\])\.\.([/\\]|$)|:|\\)') 'Unsafe ZIP entry.'
        Assert-Package ($name -match '^(Modules/SqlUpgradeAudit/|SqlUpgradeDbatoolsAudit\.(mof|metaconfig\.json|cat)$)') 'Unexpected package content.'
    }
    foreach ($required in @('SqlUpgradeDbatoolsAudit.mof', 'SqlUpgradeDbatoolsAudit.metaconfig.json',
                            'Modules/SqlUpgradeAudit/SqlUpgradeAudit.psd1', 'Modules/SqlUpgradeAudit/SqlUpgradeAudit.psm1')) {
        Assert-Package ($required -in $names) "Missing required package entry: $required"
    }
    $reader = [IO.StreamReader]::new($zip.GetEntry('SqlUpgradeDbatoolsAudit.metaconfig.json').Open())
    try { $meta = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    Assert-Package ($meta.Type -ceq 'Audit' -and $meta.Version -eq '1.0.0') 'Unexpected package mode/version.'
    $reader = [IO.StreamReader]::new($zip.GetEntry('SqlUpgradeDbatoolsAudit.mof').Open())
    try { $mof = $reader.ReadToEnd() } finally { $reader.Dispose() }
    Assert-Package ($mof -match 'instance of DbatoolsPresence' -and $mof -match 'ModuleVersion = "1.0.0"') 'Audit resource missing from compiled MOF.'
    Assert-Package ($mof -notmatch 'SourceInfo|GenerationHost|GeneratedBy|GenerationDate|Author\s*=') 'Authoring-host metadata leaked into package.'
} finally { $zip.Dispose() }
if (-not $IsolatedSystemTest) {
    $null = New-Item -ItemType Directory -Path $OutputPath
    @{ sha256 = $ExpectedSha256; structuralValidation = 'passed'; guestValidation = 'not-run' } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutputPath 'qualification.json')
    return
}
Assert-Package ($IsWindows -and $env:COMPUTERNAME -ceq $ExpectedComputerName -and $ExpectedComputerName) 'Explicit isolated Windows host identity required.'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
try { Assert-Package $identity.IsSystem 'Package qualification must run as LocalSystem on a disposable/protected host.' }
finally { $identity.Dispose() }
$roots = @((Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'), (Join-Path $env:ProgramFiles 'PowerShell\Modules'))
foreach ($root in $roots) {
    if (Test-Path -LiteralPath $root) {
        Assert-Package (-not ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) 'Module root must not be a reparse point.'
    }
    foreach ($name in @('dbatools', 'dbatools.library')) {
        Assert-Package (-not (Test-Path -LiteralPath (Join-Path $root $name))) 'Pre-existing dbatools metadata: use a clean isolated host. Nothing will be replaced.'
    }
}
if ($ModulePath) { $env:PSModulePath = "$ModulePath;$env:PSModulePath" }
Import-Module GuestConfiguration -RequiredVersion 4.12.0
$null = New-Item -ItemType Directory -Path $OutputPath
$owner = [guid]::NewGuid().ToString()
$fixtureRoot = $roots[1]
$owned = @()
$results = [Collections.Generic.List[object]]::new()
$passed = $false
function Clear-Fixtures {
    foreach ($path in $script:owned) {
        $marker = Join-Path $path '.sql-audit-fixture'
        Assert-Package ((Get-Content -LiteralPath $marker -Raw).Trim() -ceq $owner) 'Fixture ownership changed; cleanup blocked.'
        Remove-Item -LiteralPath $path -Recurse -Force
    }
    $script:owned = @()
}
function Add-Fixture([string] $Name, [string] $Version, [switch] $Invalid) {
    $module = Join-Path $fixtureRoot $Name
    if ($module -notin $script:owned) {
        Assert-Package (-not (Test-Path -LiteralPath $module)) 'Unexpected module appeared; refusing fixture overwrite.'
        $null = New-Item -ItemType Directory -Path $module
        Set-Content -LiteralPath (Join-Path $module '.sql-audit-fixture') -Value $owner
        $script:owned += $module
    }
    $directory = Join-Path $module $Version
    $null = New-Item -ItemType Directory -Path $directory
    $content = if ($Invalid) { "@{ModuleVersion=(throw 'must not execute')}" } else { "@{ModuleVersion='$Version'}" }
    Set-Content -LiteralPath (Join-Path $directory "$Name.psd1") -Value $content
}
function Test-Observation([string] $Name, [bool] $Complete, [string[]] $Versions, [bool] $Compliant) {
    $parameter = @{
        ResourceType = 'DbatoolsPresence'; ResourceId = 'DbatoolsPresence'
        ResourcePropertyName = 'ApprovedVersions'; ResourcePropertyValue = '2.5.0'
    }
    $result = Get-GuestConfigurationPackageComplianceStatus -Path $PackagePath -Parameter @($parameter)
    $result | ConvertTo-Json -Depth 30 | Set-Content -LiteralPath (Join-Path $OutputPath "$Name.json")
    $reasons = @($result.resources | ForEach-Object { $_.reasons } | Where-Object {
        $_.code -ceq 'DbatoolsPresence:DbatoolsPresence:ObservationV1'
    })
    Assert-Package ($reasons.Count -eq 1) "$Name did not return exactly one actual custom observation."
    $observation = $reasons[0].phrase | ConvertFrom-Json
    Assert-Package ($observation.schemaVersion -eq '1' -and $observation.packageVersion -eq '1.0.0') "$Name returned an unsupported observation."
    Assert-Package ($observation.account -ceq 'LocalSystem' -and $observation.architecture -ceq 'x64') "$Name ran in the wrong context."
    Assert-Package ($observation.complete -eq $Complete) "$Name collection completeness mismatch."
    Assert-Package ((@($observation.versions | Sort-Object) -join ',') -ceq (@($Versions | Sort-Object) -join ',')) "$Name reported incorrect versions."
    Assert-Package ($result.complianceStatus -is [bool] -and $result.complianceStatus -eq $Compliant) "$Name compliance mismatch."
    Assert-Package (-not (Get-Module dbatools,dbatools.library)) 'Qualification imported a fixture.'
    $script:results.Add(@{ scenario = $Name; passed = $true; observation = $observation })
}
try {
    Test-Observation 'absent-in-scope' $true @() $false
    Add-Fixture 'dbatools' '2.5.0'
    Test-Observation 'missing-dependency' $true @('2.5.0') $false
    Add-Fixture 'dbatools.library' '2025.1.1'
    Add-Fixture 'dbatools' '2.1.0'
    Test-Observation 'multiple-approved-versions' $true @('2.1.0', '2.5.0') $true
    Clear-Fixtures
    Add-Fixture 'dbatools' '9.0.0'
    Add-Fixture 'dbatools.library' '2025.1.1'
    Test-Observation 'version-not-qualified' $true @('9.0.0') $false
    Clear-Fixtures
    Add-Fixture 'dbatools' '2.5.0' -Invalid
    Test-Observation 'invalid-manifest' $false @() $false
    Clear-Fixtures
    for ($i = 0; $i -lt 33; $i++) { Add-Fixture 'dbatools' "3.0.$i" }
    Test-Observation 'directory-bound' $false @() $false
    $passed = $true
} finally {
    Clear-Fixtures
    @{ sha256 = $ExpectedSha256; structuralValidation = 'passed'; guestValidation = if ($passed) { 'passed' } else { 'failed' }
       scenarios = @($results.ToArray()); syntheticMetadataOnly = $true } |
        ConvertTo-Json -Depth 15 | Set-Content -LiteralPath (Join-Path $OutputPath 'qualification.json')
}
