"""Seed a test database with synthetic security tables (SigninLogs, DeviceEvents).

Placeholder data only: example.com names and 203.0.113.0/24 (TEST-NET-3) addresses.
The bearer token comes from the signed-in az CLI session and is never printed. The caller needs
Database Admin on the database (it drops and recreates the rows).

Usage: python tools/seed_adx.py https://<cluster-name>.<region>.kusto.windows.net <database>
"""
import json
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import requests

cluster_uri, database = sys.argv[1].rstrip('/'), sys.argv[2]
token = subprocess.run(['az', 'account', 'get-access-token', '--resource', cluster_uri,
                        '--query', 'accessToken', '-o', 'tsv'],
                       capture_output=True, text=True, check=True).stdout.strip()
headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=utf-8',
           'Accept': 'application/json'}
random.seed(20261129)
NOW = datetime.now(timezone.utc).replace(microsecond=0)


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


USERS = [('alice', 'Alice Example'), ('bob', 'Bob Example'), ('carol', 'Carol Example'),
         ('dave', 'Dave Example'), ('erin', 'Erin Example'), ('frank', 'Frank Example')]
APPS = ['Office 365 Exchange Online', 'Microsoft Teams', 'SharePoint Online', 'Azure Portal']
LOCS = ['Paris, FR', 'Toronto, CA', 'Chicago, US', 'Berlin, DE']
DEVICES = ['ws-finance-01', 'ws-hr-02', 'srv-app-03', 'ws-sales-04']
ACTIONS = ['ProcessCreated', 'NetworkConnectionEvent', 'FileCreated', 'ConnectionFailed', 'LogonAttempted']


def ts(minutes_back):
    return (NOW - timedelta(minutes=minutes_back)).strftime('%Y-%m-%dT%H:%M:%SZ')


signin_rows = []
for i in range(300):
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
for i in range(250):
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
