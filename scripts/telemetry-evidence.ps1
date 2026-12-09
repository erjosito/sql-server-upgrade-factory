function EvidenceRows([string]$sql) {
    $cmd = $connection.CreateCommand()
    $cmd.CommandTimeout = 30
    $cmd.CommandText = $sql
    $table = New-Object System.Data.DataTable
    $adapter = New-Object System.Data.SqlClient.SqlDataAdapter $cmd
    try {
        $null = $adapter.Fill($table)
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
    } finally { $adapter.Dispose(); $cmd.Dispose() }
}
function EvidenceFailure($errorRecord) {
    $exception = $errorRecord.Exception
    while ($exception.InnerException) { $exception = $exception.InnerException }
    $status = 'error'
    if ($exception.Number -in @(229,297,300,916)) { $status = 'permission_denied' }
    # Do not publish SQL text, connection strings or unrestricted exception messages.
    return @{status=$status;errorType=$exception.GetType().Name;sqlErrorNumber=$exception.Number}
}
function CallerEvidence {
    $result = @{
        schemaVersion=1;status='unavailable';capturedAtUtc=[DateTime]::UtcNow.ToString('o')
        source='sys.dm_exec_connections + sys.dm_exec_sessions';limit=200;truncated=$false;rows=@()
        limitations='Point-in-time active user sessions only. Misses disconnected, short-lived and infrequent callers. IP may identify a proxy/NAT, not an application owner. Host/program names are client supplied. No historical query-to-client correlation.'
    }
    try {
        $permission = if ([int]$v.major -ge 16) { 'VIEW SERVER PERFORMANCE STATE' } else { 'VIEW SERVER STATE' }
        $result.requiredPermission = $permission
        $allowed = EvidenceRows "SELECT HAS_PERMS_BY_NAME(NULL,NULL,'$permission') allowed"
        if ($allowed[0].allowed -ne 1) {
            $result.status='permission_denied'
            $result.completedAtUtc=[DateTime]::UtcNow.ToString('o')
            return $result
        }
        $rows = EvidenceRows @'
SELECT TOP (201) c.session_id sessionId, c.connection_id connectionId,
 c.net_transport transport, c.client_net_address clientAddress,
 c.client_tcp_port clientPort, s.host_name hostName, s.program_name programName,
 DB_NAME(s.database_id) databaseName,
 CASE WHEN c.net_transport <> 'TCP' THEN 'non_ip_transport'
      WHEN c.client_net_address IS NULL THEN 'unavailable'
      WHEN c.client_net_address IN ('127.0.0.1','::1','<local machine>') THEN 'local'
      ELSE 'tcp_ip' END addressKind
FROM sys.dm_exec_connections c JOIN sys.dm_exec_sessions s ON s.session_id=c.session_id
WHERE s.is_user_process=1 AND s.session_id<>@@SPID
ORDER BY c.session_id,c.connection_id
'@
        $result.truncated = ($rows.Count -gt 200)
        $result.rows = @($rows | Select-Object -First 200)
        $result.status = if ($rows.Count) { 'captured' } else { 'empty_snapshot' }
    } catch {
        $failure = EvidenceFailure $_
        foreach ($key in $failure.Keys) { $result[$key] = $failure[$key] }
    }
    $result.completedAtUtc = [DateTime]::UtcNow.ToString('o')
    return $result
}
function QueryStoreEvidence {
    param([string]$NotBeforeUtc='', [string]$Purpose='prepare_baseline')
    $end = [DateTimeOffset]::UtcNow
    $start = $end.AddHours(-24)
    if ($NotBeforeUtc) {
        $boundary = [DateTimeOffset]::Parse($NotBeforeUtc,[Globalization.CultureInfo]::InvariantCulture)
        if ($boundary -gt $start) { $start = $boundary }
    }
    $result = @{
        schemaVersion=2;status='unavailable';capturedAtUtc=$end.ToString('o')
        windowStartUtc=$start.ToString('o');windowEndUtc=$end.ToString('o')
        purpose=$Purpose;controlBoundaryUtc=$NotBeforeUtc;windowPolicy='fully_contained_regular_intervals'
        scope=@{runId=$runId;sourceHost=$env:COMPUTERNAME;serverName=$v.serverName;instanceName='MSSQLSERVER';engineVersion=$v.version}
        source='Per-database Query Store catalog views';limitPerDatabase=20;queryLimitPerDatabase=20;planIdLimitPerQuery=20;databases=@()
        queryAggregatePolicy='all_retained_plans_for_selected_queries'
        units=@{duration='ms';cpu='ms';executionCount='executions'}
        limitations='Only retained regular executions in fully contained runtime intervals, bounded to 24 hours and any recorded post-upgrade boundary. Capture policy, retention, flush lag and interval boundaries can omit activity. Top 20 queries aggregate all their retained plans; other queries are omitted. Only 20 plan IDs per query and 20 detail plans per database are shown. No SQL text or plan XML collected. Nonzero activity does not prove a representative workload. Query Store does not record client IPs.'
        representativeWorkload='not_verified'
    }
    if ($start -ge $end) {
        $result.status='window_not_ready'
        $result.completedAtUtc=[DateTimeOffset]::UtcNow.ToString('o')
        return $result
    }
    if ([int]$v.major -lt 13) {
        $result.status='unsupported'
        $result.completedAtUtc=[DateTime]::UtcNow.ToString('o')
        return $result
    }
    try {
        $databases = EvidenceRows 'SELECT name,state_desc state,compatibility_level compatibilityLevel FROM sys.databases WHERE database_id>4 ORDER BY name'
        foreach ($db in $databases) {
            $item = @{databaseName=$db.name;databaseState=$db.state;compatibilityLevel=$db.compatibilityLevel;status='unavailable';plans=@();queries=@()}
            if ($db.state -ne 'ONLINE') { $result.databases += $item; continue }
            $quoted = $db.name.Replace(']',']]')
            try {
                $permission = if ([int]$v.major -ge 16) { 'VIEW DATABASE PERFORMANCE STATE' } else { 'VIEW DATABASE STATE' }
                $item.requiredPermission = $permission
                $allowed = EvidenceRows "USE [$quoted]; SELECT HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','$permission') allowed"
                if ($allowed[0].allowed -ne 1) { $item.status='permission_denied' }
                else {
                    $options = EvidenceRows "USE [$quoted]; SELECT actual_state_desc actualState,desired_state_desc desiredState,readonly_reason readonlyReason,query_capture_mode_desc captureMode,interval_length_minutes intervalMinutes FROM sys.database_query_store_options"
                    if (-not $options.Count) { $item.status='unavailable' }
                    else {
                        $item.options = $options[0]
                        $identity = EvidenceRows "USE [$quoted]; SELECT CONVERT(varchar(36),database_guid) databaseGuid FROM master.sys.database_recovery_status WHERE database_id=DB_ID()"
                        if ($identity.Count) { $item.databaseGuid = $identity[0].databaseGuid }
                        $from = $start.ToString('yyyy-MM-ddTHH:mm:ss.fffffff+00:00')
                        $to = $end.ToString('yyyy-MM-ddTHH:mm:ss.fffffff+00:00')
                        $filter = "i.start_time >= CONVERT(datetimeoffset,'$from') AND i.end_time <= CONVERT(datetimeoffset,'$to') AND r.execution_type=0"
                        $coverage = EvidenceRows "USE [$quoted]; SELECT (SELECT COUNT_BIG(*) FROM sys.query_store_plan) retainedPlanCount,(SELECT COUNT_BIG(*) FROM sys.query_store_runtime_stats_interval i WHERE i.start_time>=CONVERT(datetimeoffset,'$from') AND i.end_time<=CONVERT(datetimeoffset,'$to')) completeIntervalCount,COUNT(DISTINCT r.plan_id) plansInWindow,COUNT(DISTINCT p.query_id) queriesInWindow,COALESCE(SUM(CONVERT(bigint,r.count_executions)),0) executionCount,CONVERT(varchar(40),SWITCHOFFSET(MIN(i.start_time),'+00:00'),127) firstIntervalUtc,CONVERT(varchar(40),SWITCHOFFSET(MAX(i.end_time),'+00:00'),127) lastIntervalUtc FROM sys.query_store_runtime_stats r JOIN sys.query_store_runtime_stats_interval i ON i.runtime_stats_interval_id=r.runtime_stats_interval_id JOIN sys.query_store_plan p ON p.plan_id=r.plan_id WHERE $filter"
                        $item.coverage = $coverage[0]
                        $item.plans = EvidenceRows @"
USE [$quoted];
SELECT TOP (20) p.query_id queryId,r.plan_id planId,q.object_id objectId,q.context_settings_id contextSettingsId,
 CONVERT(varchar(18),q.query_hash,1) queryHash,
 CONVERT(varchar(64),HASHBYTES('SHA2_256',CONVERT(varbinary(max),qt.query_sql_text)),2) queryTextHash,
 SUM(CONVERT(bigint,r.count_executions)) executionCount,
 SUM(CONVERT(float,r.count_executions)*r.avg_duration)/1000.0 totalDurationMs,
 SUM(CONVERT(float,r.count_executions)*r.avg_duration)/NULLIF(SUM(CONVERT(float,r.count_executions)),0)/1000.0 avgDurationMs,
 SUM(CONVERT(float,r.count_executions)*r.avg_cpu_time)/1000.0 totalCpuMs,
 SUM(CONVERT(float,r.count_executions)*r.avg_cpu_time)/NULLIF(SUM(CONVERT(float,r.count_executions)),0)/1000.0 avgCpuMs
FROM sys.query_store_runtime_stats r
JOIN sys.query_store_runtime_stats_interval i ON i.runtime_stats_interval_id=r.runtime_stats_interval_id
JOIN sys.query_store_plan p ON p.plan_id=r.plan_id
JOIN sys.query_store_query q ON q.query_id=p.query_id
JOIN sys.query_store_query_text qt ON qt.query_text_id=q.query_text_id
WHERE $filter
GROUP BY p.query_id,r.plan_id,q.object_id,q.context_settings_id,q.query_hash,HASHBYTES('SHA2_256',CONVERT(varbinary(max),qt.query_sql_text))
HAVING SUM(CONVERT(bigint,r.count_executions))>0
ORDER BY totalDurationMs DESC,r.plan_id
"@
                        $item.queries = EvidenceRows @"
USE [$quoted];
;WITH PlanStats AS (
 SELECT q.query_id queryId,p.plan_id planId,q.query_hash queryHash,q.object_id objectId,q.initial_compile_start_time initialCompileStart,
 q.context_settings_id contextSettingsId,HASHBYTES('SHA2_256',CONVERT(varbinary(max),qt.query_sql_text)) queryTextHash,
 SUM(CONVERT(bigint,r.count_executions)) executionCount,
 SUM(CONVERT(float,r.count_executions)*r.avg_duration)/1000.0 totalDurationMs,
 SUM(CONVERT(float,r.count_executions)*r.avg_cpu_time)/1000.0 totalCpuMs
 FROM sys.query_store_runtime_stats r
 JOIN sys.query_store_runtime_stats_interval i ON i.runtime_stats_interval_id=r.runtime_stats_interval_id
 JOIN sys.query_store_plan p ON p.plan_id=r.plan_id
 JOIN sys.query_store_query q ON q.query_id=p.query_id
 JOIN sys.query_store_query_text qt ON qt.query_text_id=q.query_text_id
 WHERE $filter
 GROUP BY q.query_id,p.plan_id,q.query_hash,q.object_id,q.initial_compile_start_time,q.context_settings_id,HASHBYTES('SHA2_256',CONVERT(varbinary(max),qt.query_sql_text))
 HAVING SUM(CONVERT(bigint,r.count_executions))>0
), QueryStats AS (
 SELECT queryId,queryHash,objectId,initialCompileStart,contextSettingsId,queryTextHash,COUNT_BIG(*) planCount,
 SUM(executionCount) executionCount,SUM(totalDurationMs) totalDurationMs,SUM(totalCpuMs) totalCpuMs
 FROM PlanStats GROUP BY queryId,queryHash,objectId,initialCompileStart,contextSettingsId,queryTextHash
)
SELECT TOP(20) q.queryId,CONVERT(varchar(18),q.queryHash,1) queryHash,q.objectId,q.contextSettingsId,
 CONVERT(varchar(64),q.queryTextHash,2) queryTextHash,
 CONVERT(varchar(40),SWITCHOFFSET(q.initialCompileStart,'+00:00'),127) initialCompileStartUtc,
 q.planCount,q.executionCount,q.totalDurationMs,q.totalCpuMs,
 q.totalDurationMs/NULLIF(CONVERT(float,q.executionCount),0) avgDurationMs,
 q.totalCpuMs/NULLIF(CONVERT(float,q.executionCount),0) avgCpuMs,
 (SELECT TOP(20) p.planId FROM PlanStats p WHERE p.queryId=q.queryId ORDER BY p.planId FOR JSON PATH) planIdsJson
FROM QueryStats q ORDER BY q.totalDurationMs DESC,q.queryId
"@
                        foreach ($query in $item.queries) {
                            $query.planIds = @($query.planIdsJson | ConvertFrom-Json | ForEach-Object { $_.planId })
                            $query.Remove('planIdsJson')
                            $query.aggregateComplete = $true
                            $query.planIdsTruncated = ([long]$query.planCount -gt 20)
                        }
                        $item.querySampleTruncated = ([long]$item.coverage.queriesInWindow -gt $item.queries.Count)
                        $item.truncated = ([long]$item.coverage.plansInWindow -gt 20)
                        $item.status = if ($item.options.actualState -eq 'OFF') { 'disabled' }
                            elseif ($item.options.actualState -eq 'ERROR') { 'error' }
                            elseif ($item.coverage.executionCount -gt 0) { 'captured' }
                            elseif (($end-$start).TotalMinutes -lt [double]$item.options.intervalMinutes) { 'window_too_short' }
                            elseif ($item.coverage.retainedPlanCount -eq 0) { 'empty' } else { 'no_workload_in_window' }
                    }
                }
            } catch {
                $failure = EvidenceFailure $_
                foreach ($key in $failure.Keys) { $item[$key] = $failure[$key] }
            }
            $result.databases += $item
        }
        $result.status = if ($databases.Count) { 'collected' } else { 'no_scoped_databases' }
    } catch {
        $failure = EvidenceFailure $_
        foreach ($key in $failure.Keys) { $result[$key] = $failure[$key] }
    } finally { $connection.ChangeDatabase('master') }
    $result.completedAtUtc = [DateTime]::UtcNow.ToString('o')
    return $result
}
