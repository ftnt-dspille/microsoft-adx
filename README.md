# Microsoft Azure Data Explorer - FortiSOAR connector

A FortiSOAR connector for Azure Data Explorer (Kusto): run KQL queries and
management commands, stream inline data into tables, inspect databases,
tables and schemas, and call any REST endpoint on the cluster.

Authentication is a Microsoft Entra ID app registration (client credentials:
tenant ID, client ID, client secret). Register an app, create a client
secret, and grant the app **Database Viewer** on the databases your playbooks read, and
**Database Ingestor** on the databases your playbooks stream data into (Viewer alone cannot ingest:
Kusto reports the target table as not found). Streaming ingestion must be enabled on the cluster and
on the database and table. Tokens
are requested per cluster and cached in the integrations worker until shortly
before expiry, so one connector configuration can serve several operations
without re-authenticating on every call.

Operations:

- **Execute KQL Query** (`execute_query`): POST /v1/rest/query. Returns every
  result table (columns, rows, records), plus the first result table as
  `primary` so playbooks can iterate records without knowing Kusto's table
  naming. An optional request-properties JSON carries query options such as
  `{"Options": {"queryconsistency": "strongconsistency"}, "timeout": "00:01:00"}`.
- **Execute Management Command** (`execute_management_command`): POST
  /v1/rest/mgmt for control commands (.show, .create, .alter, .drop...).
- **Ingest Inline Data** (`ingest_inline`): POST /v1/rest/ingest/{database}/{table},
  the streaming-ingestion endpoint. The data travels in the request body, which
  suits playbook-sized batches; for bulk loads use queued ingestion outside
  this connector. CSV, JSON (one document per line), MULTILINEJSON, TSV, SCSV,
  SOHSV and TXT are offered; a pre-created ingestion mapping can be referenced by
  name. The target table must already exist and have the streaming ingestion
  policy enabled. The result reports the rows the cluster accepted.
- **List Databases / List Tables / Get Table Schema**: convenience wrappers
  around .show databases, .show tables and .show table ... cslschema.
- **Execute API Request** (`execute_api_request`): any REST endpoint on the
  configured cluster (GET/POST/PUT/PATCH/DELETE, query parameters, JSON body,
  extra headers) with the connector's access token - so new Kusto REST
  capabilities are usable without a connector update. A full URL is refused
  so the token only ever goes to the configured cluster.

## Entra ID setup

1. Entra ID > App registrations > New registration (name it, single tenant).
2. Certificates & secrets > New client secret; copy the secret Value.
3. Grant the app Database Viewer (and Database Ingestor for Ingest Inline Data) on the
   database; see the test environment section for the commands.
4. In FortiSOAR, configure this connector with the cluster URL, tenant ID,
   client ID and secret.

## Setting up a test environment

Reproduce the live test cluster with the Azure CLI (placeholders in angle brackets; never commit real IDs):

```bash
az login
az account set --subscription <subscription-id>

# 1. Resource group and the cheapest cluster: Dev (No SLA), one E2a_v4 node
az group create -n <resource-group> -l eastus
az provider register -n Microsoft.Kusto          # once per subscription
az kusto cluster create -g <resource-group> -n <cluster-name> -l eastus \
  --sku name="Dev(No SLA)_Standard_E2a_v4" tier=Basic capacity=1

# 2. Streaming ingestion is off by default; Ingest Inline Data needs it on
az kusto cluster update -g <resource-group> -n <cluster-name> --enable-streaming-ingest true

# 3. Database
az kusto database create -g <resource-group> --cluster-name <cluster-name> --database-name socdb \
  --read-write-database location=eastus soft-delete-period=P31D hot-cache-period=P31D
```

**App registration and database roles.** Register an app in Entra ID (single tenant), add a client
secret, and note its application (client) ID, the tenant ID and the secret value. Then grant the app
Viewer (read operations) and Ingestor (Ingest Inline Data) on the database:

```bash
az kusto database add-principal -g <resource-group> --cluster-name <cluster-name> --database-name socdb \
  --value role=Viewer name=<app-display-name> type=App fqn="aadapp=<client-id>;<tenant-id>" app-id="<client-id>"
az kusto database add-principal -g <resource-group> --cluster-name <cluster-name> --database-name socdb \
  --value role=Ingestor name=<app-display-name> type=App fqn="aadapp=<client-id>;<tenant-id>" app-id="<client-id>"
```

