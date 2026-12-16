param([Parameter(Mandatory)][string]$OutputPath)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $OutputPath) { throw 'Use a new private fixture directory.' }
$null = New-Item -ItemType Directory -Path $OutputPath
$errors = $null
$tokens = $null
$source = Join-Path $PSScriptRoot 'dbatools-install.ps1'
$ast = [Management.Automation.Language.Parser]::ParseFile($source, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Installer has syntax errors.' }
foreach ($name in @('SafeDirectory','ExpandPinnedPackage','VerifyPublisher')) {
    $definition = @($ast.FindAll({
        param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
    }, $true))
    if ($definition.Count -ne 1) { throw 'Expected one isolated installer helper.' }
    . ([scriptblock]::Create($definition[0].Extent.Text))
}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Archive([string]$path, [string[]]$names) {
    $zip = [IO.Compression.ZipFile]::Open($path, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in $names) {
            $entry = $zip.CreateEntry($name)
            $writer = [IO.StreamWriter]::new($entry.Open())
            try { $writer.Write('fixture') } finally { $writer.Dispose() }
        }
    } finally { $zip.Dispose() }
}
$safe = Join-Path $OutputPath 'safe'
$null = New-Item -ItemType Directory -Path $safe
SafeDirectory (Join-Path $safe 'not-created')
$zip = Join-Path $OutputPath 'safe.zip'
Archive $zip @('module/module.psd1', 'module/nested/data.txt')
ExpandPinnedPackage $zip $safe
if ((Get-Content -LiteralPath (Join-Path $safe 'module\nested\data.txt') -Raw) -cne 'fixture') {
    throw 'Safe package data was not preserved.'
}
$sentinel = Join-Path $safe 'module\module.psd1'
Set-Content -LiteralPath $sentinel -Value 'preserve-existing' -NoNewline
$rejected = $false
try { ExpandPinnedPackage $zip $safe } catch { $rejected = $true }
if (-not $rejected -or (Get-Content -LiteralPath $sentinel -Raw) -cne 'preserve-existing') {
    throw 'Existing extraction content was overwritten.'
}
$unsafe = @(
    @('../escape.txt'), @('..\escape.txt'), @('/rooted.txt'), @('C:\rooted.txt'),
    @('file.txt:stream'), @('trailing./file.txt'), @('module/File.txt','module/file.txt')
)
$index = 0
foreach ($names in $unsafe) {
    $index++
    $zip = Join-Path $OutputPath "unsafe-$index.zip"
    Archive $zip $names
    $destination = Join-Path $OutputPath "unsafe-$index"
    $null = New-Item -ItemType Directory -Path $destination
    $rejected = $false
    try { ExpandPinnedPackage $zip $destination } catch { $rejected = $true }
    if (-not $rejected) { throw 'Unsafe package path was accepted.' }
}
$zip = Join-Path $OutputPath 'over-entry-limit.zip'
Archive $zip @(1..12001 | ForEach-Object { "entry-$_.txt" })
$destination = Join-Path $OutputPath 'over-entry-limit'
$null = New-Item -ItemType Directory -Path $destination
$rejected = $false
try { ExpandPinnedPackage $zip $destination } catch { $rejected = $true }
if (-not $rejected -or @(Get-ChildItem -LiteralPath $destination -Force).Count) {
    throw 'Over-limit package was not rejected before extraction.'
}
$file = Join-Path $OutputPath 'not-a-directory.txt'
Set-Content -LiteralPath $file -Value 'not signed'
$rejected = $false
try { SafeDirectory $file } catch { $rejected = $true }
if (-not $rejected) { throw 'A regular file was accepted as an install directory.' }
$rejected = $false
try { VerifyPublisher $file } catch { $rejected = $true }
if (-not $rejected) { throw 'Unsigned content was accepted as a publisher-verified entry point.' }
if (Test-Path -LiteralPath (Join-Path $OutputPath 'escape.txt')) { throw 'Package escaped its extraction root.' }
Write-Output 'Installer fixtures passed: safe extraction, existing-file preservation, seven unsafe entry cases, entry bound, directory type and unsigned publisher rejection.'
