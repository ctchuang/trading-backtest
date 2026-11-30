"""Minimal SEC EDGAR client.

SEC requires every automated request to carry a User-Agent with a contact, e.g.
'trading-backtest name@example.com'. It is read from the SEC_USER_AGENT environment variable;
nothing is hard-coded. Responses are cached on disk and requests are throttled (SEC allows
10 per second).
"""

from __future__ import annotations

import gzip
import hashlib
import os
import time
import urllib.request
from pathlib import Path

import download

MIN_INTERVAL = 0.15  # seconds between requests
ONE_DAY = 24 * 60 * 60
_last_request = 0.0


def cache_dir() -> Path:
    return download.DATA_DIR / "edgar_cache"


def user_agent() -> str:
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if not agent:
        raise SystemExit("Set SEC_USER_AGENT first, e.g. export SEC_USER_AGENT='trading-backtest name@example.com'")
    return agent


def get(url: str, opener=urllib.request.urlopen, max_age: float | None = None) -> bytes:
    """Return the body of `url`, from the cache when available. Filed documents never change and
    are cached for good; pass `max_age` (seconds) for pages that do change, such as a fund's
    list of filings, so a new filing shows up."""
    path = cache_dir() / hashlib.sha1(url.encode()).hexdigest()
    if path.exists() and (max_age is None or time.time() - path.stat().st_mtime < max_age):
        return path.read_bytes()
    global _last_request
    time.sleep(max(0.0, MIN_INTERVAL - (time.time() - _last_request)))
    req = urllib.request.Request(url, headers={"User-Agent": user_agent(), "Accept-Encoding": "gzip"})
    with opener(req, timeout=60) as resp:
        body = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    _last_request = time.time()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return body
