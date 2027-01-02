# Permissions per operation: Microsoft Azure Data Explorer (Kusto)

The connector authenticates as an **Entra ID app registration** (client credentials) against one
Azure Data Explorer (Kusto) cluster. Kusto has no per-operation scopes: access is **security roles
on the cluster or on a database** (`AllDatabasesAdmin`, `Admin` / `Ingestor` / `Monitor` / `User` /
`Viewer` / `UnrestrictedViewer` at database level). The README grants nothing above database level:
`Viewer` for queries, `Ingestor` for streaming ingest, `Admin` where a playbook creates or alters
tables - assigned with `az kusto database add-principal` (app as `type=App`).

The rows mark *inferred from code* where the role is the least Kusto role that covers that call,
read from the endpoint the operation uses; the three role grants themselves come from the README
and the Kusto access-control docs linked below.

| Operation | Calls | Least-privileged security role | Source |
|---|---|---|---|
| Health Check (`health_check`) | token acquisition + POST /v1/rest/query `print One=1` | **Viewer** on any database (query permission) *inferred from code* | [Query - Kusto REST API](https://learn.microsoft.com/azure/data-explorer/kusto/api/rest/query) |
| Execute KQL Query (`execute_query`) | POST /v1/rest/query | **Viewer** at the query's database scope (database Viewer; table-level access also works) *inferred from code* | [Query - Kusto REST API](https://learn.microsoft.com/azure/data-explorer/kusto/api/rest/query); roles: [Access control](https://learn.microsoft.com/azure/data-explorer/kusto/management/access-control/) |
| Execute Management Command (`execute_management_command`) | POST /v1/rest/mgmt (`.show`, `.create`, `.alter`, ...) | as granted: `.show...` needs **User/Viewer**, `.create`/`.alter`/`.drop` need database **Admin** *inferred from code* | [Management - Kusto REST API](https://learn.microsoft.com/azure/data-explorer/kusto/api/rest/management) |
| Ingest Inline Data (`ingest_inline`) | POST /v1/rest/ingest/{database}/{table} (streaming ingest) | **Ingestor** on the target database *inferred from code* | [Ingest - Kusto REST API](https://learn.microsoft.com/azure/data-explorer/kusto/api/streaming-ingest); README's Ingestor role |
| List Databases (`list_databases`) | .show databases via mgmt | **Viewer** (databases visible to the principal) *inferred from code* | [Access control](https://learn.microsoft.com/azure/data-explorer/kusto/management/access-control/) |
| List Tables (`list_tables`) | .show tables | **Viewer** on the database *inferred from code* | same |
| Get Table Schema (`get_table_schema`) | `['table'] \| getschema` via query | **Viewer** on the database *inferred from code* | same |
| Execute API Request (`execute_api_request`) | any /v1/rest/... endpoint on the configured cluster | the role the called endpoint needs - /v1/admin/... paths need cluster **Admin**; keep higher roles off the app if it should not have them *inferred from code* | [Kusto REST API reference](https://learn.microsoft.com/azure/data-explorer/kusto/api/) |
| Get Database Options (`get_database_options`) | .show databases (dropdown filler) | **Viewer** *inferred from code* | same |
| Get Table Options (`get_table_options`) | .show tables (dropdown filler) | **Viewer** *inferred from code* | same |

## Who grants what

- **In Azure Data Explorer**: register the app in Entra ID, add a client secret, then add the app as
  a database principal with `az kusto database add-principal` - `role=Viewer` (+ `role=Ingestor`,
  only for databases playbooks ingest into; `Admin` only for ones they manage). AllDatabasesAdmin is
  never needed for this connector.
- **In FortiSOAR**: `execute_management_command` and `execute_api_request` can change or drop data,
  so restrict those connector actions to roles that author playbooks; the read operations can go to
  analyst roles. See the [FortiSOAR Connectors Guide, Role-based Access Control for connector
  actions](https://docs.fortinet.com/document/fortisoar/8.0.1/connectors-guide).
