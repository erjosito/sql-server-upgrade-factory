# Read-only Orders example

This is an illustrative application over the existing
`FactoryUpgradeDemo.dbo.Orders(OrderId int PRIMARY KEY, Amount int NOT NULL)`.
It does not initialize a database, enable Query Store, grant permissions or
modify fixture records. The native disposable Prepare path owns fixture setup.
No live database or deployment is included with this example.

## Run locally

Use a separate terminal and a dedicated Python environment:

```powershell
python -m venv .orders-venv
.\.orders-venv\Scripts\python.exe -m pip install -r .\examples\orders\requirements.txt
```

Install Microsoft ODBC Driver 18 separately. Have an authorized DBA supply an
application identity with CONNECT and SELECT on `dbo.Orders`, but no write,
DDL, procedure-execution or administrative privileges. Never use the factory's
Setup identity. `ApplicationIntent=ReadOnly` is a routing hint, not a permission
boundary. Do not copy credentials into this repository.

Set `ORDERS_SQL_CONNECTION_STRING` securely in that terminal. For Windows
integrated authentication with a correctly trusted SQL TLS certificate:

```powershell
$env:ORDERS_SQL_CONNECTION_STRING = 'DRIVER={ODBC Driver 18 for SQL Server};SERVER=<approved SQL endpoint>;DATABASE=FactoryUpgradeDemo;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=no;APP=FactoryOrdersExample'
.\.orders-venv\Scripts\python.exe .\examples\orders\app.py
```

Open `http://127.0.0.1:8090`. The unauthenticated development application is
loopback-only; do not expose it publicly or relax TLS validation to make a
remote connection work. Network access, a trusted certificate and permissions
remain customer-controlled prerequisites.

## Application contract and limitations

- `GET /api/orders`: `minAmount` and `afterId` are nonnegative SQL integers;
  `limit` is 1-100 (default 20). Results are ordered by `OrderId`, filtered by
  `Amount >= minAmount` and `OrderId > afterId`. Unknown/repeated parameters
  and invalid numeric values return 400.
- `GET /api/orders/<id>`: positive SQL integer; 200 with the exact record or
  404 when absent. Invalid IDs return 400.
- `GET /api/summary`: exact `orderCount` and `totalAmount` for the default
  visible cohort (`OrderId>0`, `Amount>=0`); an empty cohort returns zero for both.
  Amounts are fixture integers, not a defined currency.
- `GET /api/identity`: application/source identity and application-reported
  SQL server, instance and database. These are not independent guest evidence.
- Missing driver/configuration, failed reads or a wrong database return 503,
  never synthetic rows or a success-shaped empty result.

The original disposable fixture has 100 orders with `OrderId=1..100` and
`Amount=OrderId*10`, but tests must not assume that those rows still exist.
This sample has no writes, transactions, authorization model, external
integrations or production load characteristics. Passing it is not acceptance
of a real customer application.

## Source-guided test proposals

The factory can send only this bundled example source and contract to its
configured Foundry agent after explicit consent. No customer repository, SQL
rows, credentials or arbitrary filesystem path is submitted. The LLM selects
and explains cases from a fixed read-only catalog; it cannot supply executable
code, SQL, arbitrary URLs or assertion implementations.

In the controller process, explicitly set
`FACTORY_ORDERS_APP_URL=http://127.0.0.1:8090` before startup. This first runner
supports only the loopback example on the same host as the controller; it is
not a general customer-application connector. Register the existing reviewed
Foundry corpus separately if it has not been registered.
The proposal call uses the project Responses API with the registered agent
version and a request-specific structured-output schema; it disables tool
selection and does not alter the saved agent's advisory schema.

Select a single-instance run, open the application-test panel in Plan/Prepare/
Validate, review the bundled source, request a proposal, select cases and
approve the exact set. Approval binds the run, source/catalog, proposal,
endpoint and runner version. Changing any bound input requires reapproval.
Requesting native Validate then runs that approved set and records a separate
application result. Failed, blocked or inconclusive approved cases block that
Validate attempt; they cannot be cleared by component attestations. No approved
set means application tests are not assessed, not passed.

Use a stable dataset during execution. Tests with insufficient records or
more than 500 records to reconcile are inconclusive; the runner never scans
without a bound. Query Store might not capture short/low-frequency probes.
There is no claim of performance acceptance, upgrade causation or automatic
execution of model-generated programs.
