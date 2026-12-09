param([string]$EvidenceUri)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$runId = '__RUN_ID__'
$selectedTarget = '__SELECTED_TARGET__' -eq 'true'
$target = @{resourceId='__ENGINE_RESOURCE_ID__';serverResourceId='__MACHINE_RESOURCE_ID__';server='__SOURCE_HOST__';instance='MSSQLSERVER'}
if ($selectedTarget) {
    $metadata = Invoke-RestMethod -Uri 'http://localhost:40342/metadata/instance?api-version=2020-06-01' -Headers @{Metadata='true'} -TimeoutSec 30
    if ($metadata.compute.resourceId -ne $target.serverResourceId -or $env:COMPUTERNAME -ne $target.server) {
        throw 'Selected Arc machine identity does not match local guest metadata and Windows host.'
    }
} else {
$owner = Get-Content -LiteralPath 'C:\ProgramData\SqlUpgradeFactory\owned-lab.json' -Raw | ConvertFrom-Json
if ($env:COMPUTERNAME -ne '__SOURCE_HOST__' -or $owner.machine -ne '__SOURCE_HOST__' -or
    $owner.factoryOwner -ne '__OWNER_ID__') {
    throw 'Postmortem is restricted to the disposable owned pilot.'
}
}
$destination = [Uri]$EvidenceUri
if ($destination.Scheme -ne 'https' -or $destination.Host -ne '__STORAGE_ACCOUNT__.blob.core.windows.net' -or
    -not $destination.AbsolutePath.StartsWith("/factory-evidence/$runId/diagnostics/")) {
    throw 'Postmortem evidence requires the owned private destination.'
}
$started = [DateTime]::UtcNow.ToString('o')
$script:logBytes = 0
$script:budgetTruncated = $false
$collectionErrors = New-Object 'System.Collections.Generic.List[object]'
function ProbeFailure([string]$probe, $failure) {
    $info = @{probe=$probe;status='error';errorType=$failure.Exception.GetType().FullName}
    $collectionErrors.Add($info)
    return $info
}
function SafeLines([object[]]$lines, [int]$limit) {
    $redacted = 0
    $truncated = $lines.Count -gt $limit
    $safe = @(
        foreach ($line in @($lines | Select-Object -Last $limit)) {
            if ($line -match '(?i)password|pwd|token|secret|sig\s*=|sv=|skoid|sktid|authorization|protected.?parameters|command.?line|product.?key|\bpid\s*=') {
                $redacted++
                continue
            }
            $value = [string]$line
            if ($value.Length -gt 1024) { $value = $value.Substring(0,1024); $truncated = $true }
            while ([Text.Encoding]::UTF8.GetByteCount($value) -gt 1024) {
                $value = $value.Substring(0,[Math]::Max(0,$value.Length-64))
                $truncated = $true
            }
            $length = [Text.Encoding]::UTF8.GetByteCount($value)
            if ($script:logBytes + $length -gt 131072) { $script:budgetTruncated = $true; break }
            $script:logBytes += $length
            $value
        }
    )
    return @{lines=$safe;redactedLineCount=$redacted;truncated=$truncated}
}
function Window([IO.FileInfo]$file, [int]$maximum, [bool]$tail) {
    $file.Refresh()
    $size = $file.Length
    $mtime = $file.LastWriteTimeUtc.ToString('o')
    $offset = 0L
    if ($tail) { $offset = [Math]::Max(0L,$size-$maximum) }
    $length = [int][Math]::Min($maximum,$size-$offset)
    $bytes = New-Object byte[] $length
    $stream = [IO.File]::Open($file.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
    try {
        $null = $stream.Seek($offset,[IO.SeekOrigin]::Begin)
        $count = 0
        while ($count -lt $length) {
            $read = $stream.Read($bytes,$count,$length-$count)
            if ($read -eq 0) { break }
            $count += $read
        }
    } finally { $stream.Dispose() }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes,0,$count))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $file.Refresh()
    return @{
        text=[Text.Encoding]::UTF8.GetString($bytes,0,$count)
        metadata=@{path=$file.FullName;bytes=$size;modifiedAt=$mtime;capturedAt=[DateTime]::UtcNow.ToString('o')
            byteOffset=$offset;capturedBytes=$count;rawWindowSha256=$digest
            fingerprintScope='Captured raw byte window only, not the complete file'
            fileWindowTruncated=($offset -gt 0 -or $count -lt $size)
            sourceChangedDuringCapture=($file.Length -ne $size -or $file.LastWriteTimeUtc.ToString('o') -ne $mtime)}
    }
}
$root = 'C:\Program Files\Microsoft SQL Server\160\Setup Bootstrap\Log'
$summary = $null
$detail = $null
$summaryResult = @{status='missing';reason='SQL160 overall Summary.txt was not available at the fixed log location'}
$detailResult = @{status='missing';reason='SQL160 Detail.txt was not available in the ten latest setup directories'}
try {
    $path = Join-Path $root 'Summary.txt'
    if (Test-Path -LiteralPath $path -ErrorAction Stop) { $summary = Get-Item -LiteralPath $path -ErrorAction Stop }
} catch { $summaryResult = @{status='error';error=(ProbeFailure 'summary-discovery' $_)} }
try {
    if (Test-Path -LiteralPath $root -ErrorAction Stop) {
        $directories = @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction Stop |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 10)
        foreach ($directory in $directories) {
            $candidate = Join-Path $directory.FullName 'Detail.txt'
            if (Test-Path -LiteralPath $candidate -ErrorAction Stop) { $detail = Get-Item -LiteralPath $candidate -ErrorAction Stop; break }
        }
    }
} catch { $detailResult = @{status='error';error=(ProbeFailure 'detail-discovery' $_)} }
if ($summary) {
    try {
        $window = Window $summary 16384 $false
        $allLines = @($window.text -split '\r?\n')
        $lines = @($allLines | Select-Object -First 25)
        $summaryResult = @{status='captured';metadata=$window.metadata;header=(SafeLines $lines 25)}
        if ($allLines.Count -gt 25) { $summaryResult.header.truncated = $true }
    } catch { $summaryResult = @{status='error';path=$summary.FullName;error=(ProbeFailure 'summary-read' $_)} }
}
if ($detail) {
    try {
        $window = Window $detail 98304 $true
        $lines = @($window.text -split '\r?\n')
        $matches = @($lines | Where-Object {$_ -match '(?i)final result|exit code|return code|error|reboot|restart|exception|completed'})
        $detailResult = @{status='captured';metadata=$window.metadata;tail=(SafeLines $lines 80);matches=(SafeLines $matches 20)}
    } catch { $detailResult = @{status='error';path=$detail.FullName;error=(ProbeFailure 'detail-read' $_)} }
}
foreach ($entry in @(@{name='summary';value=$summaryResult},@{name='detail';value=$detailResult})) {
    if ($entry.value.status -eq 'missing') { $collectionErrors.Add(@{probe=$entry.name;status='missing';reason=$entry.value.reason}) }
}
$processes = @()
$processProbe = @{status='observed'}
try {
    $processes = @(Get-CimInstance Win32_Process -Property Name,ProcessId,ParentProcessId,CreationDate,KernelModeTime,UserModeTime -ErrorAction Stop |
        Where-Object {$_.Name -match '^(setup|setup100|msiexec|powershell|pwsh|sqlservr|sqlagent|sqlceip|sqlsqm|.*telemetry.*|WerFault|RunCommandHandler)(\.exe)?$'} |
        Select-Object -First 64 | ForEach-Object {
            @{name=$_.Name;pid=$_.ProcessId;parentPid=$_.ParentProcessId
              startedAt=$_.CreationDate.ToUniversalTime().ToString('o')
              cpuSeconds=([double]$_.KernelModeTime+[double]$_.UserModeTime)/10000000}
        })
} catch { $processProbe = ProbeFailure 'process-metadata' $_ }
$services = @(
    foreach ($name in @('MSSQLSERVER','SQLSERVERAGENT')) {
        try {
            $service = Get-Service -Name $name -ErrorAction Stop
            @{name=$name;status=$service.Status.ToString()}
        } catch { @{name=$name;status='error';error=(ProbeFailure "service-$name" $_)} }
    }
)
$boot = $null
$bootProbe = @{status='observed'}
try { $boot = (Get-CimInstance Win32_OperatingSystem -Property LastBootUpTime -ErrorAction Stop).LastBootUpTime.ToUniversalTime().ToString('o') }
catch { $bootProbe = ProbeFailure 'boot-state' $_ }
$installerProbe = @{status='unknown';count=$null}
try {
    $installers = @(Get-Process -ErrorAction Stop | Where-Object {$_.ProcessName -in @('setup','setup100','msiexec')})
    $installerProbe = @{status='observed';count=$installers.Count;observedAt=[DateTime]::UtcNow.ToString('o')}
} catch { $installerProbe = ProbeFailure 'installer-absence' $_ }
$sql = @{status='skipped';reason='Probe errors, installer presence, or Engine readiness do not permit an optional SQL observation'}
$engineRunning = @($services | Where-Object {$_.name -eq 'MSSQLSERVER' -and $_.status -eq 'Running'}).Count -eq 1
if ($collectionErrors.Count -eq 0 -and $installerProbe.status -eq 'observed' -and $installerProbe.count -eq 0 -and $engineRunning) {
    $connection = New-Object System.Data.SqlClient.SqlConnection 'Server=np:\\.\pipe\sql\query;Database=master;Integrated Security=True;Encrypt=True;TrustServerCertificate=True;Connect Timeout=5'
    try {
        $connection.Open()
        $command = $connection.CreateCommand()
        $command.CommandTimeout = 5
        $command.CommandText = "SELECT CONVERT(varchar(40),SERVERPROPERTY('ProductVersion')),CONVERT(int,SERVERPROPERTY('ProductMajorVersion')),CONVERT(varchar(100),SERVERPROPERTY('Edition'))"
        $reader = $command.ExecuteReader()
        if (-not $reader.Read()) { throw 'Version SELECT returned no row' }
        $sql = @{status='observed';version=$reader.GetString(0);major=$reader.GetInt32(1);edition=$reader.GetString(2)}
        $reader.Close()
    } catch {
        $sql = @{status='error';error=(ProbeFailure 'sql-version' $_);reason='Bounded version observation failed; no retry'}
    } finally { $connection.Dispose() }
}
$result = @{
    schemaVersion=1;scope='Read-only postmortem, not Upgrade or validation acceptance';runId=$runId
    observedAt=$started;finishedAt=[DateTime]::UtcNow.ToString('o');host=$env:COMPUTERNAME
    summary=$summaryResult;detail=$detailResult;processes=$processes;services=$services;bootTime=$boot
    processProbe=$processProbe;bootProbe=$bootProbe;installerProbe=$installerProbe
    sql=$sql;installerCountBeforeSql=$installerProbe.count;collectionErrors=@($collectionErrors.ToArray())
    captureStatus=$(if ($collectionErrors.Count -gt 0) {'partial'} else {'complete'})
    logContentUtf8Bytes=$script:logBytes;logContentLimitBytes=131072;budgetTruncated=$script:budgetTruncated
}
if ($selectedTarget) { $result.target = $target }
$bytes = [Text.Encoding]::UTF8.GetBytes(($result | ConvertTo-Json -Depth 15 -Compress))
$sha = [Security.Cryptography.SHA256]::Create()
try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
finally { $sha.Dispose() }
try {
    $null = Invoke-WebRequest -UseBasicParsing -Method Put -Uri $EvidenceUri -Body $bytes -ContentType 'application/json' -Headers @{'x-ms-blob-type'='BlockBlob';'If-None-Match'='*'} -TimeoutSec 15
} catch {
    $status = 'unavailable'
    if ($_.Exception.Response -and $_.Exception.Response.StatusCode) { $status = [int]$_.Exception.Response.StatusCode }
    throw "Private postmortem evidence upload failed (HTTP $status); no successful collection is recorded."
}
"FACTORY_JSON:{`"artifactSha256`":`"$digest`"}"
