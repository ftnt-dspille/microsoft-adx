"""Operation handlers for the Microsoft ADX (Azure Data Explorer) connector."""

from __future__ import annotations

from .connections import ADXClient, ConnectorError, json_object

# Streaming formats that accept inline text data. Parquet/AVRO/ORC need binary
# payloads and are deliberately not offered for inline ingestion.
INLINE_FORMATS = ('CSV', 'JSON', 'MULTILINEJSON', 'TSV', 'SCSV', 'SOHSV', 'TXT')


def _client(config):
    return ADXClient(
        cluster_url=config.get('cluster_url'),
        tenant_id=config.get('tenant_id'),
        client_id=config.get('client_id'),
        client_secret=config.get('client_secret'),
        database=config.get('default_database'),
        verify_ssl=_bool_param(config.get('verify_ssl')),
        timeout=config.get('timeout') or 30,
        authority_host=config.get('authority_host'),
        auth_base_url=config.get('auth_base_url'),
        api_base_url=config.get('api_base_url'),
    )


def _bool_param(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('true', '1', 'yes')


def health_check(config, params=None, **_):
    """Connectivity check: acquire a token and run a trivial query."""
    client = _client(config)
    result = client.query('print One=1')
    return {'connected': True,
            'cluster': client.cluster,
            'database': client.database or '(none)',
            'row_count': result['row_count']}


def _check_health(config, connector_info=None, **_):
    return health_check(config, {}, connector_info=connector_info)


def execute_query(config, params, **_):
    client = _client(config)
    return client.query(
        params.get('query'),
        database=params.get('database'),
        properties=json_object(params.get('request_properties'), 'Request Properties') or None,
    )


def execute_management_command(config, params, **_):
    client = _client(config)
    return client.management(
        params.get('command'),
        database=params.get('database'),
        properties=json_object(params.get('request_properties'), 'Request Properties') or None,
    )


def ingest_inline(config, params, **_):
    client = _client(config)
    data_format = (params.get('data_format') or 'CSV').strip().upper()
    if data_format not in INLINE_FORMATS:
        raise ConnectorError('data_format must be one of: {0}'.format(', '.join(INLINE_FORMATS)))
    return client.ingest_inline(
        database=params.get('database') or config.get('default_database'),
        table=params.get('table'),
        source=params.get('data'),
        data_format=data_format,
        mapping_name=params.get('mapping_name') or None,
    )


def list_databases(config, params=None, **_):
    client = _client(config)
    result = client.management('.show databases | project DatabaseName, PrettyName')
    names = [record.get('DatabaseName') for record in result['primary']['records']
             if record.get('DatabaseName')]
    return {'databases': names, 'count': len(names)}


def list_tables(config, params, **_):
    client = _client(config)
    command = '.show tables'
    table = (params.get('table') or '').strip()
    if table:
        command = '.show tables ({0})'.format(table)
    result = client.management(command, database=params.get('database'))
    records = result['primary']['records']
    return {'tables': [r.get('TableName') for r in records if r.get('TableName')],
            'count': len(records)}


def get_table_schema(config, params, **_):
    """Column names and types from `['table'] | getschema` (the query endpoint; .show ... cslschema has one string row)."""
    client = _client(config)
    table = (params.get('table') or '').strip()
    if not table:
        raise ConnectorError('table is required')
    if "'" in table or '\\' in table:
        raise ConnectorError('table name must not contain quotes or backslashes')
    result = client.query("['{0}'] | getschema | project ColumnName, ColumnOrdinal, ColumnType".format(table),
                          database=params.get('database'))
    records = result['primary']['records']
    columns = {}
    for record in records:
        name = record.get('ColumnName')
        if name:
            columns[name] = record.get('ColumnType')
    return {'table': table, 'columns': columns,
            'column_order': [r.get('ColumnName') for r in records if r.get('ColumnName')]}


#: Picker lists are capped: a dropdown must open fast on a cluster with many tables.
PICKER_LIMIT = 200


def get_database_options(config, params=None, **_):
    """Database names for the Database dropdowns (hidden from the palette)."""
    names = list_databases(config)['databases']
    return names[:PICKER_LIMIT]


def get_table_options(config, params=None, **_):
    """Table names of the database the form selected (the Table dropdown; re-run on a database change)."""
    client = _client(config)
    result = client.management('.show tables', database=(params or {}).get('database'))
    names = [r.get('TableName') for r in result['primary']['records'] if r.get('TableName')]
    return sorted(names)[:PICKER_LIMIT]


def execute_api_request(config, params, **_):
    """Any REST endpoint on the configured cluster (generic escape hatch)."""
    client = _client(config)
    return client.api_request(
        method=params.get('method') or 'GET',
        endpoint=params.get('endpoint'),
        query_params=json_object(params.get('query_params'), 'Query Parameters') or None,
        request_body=json_object(params.get('request_body'), 'Request Body') or None,
        extra_headers=json_object(params.get('extra_headers'), 'Extra Headers') or None,
    )


operations = {
    'health_check': health_check,
    'execute_query': execute_query,
    'execute_management_command': execute_management_command,
    'ingest_inline': ingest_inline,
    'list_databases': list_databases,
    'list_tables': list_tables,
    'get_table_schema': get_table_schema,
    'execute_api_request': execute_api_request,
    'get_database_options': get_database_options,
    'get_table_options': get_table_options,
}
