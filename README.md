# Microsoft Azure Data Explorer - FortiSOAR connector

A FortiSOAR connector for Azure Data Explorer (Kusto): run KQL queries and
management commands, stream inline data into tables, inspect databases,
tables and schemas, and call any REST endpoint on the cluster.

Authentication is a Microsoft Entra ID app registration (client credentials:
tenant ID, client ID, client secret). Register an app, create a client
secret, and grant the app at least **Database User** on the databases your
playbooks touch (Database Viewer is enough for read-only query work). Tokens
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
- **Ingest Inline Data** (`ingest_inline`): POST /v1/rest/ingest, the
  streaming-ingestion endpoint. The data travels in the request body, which
  suits playbook-sized batches; for bulk loads use queued ingestion outside
  this connector. CSV, CSV23, JSON (one document per line), MULTILINEJSON,
  TSV, SCSV, SOHSV and TXT are offered; a pre-created ingestion mapping can
  be referenced by name.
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
3. Grant the app rights on the cluster/database (Kusto Database User role,
   via the cluster UI or `.add database Security users ('appid="<client-id>"')`).
4. In FortiSOAR, configure this connector with the cluster URL, tenant ID,
   client ID and secret.

## Tests

```
pytest tests/test_offline.py     # loopback FakeKusto, no network
pytest tests                     # adds the coverage gate (models, mocks, error mocks, offline calls)
```

The lab has no ADX cluster, so success mocks (`fixtures/synthetic/`) are shaped
from the Kusto REST response format and labelled in `fixtures/registry.py`. The
401 error mocks (`fixtures/live/`) are live: Entra ID refused a wrong client
secret before any cluster call. `tools/capture_adx.py` captures them.

The suite covers query/mgmt/ingest parsing, token caching (one token request
serves several operations), the v2-to-v1 token endpoint fallback, error
normalization, and the endpoint guards of execute_api_request.

## Packaging

`scripts/package.sh` builds `dist/microsoft-adx-v2-<version>.tgz` (single
top-level `microsoft-adx-v2/` directory). Prefers git-tracked files, falls back
to the working tree excluding tests / scripts / dist / caches.
