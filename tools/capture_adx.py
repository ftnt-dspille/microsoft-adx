#!/usr/bin/env python3
"""Capture what a FortiSOAR box returns from the ADX connector when the cluster cannot be reached.

The lab has no Azure Data Explorer cluster, so success mocks are synthetic (fixtures/synthetic/).
The one error path a lab can produce for real is Entra ID refusing the client secret: every
operation acquires its token before it touches the cluster, so a throwaway configuration with a
wrong secret captures the live 401 text for all eight operations and the 401 status class. Those
captures land in fixtures/live/. The 400, 403, 404 and 429 classes are synthetic.

Usage (lab env loaded with envrun, never sourced):
  envrun <env-file> -- python tools/capture_adx.py auth-error
  python tools/capture_adx.py sanitize-check   # refuses real tenant strings in fixtures

Env keys read (never printed): M365_TENANT_ID, M365_CLIENT_ID, plus ADX_CAPTURE_REAL_STRINGS (comma list).
The box alias defaults to 159 (override with PYFSR_INSTANCE).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "live"
CONNECTOR = "microsoft-adx-v2"
VERSION = "3.0.0"
CONFIG = "M365 Lab ADX (bad secret, capture)"
CLUSTER = "https://contoso.kusto.windows.net"  # placeholder: the token request fails before the cluster is reached

CALLS = {
    "health_check": {},
    "execute_query": {"query": "print One=1"},
    "execute_management_command": {"command": ".show databases"},
    "ingest_inline": {"database": "db", "table": "t", "data": "a,b", "data_format": "CSV"},
    "list_databases": {},
    "list_tables": {"database": "db"},
    "get_table_schema": {"table": "t", "database": "db"},
    "execute_api_request": {"endpoint": "/v1/rest/query", "method": "POST",
                            "request_body": {"csl": "print One=1"}},
}


def real_strings() -> list[str]:
    values = [os.environ.get("M365_TENANT_ID", ""), os.environ.get("M365_CLIENT_ID", "")]
    values += [x for x in os.environ.get("ADX_CAPTURE_REAL_STRINGS", "").split(",") if x.strip()]
    return [v.strip().lower() for v in values if v and v.strip()]


def sanitize(text: str) -> str:
    for value in real_strings():
        text = re.sub(re.escape(value), "redacted", text, flags=re.I)
    text = re.sub(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "00000000-0000-0000-0000-000000000000", text)
    text = re.sub(r"20\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", "2000-01-01 00:00:00Z", text)
    return text


def _write(path: Path, body: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = sanitize(json.dumps(body, indent=2)) + "\n"
    path.write_text(text)


def cmd_auth_error() -> None:
    from pyfsr.instances import InstanceRegistry
    c = InstanceRegistry.load().client(os.environ.get("PYFSR_INSTANCE", "159"))
    body = {"tenant_id": os.environ["M365_TENANT_ID"], "client_id": os.environ["M365_CLIENT_ID"],
            "client_secret": "not-the-secret", "cluster_url": CLUSTER, "default_database": "",
            "verify_ssl": True, "timeout": 30}
    c.connectors.create_configuration(CONNECTOR, body, name=CONFIG, default=False)
    try:
        for op, params in CALLS.items():
            try:
                c.connectors.execute(CONNECTOR, op, version=VERSION, config=CONFIG, params=params)
                sys.exit("unexpected success for %s" % op)
            except SystemExit:
                raise
            except Exception as error:
                text = str(error).split("  Connector ::")[0].strip()
                _write(FIXTURES / "errors" / (op + ".json"),
                       {"op": op, "source": "live", "error": text,
                        "path": "Entra ID token request (the cluster is not reached)"})
                print("LIVE", op, text[:100])
        first = CALLS["health_check"]
        try:
            c.connectors.execute(CONNECTOR, "health_check", version=VERSION, config=CONFIG, params=first)
        except Exception as error:
            text = str(error).split("  Connector ::")[0].strip()
            _write(FIXTURES / "status" / "401.json",
                   {"status": "401", "op": "health_check", "source": "live", "error": text})
    finally:
        cfg_id = c.connectors.resolve_config(CONNECTOR, CONFIG)
        if cfg_id:
            c.connectors.delete_configuration(cfg_id)
            print("REMOVED", CONFIG)


def cmd_sanitize_check() -> None:
    bad = []
    for path in sorted((ROOT / "fixtures").rglob("*.json")):
        text = path.read_text().lower()
        if any(v in text for v in real_strings()):
            bad.append(str(path))
    if bad:
        sys.exit("real strings in: " + ", ".join(bad))
    print("sanitize-check clean")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    {"auth-error": cmd_auth_error, "sanitize-check": cmd_sanitize_check}.get(
        command, lambda: sys.exit(__doc__))()
