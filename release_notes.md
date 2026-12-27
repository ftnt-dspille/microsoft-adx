# Release notes

## 3.1.7

- New playbook "ADX Hunt an Address and Keep the Evidence": looks for an IP address in the sign-in and network tables, stores one evidence row for each table that has it, and reads the rows back.
- Not proven live: the new playbook ran on a FortiSOAR box against a mock cluster, not against a real one.

## 3.1.6

- Optional base-URL override fields (leave empty for the real service; set to a mock server for demos and tests). With the fields empty nothing changes.

## 3.1.5

Sample playbooks now cover every operation: 5 per-operation playbooks were added beside the existing use-case playbooks. Each one takes its operation's parameters as typed inputs, makes one connector call and returns a summary. The sample collection is renamed to "Sample - Microsoft Azure Data Explorer v2 - 3.1.5".

No connector code changed. Verification: offline tests and compile/validate. The new playbooks have not been run against a live box.

## 3.1.4

- Fix: the token cache is keyed by the client secret as well as the tenant, client and cluster (as a SHA-256 digest; the
  secret is never stored). A configuration with a wrong secret used to reuse another configuration's still-valid token.

# Release notes

## 3.1.3

Live-verified on a Dev cluster: every operation was run against a real cluster, and the success and error mocks are captured from it (sanitized, `fixtures/live/`). The synthetic mocks are gone; only the 429 status stays synthetic.

Fixes found by the live run (3.0.x never reached a live cluster):

- Result columns: the v1 REST response names columns `ColumnName` and `ColumnType`. The connector read `Name` and `Type`, so every result table came back without column names.
- Ingest Inline Data posts to `/v1/rest/ingest/{database}/{table}` with the data as the request body. The old JSON body on `/v1/rest/ingest` is not accepted by the cluster.
- Get Table Schema reads the schema through `['table'] | getschema`. `.show table ... cslschema` returns one string row, so the column list was empty.
- Ingest Inline Data reports `rows_ingested`: the cluster answers with a result table (`ConsumedRecordsCount`), not a status.

Changes to inputs:

- The Tags input is removed: streaming ingestion has no tags.
- The CSV23 format is removed: streaming ingestion does not accept it.

Setup: the README gains a test-environment section (cluster, streaming policy, Viewer and Ingestor grants, the seed script `tools/seed_adx.py`, the connector configuration and how to stop the cluster).

## 3.0.1

- Database dropdowns on every operation that takes one, and Table dropdowns on Ingest Inline and Get Table Schema. The lists come from hidden picker operations (Get Database Options, Get Table Options; at most 200 each). The Table list follows the Database chosen in the form. Free text still works, so existing playbooks are unchanged.
- KQL query and management command are multi-line text areas; the inline data field too. Every parameter has a description.

## 3.0.0

- Pydantic input and output models for all eight operations (`typed/models.py`), including Execute API Request, the generic cluster pass-through that was already in 2.0.0.
- Offline coverage gate (`tests/test_operation_coverage.py`): every operation needs models, a mock that validates, an error mock and an offline test.
- Mocks: the lab has no ADX cluster, so every success payload and the 400, 403, 404 and 429 status mocks are synthetic (labelled in `fixtures/registry.py`). The 401 is live: Entra ID refused a wrong client secret before any cluster call, and the error text is captured for all eight operations (`tools/capture_adx.py`).

## 2.0.0

- Renamed the connector to `microsoft-adx-v2` (label "Microsoft Azure Data Explorer v2"). It was `microsoft-adx`. Install `microsoft-adx-v2` alongside `microsoft-adx`: this is a separate connector, not an upgrade in place, and `microsoft-adx` and its configurations are left as they are.

## 1.0.0

Initial release.

- Execute KQL Query and Execute Management Command with full result-table
  parsing (tables, rows, records, primary table, status table).
- Ingest Inline Data through the streaming-ingestion REST endpoint, with
  format selection and mapping reference.
- List Databases, List Tables, Get Table Schema convenience operations.
- Execute API Request: any REST endpoint on the configured cluster with the
  connector's access token.
- Entra ID client-credential authentication with in-process token caching and
  a v2-to-v1 token endpoint fallback.
