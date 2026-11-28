# Release notes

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
