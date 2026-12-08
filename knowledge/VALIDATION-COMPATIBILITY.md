# Post-upgrade validation and compatibility

Knowledge ID: VALIDATION-COMPATIBILITY
Reviewed: 2026-12-08
Scope: SQL Server Database Engine and application/workload validation.

## Guidance

- Confirm the actual engine version and edition after Setup. A successful process exit or Arc registration alone does not prove that the intended instance was upgraded.
- Retain Setup results and logs. Check service health, startup errors, database availability and integrity.
- Compare pre/post instance identity, user databases, compatibility levels, logins/SIDs/roles, Agent jobs and relevant server configuration.
- Check dependencies and actual application transactions with application owners. A synthetic transaction or matching row count does not establish production application acceptance.
- Separate engine upgrade from compatibility-level uplift. Microsoft's Query Store upgrade workflow initially retains the earlier compatibility level, establishes a stable workload baseline, then evaluates the newer level separately.
- For SQL Server 2019 to 2022, a database at compatibility level 150 can initially remain at 150. A subsequent move to 160 requires its own validation.
- Use representative observation windows and workloads. Compare relevant query duration, CPU, I/O, plans and business transaction outcomes. A short artificial load is not a production performance baseline.
- Query Store supports detecting plan regressions and comparing plans and runtime metrics. Assess capacity and workload-appropriate configuration before relying on collected evidence.
- Changing database compatibility level back is not an engine downgrade and is not guaranteed to reverse every behavioral change.
- Record engine-upgrade acceptance, application acceptance and performance acceptance separately. Do not show a single production-ready badge when only engine checks have passed.

## Query latency comparison

- Use actual per-database Query Store runtime statistics for SQL query duration. Capture a genuine pre-upgrade baseline before changing the engine and a post-upgrade observation after a proven successful upgrade. Missing historical collection must not be presented as a reconstructed baseline.
- Compare nonoverlapping UTC windows that exclude the upgrade itself, with representative workload, comparable concurrency and the relevant compatibility level recorded. Immediately after Setup there may be no complete post-upgrade statistics interval or representative workload.
- Query Store averages are per plan and interval. Compute mean query duration from total execution duration divided by execution count across the included executions/plans. Do not average averages without their execution counts. Query Store duration is reported in microseconds; label any millisecond conversion explicitly.
- Match queries conservatively within the same identified database and run, preserving query identity/context and showing plan changes rather than treating a new plan as an unrelated query.
- A bounded top-query sample is not a complete workload comparison. Show omitted queries, incomplete evidence, permission errors, capture mode/retention, unmatched queries and window differences. Do not calculate from partial per-plan coverage as if it represented the complete query aggregate.
- Report before/after mean duration, execution count and absolute/percentage change only when their inputs support it. A zero/missing denominator is not a valid percentage regression. An absent query or empty store is not zero latency.
- Query Store aggregate averages do not provide per-execution p95/p99 or application end-to-end response time. Use suitably configured Extended Events or application telemetry when those measures are required. Cache/DMV statistics reset or change with restart, recompilation and eviction; they are not a durable substitute for a captured baseline.
- A measured difference does not establish upgrade causation or performance acceptance. Workload mix, parameter values, warm-up, cache state, resource contention, configuration and observation windows can differ. Acceptance thresholds and representative workload require owner agreement.

## Component acceptance

Use COMPONENT-UPGRADES for SSIS, SSRS, SSAS and other SQL integration planning, backup and testing requirements. Detection and a manual plan review are not post-upgrade component acceptance. Package/report/model tests and usable component recovery evidence stay separate from engine preservation checks.

## Evidence needed

Actual engine build; Setup logs; pre/post instance artifact comparison; integrity checks; application owner results; comparable workload baselines; Query Store evidence where applicable; explicit outstanding risks.

## Sources

- [Microsoft: plan and test the Database Engine upgrade](https://learn.microsoft.com/en-us/sql/database-engine/install-windows/plan-and-test-the-database-engine-upgrade-plan?view=sql-server-ver16)
- [Microsoft: Query Store usage scenarios, including upgrade performance stability](https://learn.microsoft.com/en-us/sql/relational-databases/performance/query-store-usage-scenarios?view=sql-server-ver16)
- [Microsoft: Query Store runtime statistics and execution counts](https://learn.microsoft.com/en-us/sql/relational-databases/system-catalog-views/sys-query-store-runtime-stats-transact-sql?view=sql-server-ver17)
- [Microsoft: how Query Store collects and aggregates data](https://learn.microsoft.com/en-us/sql/relational-databases/performance/how-query-store-collects-data?view=sql-server-ver17)

These are validation objectives. They must not be represented as collected results until the factory has actually gathered them.
