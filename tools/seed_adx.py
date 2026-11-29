"""Seed a test database with synthetic security tables (SigninLogs, DeviceEvents) for the live tests.

Placeholder data only: example.com names and 203.0.113.0/24 (TEST-NET-3) addresses. Re-running clears the two
tables and ingests the same shape of rows again (idempotent in content, timestamps move with the clock).
The bearer token comes from the signed-in az CLI session and is never printed. The caller needs Database Admin
on the database.

It also writes scratch/seed.json (gitignored), which the live.yaml placeholders read:
adx_database and adx_config. Nothing here is a cluster or database name in a tracked file; the values come
from the environment (or flags):

    ADX_CLUSTER_URL   https://<cluster-name>.<region>.kusto.windows.net
    ADX_DATABASE      the database to seed
    ADX_CONFIG_NAME   the box configuration that points at it

Usage (make seed passes these through envrun):
    python tools/seed_adx.py [--cluster-uri URI] [--database NAME] [--config NAME]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
SEED = REPO / "scratch" / "seed.json"

USERS = [('alice', 'Alice Example'), ('bob', 'Bob Example'), ('carol', 'Carol Example'),
         ('dave', 'Dave Example'), ('erin', 'Erin Example'), ('frank', 'Frank Example')]
APPS = ['Office 365 Exchange Online', 'Microsoft Teams', 'SharePoint Online', 'Azure Portal']
LOCS = ['Paris, FR', 'Toronto, CA', 'Chicago, US', 'Berlin, DE']
DEVICES = ['ws-finance-01', 'ws-hr-02', 'srv-app-03', 'ws-sales-04']
ACTIONS = ['ProcessCreated', 'NetworkConnectionEvent', 'FileCreated', 'ConnectionFailed', 'LogonAttempted']


def _need(value: str | None, flag: str, env: str) -> str:
    if not value:
        sys.exit(f"seed_adx: set {env} or pass {flag}")
    return value


def _write_seed(database: str, config: str) -> None:
    seed = json.loads(SEED.read_text(encoding="utf-8")) if SEED.is_file() else {}
    seed.update({"adx_database": database, "adx_config": config})
    SEED.parent.mkdir(parents=True, exist_ok=True)
    SEED.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cluster-uri", default=os.environ.get("ADX_CLUSTER_URL", ""))
    ap.add_argument("--database", default=os.environ.get("ADX_DATABASE", ""))
    ap.add_argument("--config", default=os.environ.get("ADX_CONFIG_NAME", ""))
    args = ap.parse_args(argv)
    cluster_uri = _need(args.cluster_uri, "--cluster-uri", "ADX_CLUSTER_URL").rstrip("/")
    database = _need(args.database, "--database", "ADX_DATABASE")
    config = _need(args.config, "--config", "ADX_CONFIG_NAME")

    token = subprocess.run(['az', 'account', 'get-access-token', '--resource', cluster_uri,
                            '--query', 'accessToken', '-o', 'tsv'],
                           capture_output=True, text=True, check=True).stdout.strip()
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=utf-8',
               'Accept': 'application/json'}
    random.seed(1)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def query(csl):
        r = requests.post(cluster_uri + '/v1/rest/query', headers=headers,
                          json={'db': database, 'csl': csl}, timeout=120)
        if r.status_code >= 400:
            sys.exit('query failed HTTP %s: %s' % (r.status_code, r.text[:400]))
        return r.json()

    def mgmt(csl):
        r = requests.post(cluster_uri + '/v1/rest/mgmt', headers=headers,
                          json={'db': database, 'csl': csl}, timeout=120)
        if r.status_code >= 400:
            sys.exit('mgmt failed HTTP %s: %s' % (r.status_code, r.text[:400]))
        return r.json()

    def ts(minutes_back):
        return (now - timedelta(minutes=minutes_back)).strftime('%Y-%m-%dT%H:%M:%SZ')

    signin_rows = []
    for _ in range(300):
        upn_name, display = random.choice(USERS)
        failed = random.random() < 0.15
        signin_rows.append(','.join([
            ts(random.randint(0, 7 * 24 * 60)),
            upn_name + '@example.com', display,
            '203.0.113.%d' % random.randint(1, 254),
            random.choice(APPS),
            '50126' if failed else '0',
            random.choice(LOCS),
            random.choice(['success', 'failure']) if failed else 'success',
            random.choice(['none', 'low', 'medium']),
        ]))

    device_rows = []
    for _ in range(250):
        device_rows.append(','.join([
            ts(random.randint(0, 7 * 24 * 60)),
            random.choice(DEVICES),
            random.choice(ACTIONS),
            random.choice(USERS)[0],
            '203.0.113.%d' % random.randint(1, 254),
            random.choice(['updates.example.com', 'cdn.example.com', 'files.example.com', 'unknown.example.net']),
            random.choice(['invoice.pdf', 'setup.exe', 'report.xlsx', 'svc.ps1']),
            random.choice(['Informational', 'Low', 'Medium', 'High']),
        ]))

    mgmt('.create-merge table SigninLogs (TimeGenerated: datetime, UserPrincipalName: string, '
         'UserDisplayName: string, IPAddress: string, AppDisplayName: string, ResultType: string, '
         'Location: string, ConditionalAccessStatus: string, RiskLevelDuringSignIn: string)')
    mgmt('.create-merge table DeviceEvents (Timestamp: datetime, DeviceName: string, ActionType: string, '
         'AccountName: string, RemoteIP: string, RemoteUrl: string, FileName: string, Severity: string)')
    mgmt('.create-merge table AdxConnectorProbe (Timestamp: datetime, UserPrincipalName: string, IPAddress: string)')
    mgmt('.clear table SigninLogs data')
    mgmt('.clear table DeviceEvents data')
    mgmt('.ingest inline into table SigninLogs <|\n' + '\n'.join(signin_rows))
    mgmt('.ingest inline into table DeviceEvents <|\n' + '\n'.join(device_rows))
    mgmt('.alter database %s policy streamingingestion enable' % database)
    for table in ('SigninLogs', 'DeviceEvents', 'AdxConnectorProbe'):
        mgmt('.alter table %s policy streamingingestion enable' % table)
    for table in ('SigninLogs', 'DeviceEvents', 'AdxConnectorProbe'):
        out = query('%s | count' % table)
        print(table, 'rows', out['Tables'][0]['Rows'][0][0])
    _write_seed(database, config)
    print(f"seed_adx: wrote adx_database and adx_config to {SEED}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