The signed-in user that seeds the data needs Admin on the database; add it the same way with
`type=User fqn="aaduser=<user-object-id>;<tenant-id>"`. The streaming ingestion policy is needed at
database level as well as on each table (the seed script sets both):

```bash
# as the Admin user, e.g. with an az CLI token for the cluster
.alter database socdb policy streamingingestion enable
.alter table AdxConnectorProbe policy streamingingestion enable
```

**Seed data.** `tools/seed_adx.py` creates `SigninLogs` and `DeviceEvents` and loads a few hundred
placeholder rows (example.com names, 203.0.113.0/24 addresses). It uses the az CLI token:

```bash
python tools/seed_adx.py https://<cluster-name>.eastus.kusto.windows.net socdb
```

**Connector configuration** (FortiSOAR > Connectors > Microsoft Azure Data Explorer v2):

| Field | Value |
|---|---|
| Cluster URL | `https://<cluster-name>.eastus.kusto.windows.net` |
| API Base URL (override), Authority Base URL (override) | empty; leave empty for the real service, set to a mock server for demos and tests |
| Tenant ID | `<tenant-id>` |
| Client ID | `<client-id>` |
| Client Secret | the app's secret value |
| Default database | `socdb` |
| Verify SSL | on |

**Stop the cluster when idle.** Stopping suspends compute charges (storage still bills); stop it rather
than delete it so the setup survives:

```bash
az kusto cluster stop -g <resource-group> -n <cluster-name>
az kusto cluster start -g <resource-group> -n <cluster-name>   # before the next run
```

## Use-case playbooks

| Playbook | What it does | Stops when | Database role |
|---|---|---|---|
| ADX Hunt an Address and Keep the Evidence | Looks for an IP address in the sign-in and network tables, stores one evidence row for each table that has it, reads the rows back | the input is no address, a table is missing, or nothing was seen | Viewer to hunt, Ingestor to store |
| ADX Table Health Check | Checks that a table exists and has its time column | | Viewer |
| ADX Query Triage | Runs a query and branches on whether it found rows | | Viewer |

The hunt expects the tables `SigninLogs`, `NetworkTraffic` and `HuntEvidence`; the playbook's description has the columns and the
command that creates the evidence table. It ran on a FortiSOAR box against a stateful mock cluster, not against a real one.

## Tests

```
pytest tests/test_offline.py     # loopback FakeKusto, no network
pytest tests                     # adds the coverage gate (models, mocks, error mocks, offline calls)
```

The success and error mocks in `fixtures/live/` are captured from a live Dev cluster by
`tools/capture_adx.py capture` (sanitized: placeholder cluster host, zeroed GUIDs, fixed timestamps).
The 401 error is live from Entra ID (a wrong secret). The 429 status is synthetic, because Kusto
throttling cannot be provoked on demand; `fixtures/registry.py` says so.

The suite covers query/mgmt/ingest parsing, token caching (one token request
serves several operations), the v2-to-v1 token endpoint fallback, error
normalization, and the endpoint guards of execute_api_request.

### Make targets

- `make test`: offline suite with the coverage gate (`COV_MIN`, default 80). No cluster.
- `make seed`: seeds `SigninLogs` and `DeviceEvents` (synthetic rows) and the probe table in the test
  database, then writes `scratch/seed.json` (`adx_database`, `adx_config`). Needs `ADX_CLUSTER_URL`,
  `ADX_DATABASE` and `ADX_CONFIG_NAME` in the environment (an envrun file or the shell) and the signed-in
  `az` CLI with Database Admin on the database. The values stay local; nothing is tracked.
- `make warm INSTANCE=<alias>`: writes `.cache/fsr_reference.db`, the box's catalog copy that `fsrpb` needs to
  compile the playbooks. Run it once per box.
- `make live INSTANCE=<alias>`: installs the staged connector if the box does not serve it yet, compiles
  `playbooks/playbooks.yaml`, deploys the collection, and runs every operation and branch in `live.yaml`.
  Writes `docs/live-record.json`. Add `LIVE_ENV=<envrun file>` to load the seed inputs, and
  `PYFSR="-e /path/to/pyfsr"` for a local pyfsr build with the live harness; the box alias is the pyfsr registry name.

## Packaging

`scripts/package.sh` builds `dist/microsoft-adx-v2-<version>.tgz` (single
top-level `microsoft-adx-v2/` directory). Prefers git-tracked files, falls back
to the working tree excluding tests / scripts / dist / caches.
