"""Offline tests for the Microsoft ADX connector (loopback FakeKusto, no network)."""

from __future__ import annotations

import ast
import json

import pytest
from conftest import CONNECTOR_DIR, make_client

from adx.connections import ADXClient, ConnectorError, _token_cache, parse_tables
from adx.operations import operations


def test_info_json_and_operations_agree():
    info = json.loads((CONNECTOR_DIR / 'info.json').read_text())
    declared = {op['operation'] for op in info['operations']}
    assert declared == set(operations), 'info.json and operations.py disagree'
    assert info['name'] == 'microsoft-adx-v2'


def test_client_boundary_methods_exist():
    """Every ADXClient method called from operations.py exists on the class.

    Offline mocks hide a renamed method until a live box dies mid-run; this
    AST check closes that gap. Only called methods count, not attribute reads.
    """
    source = (CONNECTOR_DIR / 'operations.py').read_text()
    tree = ast.parse(source)
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == 'client':
            called.add(node.func.attr)
    missing = sorted(c for c in called if not callable(getattr(ADXClient, c, None)))
    assert not missing, 'operations.py calls missing ADXClient methods: {0}'.format(missing)


def test_health_check_acquires_token_once(config, fake):
    from adx.operations import health_check
    result = health_check(config, {})
    assert result['connected'] is True
    assert result['database'] == 'Security'
    assert fake.token_hits == 1


def test_token_is_cached_across_operations(config, fake):
    from adx.operations import execute_query, list_databases
    execute_query(config, {'query': 'print One=1'})
    list_databases(config, {})
    assert fake.token_hits == 1, 'the second operation must reuse the cached token'


def test_a_different_secret_never_reuses_a_cached_token(config, fake):
    from adx.operations import list_databases
    list_databases(config, {})  # caches the token for the configured secret
    real = make_client(config)
    other = make_client(dict(config, client_secret='not-the-real-secret'))
    assert real._token_key() != other._token_key(), 'a wrong secret must not share the cached token'
    assert config['client_secret'] not in repr(list(_token_cache)), 'the cache holds a digest, not the secret'


def test_v2_scope_rejected_falls_back_to_v1(config, fake):
    fake.v2_fails = 1
    client = make_client(config)
    assert client.get_token() == fake.token
    methods = [path for _, path in fake.requests if path.endswith('/token')]
    assert methods[0].endswith('/oauth2/v2.0/token')
    assert methods[1].endswith('/oauth2/token')


def test_both_token_endpoints_failing_raises(config, fake):
    fake.v2_fails = 1
    fake.v1_fails = 1
    with pytest.raises(ConnectorError) as excinfo:
        make_client(config).get_token()
    assert 'access token' in str(excinfo.value)


def test_query_returns_records_and_primary(config):
    from adx.operations import execute_query
    result = execute_query(config, {'query': 'MyTable | take 5'})
    assert result['row_count'] == 2
    assert result['primary']['columns'] == ['Timestamp', 'User', 'db_marker']
    assert result['primary']['records'][0]['User'] == 'alice'
    assert result['database'] == 'Security'
    assert result['csl'] == 'MyTable | take 5'


def test_query_param_overrides_default_database(config, fake):
    from adx.operations import execute_query
    result = execute_query(config, {'query': 'T | take 1', 'database': 'Samples'})
    assert result['primary']['records'][0]['db_marker'] == 'Samples'


def test_query_without_csl_is_rejected(config):
    from adx.operations import execute_query
    with pytest.raises(ConnectorError):
        execute_query(config, {'query': '   '})


def test_query_error_is_normalized(config):
    from adx.operations import execute_query
    with pytest.raises(ConnectorError) as excinfo:
        execute_query(config, {'query': 'NoSuchTable | take 1'})
    message = str(excinfo.value)
    assert 'SEMANTIC_ERROR' in message
    assert 'permanent' in message


def test_list_databases_skips_status_table(config):
    from adx.operations import list_databases
    result = list_databases(config, {})
    assert result['databases'] == ['Samples', 'Security']
    assert result['count'] == 2


def test_management_command_runs_on_mgmt_endpoint(config, fake):
    from adx.operations import execute_management_command
    result = execute_management_command(config, {'command': '.show tables'})
    assert result['csl'] == '.show tables'
    assert result['row_count'] >= 1
    assert result['primary']['records'], 'management results carry records'


def test_list_tables(config):
    from adx.operations import list_tables
    result = list_tables(config, {})
    assert result['tables'] == ['AlertsRaw', 'Events']


def test_get_table_schema(config):
    from adx.operations import get_table_schema
    result = get_table_schema(config, {'table': 'AlertsRaw'})
    assert result['columns'] == {'Timestamp': 'datetime', 'Source': 'string'}
    assert result['column_order'] == ['Timestamp', 'Source']


