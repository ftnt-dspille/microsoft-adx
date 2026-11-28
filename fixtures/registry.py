"""Which ADX mocks were not captured live, and why.

The lab has no Azure Data Explorer cluster (a cluster is paid Azure infrastructure), so every
success payload is synthetic: shaped from the Kusto REST v1 response format the connector parses
(Tables, Columns, Rows, QueryStatus). Error mocks are live where the token request reached Entra ID
(captured with a wrong client secret, see tools/capture_adx.py); the 400, 403, 404 and 429 status
classes are synthetic and labelled ``source: synthetic``.
"""
from __future__ import annotations

_NO_CLUSTER = ("no ADX cluster in the lab: success payloads are shaped from the Kusto REST v1 response "
               "format the connector parses; replace with a capture once a cluster exists")

#: operation -> why its success mock is synthetic
SYNTHETIC_OPS: dict[str, str] = {op: _NO_CLUSTER for op in (
    "health_check", "execute_query", "execute_management_command", "ingest_inline",
    "list_databases", "list_tables", "get_table_schema", "execute_api_request",
    "get_database_options", "get_table_options")}

#: HTTP status -> why its error mock is synthetic (absent entries were captured live)
SYNTHETIC_STATUS: dict[str, str] = {
    "400": "needs a cluster to return a semantic error; the shape follows the Kusto REST error envelope",
    "403": "needs a cluster and a principal without database rights",
    "404": "needs a cluster to report a missing database",
    "429": "Kusto throttling cannot be provoked without a cluster",
}
