$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\telemetry-evidence.ps1"
$connection = New-Object PSObject
$connection | Add-Member ScriptMethod ChangeDatabase { param($name) $script:restoredDatabase=$name }
$v = @{major=15}
function Assert($condition,[string]$message) { if (-not $condition) { throw $message } }
$script:mode = 'empty'
function EvidenceRows([string]$sql) {
    if ($script:mode -eq 'error') { throw 'Synthetic collection failure containing sensitive text' }
    if ($sql -match 'HAS_PERMS_BY_NAME') {
        return ,@(@{allowed=$(if ($script:mode -eq 'denied') { 0 } else { 1 })})
    }
    if ($sql -match 'FROM sys.databases') { return ,@(@{name='Example';state='ONLINE';compatibilityLevel=150},@{name='Offline';state='OFFLINE';compatibilityLevel=150}) }
    if ($sql -match 'sys.database_query_store_options') {
        return ,@(@{actualState=$(if ($script:mode -eq 'disabled') {'OFF'} else {'READ_WRITE'});desiredState='READ_WRITE';intervalMinutes=60})
    }
    if ($sql -match 'COUNT\(DISTINCT') {
        if ($script:mode -eq 'captured') {
            return ,@(@{retainedPlanCount=2;executionCount=10;plansInWindow=2;queriesInWindow=1;completeIntervalCount=2})
        }
        return ,@(@{retainedPlanCount=$(if ($script:mode -eq 'no_window') { 2 } else { 0 });executionCount=0;plansInWindow=0})
    }
    if ($sql -match 'QueryStats AS' -and $script:mode -eq 'captured') {
        return ,@([ordered]@{queryId=1;planCount=2;executionCount=10;totalDurationMs=190;planIdsJson='[{"planId":1},{"planId":2}]'})
    }
    if ($sql -match 'TOP \(201\)' -and $script:mode -eq 'many') {
        return ,@(1..201 | ForEach-Object { @{sessionId=$_;addressKind='tcp_ip';clientAddress='192.0.2.1'} })
    }
    return ,@()
}
$snapshot = CallerEvidence
Assert ($snapshot.status -eq 'empty_snapshot') 'No sessions must not be reported healthy'
$script:mode = 'many'
$snapshot = CallerEvidence
Assert ($snapshot.truncated -and $snapshot.rows.Count -eq 200) 'Caller cap must be explicit'
$script:mode = 'denied'
$snapshot = CallerEvidence
Assert ($snapshot.status -eq 'permission_denied') 'Server permission failure must be explicit'
Assert ($snapshot.completedAtUtc -and ([DateTimeOffset]$snapshot.completedAtUtc -ge [DateTimeOffset]$snapshot.capturedAtUtc)) 'Denied caller capture must record completion UTC'
$qs = QueryStoreEvidence
Assert ($qs.databases[0].status -eq 'permission_denied') 'Database permission failure must be explicit'
$script:mode = 'disabled'
$qs = QueryStoreEvidence
Assert ($qs.databases[0].status -eq 'disabled') 'Disabled Query Store must not imply healthy workload'
Assert ($qs.databases[1].status -eq 'unavailable') 'Offline database must be unavailable'
$script:mode = 'empty'
Assert ((QueryStoreEvidence).databases[0].status -eq 'empty') 'Empty Query Store must be distinct'
$script:mode = 'no_window'
Assert ((QueryStoreEvidence).databases[0].status -eq 'no_workload_in_window') 'No retained window must be distinct'
Assert ($script:restoredDatabase -eq 'master') 'Collection must restore master context'
$script:mode = 'error'
$snapshot = CallerEvidence
Assert ($snapshot.status -eq 'error') 'Collection error must be explicit'
Assert (($snapshot | ConvertTo-Json) -notmatch 'sensitive text') 'Do not expose raw exception text'
Assert ((QueryStoreEvidence).status -eq 'error') 'Database enumeration error must be explicit'
$v.major=12
$qs = QueryStoreEvidence
Assert ($qs.status -eq 'unsupported') 'Pre-2016 Query Store must be unsupported'
Assert ($qs.completedAtUtc -and ([DateTimeOffset]$qs.completedAtUtc -ge [DateTimeOffset]$qs.capturedAtUtc)) 'Unsupported Query Store capture must record completion UTC'
$v.major=15
$script:mode='empty'
$boundary=[DateTimeOffset]::UtcNow.AddMinutes(-10).ToString('o')
$qs=QueryStoreEvidence -NotBeforeUtc $boundary -Purpose 'post_upgrade'
Assert ($qs.databases[0].status -eq 'window_too_short') 'A short post-upgrade window must not claim representative metrics'
Assert ([DateTimeOffset]$qs.windowStartUtc -ge [DateTimeOffset]$boundary) 'Post window must exclude upgrade-time activity'
$future=[DateTimeOffset]::UtcNow.AddHours(1).ToString('o')
$script:mode='error'
Assert ((QueryStoreEvidence -NotBeforeUtc $future -Purpose 'post_upgrade').status -eq 'window_not_ready') 'Future boundary must defer without querying SQL'
$script:mode='captured'
$qs=QueryStoreEvidence
Assert ($qs.schemaVersion -eq 2) 'Comparable capture must bind schema and query identity'
Assert ($qs.databases[0].compatibilityLevel -eq 150) 'Capture must retain the actual database compatibility level'
Assert ($qs.databases[0].queries[0].planIds.Count -eq 2) 'Bounded plan IDs must be decoded as actual IDs'
Assert ($qs.databases[0].queries[0].aggregateComplete -eq $true) 'Selected query metrics must cover all retained plans'
Assert ($qs.databases[0].queries[0].totalDurationMs -eq 190) 'Collector must preserve execution-weighted query totals'
'Telemetry collector status/cap/context tests passed.'
