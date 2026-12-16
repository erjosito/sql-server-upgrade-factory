param([string]$EvidenceUri)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$runId = '__RUN_ID__'
$target = @{resourceId='__ENGINE_RESOURCE_ID__';serverResourceId='__MACHINE_RESOURCE_ID__';server='__SOURCE_HOST__';instance='MSSQLSERVER'}
$destination = [Uri]$EvidenceUri
if ($destination.Scheme -ne 'https' -or $destination.Host -ne '__STORAGE_ACCOUNT__.blob.core.windows.net' -or
    -not $destination.AbsolutePath.StartsWith("/factory-evidence/$runId/factory-engine-") -or
    -not $destination.AbsolutePath.EndsWith('.json')) {
    throw 'Invalid private evidence destination.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$result = @{
    runId=$runId;target=$target;operation='dbatools-assessment';startedAt=[DateTime]::UtcNow.ToString('o')
    status='runtime_failed';modules=@()
    runtime=@{account=$identity.Name;sid=$identity.User.Value;psVersion=('{0}.{1}' -f $PSVersionTable.PSVersion.Major,$PSVersionTable.PSVersion.Minor)
        fullPSVersion=$PSVersionTable.PSVersion.ToString();is64Bit=[Environment]::Is64BitProcess
        executable=[Diagnostics.Process]::GetCurrentProcess().MainModule.FileName;computerName=$env:COMPUTERNAME}
    connection=@{transport='Local named pipe';endpoint='np:\\.\pipe\sql\query';database='master'
        integratedAuthentication=$true;encrypt=$true;trustServerCertificate=$true
        scope='Connection object only; no persisted dbatools configuration or global TLS changes'}
}
$phase = 'runtime'
$connection = $null
try {
    if ($result.runtime.sid -ne 'S-1-5-18' -or $result.runtime.psVersion -ne '5.1' -or
        -not $result.runtime.is64Bit -or $PSVersionTable.PSEdition -ne 'Desktop') {
        throw 'Requires Windows PowerShell 5.1 x64 LocalSystem.'
    }
    $phase = 'identity'
    $metadata = Invoke-RestMethod -Uri 'http://localhost:40342/metadata/instance?api-version=2020-06-01' -Headers @{Metadata='true'} -TimeoutSec 20
    if ($metadata.compute.resourceId -ne $target.serverResourceId -or $env:COMPUTERNAME -ne $target.server) {
        throw 'Selected Arc target differs from local metadata or Windows identity.'
    }
    $phase = 'import'
    foreach ($pin in @(
        @{name='dbatools.library';version='2025.8.5';manifestHash='a786c374fe9074dc68e540709251916d2c801c8dd6bf3728008a2eec236287f5';entrypointHash='63aa012d17a890223e9dd9def1a33d2a2c9280ecd89718bb70b3184a5410eb8d'},
        @{name='dbatools';version='2.5.5';manifestHash='5945df2361cad6a638704c77e78eeab26f0163ab179461f22195b6b1ea05e3f3';entrypointHash='002f6608eadf67096eb0fc0d01f31545fc0ffbfcb6c59a2c9385ded91f41aa4d'}
    )) {
        $root = "C:\Program Files\WindowsPowerShell\Modules\$($pin.name)\$($pin.version)"
        foreach ($directory in @("C:\Program Files\WindowsPowerShell\Modules", (Split-Path $root), $root)) {
            if (((Get-Item -LiteralPath $directory).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw 'Pinned module directories must not be reparse points.'
            }
        }
        $manifest = Join-Path $root "$($pin.name).psd1"
        $entrypoint = Join-Path $root "$($pin.name).psm1"
        $module = @{name=$pin.name;version=$pin.version;manifest=$manifest;signatureStatus='NotVerified'}
        $result.modules += $module
        if (@(Get-Module -Name $pin.name).Count -ne 0) { throw 'A pinned module is already loaded; refusing ambiguous import.' }
        $files = @(Get-ChildItem -LiteralPath $root -File -Recurse | Sort-Object FullName)
        if (@(Get-ChildItem -LiteralPath $root -Directory -Recurse |
                Where-Object { ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 }).Count -ne 0) {
            throw 'Module source contains a directory reparse point.'
        }
        if (-not (Test-Path -LiteralPath $manifest) -or -not (Test-Path -LiteralPath $entrypoint) -or
            $files.Count -eq 0 -or $files.Count -gt 10000) {
            throw 'Exact pinned module source is missing or exceeds its bound.'
        }
        foreach ($module in $result.modules) {
            $loaded = @(Get-Module -Name $module.name)
            if ($loaded.Count -ne 1 -or $loaded[0].Version.ToString() -ne $module.version -or
                $loaded[0].ModuleBase -ne (Split-Path $module.manifest)) {
                throw 'A dependency changed after exact-version imports.'
            }
        }
        $fingerprints = New-Object 'System.Collections.Generic.List[string]'
        $signed = 0
        foreach ($file in $files) {
            if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Module source contains a reparse point.' }
            $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            $fingerprints.Add(($file.FullName.Substring($root.Length) + ':' + $hash))
            if ($file.FullName -eq $manifest -or $file.FullName -eq $entrypoint) {
                $expectedHash = if ($file.FullName -eq $manifest) { $pin.manifestHash } else { $pin.entrypointHash }
                if ($hash -ne $expectedHash) { throw 'Signed entrypoint differs from the exact pinned package.' }
                $signature = Get-AuthenticodeSignature -LiteralPath $file.FullName
                if ($signature.Status -ne 'Valid' -or
                    $signature.SignerCertificate.Thumbprint -ne '33C788A6A72BEEF315CF9C10FF093048A9608B72') {
                    throw "Pinned module Authenticode validation failed: $($signature.Status)."
                }
                $signed++
            }
        }
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $module.sourceSha256 = ([BitConverter]::ToString($sha.ComputeHash(
                [Text.Encoding]::UTF8.GetBytes(($fingerprints -join "`n"))))).Replace('-','').ToLowerInvariant()
        } finally { $sha.Dispose() }
        $module.fileCount = $files.Count
        if ($signed -ne 2) { throw 'Both pinned manifest and root module signatures are required.' }
        $module.signedFileCount = $signed
        $module.signatureStatus = 'Valid'
        $manifestSignature = Get-AuthenticodeSignature -LiteralPath $manifest
        $module.signerThumbprint = $manifestSignature.SignerCertificate.Thumbprint
        $manifestData = Import-PowerShellDataFile -LiteralPath $manifest
        if ([string]$manifestData.ModuleVersion -ne $pin.version -or $manifestData.RootModule -ne "$($pin.name).psm1") {
            throw 'Pinned manifest version or root module differs.'
        }
        Import-Module -Name $manifest -Force -ErrorAction Stop
        $loaded = @(Get-Module -Name $pin.name)
        if ($loaded.Count -ne 1 -or $loaded[0].Version.ToString() -ne $pin.version -or $loaded[0].ModuleBase -ne $root) {
            throw 'Imported module path or version differs from the exact pin.'
        }
        $module.loadedPath = $loaded[0].Path
        $module.loadedVersion = $loaded[0].Version.ToString()
    }
    $phase = 'sql'
    $command = Get-Command -Name Invoke-DbaQuery -Module dbatools -ErrorAction Stop
    if ($command.Module.Version.ToString() -ne '2.5.5') { throw 'Unexpected SQL command module.' }
    $query = "SELECT CONVERT(nvarchar(128),SERVERPROPERTY('ServerName')) AS serverName,CONVERT(nvarchar(128),SERVERPROPERTY('MachineName')) AS machineName,CONVERT(nvarchar(128),SERVERPROPERTY('InstanceName')) AS instanceName,CONVERT(nvarchar(128),SERVERPROPERTY('ProductVersion')) AS version,CONVERT(nvarchar(128),SERVERPROPERTY('Edition')) AS edition"
    $result.command = @{name='Invoke-DbaQuery';moduleVersion=$command.Module.Version.ToString();source=$command.Module.Path
        query=$query;enableException=$true;queryTimeoutSeconds=30;queryAttempted=$false}
    $result.connection.connectCommand = 'Connect-DbaInstance -SqlInstance np:\\.\pipe\sql\query -Database master -EncryptConnection -TrustServerCertificate -ConnectTimeout 15 -EnableException'
    $result.connection.startedAt = [DateTime]::UtcNow.ToString('o')
    $connection = Connect-DbaInstance -SqlInstance 'np:\\.\pipe\sql\query' -Database master -EncryptConnection -TrustServerCertificate -ConnectTimeout 15 -EnableException
    $result.command.queryAttempted = $true
    $result.command.startedAt = [DateTime]::UtcNow.ToString('o')
    $rows = @(Invoke-DbaQuery -SqlInstance $connection -Database master -Query $query -QueryTimeout 30 -EnableException)
    $result.command.completedAt = [DateTime]::UtcNow.ToString('o')
    if ($rows.Count -ne 1) { throw 'The identity query did not return exactly one row.' }
    $row = $rows[0]
    $instance = if ($row.instanceName -is [DBNull]) { $null } else { $row.instanceName }
    $result.sql = @{serverName=[string]$row.serverName;machineName=[string]$row.machineName;instanceName=$instance
        version=[string]$row.version;edition=[string]$row.edition;queriedAt=[DateTime]::UtcNow.ToString('o')}
    $phase = 'identity'
    if ($result.sql.machineName -ne $target.server -or $result.sql.serverName -ne $target.server -or $null -ne $instance -or
        $result.sql.version -notmatch '^\d+\.\d+\.\d+\.\d+$' -or -not $result.sql.edition) {
        throw 'SQL SERVERPROPERTY identity differs from the selected default instance.'
    }
    $result.status = 'observed'
} catch {
    $result.status = switch ($phase) { 'import' {'import_failed'} 'sql' {'sql_failed'} 'identity' {'identity_failed'} default {'runtime_failed'} }
    $result.error = @{phase=$phase;type=$_.Exception.GetType().FullName
        message=([string]$_.Exception.Message).Substring(0,[Math]::Min(800,([string]$_.Exception.Message).Length))}
} finally {
    if ($null -ne $connection) { try { $connection.ConnectionContext.Disconnect() } catch {} }
}
$result.finishedAt = [DateTime]::UtcNow.ToString('o')
$bytes = [Text.Encoding]::UTF8.GetBytes(($result | ConvertTo-Json -Depth 12 -Compress))
if ($bytes.Length -gt 65536) { throw 'Evidence exceeds the fixed output bound.' }
$sha = [Security.Cryptography.SHA256]::Create()
try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
finally { $sha.Dispose() }
$null = Invoke-WebRequest -UseBasicParsing -Uri $EvidenceUri -Method Put -Body $bytes -Headers @{'x-ms-blob-type'='BlockBlob';'If-None-Match'='*'} -ContentType 'application/json' -TimeoutSec 30
Write-Output ('FACTORY_JSON:' + (@{artifactSha256=$digest} | ConvertTo-Json -Compress))
