#!/usr/bin/env python3
"""Capture what a FortiSOAR box returns from the ADX connector when the cluster cannot be reached.

The lab has no Azure Data Explorer cluster, so success mocks are synthetic (fixtures/synthetic/).
The one error path a lab can produce for real is Entra ID refusing the client secret: every
operation acquires its token before it touches the cluster, so a throwaway configuration with a
wrong secret captures the live 401 text for all eight operations and the 401 status class. Those
captures land in fixtures/live/. The 400, 403, 404 and 429 classes are synthetic.

Usage (lab env loaded with envrun, never sourced):
  envrun <env-file> -- python tools/capture_adx.py auth-error
  envrun <env-file> -- python tools/capture_adx.py sweep      # every op once, no configuration -> docs/live-record.json
  envrun <env-file> -- python tools/capture_adx.py branches   # the sample playbooks once each, live
  python tools/capture_adx.py sanitize-check   # refuses real tenant strings in fixtures

Env keys read (never printed): M365_TENANT_ID, M365_CLIENT_ID, plus ADX_CAPTURE_REAL_STRINGS (comma list).
The box alias defaults to 159 (override with PYFSR_INSTANCE).

The lab has no Azure Data Explorer cluster and the box has no ADX configuration, so sweep and branches record
what the box really returns (no configuration, cannot connect) as blocked or unreachable. Nothing is a pass
here unless a live cluster answers. sweep and branches read optional LIVE_PARAMS (gitignored JSON: database,
table, timestamp_column, query) and write LIVE_RUNS_DIR/<connector>-runs.json (local, with timestamps).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "live"
CONNECTOR = "microsoft-adx-v2"
VERSION = "3.0.1"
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


LIVE_PARAMS_DEFAULT = (Path.home() / "PycharmProjects" / "Miscellaneous" / "fortisoar" / "scratch"
                       / "live-params" / "microsoft-adx-v2.json")
LIVE_RUNS_DIR = (Path.home() / "PycharmProjects" / "Miscellaneous" / "fortisoar" / "scratch" / "live-runs")
RECORD = ROOT / "docs" / "live-record.json"
NOT_VERIFIABLE = "ADX is not live-verifiable on this tenant (no cluster, no configuration on the box): "
#: every operation in info.json: the eight above plus the two picker operations
SWEEP = list(CALLS.items()) + [("get_database_options", {}), ("get_table_options", {"database": "db"})]


def _load_params() -> dict:
    path = Path(os.environ.get("LIVE_PARAMS", str(LIVE_PARAMS_DEFAULT)))
    values = json.loads(path.read_text()) if path.exists() else {}
    return {"database": values.get("database", "db"), "table": values.get("table", "t"),
            "timestamp_column": values.get("timestamp_column", "Timestamp"),
            "query": values.get("query", "print One=1")}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def client():
    from pyfsr.instances import InstanceRegistry
    return InstanceRegistry.load().client(os.environ.get("PYFSR_INSTANCE", "159"))


def _scrub_reason(text: str) -> str:
    text = str(text).split("  Connector ::")[0].strip()
    for value in real_strings():
        text = re.sub(re.escape(value), "<redacted>", text, flags=re.I)
    text = re.sub(r"(?i)[a-z0-9._%+-]+@[a-z0-9.-]+", "<upn>", text)
    text = re.sub(r"(?i)[a-z0-9-]+\.kusto\.windows\.net", "<cluster>", text)
    text = re.sub(r"(?i)[a-z0-9-]+\.onmicrosoft\.com", "<tenant>", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", text)
    text = re.sub(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<guid>", text)
    text = re.sub(r"\b20\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", "<timestamp>", text)
    return re.sub(r"\s+", " ", text)[:300]


def _execute(c, op: str, params: dict, attempts: int = 3):
    """One call with no configuration (the box has none for this connector); transport noise is retried."""
    msg = ""
    for attempt in range(attempts):
        try:
            c.connectors.execute(CONNECTOR, op, version=VERSION, config=None, params=params)
            return True, ""
        except Exception as error:
            msg = str(error)
            if not any(marker in msg for marker in ("502", "Bad Gateway", "timed out", "Connection refused")):
                return False, msg
            time.sleep(5 * 2 ** attempt)
    return False, msg


def _write_record(update: dict) -> None:
    record = json.loads(RECORD.read_text()) if RECORD.exists() else {}
    record.update(update)
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps(record, indent=2) + "\n")
    if any(v in RECORD.read_text().lower() for v in real_strings()):
        sys.exit("real tenant string in the live record: refusing")


def _append_local(entry: dict) -> None:
    LIVE_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = LIVE_RUNS_DIR / (CONNECTOR + "-runs.json")
    runs = json.loads(path.read_text()) if path.exists() else []
    runs.append(entry)
    path.write_text(json.dumps(runs, indent=2) + "\n")


def cmd_sweep() -> None:
    c = client()
    started = _now()
    calls = []
    results = {}
    for op, params in SWEEP:
        ok, msg = _execute(c, op, params)
        reason = "" if ok else _scrub_reason(msg)
        calls.append({"op": op, "at": _now(), "ok": ok, "error": reason})
        results[op] = (ok, reason)
        print("OK  " if ok else "ERR ", op, "|", reason[:140] or "returned data")
    info = json.loads((ROOT / "info.json").read_text())
    ops = []
    for op in [o["operation"] for o in info["operations"]]:
        ok, reason = results.get(op, (False, "not called"))
        if ok:
            ops.append({"op": op, "version": VERSION, "status": "pass", "reason": "live call returned data"})
        else:
            ops.append({"op": op, "version": VERSION, "status": "blocked",
                        "reason": NOT_VERIFIABLE + "the live call with no configuration returned: " + reason})
    _write_record({"connector": CONNECTOR, "version": VERSION, "ops": ops})
    _append_local({"kind": "sweep", "version": VERSION, "started_at": started, "finished_at": _now(),
                   "calls": calls})
    print("ops:", sum(o["status"] == "pass" for o in ops), "pass of", len(ops))


#: sample playbook name -> inputs (keys from _load_params)
BRANCHES = [
    ("ADX Table Health Check", {"table": "table", "database": "database", "timestamp_column": "timestamp_column"}),
    ("ADX Query Triage", {"query": "query", "database": "database"}),
]


def cmd_branches() -> None:
    c = client()
    values = _load_params()
    results = []
    runs_log = []
    for name, keys in BRANCHES:
        env = {k: values[v] for k, v in keys.items()}
        rows = c.playbooks.find(name=name) or []
        if len(rows) != 1:
            results.append({"playbook": name, "status": "unreachable", "run_pk": None,
                            "reason": NOT_VERIFIABLE + "playbook not found on the box (%d matches)" % len(rows)})
            continue
        started = _now()
        try:
            run = c.playbooks.run_and_wait(playbook_uuid=rows[0]["uuid"], env=env, timeout=180, poll_interval=3)
        except Exception as error:
            results.append({"playbook": name, "status": "unreachable", "run_pk": None,
                            "reason": NOT_VERIFIABLE + _scrub_reason(str(error))})
            runs_log.append({"playbook": name, "started_at": started, "error": _scrub_reason(str(error))})
            continue
        steps = [(s.name, s.status) for s in (run.steps or [])]
        failed_row = next(((s.name, s.result_preview) for s in (run.steps or []) if s.status == "failed"),
                          (None, None))
        failed = failed_row[0]
        if run.status == "finished":
            status, reason = "pass", "finished"
        else:
            status = "unreachable"
            reason = NOT_VERIFIABLE + "run %s at step %s: %s" % (
                run.status, failed, _scrub_reason(failed_row[1] or str(run.failure or "")) or "no step text")
        results.append({"playbook": name, "status": status, "run_pk": run.pk, "reason": reason})
        runs_log.append({"playbook": name, "started_at": started, "finished_at": _now(), "run_pk": run.pk,
                         "status": run.status, "steps": steps, "reason": reason})
        print("RUN", name, run.pk, run.status, failed)
    _write_record({"connector": CONNECTOR, "version": VERSION, "branches": results})
    _append_local({"kind": "branches", "version": VERSION, "runs": runs_log})
    print("branches:", sum(r["status"] == "pass" for r in results), "pass of", len(results))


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
    {"auth-error": cmd_auth_error, "sanitize-check": cmd_sanitize_check,
     "sweep": cmd_sweep, "branches": cmd_branches}.get(
        command, lambda: sys.exit(__doc__))()
