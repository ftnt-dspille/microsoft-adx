# Release notes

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
