param([string]$EvidenceUri)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$operation = '__OPERATION__'
$runId = '__RUN_ID__'
$targetBuild = '__TARGET_BUILD__'
$requiresPatch = '__TARGET_REQUIRES_PATCH__' -eq 'true'
if ($targetBuild -notin @('16.0.1000.6','16.0.4325.4') -or
    $requiresPatch -ne ($targetBuild -eq '16.0.4325.4')) {
    throw 'Unsupported or inconsistent native target profile.'
}
$root = 'C:\ProgramData\SqlUpgradeFactory'
$selectedTarget = '__SELECTED_TARGET__' -eq 'true'
$target = @{resourceId='__ENGINE_RESOURCE_ID__';serverResourceId='__MACHINE_RESOURCE_ID__';server='__SOURCE_HOST__';instance='MSSQLSERVER'}
if ($selectedTarget) {
    $metadata = Invoke-RestMethod -Uri 'http://localhost:40342/metadata/instance?api-version=2020-06-01' -Headers @{Metadata='true'} -TimeoutSec 30
    if ($metadata.compute.resourceId -ne $target.serverResourceId -or $env:COMPUTERNAME -ne $target.server) {
        throw 'Selected Arc machine identity does not match local guest metadata and Windows host.'
    }
    $null = New-Item -ItemType Directory -Path $root -Force
} else {
$owner = Get-Content -LiteralPath (Join-Path $root 'owned-lab.json') -Raw | ConvertFrom-Json
if ($env:COMPUTERNAME -ne '__SOURCE_HOST__' -or $owner.machine -ne '__SOURCE_HOST__' -or
    $owner.factoryOwner -ne '__OWNER_ID__') {
    throw 'Only the disposable prototype-owned instance may be changed.'
}
}
$connection = New-Object System.Data.SqlClient.SqlConnection 'Server=np:\\.\pipe\sql\query;Database=master;Integrated Security=True;Encrypt=True;TrustServerCertificate=True;Connect Timeout=30'
function Query([string]$sql) {
    $cmd = $connection.CreateCommand()
    $cmd.CommandTimeout = 600
    $cmd.CommandText = $sql
    $table = New-Object System.Data.DataTable
    $adapter = New-Object System.Data.SqlClient.SqlDataAdapter $cmd
    $null = $adapter.Fill($table)
    return ,$table
}
function Records([string]$sql) {
    $table = Query $sql
    $rows = @(foreach ($row in $table.Rows) {
        $record = [ordered]@{}
        foreach ($column in $table.Columns) {
            $value = $row[$column.ColumnName]
            if ($value -is [DBNull]) { $value = $null }
            $record[$column.ColumnName] = $value
        }
        $record
    })
    return ,$rows
}
# __TELEMETRY_EVIDENCE__
# __COMPONENT_EVIDENCE__
function Version {
    $identity = (Query "SELECT CONVERT(varchar(40),SERVERPROPERTY('ProductVersion')) version, CONVERT(int,SERVERPROPERTY('ProductMajorVersion')) major, CONVERT(varchar(100),SERVERPROPERTY('Edition')) edition, CONVERT(varchar(100),SERVERPROPERTY('Collation')) collation, CONVERT(varchar(100),SERVERPROPERTY('ServerName')) serverName, IS_SRVROLEMEMBER('sysadmin') sysadmin, CONVERT(int,SERVERPROPERTY('IsClustered')) [clustered], CONVERT(int,SERVERPROPERTY('IsHadrEnabled')) hadr, CONVERT(nvarchar(128),SERVERPROPERTY('MachineName')) machineName, COALESCE(CONVERT(nvarchar(128),SERVERPROPERTY('InstanceName')),N'MSSQLSERVER') instanceName").Rows[0]
    if ($selectedTarget -and ($identity.machineName -ne $target.server -or $identity.instanceName -ne $target.instance)) {
        throw 'Connected SQL Engine does not match the selected host and instance.'
    }
    return $identity
}
function Baseline {
    $v = Version
    @{
        version=$v.version; major=$v.major; edition=$v.edition; collation=$v.collation; serverName=$v.serverName
        databases=(Records 'SELECT name,compatibility_level,recovery_model_desc,state_desc FROM sys.databases WHERE database_id>4 ORDER BY name')
        logins=(Records "SELECT name,type_desc,CONVERT(varchar(260),sid,1) sid,is_disabled FROM sys.server_principals WHERE type IN ('S','U','G') AND name NOT LIKE '##MS_%' ORDER BY name")
        roles=(Records 'SELECT r.name roleName,m.name memberName FROM sys.server_role_members rm JOIN sys.server_principals r ON r.principal_id=rm.role_principal_id JOIN sys.server_principals m ON m.principal_id=rm.member_principal_id ORDER BY r.name,m.name')
        jobs=(Records 'SELECT name,CONVERT(varchar(40),job_id) id,enabled FROM msdb.dbo.sysjobs ORDER BY name')
        configuration=(Records "SELECT name,CONVERT(int,value_in_use) value FROM sys.configurations WHERE name IN ('max server memory (MB)','max degree of parallelism','cost threshold for parallelism','backup compression default') ORDER BY name")
        services=(Records "SELECT servicename,startup_type_desc,status_desc,service_account FROM sys.dm_server_services WHERE servicename IN ('SQL Server (MSSQLSERVER)','SQL Server Agent (MSSQLSERVER)') ORDER BY servicename")
        linkedServers=(Records 'SELECT name,provider,data_source,catalog,is_data_access_enabled FROM sys.servers WHERE is_linked=1 ORDER BY name')
        credentials=(Records 'SELECT name,credential_identity FROM sys.credentials ORDER BY name')
        endpoints=(Records 'SELECT name,type_desc,protocol_desc,state_desc FROM sys.endpoints ORDER BY name')
        encryption=(Records 'SELECT DB_NAME(database_id) databaseName,encryption_state,key_algorithm,key_length FROM sys.dm_database_encryption_keys ORDER BY database_id')
        fixture=$(if ($selectedTarget) { @() } else { Records 'SELECT COUNT(*) orders,CONVERT(int,SUM(Amount)) total,CONVERT(varchar(64),HASHBYTES(''SHA2_256'',(SELECT OrderId,Amount FROM FactoryUpgradeDemo.dbo.Orders ORDER BY OrderId FOR JSON PATH)),2) sha256 FROM FactoryUpgradeDemo.dbo.Orders' })
        queryStore=$(if ($selectedTarget) { @() } else { Records 'SELECT actual_state_desc,desired_state_desc FROM FactoryUpgradeDemo.sys.database_query_store_options' })
    }
}
function SignedMicrosoft([string]$path) {
    $signature = Get-AuthenticodeSignature -FilePath $path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
        throw "Microsoft signature validation failed: $([IO.Path]::GetFileName($path))"
    }
}
function SetupProcess([string]$path, [string]$arguments, [string]$stdout, [string]$stderr) {
    $options = @{FilePath=$path;ArgumentList=$arguments;PassThru=$true}
    if ($stdout) { $options.RedirectStandardOutput = $stdout }
    if ($stderr) { $options.RedirectStandardError = $stderr }
    $process = Start-Process @options
    $null = $process.Handle
    # -Wait includes descendants, including services that outlive SQL Setup.
    $process.WaitForExit()
    $process.Refresh()
    return $process
}
function SetupLogs {
    @(Get-ChildItem 'C:\Program Files\Microsoft SQL Server\160\Setup Bootstrap\Log' -Filter Summary.txt -Recurse |
        Sort-Object LastWriteTime -Descending | Select-Object -First 2 | ForEach-Object {
            @{path=$_.FullName;summary=[IO.File]::ReadAllText($_.FullName)}
        })
}
function PublishEvidence([string]$uri, [byte[]]$payload) {
    for ($attempt=1; $attempt -le 3; $attempt++) {
        try {
            $null = Invoke-WebRequest -UseBasicParsing -Method Put -Uri $uri -Body $payload -ContentType 'application/json' -TimeoutSec 30 -DisableKeepAlive -Headers @{'x-ms-blob-type'='BlockBlob';'If-None-Match'='*'}
            return
        } catch {
            $status = 0
            if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
            if ($attempt -lt 3 -and ($status -eq 0 -or $status -in @(408,429,500,502,503,504))) {
                Start-Sleep -Seconds (2 * $attempt)
                continue
            }
            $transport = if ($_.Exception -is [Net.WebException]) { $_.Exception.Status.ToString() } else { $_.Exception.GetType().Name }
            throw "Private evidence upload failed (HTTP $status; attempts $attempt; transport $transport). No success is recorded."
        }
    }
}
function Download([string]$uri, [string]$destination) {
    if (Test-Path -LiteralPath $destination) { return }
    $temporary = "$destination.partial"
    if (Test-Path -LiteralPath $temporary) { throw 'Inspect the existing partial media download before proceeding.' }
    $response = $null
    $inputStream = $null
    $outputStream = $null
    try {
        $request = [Net.HttpWebRequest]::Create($uri)
        $request.Timeout = 60000
        $request.ReadWriteTimeout = 120000
        $response = $request.GetResponse()
        $inputStream = $response.GetResponseStream()
        $outputStream = [IO.File]::Create($temporary)
        $inputStream.CopyTo($outputStream)
        if ($response.ContentLength -ge 0 -and $outputStream.Length -ne $response.ContentLength) {
            throw 'The downloaded media length does not match the HTTP response.'
        }
        $outputStream.Dispose()
        $outputStream = $null
        Move-Item -LiteralPath $temporary -Destination $destination
    } catch {
        if ($outputStream) { $outputStream.Dispose(); $outputStream = $null }
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
        throw
    } finally {
        if ($outputStream) { $outputStream.Dispose() }
        if ($inputStream) { $inputStream.Dispose() }
        if ($response) { $response.Dispose() }
    }
}
function MediaSetup {
    $images = @(Get-ChildItem -LiteralPath (Join-Path $root 'Media2022') -Filter '*.iso')
    if ($images.Count -ne 1) { throw 'Exactly one SQL Server 2022 ISO is required.' }
    return $images[0].FullName
}
function Integrity {
    if ($selectedTarget) {
        $databases = Records "SELECT name,state_desc FROM sys.databases WHERE name<>'tempdb'"
        foreach ($database in $databases) {
            if ($database.state_desc -ne 'ONLINE') { throw 'All persistent databases must be ONLINE for complete backup/integrity coverage.' }
            $quoted = $database.name.Replace(']',']]')
            $issues = Records "DBCC CHECKDB ([$quoted]) WITH NO_INFOMSGS, ALL_ERRORMSGS, TABLERESULTS"
            if ($issues.Count) { throw "DBCC CHECKDB reported integrity errors in $($database.name)." }
        }
        return $true
    }
    $issues = Records 'DBCC CHECKDB ([FactoryUpgradeDemo]) WITH NO_INFOMSGS, ALL_ERRORMSGS, TABLERESULTS'
    if ($issues.Count) { throw 'DBCC CHECKDB reported integrity errors.' }
    return $true
}
try {
    if ($operation -notin @('media','resume-services','request-reboot','boot-state')) {
        $connection.Open()
        $v = Version
        if ($v.sysadmin -ne 1) { throw 'Owned lab Setup identity requires SQL sysadmin.' }
    }
    switch ($operation) {
        'caller-snapshot' {
            $result = @{version=$v.version;major=$v.major;callerSnapshot=(CallerEvidence)}
        }
        'assess' {
            $os = Get-CimInstance Win32_OperatingSystem
            $disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'"
            $pending = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
                       (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
            $externalSources = @()
            foreach ($db in (Records 'SELECT name FROM sys.databases WHERE database_id>4 AND state_desc=''ONLINE''')) {
                $quoted = $db.name.Replace(']',']]')
                $literal = $db.name.Replace("'","''")
                $externalSources += Records "SELECT N'$literal' databaseName, s.name, s.type_desc, (SELECT COUNT(*) FROM [$quoted].sys.external_tables t WHERE t.data_source_id=s.data_source_id) externalTableCount FROM [$quoted].sys.external_data_sources s"
            }
            $result = @{
                version=$v.version; major=$v.major; edition=$v.edition; sysadmin=($v.sysadmin -eq 1)
                clustered=($v.clustered -eq 1); hadr=($v.hadr -eq 1); os=$os.Caption; osBuild=[int]$os.BuildNumber
                freeGB=[Math]::Round($disk.FreeSpace/1GB,2); pendingReboot=[bool]$pending
                filesOnOsDisk=((Query "SELECT COUNT(*) n FROM sys.master_files WHERE database_id<>2 AND physical_name NOT LIKE 'C:\%'").Rows[0].n -eq 0)
                components=(Records "SELECT servicename,startup_type_desc,status_desc FROM sys.dm_server_services ORDER BY servicename")
                externalSources=@($externalSources)
                callerSnapshot=(CallerEvidence)
                componentInventory=(ComponentInventory)
                tdeCertificates=(Records 'SELECT DB_NAME(k.database_id) databaseName,k.encryption_state encryptionState,k.encryptor_type encryptorType,c.name certificateName,CONVERT(varchar(64),k.encryptor_thumbprint,2) encryptorThumbprint,c.pvt_key_last_backup_date privateKeyLastBackupDate FROM sys.dm_database_encryption_keys k LEFT JOIN master.sys.certificates c ON c.thumbprint=k.encryptor_thumbprint WHERE k.database_id>4 ORDER BY k.database_id')
            }
        }
        'baseline' {
            if ($v.major -ne 15) { throw 'A baseline must be captured on SQL Server 2019.' }
            $preUpgradeCallers = CallerEvidence
            $preUpgradeQueryStore = QueryStoreEvidence
            if (-not $selectedTarget) {
            $null = Query @'
IF DB_ID(N'FactoryUpgradeDemo') IS NOT NULL AND OBJECT_ID(N'FactoryUpgradeDemo.dbo.FactoryOwnership') IS NULL
    THROW 51000,'Existing database is not an owned factory fixture',1;
IF DB_ID(N'FactoryUpgradeDemo') IS NULL
BEGIN
    CREATE DATABASE FactoryUpgradeDemo;
END;
'@
            $null = Query @'
USE FactoryUpgradeDemo;
IF OBJECT_ID(N'dbo.FactoryOwnership') IS NULL
BEGIN
    CREATE TABLE dbo.FactoryOwnership(OwnerId varchar(36) NOT NULL);
    INSERT dbo.FactoryOwnership VALUES ('__OWNER_ID__');
    CREATE TABLE dbo.Orders(OrderId int PRIMARY KEY,Amount int NOT NULL);
    ;WITH n AS (SELECT TOP(100) ROW_NUMBER() OVER(ORDER BY (SELECT NULL)) n FROM sys.all_objects)
    INSERT dbo.Orders SELECT n,n*10 FROM n;
END;
IF (SELECT COUNT(*) FROM dbo.FactoryOwnership)<>1 OR
   (SELECT COUNT(*) FROM dbo.FactoryOwnership WHERE OwnerId='__OWNER_ID__')<>1
    THROW 51000,'Fixture ownership mismatch',1;
ALTER DATABASE FactoryUpgradeDemo SET QUERY_STORE=ON;
USE master;
IF SUSER_ID(N'FactoryUpgradeSentinel') IS NULL
BEGIN
    DECLARE @password nvarchar(128)=CONVERT(nvarchar(36),NEWID())+N'!Aa123';
    DECLARE @statement nvarchar(max)=N'CREATE LOGIN FactoryUpgradeSentinel WITH PASSWORD='''+@password+N''',CHECK_POLICY=ON';
    EXEC(@statement);
    ALTER LOGIN FactoryUpgradeSentinel DISABLE;
END;
IF NOT EXISTS(SELECT 1 FROM msdb.dbo.sysjobs WHERE name=N'FactoryUpgradeSentinel')
    EXEC msdb.dbo.sp_add_job @job_name=N'FactoryUpgradeSentinel',@enabled=0;
'@
            Set-Service SQLSERVERAGENT -StartupType Automatic
            Start-Service SQLSERVERAGENT
            }
            $result = Baseline
            $result.componentInventory = ComponentInventory
            $result.callerSnapshot = $preUpgradeCallers
            $result.queryStoreEvidence = $preUpgradeQueryStore
            $result.integrityOk = Integrity
            $backup = Join-Path $root "Backups\$runId"
            $null = New-Item -ItemType Directory -Path $backup -Force
            $serviceAccount = (Get-CimInstance Win32_Service -Filter "Name='MSSQLSERVER'").StartName
            if (-not $serviceAccount) { throw 'The SQL service account could not be resolved.' }
            & icacls.exe $backup /grant "${serviceAccount}:(OI)(CI)M" | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Cannot grant the SQL service access to its dedicated backup directory.' }
            $verified = @()
            foreach ($db in (Records "SELECT database_id,name FROM sys.databases WHERE name<>'tempdb' AND state_desc='ONLINE' ORDER BY database_id")) {
                $file = Join-Path $backup ("db" + $db.database_id + '.bak')
                if (Test-Path -LiteralPath $file) { throw 'A backup exists. Never silently repeat preparation.' }
                $name = $db.name.Replace(']',']]')
                $null = Query "BACKUP DATABASE [$name] TO DISK=N'$file' WITH COPY_ONLY,CHECKSUM; RESTORE VERIFYONLY FROM DISK=N'$file' WITH CHECKSUM;"
                $verified += @{database=$db.name;file=$file;bytes=(Get-Item -LiteralPath $file).Length;verifyOnly=$true}
            }
            $result.backups = $verified
        }
        'media' {
            $media = Join-Path $root 'Media2022'
            $null = New-Item -ItemType Directory -Path $media -Force
            $isoUrl = 'https://download.microsoft.com/download/3/8/d/38de7036-2433-4207-8eae-06e247e17b25/SQLServer2022-x64-ENU-Dev.iso'
            Download $isoUrl (Join-Path $media 'SQLServer2022-x64-ENU-Dev.iso')
            $iso = MediaSetup
            if ($requiresPatch) {
                $cu = Join-Path $media 'SQLServer2022-KB5125472-x64.exe'
                Download 'https://download.microsoft.com/download/a89001cb-9c99-48d3-9f14-ded054b35fe4/SQLServer2022-KB5125472-x64.exe' $cu
                SignedMicrosoft $cu
            }
            $null = Mount-DiskImage -ImagePath $iso
            try {
                $letter = (Get-DiskImage -ImagePath $iso | Get-Volume).DriveLetter
                $setup = "${letter}:\setup.exe"
                SignedMicrosoft $setup
                if ((Get-Item -LiteralPath $setup).VersionInfo.ProductMajorPart -ne 2022 -and
                    (Get-Item -LiteralPath $setup).VersionInfo.ProductMajorPart -ne 16) {
                    throw 'Target installation media is not SQL Server 2022.'
                }
                $result = @{iso=$iso;isoSource=$isoUrl;isoSha256=(Get-FileHash -LiteralPath $iso -Algorithm SHA256).Hash
                    setupSigned=$true;targetBuild=$targetBuild;servicingRequired=$requiresPatch}
                if ($requiresPatch) {
                    $result.cu='KB5125472'
                    $result.cuSha256=(Get-FileHash -LiteralPath $cu -Algorithm SHA256).Hash
                }
            } finally { Dismount-DiskImage -ImagePath $iso }
        }
        'quiesce' {
            if ($selectedTarget) { throw 'Disposable checkpoint quiesce is unavailable for selected targets.' }
            if ($v.major -ne 15) { throw 'Checkpoint source must be SQL Server 2019.' }
            $connection.Close()
            Stop-Service SQLSERVERAGENT -Force
            Stop-Service MSSQLSERVER -Force
            $result = @{sqlStopped=((Get-Service MSSQLSERVER).Status -eq 'Stopped')}
        }
        'request-reboot' {
            $before = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')
            $requested = [DateTime]::UtcNow
            & shutdown.exe /r /t 120 /d p:4:1 /c "SQL Upgrade Factory approved instance servicing"
            if ($LASTEXITCODE -ne 0) { throw "Windows restart request failed: $LASTEXITCODE" }
            $result = @{restartRequested=$true;beforeBootTime=$before;requestedAt=$requested.ToString('o')
                delaySeconds=120;earliestRestartAt=$requested.AddSeconds(120).ToString('o')}
        }
        'boot-state' {
            $result = @{bootTime=(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')
                observedAt=[DateTime]::UtcNow.ToString('o')}
        }
        'resume-services' {
            Start-Service MSSQLSERVER
            (Get-Service MSSQLSERVER).WaitForStatus('Running',[TimeSpan]::FromSeconds(60))
            Start-Service SQLSERVERAGENT
            (Get-Service SQLSERVERAGENT).WaitForStatus('Running',[TimeSpan]::FromSeconds(60))
            $connection.Open()
            $v = Version
            $result = @{version=$v.version;major=$v.major;edition=$v.edition
                sqlServicesRunning=((Get-Service MSSQLSERVER).Status -eq 'Running' -and
                    (Get-Service SQLSERVERAGENT).Status -eq 'Running')}
        }
        'upgrade' {
            if ($v.major -ne 15 -or $v.edition -notmatch 'Developer' -or $v.clustered -eq 1 -or $v.hadr -eq 1) {
                throw 'Only a standalone SQL Server 2019 Developer instance can be upgraded.'
            }
            $connection.Close()
            $iso = MediaSetup
            $null = Mount-DiskImage -ImagePath $iso
            try {
                $letter = (Get-DiskImage -ImagePath $iso | Get-Volume).DriveLetter
                $setup = "${letter}:\setup.exe"
                SignedMicrosoft $setup
                $p = SetupProcess $setup '/QUIET /ACTION=Upgrade /INSTANCENAME=MSSQLSERVER /IACCEPTSQLSERVERLICENSETERMS /UpdateEnabled=False' (Join-Path $root "setup-$runId.log") (Join-Path $root "setup-$runId.err")
                if ($p.ExitCode -notin @(0,3010)) { throw "SQL engine upgrade failed: $($p.ExitCode). Inspect SQL Setup Bootstrap logs." }
                $setupExit = $p.ExitCode
            } finally { Dismount-DiskImage -ImagePath $iso }
            $v = $null
            if ($setupExit -eq 0) { $connection.Open(); $v = Version }
            $logs = @(SetupLogs)
            $result = @{major=$v.major;version=$v.version;edition=$v.edition;setupExit=$setupExit
                restartRequired=($setupExit -eq 3010);setupLogs=$logs}
        }
        'service' {
            if (!$requiresPatch) { throw 'The selected RTM target does not permit CU servicing.' }
            if ($v.major -ne 16 -or $v.edition -notmatch 'Developer') { throw 'Servicing requires the upgraded Developer instance.' }
            $connection.Close()
            $cu = Join-Path $root 'Media2022\SQLServer2022-KB5125472-x64.exe'
            SignedMicrosoft $cu
            $p = SetupProcess $cu '/QUIET /ACTION=Patch /INSTANCENAME=MSSQLSERVER /IACCEPTSQLSERVERLICENSETERMS'
            if ($p.ExitCode -notin @(0,3010)) { throw "SQL CU installation failed: $($p.ExitCode). Inspect SQL Setup Bootstrap logs." }
            $v = $null
            if ($p.ExitCode -eq 0) { $connection.Open(); $v = Version }
            $logs = @(SetupLogs)
            $result = @{major=$v.major;version=$v.version;edition=$v.edition;patchExit=$p.ExitCode
                restartRequired=($p.ExitCode -eq 3010);setupLogs=$logs}
        }
        'validate' {
            $postBoundary = '__QUERY_STORE_POST_START__'
            if ($postBoundary) {
                $postQueryStore = QueryStoreEvidence -NotBeforeUtc $postBoundary -Purpose 'post_upgrade'
            } else {
                $postQueryStore = @{schemaVersion=2;status='boundary_unavailable';purpose='post_upgrade'
                    capturedAtUtc=[DateTimeOffset]::UtcNow.ToString('o')
                    completedAtUtc=[DateTimeOffset]::UtcNow.ToString('o')
                    source='Per-database Query Store catalog views';databases=@()
                    limitations='A recorded successful Upgrade completion boundary is required. No post-upgrade Query Store query was submitted.'}
            }
            $result = Baseline
            $result.queryStoreEvidence = $postQueryStore
            $result.componentInventory = ComponentInventory
            $result.integrityOk = Integrity
            if ($selectedTarget) {
                $null = Query 'BEGIN TRAN; SELECT COUNT(*) FROM sys.databases; ROLLBACK;'
                $result.smokeScope = 'Local metadata transaction only; application writes and business transactions require separate owner tests.'
            } else {
                $null = Query 'BEGIN TRAN; UPDATE FactoryUpgradeDemo.dbo.Orders SET Amount=Amount+1 WHERE OrderId=1; IF @@ROWCOUNT<>1 THROW 51000,''Smoke transaction failed'',1; ROLLBACK;'
            }
            $result.smokeOk = $true
        }
        default { throw 'Unknown instance operation.' }
    }
    if ($selectedTarget) { $result.target = $target; $result.runId = $runId }
    $json = $result | ConvertTo-Json -Depth 15 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    PublishEvidence $EvidenceUri $bytes
    "FACTORY_JSON:{`"artifactSha256`":`"$digest`"}"
} finally {
    $connection.Dispose()
}
