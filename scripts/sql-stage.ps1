$ErrorActionPreference = 'Stop'
$root = 'C:\ProgramData\SqlUpgradeFactory'
$owner = Get-Content -LiteralPath (Join-Path $root 'owned-lab.json') -Raw | ConvertFrom-Json
if ($env:COMPUTERNAME -ne '__SOURCE_HOST__' -or $owner.machine -ne '__SOURCE_HOST__' -or
    $owner.factoryOwner -ne '__OWNER_ID__') {
    throw 'Bootstrap verification is limited to the owned pilot.'
}
$connection = New-Object System.Data.SqlClient.SqlConnection 'Server=np:\\.\pipe\sql\query;Database=master;Integrated Security=True;Encrypt=True;TrustServerCertificate=True;Connect Timeout=30'
try {
    $connection.Open()
    $command = $connection.CreateCommand()
    $command.CommandText = "SELECT CONVERT(varchar(40),SERVERPROPERTY('ProductVersion')) [version],CONVERT(int,SERVERPROPERTY('ProductMajorVersion')) major,CONVERT(varchar(100),SERVERPROPERTY('Edition')) edition,IS_SRVROLEMEMBER('sysadmin') sysadmin,HAS_PERMS_BY_NAME(NULL,NULL,'CREATE ANY DATABASE') canCreateDatabase,(SELECT state FROM sys.databases WHERE database_id=1) masterState"
    $table = New-Object System.Data.DataTable
    $adapter = New-Object System.Data.SqlClient.SqlDataAdapter $command
    $null = $adapter.Fill($table)
    $row = $table.Rows[0]
    $result = @{version=$row.version;major=$row.major;edition=$row.edition
        sysadmin=($row.sysadmin -eq 1);canCreateDatabase=($row.canCreateDatabase -eq 1);online=($row.masterState -eq 0)}
    'FACTORY_JSON:' + ($result | ConvertTo-Json -Compress)
} finally {
    $connection.Dispose()
}
