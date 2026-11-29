#!/usr/bin/env python3
"""Capture live Azure Data Explorer responses from a FortiSOAR box into the fixtures.

Runs every operation against a real cluster through the box's connector configuration, keeps the raw
result in a local capture directory (never tracked), and writes sanitized copies into fixtures/live/.

Usage (credentials are read from the environment, never printed; load them with envrun):
  envrun <env-file> -- python tools/capture_adx.py config       # default configuration, real cluster
  envrun <env-file> -- python tools/capture_adx.py capture      # good sweep, then the error sweep on a
                                                                # database that does not exist; writes fixtures
  python tools/capture_adx.py sanitize-check                    # refuses real strings in fixtures/

Environment:
  ADX_CLUSTER_URL       https://<cluster-name>.<region>.kusto.windows.net
  M365_TENANT_ID, M365_CLIENT_ID, M365_CLIENT_SECRET   the app registration (Viewer + Ingestor on socdb)
  ADX_CAPTURE_REAL_STRINGS   optional comma list of extra strings to scrub (cluster name, user names)
  PYFSR_INSTANCE        box alias (default 159)
  ADX_CAPTURES          local directory for raw captures (default ./adx-captures, gitignore it)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "live"
CONNECTOR = "microsoft-adx-v2"
VERSION = "3.1.3"
CONFIG = "ADX Lab socdb"
BAD_CONFIG = "ADX Lab nosuchdb"
DATABASE = "socdb"
PLACEHOLDER_CLUSTER = "https://contoso.kusto.windows.net"

#: operation -> parameters for the success sweep (the seeded socdb tables)
SWEEP_PARAMS = {
    "health_check": {},
    "execute_query": {"query": "SigninLogs | summarize Logins=count() by ResultType | order by Logins desc | take 5"},
    "execute_management_command": {"command": ".show tables | project TableName, Folder"},
    "ingest_inline": {"table": "AdxConnectorProbe",
                      "data": "2000-01-01T00:00:00Z,probe-user@example.com,203.0.113.10\n"
                              "2000-01-01T00:01:00Z,probe-user@example.com,203.0.113.11",
                      "data_format": "CSV"},
    "list_databases": {},
    "list_tables": {"database": DATABASE},
    "get_table_schema": {"table": "SigninLogs", "database": DATABASE},
    "execute_api_request": {"endpoint": "/v1/rest/query", "method": "POST",
                            "request_body": {"db": DATABASE, "csl": "DeviceEvents | count"}},
    "get_database_options": {},
    "get_table_options": {"database": DATABASE},
}

def _as_bad_database(params: dict) -> dict:
    """The success parameters with every database pointed at a database that does not exist."""
    out = {}
    for key, value in params.items():
        if key == "database":
            out[key] = "nosuchdb"
        elif key == "request_body" and isinstance(value, dict):
            out[key] = dict(value, db="nosuchdb")
        else:
            out[key] = value
    return out


#: error provocations on the bad database (the cluster refuses: Entity ID 'nosuchdb' was not found)
ERROR_PARAMS = {op: _as_bad_database(params) for op, params in SWEEP_PARAMS.items()}
#: operations that never touch a database: provoked against a cluster that does not exist
CLUSTER_ERROR_OPS = ("list_databases", "get_database_options")
MISSING_CLUSTER = "https://adx-missing-cluster.eastus.kusto.windows.net"


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit("missing environment variable: " + name)
    return value


def real_strings() -> list[str]:
    values = [os.environ.get("M365_TENANT_ID", ""), os.environ.get("M365_CLIENT_ID", ""),
              os.environ.get("M365_CLIENT_SECRET", ""), os.environ.get("ADX_CLUSTER_URL", "")]
    values += [x for x in os.environ.get("ADX_CAPTURE_REAL_STRINGS", "").split(",") if x.strip()]
    host = re.sub(r"^https?://", "", os.environ.get("ADX_CLUSTER_URL", "")).split(".")[0]
    values.append(host)
    return [v.strip().lower() for v in values if v and v.strip()]


def sanitize(text: str) -> str:
    for value in real_strings():
        text = re.sub(re.escape(value), "redacted", text, flags=re.I)
    text = re.sub(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
                  "00000000-0000-0000-0000-000000000000", text)
    text = re.sub(r"[a-z0-9-]+\.[a-z0-9-]+\.kusto\.windows\.net", "contoso.kusto.windows.net", text, flags=re.I)
    text = re.sub(r"20\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", "2000-01-01T00:00:00Z", text)
    return text


def client():
    from pyfsr.instances import InstanceRegistry
    return InstanceRegistry.load().client(os.environ.get("PYFSR_INSTANCE", "159"))


def config_body(database: str, cluster: str = None) -> dict:
    return {
        "cluster_url": cluster or _env("ADX_CLUSTER_URL"),
        "tenant_id": _env("M365_TENANT_ID"),
        "client_id": _env("M365_CLIENT_ID"),
        "client_secret": _env("M365_CLIENT_SECRET"),
        "default_database": database,
        "authority_host": "",
        "verify_ssl": True,
        "timeout": "60",
    }


def _replace_config(c, name: str, body: dict, default: bool) -> None:
    try:
        existing = c.connectors.resolve_config(CONNECTOR, name)
    except Exception:
        existing = None
    if existing:
        c.connectors.delete_configuration(existing)
    c.connectors.create_configuration(CONNECTOR, body, name=name, default=default, version=VERSION)


def cmd_config(c) -> None:
    _replace_config(c, CONFIG, config_body(DATABASE), default=True)
    print("configuration ready:", CONFIG)


def _text_of(error: Exception) -> str:
    return str(error).split("  Connector ::")[0].strip()


def _run(c, config_name: str, params_by_op: dict) -> dict:
    results = {}
    for op, params in params_by_op.items():
        try:
            res = c.connectors.execute(CONNECTOR, op, version=VERSION, config=config_name, params=params)
            results[op] = {"ok": True, "data": res.data}
        except Exception as error:
            results[op] = {"ok": False, "error": _text_of(error)}
        print("OK " if results[op]["ok"] else "ERR", op, "" if results[op]["ok"] else results[op]["error"][:160])
    return results


def _write(path: Path, body: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sanitize(json.dumps(body, indent=2)) + "\n")


def _only_config(c, name: str, body: dict) -> None:
    """Leave exactly one configuration on the box: the box refuses to run an action while two
    configurations of the connector are marked default, so the error sweep runs alone."""
    for row in c.connectors.configurations(CONNECTOR):
        c.connectors.delete_configuration(row.id)
    c.connectors.create_configuration(CONNECTOR, body, name=name, default=True, version=VERSION)
    c.connectors.clear_cache()  # the client caches configuration ids: a stale id runs the wrong database


def cmd_capture(c) -> None:
    raw_dir = Path(os.environ.get("ADX_CAPTURES", str(ROOT / "adx-captures")))
    raw_dir.mkdir(parents=True, exist_ok=True)
    # Each pass gets its own configuration name: a name reused across passes can resolve to a stale configuration.
    stamp = str(int(time.time()))
    good_name = CONFIG + " " + stamp
    bad_name = BAD_CONFIG + " " + stamp
    missing_name = "ADX Lab missing cluster " + stamp
    _only_config(c, good_name, config_body(DATABASE))
    try:
        good = _run(c, good_name, SWEEP_PARAMS)
        # A pass that reads the default database must not return data: the leak guard below refuses to continue.
        _only_config(c, bad_name, config_body("nosuchdb"))
        bad_params = {op: p for op, p in ERROR_PARAMS.items() if op not in CLUSTER_ERROR_OPS}
        for attempt in range(4):
            bad = _run(c, bad_name, bad_params)
            leaked = [op for op, outcome in bad.items() if outcome["ok"]]
            if not leaked:
                break
        if leaked:
            sys.exit("bad-database pass returned data for " + ", ".join(leaked) + ": refusing to write error fixtures")
        _only_config(c, missing_name, config_body(DATABASE, MISSING_CLUSTER))
        bad.update(_run(c, missing_name, {op: ERROR_PARAMS[op] for op in CLUSTER_ERROR_OPS}))
    finally:
        _only_config(c, CONFIG, config_body(DATABASE))
    (raw_dir / "sweep-good.json").write_text(json.dumps(good, indent=2, default=str) + "\n")
    (raw_dir / "sweep-bad.json").write_text(json.dumps(bad, indent=2, default=str) + "\n")
    for op, outcome in good.items():
        if outcome["ok"]:
            _write(FIXTURES / (op + ".json"), outcome["data"])
    for op, outcome in bad.items():
        if not outcome["ok"]:
            _write(FIXTURES / "errors" / (op + ".json"),
                   {"op": op, "source": "live", "error": outcome["error"],
                    "path": "database nosuchdb on the live cluster"})
    print("fixtures written:", sum(o["ok"] for o in good.values()), "success,",
          sum(not o["ok"] for o in bad.values()), "error")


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
    if command == "sanitize-check":
        cmd_sanitize_check()
    elif command in ("config", "capture"):
        handler = {"config": cmd_config, "capture": cmd_capture}[command]
        handler(client())
    else:
        sys.exit(__doc__)
