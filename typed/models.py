"""Pydantic models for every ADX operation: the input a playbook sends and the output it gets back.

``OPERATION_MODELS`` maps each operation to ``(InputModel, OutputModel)``. The connector still returns
plain dicts; these models are the contract. Output models allow extra keys so a Kusto field added later
does not break a playbook.
"""
from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, RootModel


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow")


# --- inputs -------------------------------------------------------------------

class NoInput(_Model):
    """Operations that take no parameters."""


class ExecuteQueryInput(_Model):
    query: str = Field(min_length=1)
    database: Optional[str] = None
    request_properties: Optional[Union[dict[str, Any], str]] = None


class ExecuteManagementInput(_Model):
    command: str = Field(min_length=1)
    database: Optional[str] = None
    request_properties: Optional[Union[dict[str, Any], str]] = None


class IngestInlineInput(_Model):
    database: Optional[str] = None
    table: str = Field(min_length=1)
    data: str = Field(min_length=1)
    data_format: Literal["CSV", "CSV23", "JSON", "MULTILINEJSON", "TSV", "SCSV", "SOHSV", "TXT"] = "CSV"
    mapping_name: Optional[str] = None
    tags: Optional[Union[list[str], str]] = None


class ListTablesInput(_Model):
    database: Optional[str] = None
    table: Optional[str] = None


class OptionsNoInput(_Model):
    """Picker operations: the form sends the sibling values (for example the database); none are needed."""


class GetTableSchemaInput(_Model):
    table: str = Field(min_length=1)
    database: Optional[str] = None


class ApiRequestInput(_Model):
    endpoint: str = Field(min_length=1, description="Path on the configured cluster, for example /v1/rest/query.")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    query_params: Optional[dict[str, Any]] = None
    request_body: Optional[dict[str, Any]] = None
    extra_headers: Optional[dict[str, Any]] = None


# --- outputs ------------------------------------------------------------------

class HealthOutput(_Model):
    connected: bool
    cluster: str
    database: str
    row_count: int


class KustoTable(_Model):
    name: Optional[str] = None
    index: Optional[int] = None
    columns: list[str] = []
    column_types: list[str] = []
    rows: list[list[Any]] = []
    records: list[dict[str, Any]] = []


class TablesOutput(_Model):
    """A Kusto REST result: every table, the primary table, its row count and the query status."""
    tables: list[KustoTable] = []
    primary: KustoTable
    row_count: int
    status: dict[str, Any] = {}
    csl: str
    database: str = ""


class IngestOutput(_Model):
    ingestion_status: Optional[str] = None
    operation_id: Optional[str] = None
    database: str
    table: str
    raw: dict[str, Any] = {}


class OptionList(RootModel[list[str]]):
    """Picker operations: plain names for a dropdown."""


class DatabasesOutput(_Model):
    databases: list[str]
    count: int


class TablesListOutput(_Model):
    tables: list[str]
    count: int


class TableSchemaOutput(_Model):
    table: str
    columns: dict[str, str]
    column_order: list[str]


class ApiRequestOutput(_Model):
    status: Any = None
    endpoint: str
    response: Optional[Any] = None
    tables: Optional[list[KustoTable]] = None
    primary: Optional[KustoTable] = None
    row_count: Optional[int] = None


OPERATION_MODELS: dict[str, tuple[type[BaseModel], type[BaseModel]]] = {
    "health_check": (NoInput, HealthOutput),
    "execute_query": (ExecuteQueryInput, TablesOutput),
    "execute_management_command": (ExecuteManagementInput, TablesOutput),
    "ingest_inline": (IngestInlineInput, IngestOutput),
    "list_databases": (NoInput, DatabasesOutput),
    "list_tables": (ListTablesInput, TablesListOutput),
    "get_table_schema": (GetTableSchemaInput, TableSchemaOutput),
    "execute_api_request": (ApiRequestInput, ApiRequestOutput),
    "get_database_options": (OptionsNoInput, OptionList),
    "get_table_options": (OptionsNoInput, OptionList),
}