def test_ingest_inline_success(config, fake):
    from adx.operations import ingest_inline
    result = ingest_inline(config, {'table': 'AlertsRaw', 'data': 'a,b\n1,2'})
    assert result['ingestion_status'] == 'Succeeded'
    assert result['rows_ingested'] == 2
    assert fake.ingest_calls == 1


def test_ingest_inline_posts_raw_data_to_the_table_path(config, fake):
    from adx.operations import ingest_inline
    ingest_inline(config, {'table': 'AlertsRaw', 'data': 'a,b\n1,2', 'data_format': 'TSV'})
    paths = [path for _, path in fake.requests if path.startswith('/v1/rest/ingest/')]
    assert paths == ['/v1/rest/ingest/Security/AlertsRaw?streamFormat=Tsv']


def test_ingest_inline_rejects_unknown_format(config):
    from adx.operations import ingest_inline
    with pytest.raises(ConnectorError):
        ingest_inline(config, {'table': 'T', 'data': 'x', 'data_format': 'PARQUET'})
    with pytest.raises(ConnectorError):
        ingest_inline(config, {'table': 'T', 'data': 'x', 'data_format': 'CSV23'})


def test_ingest_inline_requires_table_and_data(config):
    from adx.operations import ingest_inline
    with pytest.raises(ConnectorError):
        ingest_inline(config, {'data': 'x'})
    with pytest.raises(ConnectorError):
        ingest_inline(config, {'table': 'T'})


def test_ingest_error_normalized(config):
    from adx.operations import ingest_inline
    with pytest.raises(ConnectorError) as excinfo:
        ingest_inline(config, {'table': 'Reject', 'data': 'x'})
    assert 'Table not found' in str(excinfo.value)


def test_api_request_echo(config, fake):
    from adx.operations import execute_api_request
    result = execute_api_request(config, {
        'endpoint': '/v1/echo',
        'method': 'POST',
        'request_body': {'hello': 'world'},
        'extra_headers': {'x-ms-app': 'FortiSOAR'},
    })
    assert result['status'] == 'success'
    assert result['response']['echo'] == {'hello': 'world'}


def test_api_request_get_carries_query_params(config, fake):
    from adx.operations import execute_api_request
    result = execute_api_request(config, {
        'endpoint': '/v1/echo',
        'query_params': {'csl': 'print 1'},
    })
    assert 'csl=print+1' in result['response']['query'] or \
        'csl=print%201' in result['response']['query']


def test_api_request_refuses_full_url(config):
    from adx.operations import execute_api_request
    with pytest.raises(ConnectorError) as excinfo:
        execute_api_request(config, {'endpoint': 'https://evil.example.com/v1/rest/query'})
    assert 'not a full URL' in str(excinfo.value)


def test_api_request_refuses_traversal(config):
    from adx.operations import execute_api_request
    with pytest.raises(ConnectorError):
        execute_api_request(config, {'endpoint': '/v1/../../admin'})


def test_bad_credentials_fail_on_both_endpoints(config, fake):
    client = make_client(config, client_secret='wrong')
    fake.v2_fails = 1
    fake.v1_fails = 1
    with pytest.raises(ConnectorError) as excinfo:
        client.get_token()
    assert 'access token' in str(excinfo.value)
    assert fake.token_hits == 2


def test_parse_tables_picks_primary_not_status():
    payload = {'Tables': [
        {'TableName': 'QueryStatus',
         'Columns': [{'Name': 'StatusCode', 'Type': 'Int'}],
         'Rows': [[200]]},
        {'TableName': 'Table_0',
         'Columns': [{'Name': 'Name', 'Type': 'String'}],
         'Rows': [['x']]},
    ]}
    parsed = parse_tables(payload)
    assert parsed['primary']['name'] == 'Table_0'
    assert parsed['row_count'] == 1


def test_parse_tables_empty():
    parsed = parse_tables({})
    assert parsed['tables'] == []
    assert parsed['row_count'] == 0


def test_cluster_url_normalization():
    from adx.connections import normalize_cluster
    assert normalize_cluster('help.kusto.windows.net') == 'https://help.kusto.windows.net'
    assert normalize_cluster('https://a.kusto.windows.net/') == 'https://a.kusto.windows.net'
    assert normalize_cluster('http://127.0.0.1:8080') == 'http://127.0.0.1:8080'
    with pytest.raises(ConnectorError):
        normalize_cluster('   ')
    with pytest.raises(ConnectorError):
        normalize_cluster('ftp://a.kusto.windows.net')
    with pytest.raises(ConnectorError):
        normalize_cluster('http://a.kusto.windows.net')


def test_get_database_options_lists_plain_names(config):
    from adx.operations import get_database_options
    names = get_database_options(config, {})
    assert names == ['Samples', 'Security']
    assert all(isinstance(n, str) for n in names)


def test_get_table_options_takes_the_database_from_the_form(config):
    from adx.operations import get_table_options
    assert get_table_options(config, {'database': 'Samples', 'query': 'ignored'}) == ['AlertsRaw', 'Events']
