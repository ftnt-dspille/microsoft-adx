"""Which ADX mocks were not captured live, and why.

Every operation's success payload is a live capture from a Dev cluster (tools/capture_adx.py). The
400, 401, 403 and 404 status mocks are live; the 429 class is synthetic because Kusto throttling
cannot be provoked on demand.
"""
from __future__ import annotations

#: operation -> why its success mock is synthetic (none: every operation is captured live)
SYNTHETIC_OPS: dict[str, str] = {}

#: HTTP status -> why its error mock is synthetic (absent entries were captured live)
SYNTHETIC_STATUS: dict[str, str] = {
    "429": "Kusto throttling cannot be provoked on demand",
}
