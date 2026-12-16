param([string]$EvidenceUri)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$runId = '__RUN_ID__'
$target = @{resourceId='__ENGINE_RESOURCE_ID__';serverResourceId='__MACHINE_RESOURCE_ID__';server='__SOURCE_HOST__';instance='MSSQLSERVER'}
$packages = @(
    @{name='dbatools.library';version='2025.8.5';sha256='02579a96ee3d2fd4c37b134ecad2ef270d05d04f83aa01149790c7fd7f12bb01'},
    @{name='dbatools';version='2.5.5';sha256='a897bbdf146f1190b4239b28647aa96539569f71fc41eb4bb5ff99b9be678b1b'}
)
$feed = 'https://ms-feed-25.pkgs.visualstudio.com/6f084628-a36d-42cb-934d-057357e379dc/_packaging/c7e286aa-df52-4a0c-b32e-1806fded4a16/nuget/v3/flat2/'
$phase = 'identity'
$stage = $null
$observation = @{
    schemaVersion=1;status='failed';modules=@();SQLExecuted=$false
    requestedAtUtc=[DateTime]::UtcNow.ToString('o')
    limitations='Approved host-level installation and exact-version import only. No SQL authentication, command compatibility, upgrade readiness or all-user inventory is established.'
}
function SafeDirectory([string]$path) {
    $current = $path
    while ($current) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Module or staging directory is not an ordinary local directory.'
            }
        }
        $parent = Split-Path -Path $current -Parent
        if ($parent -eq $current) { break }
        $current = $parent
    }
}
function VerifyPublisher([string]$path) {
    $signature = Get-AuthenticodeSignature -LiteralPath $path
    if ($signature.Status -ne 'Valid' -or
        $signature.SignerCertificate.Subject -notmatch '(?:^|,\s*)O=dbatools(?:,|$)') {
        throw 'Exact module entry point lacks a valid dbatools publisher signature.'
    }
    return @{status='Valid';publisher=$signature.SignerCertificate.Subject;thumbprint=$signature.SignerCertificate.Thumbprint}
}
function ExpandPinnedPackage([string]$archive, [string]$destination) {
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        if ($zip.Entries.Count -gt 12000) { throw 'Package entry bound exceeded.' }
        $total = 0L
        $paths = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($entry in $zip.Entries) {
            $relative = $entry.FullName.Replace('/', '\')
            if (-not $relative -or $relative.StartsWith('\') -or $relative.Contains(':') -or
                @($relative.Split('\') | Where-Object { $_ -in @('.','..') -or $_ -match '[. ]$' }).Count -or
                -not $paths.Add($relative) -or $entry.Length -gt 300MB) {
                throw 'Unsafe or duplicate package entry.'
            }
            $total += $entry.Length
            if ($total -gt 2GB) { throw 'Uncompressed package exceeds its bound.' }
            $output = Join-Path $destination $relative
            if ($relative.EndsWith('\')) { $null = New-Item -ItemType Directory -Path $output -Force; continue }
            $null = New-Item -ItemType Directory -Path (Split-Path $output -Parent) -Force
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $output, $false)
        }
    } finally { $zip.Dispose() }
}
try {
    $metadata = Invoke-RestMethod -Uri 'http://localhost:40342/metadata/instance?api-version=2020-06-01' -Headers @{Metadata='true'} -TimeoutSec 30
    if ($metadata.compute.resourceId -ine $target.serverResourceId -or $env:COMPUTERNAME -ine $target.server -or
        '__SELECTED_TARGET__' -ne 'true' -or $runId -notmatch '^[a-f0-9]{32}$') {
        throw 'Exact selected Arc machine and local Windows identity must agree.'
    }
    if (-not [Security.Principal.WindowsIdentity]::GetCurrent().IsSystem -or
        -not [Environment]::Is64BitProcess -or $PSVersionTable.PSEdition -ne 'Desktop' -or
        $PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -lt 1) {
        throw 'Installation requires the approved Arc LocalSystem Windows PowerShell 5.1 x64 context.'
    }
    $observation.context = @{account='LocalSystem';runtimeVersion=$PSVersionTable.PSVersion.ToString();architecture='x64';edition='Desktop'}
    if (-not (Get-Service -Name 'MSSQLSERVER' -ErrorAction SilentlyContinue)) {
        throw 'The selected default SQL service was not found; no installation performed.'
    }
    $agent = Get-CimInstance Win32_Service -Filter "Name='WindowsAzureGuestAgent'"
    $observation.computeGuestAgent = if ($agent) { @{state=$agent.State;startMode=$agent.StartMode} } else { @{state='not-installed'} }
    $phase = 'staging'
    $moduleRoot = Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'
    $stagingRoot = Join-Path $env:ProgramData 'SqlUpgradeFactory\dbatools-install'
    SafeDirectory $moduleRoot
    SafeDirectory $stagingRoot
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($moduleRoot))
    if ($drive.AvailableFreeSpace -lt 4GB) { throw 'At least 4 GiB free space is required for bounded package staging.' }
    $stage = Join-Path $stagingRoot ([guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $stage
    @{runId=$runId;target=$target;createdAtUtc=[DateTime]::UtcNow.ToString('o')} |
        ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $stage 'owner.json') -Encoding UTF8
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $prepared = @()
    foreach ($package in $packages) {
        $phase = 'download-' + $package.name
        $uri = $feed + "$($package.name)/$($package.version)/$($package.name).$($package.version).nupkg"
        $archive = Join-Path $stage "$($package.name).nupkg"
        Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $archive -TimeoutSec 300
        if ((Get-Item -LiteralPath $archive).Length -gt 300MB -or
            (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ine $package.sha256) {
            throw 'Package bytes do not match the reviewed immutable package digest/size bound.'
        }
        $phase = 'extract-' + $package.name
        $destination = Join-Path $stage $package.name
        $null = New-Item -ItemType Directory -Path $destination
        ExpandPinnedPackage $archive $destination
        $manifest = Join-Path $destination "$($package.name).psd1"
        $data = Import-PowerShellDataFile -LiteralPath $manifest
        if ([string]$data.ModuleVersion -cne $package.version -or $data.RootModule -cne "$($package.name).psm1") {
            throw 'Extracted module identity differs from the approved release.'
        }
        $phase = 'publisher-' + $package.name
        $signature = VerifyPublisher $manifest
        $null = VerifyPublisher (Join-Path $destination $data.RootModule)
        $installPath = Join-Path (Join-Path $moduleRoot $package.name) $package.version
        SafeDirectory $installPath
        $prepared += @{package=$package;staged=$destination;installed=$installPath;manifest=$manifest;signature=$signature;source=$uri}
    }
    $phase = 'compare-existing'
    foreach ($item in $prepared) {
        $item.existing = Test-Path -LiteralPath $item.installed
        if (-not $item.existing) { continue }
        $files = @(Get-ChildItem -LiteralPath $item.staged -File -Recurse)
        $actual = @(Get-ChildItem -LiteralPath $item.installed -Force -Recurse)
        if (@($actual | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count -or
            @($actual | Where-Object { -not $_.PSIsContainer }).Count -ne $files.Count) {
            throw 'Existing exact-version directory is not identical; no overwrite is permitted.'
        }
        foreach ($file in $files) {
            $relative = $file.FullName.Substring($item.staged.Length + 1)
            $existing = Join-Path $item.installed $relative
            if (-not (Test-Path -LiteralPath $existing -PathType Leaf) -or
                (Get-FileHash -LiteralPath $existing -Algorithm SHA256).Hash -cne (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash) {
                throw 'Existing module bytes differ; preserve them and inspect before proceeding.'
            }
        }
    }
    $phase = 'install'
    @{runId=$runId;target=$target;packages=$packages;atUtc=[DateTime]::UtcNow.ToString('o');phase='before-first-module-move-no-overwrite'} |
        ConvertTo-Json -Depth 15 | Set-Content -LiteralPath (Join-Path $stage 'installation-intent.json') -Encoding UTF8
    foreach ($item in $prepared) {
        if (-not $item.existing) {
            $null = New-Item -ItemType Directory -Path (Split-Path $item.installed -Parent) -Force
            [IO.Directory]::Move($item.staged, $item.installed)
        }
        $manifest = Join-Path $item.installed "$($item.package.name).psd1"
        $null = VerifyPublisher $manifest
        $observation.modules += @{
            name=$item.package.name;version=$item.package.version;path=$manifest
            sha256=(Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash.ToLowerInvariant()
            packageSha256=$item.package.sha256;source=$item.source;signature=$item.signature
            disposition=$(if ($item.existing) { 'identical-existing-preserved' } else { 'new-version-added' })
        }
    }
    $phase = 'independent-import'
    $library = Join-Path $moduleRoot 'dbatools.library\2025.8.5\dbatools.library.psd1'
    $module = Join-Path $moduleRoot 'dbatools\2.5.5\dbatools.psd1'
    $command = @"
`$ErrorActionPreference='Stop'
try {
    Import-Module '$library' -ErrorAction Stop
    Import-Module '$module' -ErrorAction Stop
    if ((Get-Module dbatools).Version.ToString() -cne '2.5.5' -or
        (Get-Module dbatools.library).Version.ToString() -cne '2025.8.5') { throw 'Imported versions differ.' }
    Write-Output 'FACTORY_IMPORT:{"status":"passed","dbatoolsVersion":"2.5.5","libraryVersion":"2025.8.5","SQLExecuted":false}'
    exit 0
} catch { Write-Error `$_.Exception.GetType().FullName; exit 1 }
"@
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $PSHOME 'powershell.exe'
    $start.Arguments = '-NoLogo -NoProfile -NonInteractive -EncodedCommand ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($start)
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit(300000)) {
        $process.Kill()
        $process.WaitForExit()
        throw 'Exact-module non-SQL import timed out; inspect installed files before retry.'
    }
    $stdout = $stdoutTask.GetAwaiter().GetResult()
    $null = $stderrTask.GetAwaiter().GetResult()
    $match = [regex]::Match($stdout, 'FACTORY_IMPORT:(\{[^\r\n]*\})')
    if ($process.ExitCode -ne 0 -or -not $match.Success) { throw 'Independent non-SQL module import failed.' }
    $observation.importCheck = $match.Groups[1].Value | ConvertFrom-Json
    $observation.status = if (@($prepared | Where-Object { -not $_.existing }).Count) { 'installed' } else { 'already-present' }
    $phase = 'temporary-package-cleanup'
    $owner = Get-Content -LiteralPath (Join-Path $stage 'owner.json') -Raw | ConvertFrom-Json
    if ($owner.runId -cne $runId -or $owner.target.serverResourceId -ine $target.serverResourceId) {
        throw 'Staging ownership changed; temporary files require inspection.'
    }
    foreach ($item in $prepared) {
        Remove-Item -LiteralPath (Join-Path $stage "$($item.package.name).nupkg") -Force
        if ($item.existing) { Remove-Item -LiteralPath $item.staged -Recurse -Force }
    }
} catch {
    $observation.status = 'failed'
    $observation.failurePhase = $phase
    $observation.errorType = $_.Exception.GetType().FullName
    $observation.message = $_.Exception.Message
}
$observation.completedAtUtc = [DateTime]::UtcNow.ToString('o')
$evidence = @{runId=$runId;target=$target;host=$env:COMPUTERNAME;installation=$observation}
$bytes = [Text.Encoding]::UTF8.GetBytes(($evidence | ConvertTo-Json -Depth 20 -Compress))
$sha = [Security.Cryptography.SHA256]::Create()
try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
finally { $sha.Dispose() }
Invoke-WebRequest -UseBasicParsing -Uri $EvidenceUri -Method PUT -Body $bytes -Headers @{'x-ms-blob-type'='BlockBlob'} -ContentType application/json -TimeoutSec 90 | Out-Null
Write-Output ('FACTORY_JSON:' + (@{artifactSha256=$digest} | ConvertTo-Json -Compress))
