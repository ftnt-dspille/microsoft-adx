"""Kusto (Azure Data Explorer) REST client used by the connector operations.

Wire format (https://learn.microsoft.com/azure/data-explorer/kusto/api/rest/):

- query:    POST /v1/rest/query    body {"db": ..., "csl": ..., "properties": {...}}
- mgmt:     POST /v1/rest/mgmt     same body; control commands
- ingest:   POST /v1/rest/ingest   body {"db", "table", "source", "ingestionProperties"}

Auth: OAuth2 client credentials against Microsoft Entra ID. The v2 token
endpoint (scope "<cluster>/.default") is tried first; if the tenant rejects
the scope form the legacy v1 endpoint (resource=<cluster>) is tried. Tokens
are cached in-process per (tenant, client, cluster) until shortly before
expiry.

A Kusto response is {"Tables": [{"TableName", "Columns": [{"Name", "Type"}],
"Rows": [[...]]}, ...]}. parse_tables() turns that into plain structures and
picks the first result table as "primary" so playbooks can consume rows
without knowing table naming.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from urllib.parse import quote, unquote, urlparse, urlsplit

import requests

from connectors.core.connector import ConnectorError, get_logger

logger = get_logger('microsoft-adx-v2')

DEFAULT_TIMEOUT = 30
_TOKEN_REFRESH_MARGIN = 60  # seconds before expiry a cached token is stale

#: Operation data format -> the streamFormat query value of POST /v1/rest/ingest/{db}/{table}.
STREAM_FORMATS = {'CSV': 'Csv', 'JSON': 'Json', 'MULTILINEJSON': 'MultiJSON', 'TSV': 'Tsv',
                  'SCSV': 'Scsv', 'SOHSV': 'Sohsv', 'TXT': 'Txt'}


def normalize_cluster(cluster: str) -> str:
    """A cluster URL, or an error.

    Accepts "https://help.kusto.windows.net",
    "help.kusto.windows.net" or "help.kusto.windows.net/".
    Plain http is allowed only for loopback addresses (port-forwarded
    development clusters); every other host must be https.
    """
    cluster = (cluster or '').strip().rstrip('/')
    if not cluster:
        raise ConnectorError('Cluster URL is required')
    if '://' in cluster and not (cluster.startswith('http://') or cluster.startswith('https://')):
        raise ConnectorError('Cluster URL must be an http(s) URL, for example '
                             'https://mycluster.kusto.windows.net')
    if not (cluster.startswith('http://') or cluster.startswith('https://')):
        cluster = 'https://' + cluster
    parsed = urlparse(cluster)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ConnectorError('Cluster URL must be an http(s) URL, for example '
                             'https://mycluster.kusto.windows.net')
    host = (parsed.hostname or '').lower()
    if parsed.scheme == 'http' and host not in ('127.0.0.1', 'localhost', '::1'):
        raise ConnectorError('Cluster URL must use https, for example '
                             'https://mycluster.kusto.windows.net')
    return cluster


def safe_endpoint(endpoint: str) -> str:
    """A path on the configured cluster, or an error.

    A full URL, a ".." segment (also percent-encoded, up to three layers) or a
    backslash is refused, so the bearer token can never be sent to another
    host.
    """
    endpoint = str(endpoint or '').strip()
    if not endpoint:
        raise ConnectorError('Endpoint is required')
    path = endpoint.split('?')[0]
    decoded = path
    for _ in range(3):
        decoded = unquote(decoded)
    if urlparse(endpoint).scheme or urlparse(endpoint).netloc or \
            '..' in decoded.split('/') or '\\' in decoded:
        raise ConnectorError('Endpoint must be a path on the configured cluster, '
                             'for example /v1/rest/query - not a full URL')
    return endpoint if endpoint.startswith('/') else '/' + endpoint


def _column_name(column: dict):
    """Column name from a v1 REST column: "ColumnName" (the live shape), "Name" tolerated."""
    return column.get('ColumnName') or column.get('Name')


def _column_type(column: dict):
    """Column type from a v1 REST column: "ColumnType" (the live shape), "Type" tolerated."""
    return column.get('ColumnType') or column.get('Type')


def parse_tables(payload: dict) -> dict:
    """Turn a Kusto REST response into tables, rows and records.

    Returns {"tables": [...], "primary": {...}, "row_count": n} where each
    table is {"name", "columns": ["name", ...], "column_types": [...],
    "rows": [[...]], "records": [{name: value}]} and primary is the first
    table that is not the framework's QueryStatus/DataSetCompletion table.
    """
    tables_in = (payload or {}).get('Tables') or []
    tables = []
    for index, table in enumerate(tables_in):
        columns = [_column_name(c) for c in (table.get('Columns') or [])]
        types = [_column_type(c) for c in (table.get('Columns') or [])]
        rows = table.get('Rows') or []
        tables.append({
            'name': table.get('TableName') or 'Table_{0}'.format(index),
            'index': index,
            'columns': columns,
            'column_types': types,
            'rows': rows,
            'records': [dict(zip(columns, row)) for row in rows],
        })
    primary = None
    for table in tables:
        name = (table['name'] or '').lower()
        columns_lower = [c.lower() for c in table['columns']]
        if name not in ('querystatus', 'datasetcompletion') \
                and 'statuscode' not in columns_lower:
            primary = table
            break
    if primary is None and tables:
        primary = tables[0]
    return {
        'tables': tables,
        'primary': primary or {'name': None, 'columns': [], 'rows': [], 'records': []},
        'row_count': len(primary['rows']) if primary else 0,
    }


def extract_status(payload: dict) -> dict:
    """The framework's status table of a response, when present.

    Management responses carry a QueryStatus / DataSetCompletion table whose
    rows say whether the command itself succeeded (StatusCode column).
    """
    for table in (payload or {}).get('Tables') or []:
        name = (table.get('TableName') or '').lower()
        columns = [_column_name(c) for c in (table.get('Columns') or [])]
        if name in ('querystatus', 'datasetcompletion') or 'statuscode' in [c.lower() for c in columns]:
            records = [dict(zip(columns, row)) for row in (table.get('Rows') or [])]
            return {'table': table.get('TableName'), 'records': records}
    return {}


DEFAULT_AUTHORITY = 'https://login.microsoftonline.com'


def override_base(value, default: str, label: str) -> str:
    """The base URL of an optional override field. Empty means the real service (``default``); anything else
    must be an http(s) URL with no credentials, query or fragment, so a mock server or proxy can stand in."""
    value = str(value or '').strip()
    if not value:
        return default
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.username
                 and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ConnectorError('%s must be an http or https URL without credentials, query or fragment: %r'
                             % (label, value))
    return value.rstrip('/')



def normalize_authority(host: str) -> str:
    """The Entra ID authority host, normalized.

    Defaults to the global cloud. Sovereign clouds pass their own host, for
    example https://login.microsoftonline.us or
    https://login.china.cloudapi.cn.
    """
    host = (host or '').strip().rstrip('/')
    if not host:
        return DEFAULT_AUTHORITY
    if '://' in host and not (host.startswith('http://') or host.startswith('https://')):
        raise ConnectorError('Authority host must be an http(s) URL, for example '
                             'https://login.microsoftonline.com')
    if not (host.startswith('http://') or host.startswith('https://')):
        host = 'https://' + host
    parsed = urlparse(host)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ConnectorError('Authority host must be an http(s) URL, for example '
                             'https://login.microsoftonline.com')
    if parsed.scheme == 'http' and (parsed.hostname or '').lower() \
            not in ('127.0.0.1', 'localhost', '::1'):
        raise ConnectorError('Authority host must use https, for example '
                             'https://login.microsoftonline.com')
    return host


class ADXClient:
    """Minimal Kusto REST client with Entra client-credential auth."""

    def __init__(self, cluster_url: str, tenant_id: str, client_id: str,
                 client_secret: str, database: str = None,
                 verify_ssl: bool = True, timeout: int = DEFAULT_TIMEOUT,
                 authority_host: str = DEFAULT_AUTHORITY, auth_base_url: str = None,
                 api_base_url: str = None):
        self.cluster = normalize_cluster(cluster_url)
        self.tenant_id = (tenant_id or '').strip()
        self.client_id = (client_id or '').strip()
        self.client_secret = client_secret
        if not self.tenant_id:
            raise ConnectorError('Tenant ID is required')
        if not self.client_id:
            raise ConnectorError('Client ID is required')
        if not self.client_secret:
            raise ConnectorError('Client Secret is required')
        self.database = (database or '').strip() or None
        self.verify_ssl = verify_ssl if verify_ssl is not None else True
        self.timeout = int(timeout or DEFAULT_TIMEOUT)
        self.authority_host = normalize_authority(authority_host)
        # Optional overrides (empty = the real hosts) so a mock server can stand in for demos and tests. The token
        # scope keeps naming the real cluster; only the place calls are sent to changes.
        self._authority_overridden = bool(str(auth_base_url or '').strip())
        self.authority_host = override_base(auth_base_url, self.authority_host, 'Authority base URL (override)')
        self.base_url = override_base(api_base_url, self.cluster, 'API base URL (override)')
        self.session = requests.Session()

    # --- auth -----------------------------------------------------------

    def _authority(self, version: str) -> str:
        # The default keeps its historical '//' before oauth2 (Entra accepts it); an override gets a clean path.
        if self._authority_overridden:
            version = version.lstrip('/')
        return '{0}/{1}/{2}'.format(self.authority_host, self.tenant_id, version)

    def _fetch_token(self) -> dict:
        """Client-credential token for this cluster; v2 endpoint, v1 fallback."""
        scope = self.cluster + '/.default'
        attempts = [
            ('/oauth2/v2.0/token', {'grant_type': 'client_credentials',
                                    'client_id': self.client_id,
                                    'client_secret': self.client_secret,
                                    'scope': scope}),
            ('/oauth2/token', {'grant_type': 'client_credentials',
                               'client_id': self.client_id,
                               'client_secret': self.client_secret,
                               'resource': self.cluster}),
        ]
        last_error = ''
        for version, data in attempts:
            try:
                response = self.session.post(self._authority(version), data=data,
                                             timeout=self.timeout, verify=self.verify_ssl)
            except requests.RequestException as error:
                raise ConnectorError('Token request failed: {0}'.format(error))
            if response.status_code == 200:
                return response.json()
            try:
                detail = response.json().get('error_description') or ''
            except ValueError:
                detail = response.text[:200]
            last_error = 'HTTP {0}: {1}'.format(response.status_code, detail)
        raise ConnectorError('Could not get an access token for the cluster: {0}'.format(last_error))

    def _token_key(self) -> tuple:
        # The secret is part of the key (as a digest, never stored in clear): a configuration with the same tenant,
        # client and cluster but a wrong secret must be refused by Entra, not served another configuration's token.
        fingerprint = hashlib.sha256(str(self.client_secret or '').encode('utf-8')).hexdigest()
        return (self.authority_host, self.tenant_id.lower(), self.client_id.lower(), self.cluster, fingerprint)

    def get_token(self) -> str:
        """A cached access token, refreshed before expiry."""
        key = self._token_key()
        with _token_lock:
            cached = _token_cache.get(key)
            if cached and cached['expires_at'] - _TOKEN_REFRESH_MARGIN > time.time():
                return cached['token']
            token_response = self._fetch_token()
            token = token_response.get('access_token')
            if not token:
                raise ConnectorError('Token response carried no access_token')
            try:
                expires_in = int(token_response.get('expires_in') or 3600)
            except (TypeError, ValueError):
                expires_in = 3600
            _token_cache[key] = {'token': token, 'expires_at': time.time() + expires_in}
            return token

    # --- transport ------------------------------------------------------

    def _headers(self) -> dict:
        return {
            'Authorization': 'Bearer {0}'.format(self.get_token()),
            'Accept': 'application/json',
            'Content-Type': 'application/json; charset=utf-8',
            'x-ms-client-request-id': '{0};{1}'.format('fortisoar-microsoft-adx-v2', uuid.uuid4()),
        }

    def request(self, method: str, endpoint: str, query_params: dict = None,
                json_body: dict = None, extra_headers: dict = None,
                raw_body: str = None, content_type: str = None) -> dict:
        """One HTTP call against the configured cluster, errors normalized.

        A raw_body (text) is sent as the request body instead of json_body (streaming ingestion).
        """
        method = (method or 'GET').upper()
        url = self.base_url + safe_endpoint(endpoint)
        headers = self._headers()
        if content_type:
            headers['Content-Type'] = content_type
        if extra_headers:
            headers.update({str(k): str(v) for k, v in extra_headers.items()})
        body_kwargs = {}
        if raw_body is not None:
            body_kwargs['data'] = raw_body.encode('utf-8')
        elif method not in ('GET', 'DELETE'):
            body_kwargs['json'] = json_body
        try:
            response = self.session.request(method, url, params=query_params,
                                            headers=headers, timeout=self.timeout,
                                            verify=self.verify_ssl, **body_kwargs)
        except requests.RequestException as error:
            raise ConnectorError('{0} {1} failed: {2}'.format(method, url, error))
        if response.status_code >= 400:
            raise ConnectorError(_http_error(method, endpoint, response))
        try:
            return response.json()
        except ValueError:
            raise ConnectorError('{0} {1} returned a non-JSON response '
                                 '(HTTP {2})'.format(method, endpoint, response.status_code))

    # --- Kusto operations -------------------------------------------------

    def query(self, csl: str, database: str = None, properties: dict = None) -> dict:
        return self._run('/v1/rest/query', csl, database, properties)

    def management(self, csl: str, database: str = None, properties: dict = None) -> dict:
        return self._run('/v1/rest/mgmt', csl, database, properties)

    def _run(self, endpoint: str, csl: str, database: str, properties: dict) -> dict:
        if not (csl or '').strip():
            raise ConnectorError('A query or command (csl) is required')
        body = {'csl': csl}
        db = (database or self.database or '').strip()
        if db:
            body['db'] = db
        if properties:
            body['properties'] = properties
        payload = self.request('POST', endpoint, json_body=body)
        parsed = parse_tables(payload)
        parsed['status'] = extract_status(payload)
        parsed['csl'] = csl
        parsed['database'] = db
        return parsed

    def ingest_inline(self, database: str, table: str, source: str,
                      data_format: str = 'CSV', mapping_name: str = None) -> dict:
        """Stream inline data into a table: POST /v1/rest/ingest/{database}/{table}.

        The data is the raw request body; the format and an optional ingestion mapping are query
        parameters (streamFormat, mappingName). Streaming ingestion must be enabled on the cluster.
        """
        if not (database or '').strip():
            raise ConnectorError('Database is required for ingestion')
        if not (table or '').strip():
            raise ConnectorError('Table is required for ingestion')
        if source is None or not str(source).strip():
            raise ConnectorError('Data is required for ingestion')
        stream_format = STREAM_FORMATS.get(data_format)
        if stream_format is None:
            raise ConnectorError('Unsupported data format for streaming ingestion: {0}'.format(data_format))
        params = {'streamFormat': stream_format}
        if mapping_name:
            params['mappingName'] = mapping_name
        path = '/v1/rest/ingest/{0}/{1}'.format(quote(database.strip(), safe=''), quote(table.strip(), safe=''))
        payload = self.request('POST', path, query_params=params,
                               raw_body=str(source),
                               content_type='text/plain; charset=utf-8')
        # A successful stream answers with a result table; ConsumedRecordsCount is the rows accepted.
        parsed = parse_tables(payload)
        records = parsed['primary']['records']
        consumed = records[0].get('ConsumedRecordsCount') if records else None
        try:
            rows = int(consumed) if consumed is not None else 0
        except (TypeError, ValueError):
            rows = 0
        return {'ingestion_status': 'Succeeded' if rows > 0 else 'NoRowsConsumed',
                'rows_ingested': rows,
                'database': database.strip(), 'table': table.strip(),
                'raw': parsed['primary']['records']}

    def api_request(self, method: str, endpoint: str, query_params: dict = None,
                    request_body: dict = None, extra_headers: dict = None) -> dict:
        """Any REST endpoint on the configured cluster; JSON parsed when JSON."""
        payload = self.request(method, endpoint, query_params=query_params,
                               json_body=request_body, extra_headers=extra_headers)
        result = {'status': 'success', 'endpoint': endpoint}
        if isinstance(payload, dict) and 'Tables' in payload:
            parsed = parse_tables(payload)
            result.update(parsed)
            result['status'] = extract_status(payload)
        else:
            result['response'] = payload
        return result


_token_cache = {}
_token_lock = threading.Lock()


def _http_error(method: str, endpoint: str, response) -> str:
    """The error text Kusto puts in a non-2xx response, in one line."""
    try:
        payload = response.json()
    except ValueError:
        return '{0} {1} returned HTTP {2}: {3}'.format(
            method, endpoint, response.status_code, response.text[:200])
    error = payload.get('error') if isinstance(payload, dict) else None
    if isinstance(error, dict):
        message = error.get('@message') or error.get('message') or error.get('description')
        code = error.get('code') or error.get('@type')
        inner = error.get('@permanent') is True and '(permanent)' or ''
        return '{0} {1} returned HTTP {2} {3}: {4} {5}'.format(
            method, endpoint, response.status_code, code or '', message or '', inner).strip()
    return '{0} {1} returned HTTP {2}: {3}'.format(
        method, endpoint, response.status_code, json.dumps(payload)[:300])


def json_object(value, name: str) -> dict:
    """A dict from a dict or a JSON object string, or an error."""
    if value in (None, '', 'null'):
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            raise ConnectorError('{0} must be a JSON object'.format(name))
        if isinstance(parsed, dict):
            return parsed
    raise ConnectorError('{0} must be a JSON object'.format(name))
