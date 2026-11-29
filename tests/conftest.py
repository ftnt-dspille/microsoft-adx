"""Test fixtures for the Microsoft ADX connector.

- Stubs the FortiSOAR connector SDK so the connector imports standalone.
- Registers the hyphenated connector directory as the importable virtual
  package ``adx``.
- Serves a FakeKusto on a loopback ephemeral port using only the standard
  library: OAuth2 token endpoints (v2 and v1 forms), /v1/rest/query,
  /v1/rest/mgmt, /v1/rest/ingest and an echo endpoint.
"""

from __future__ import annotations

import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

CONNECTOR_DIR = Path(__file__).resolve().parent.parent

# --- stub the FortiSOAR SDK so the connector imports standalone ----------
if "connectors" not in sys.modules:
    _connectors = types.ModuleType("connectors")
    _connectors.__path__ = []
    _core = types.ModuleType("connectors.core")
    _core.__path__ = []
    _connector_mod = types.ModuleType("connectors.core.connector")

    class ConnectorError(Exception):
        pass

    import logging

    def get_logger(name):
        return logging.getLogger(name)

    class Connector:
        pass

    _connector_mod.ConnectorError = ConnectorError
    _connector_mod.get_logger = get_logger
    _connector_mod.Connector = Connector
    _core.connector = _connector_mod
    _connectors.core = _core
    sys.modules["connectors"] = _connectors
    sys.modules["connectors.core"] = _core
    sys.modules["connectors.core.connector"] = _connector_mod

# --- make the hyphenated dir importable as the 'adx' package --------------
if "adx" not in sys.modules:
    _pkg = types.ModuleType("adx")
    _pkg.__path__ = [str(CONNECTOR_DIR)]
    sys.modules["adx"] = _pkg

from adx.connections import ADXClient, _token_cache  # noqa: E402


class FakeState:
    def __init__(self):
        self.port = 0
        self.reset()

    def reset(self):
        self.token = 'adx-test-token'
        self.requests = []          # (method, path) for every call
        self.token_hits = 0         # token endpoint POSTs
        self.v2_fails = 0           # answer this many v2 token calls with invalid_scope
        self.v1_fails = 0           # answer this many v1 token calls with an error
        self.ingest_calls = 0


STATE = FakeState()

TOKEN_FORM = 'application/x-www-form-urlencoded'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _authorized(self):
        return self.headers.get('Authorization') == 'Bearer {0}'.format(STATE.token)

    def _form(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length).decode()
        return {k: v[0] for k, v in parse_qs(body).items()}

    def _json_body(self):
        length = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(length)) if length else {}

    def do_POST(self):
        STATE.requests.append((self.command, self.path))
        parsed = urlparse(self.path)
        if parsed.path.endswith('/token'):
            self._token(parsed)
            return
        if not self._authorized():
            self._send(401, {'error': {'code': 'Unauthorized',
                                       '@message': 'Authentication failure'}})
            return
        if parsed.path.startswith('/v1/rest/ingest/'):
            self._ingest(parsed)
            return
        body = self._json_body()
        if parsed.path == '/v1/rest/query':
            self._query(body)
        elif parsed.path == '/v1/rest/mgmt':
            self._mgmt(body)
        elif parsed.path == '/v1/rest/ingest':
            self._ingest(body)
        elif parsed.path == '/v1/echo':
            self._send(200, {'echo': body, 'method': 'POST'})
        else:
            self._send(404, {'error': {'code': 'PathNotFound',
                                       '@message': 'No such endpoint'}})

    def do_GET(self):
        STATE.requests.append((self.command, self.path))
        if not self._authorized():
            self._send(401, {'error': {'code': 'Unauthorized',
                                       '@message': 'Authentication failure'}})
            return
        if urlparse(self.path).path == '/v1/echo':
            self._send(200, {'method': 'GET', 'query': self.path})
            return
        self._send(404, {'error': {'code': 'PathNotFound',
                                   '@message': 'No such endpoint'}})

    # --- endpoints ---------------------------------------------------------

    def _token(self, parsed):
        STATE.token_hits += 1
        form = self._form()
        if form.get('grant_type') != 'client_credentials' or not form.get('client_id'):
            self._send(400, {'error': 'invalid_request',
                             'error_description': 'Bad token request'})
            return
        if parsed.path.endswith('/oauth2/v2.0/token'):
            if STATE.v2_fails:
                STATE.v2_fails -= 1
                self._send(400, {'error': 'invalid_scope',
                                 'error_description': 'AADSTS700043: invalid scope'})
                return
        else:
            if STATE.v1_fails:
                STATE.v1_fails -= 1
                self._send(400, {'error': 'invalid_client',
                                 'error_description': 'AADSTS700016: bad client'})
                return
        self._send(200, {'access_token': STATE.token,
                         'expires_in': 3600,
                         'token_type': 'Bearer'})

    def _query(self, body):
        csl = body.get('csl') or ''
        db = body.get('db')
        if 'NoSuchTable' in csl:
            self._send(404, {'error': {'code': 'SemanticError',
                                       '@message': "NAME: 'NoSuchTable' - SEMANTIC_ERROR: "
                                                   "table not found",
                                       '@permanent': True}})
            return
        if 'getschema' in csl:
            self._send(200, {'Tables': [
                {'TableName': 'Table_0',
                 'Columns': [{'ColumnName': 'ColumnName', 'DataType': 'String', 'ColumnType': 'string'},
                             {'ColumnName': 'ColumnOrdinal', 'DataType': 'Int32', 'ColumnType': 'int'},
                             {'ColumnName': 'ColumnType', 'DataType': 'String', 'ColumnType': 'string'}],
                 'Rows': [['Timestamp', 0, 'datetime'], ['Source', 1, 'string']]},
            ]})
            return
        if csl.startswith('print'):
            self._send(200, {'Tables': [
                {'TableName': 'Table_0',
                 'Columns': [{'ColumnName': 'One', 'ColumnType': 'Int'}],
                 'Rows': [[1]]},
            ]})
            return
        self._send(200, {'Tables': [
            {'TableName': 'Table_0',
             'Columns': [{'ColumnName': 'Timestamp', 'ColumnType': 'DateTime'},
                         {'ColumnName': 'User', 'ColumnType': 'String'},
                         {'ColumnName': 'db_marker', 'Type': 'String'}],
             'Rows': [['2026-01-01T00:00:00Z', 'alice', db or ''],
                      ['2026-01-02T00:00:00Z', 'bob', db or '']]},
        ]})

    def _mgmt(self, body):
        csl = body.get('csl') or ''
        if csl.startswith('.show databases'):
            self._send(200, {'Tables': [
                {'TableName': 'Table_0',
                 'Columns': [{'ColumnName': 'DatabaseName', 'ColumnType': 'String'},
                             {'ColumnName': 'PrettyName', 'ColumnType': 'String'}],
                 'Rows': [['Samples', ''], ['Security', 'Logs']]},
                {'TableName': 'QueryStatus',
                 'Columns': [{'ColumnName': 'Timestamp', 'ColumnType': 'DateTime'},
                             {'ColumnName': 'StatusCode', 'ColumnType': 'Int'}],
                 'Rows': [['2026-01-01T00:00:00Z', 200]]},
            ]})
            return
        if csl.startswith('.show tables'):
            self._send(200, {'Tables': [
                {'TableName': 'Table_0',
                 'Columns': [{'ColumnName': 'TableName', 'ColumnType': 'String'},
                             {'ColumnName': 'DatabaseName', 'ColumnType': 'String'}],
                 'Rows': [['AlertsRaw', 'Security'], ['Events', 'Security']]},
            ]})
            return
        if csl.startswith('.show table'):
            self._send(200, {'Tables': [
                {'TableName': 'Table_0',
                 'Columns': [{'ColumnName': 'ColumnName', 'ColumnType': 'String'},
                             {'ColumnName': 'ColumnType', 'ColumnType': 'String'}],
                 'Rows': [['Timestamp', 'datetime'], ['Source', 'string']]},
            ]})
            return
        self._send(400, {'error': {'code': 'SemanticError',
                                   '@message': 'Bad command'}})

    def _ingest(self, parsed):
        """Streaming ingestion: POST /v1/rest/ingest/{database}/{table}?streamFormat=..., the data is the body."""
        STATE.ingest_calls += 1
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length).decode()
        parts = parsed.path.split('/')
        table = parts[-1] if len(parts) >= 6 else ''
        if table == 'Reject':
            self._send(400, {'error': {'code': 'BadRequest',
                                       '@message': 'Table not found'}})
            return
        rows = len([line for line in raw.splitlines() if line.strip()])
        self._send(200, {'Tables': [
            {'TableName': 'Table_0',
             'Columns': [{'ColumnName': 'ConsumedRecordsCount', 'DataType': 'Int64', 'ColumnType': 'long'}],
             'Rows': [[rows]]},
        ]})


@pytest.fixture()
def fake():
    STATE.reset()
    _token_cache.clear()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    STATE.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield STATE
    server.shutdown()
    server.server_close()


@pytest.fixture()
def config(fake):
    return {
        'cluster_url': 'http://127.0.0.1:{0}'.format(STATE.port),
        'authority_host': 'http://127.0.0.1:{0}'.format(STATE.port),
        'tenant_id': '11111111-1111-1111-1111-111111111111',
        'client_id': 'app-client-id',
        'client_secret': 'app-secret',
        'default_database': 'Security',
        'verify_ssl': False,
        'timeout': '5',
    }


def make_client(config, **overrides):
    merged = dict(config)
    merged.update(overrides)
    return ADXClient(
        cluster_url=merged['cluster_url'],
        tenant_id=merged['tenant_id'],
        client_id=merged['client_id'],
        client_secret=merged['client_secret'],
        database=merged.get('default_database'),
        verify_ssl=merged.get('verify_ssl', False),
        timeout=merged.get('timeout') or 30,
        authority_host=merged.get('authority_host'),
    )
