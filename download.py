"""Download daily closing prices.

Sources (chosen by the symbol prefix in tickers.yaml):
    (no prefix)  Yahoo Finance via yfinance
    csindex:     China Securities Index Co., e.g. csindex:H00016

Usage:
    uv run download.py                       # every ticker in tickers.yaml
    uv run download.py --category fx         # one category only
    uv run download.py --tickers AAPL GC=F   # specific tickers
    uv run download.py --start 2000-01-01    # start date (default: full history)
    uv run download.py --end 2020-12-31      # end date, inclusive (default: latest)

Output:
    data/<category>/<ticker>.csv   columns: date, close, adj_close
    data/closes_<category>.csv     one wide table per category (rows=dates, cols=tickers), adj_close
    data/manifest.csv              rows, first/last date and status per ticker

A partial run (--category/--tickers) updates only those tickers and keeps the rest.
A full run makes data/ match tickers.yaml: files of tickers no longer listed are removed.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import sys
import time
import urllib.request
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
ATTEMPTS = 3  # tries per ticker
# Folders under data/ owned by other tools (index_universe.py, edgar.py); never pruned here.
RESERVED_DIRS = {"ndx", "spx", "edgar_cache"}


def load_tickers(path: Path) -> dict[str, dict[str, str]]:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return {cat: {str(k): str(v) for k, v in (items or {}).items()} for cat, items in cfg.items()}


def safe_name(ticker: str) -> str:
    """Turn a ticker into a safe file name (^GSPC -> IDX_GSPC, GC=F -> GC_F, csindex:H00016 -> csindex_H00016)."""
    return ticker.replace("^", "IDX_").replace("=", "_").replace("/", "_").replace(":", "_")


def fetch_yahoo(ticker: str, start: str | None, end: str | None) -> pd.DataFrame:
    """Return a DataFrame indexed by date with columns close, adj_close.
    `end` is inclusive (Yahoo's own end date is exclusive, so one day is added)."""
    import yfinance as yf

    kwargs = {"interval": "1d", "auto_adjust": False, "actions": False}
    if start:
        kwargs["start"] = start
        if end:
            kwargs["end"] = (pd.Timestamp(end) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        kwargs["period"] = "max"  # with only `end`, download() trims the tail
    # yfinance prints and logs its own warnings on every failed request ("possibly delisted",
    # "Cookie/crumb fetch failed", HTTP 404) even when a retry then succeeds; keep them quiet and
    # let download() report retries and failures.
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        raw = yf.Ticker(ticker).history(**kwargs)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["close", "adj_close"])
    df = pd.DataFrame(
        {
            "close": raw["Close"],
            "adj_close": raw["Adj Close"] if "Adj Close" in raw else raw["Close"],
        }
    )
    # drop the time zone, keep the date only
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    df.index.name = "date"
    return df


CSINDEX_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode={code}&startDate={start}&endDate={end}"


def http_get_json(url: str, timeout: float = 120) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def fetch_csindex(code: str, start: str | None, end: str | None, get_json=http_get_json) -> pd.DataFrame:
    """CSI index levels (e.g. H00016, SSE 50 Total Return). close == adj_close. `end` is inclusive."""
    start_s = (start or "1990-01-01").replace("-", "")
    end_s = (end or pd.Timestamp.today().strftime("%Y-%m-%d")).replace("-", "")
    payload = get_json(CSINDEX_URL.format(code=code, start=start_s, end=end_s))
    rows = payload.get("data") or []
    if not rows:
        return pd.DataFrame(columns=["close", "adj_close"])
    df = pd.DataFrame(
        {"close": [r["close"] for r in rows]},
        index=pd.DatetimeIndex(pd.to_datetime([r["tradeDate"] for r in rows], format="%Y%m%d"), name="date"),
    ).sort_index()
    # The API puts a placeholder row (e.g. 1990-01-01) far before the real start; drop it.
    while len(df) > 1 and (df.index[1] - df.index[0]).days > 365:
        df = df.iloc[1:]
    df["close"] = df["close"].astype(float)
    df["adj_close"] = df["close"]
    return df


def fetch(ticker: str, start: str | None, end: str | None) -> pd.DataFrame:
    """Dispatch to the data source named by the ticker prefix."""
    if ticker.startswith("csindex:"):
        return fetch_csindex(ticker.split(":", 1)[1], start, end)
    return fetch_yahoo(ticker, start, end)


def drop_spikes(df: pd.DataFrame, jump: float = 0.20, revert: float = 0.05) -> pd.DataFrame:
    """Drop one-day bad prints: a close more than `jump` away from BOTH neighbours in the
    same direction while the neighbours are within `revert` of each other.
    Example from Yahoo: TWD=X 29.25 -> 1.8 -> 30.11 on 2011-10-25.
    The first and last rows have only one neighbour and are never dropped."""
    c = df["close"]
    prev, nxt = c.shift(1), c.shift(-1)
    up = (c / prev - 1 > jump) & (c / nxt - 1 > jump)
    down = (c / prev - 1 < -jump) & (c / nxt - 1 < -jump)
    spike = (up | down) & ((nxt / prev - 1).abs() < revert)
    return df[~spike]


def clean(df: pd.DataFrame, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """Sort, de-duplicate, drop invalid rows and one-day bad prints, and trim to [start, end] (inclusive)."""
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["close"])
    df = df[df["close"] > 0]
    df = df.loc[start:end]
    df.index.name = "date"
    return drop_spikes(df)


def download(cats: dict[str, dict[str, str]], start, end, fetcher=None, pause=0.5) -> pd.DataFrame:
    """Download every ticker into data/<category>/<ticker>.csv and return manifest rows.
    `fetcher(ticker, start, end)` defaults to fetch(); tests pass a fake."""
    fetcher = fetcher or fetch
    rows = []
    for cat, tickers in cats.items():
        out_dir = DATA_DIR / cat
        out_dir.mkdir(parents=True, exist_ok=True)
        for ticker, desc in tickers.items():
            print(f"[{cat}] {ticker} ({desc}) ...", end=" ", flush=True)
            status = "ok"
            df = pd.DataFrame()
            for attempt in range(ATTEMPTS):
                try:
                    df = clean(fetcher(ticker, start, end), start, end)
                    status = "ok" if not df.empty else "empty"
                except Exception as e:  # network errors etc.
                    status = f"error: {str(e).splitlines()[0][:120]}"
                if status == "ok":
                    break
                if attempt + 1 < ATTEMPTS:  # Yahoo is flaky: retry errors and empty results
                    reason = "no data" if status == "empty" else status
                    print(f"retry {attempt + 1}/{ATTEMPTS - 1} ({reason}) ...", end=" ", flush=True)
                    time.sleep(2 * (attempt + 1))
            if df.empty:
                print(f"FAILED: {status}")
            else:
                status = "ok"
                df.to_csv(out_dir / f"{safe_name(ticker)}.csv", float_format="%.6f")
                print(f"{len(df)} rows {df.index[0].date()} ~ {df.index[-1].date()}")
            rows.append(
                {
                    "category": cat,
                    "ticker": ticker,
                    "description": desc,
                    "rows": len(df),
                    "first_date": df.index[0].date() if len(df) else None,
                    "last_date": df.index[-1].date() if len(df) else None,
                    "status": status,
                }
            )
            time.sleep(pause)
    return pd.DataFrame(rows)


def prune_stale_files(manifest: pd.DataFrame) -> list[Path]:
    """Remove per-ticker CSVs and wide tables that are not in the manifest. Returns removed paths."""
    keep = {DATA_DIR / cat / f"{safe_name(t)}.csv" for cat, t in zip(manifest["category"], manifest["ticker"], strict=True)}
    keep |= {DATA_DIR / f"closes_{cat}.csv" for cat in manifest["category"].unique()}
    removed = []
    for path in sorted(DATA_DIR.glob("*/*.csv")) + sorted(DATA_DIR.glob("closes_*.csv")):
        if path not in keep and path.parent.name not in RESERVED_DIRS:
            path.unlink()
            removed.append(path)
    return removed


def write_wide_tables(manifest: pd.DataFrame) -> None:
    """Rebuild data/closes_<category>.csv from the per-ticker files of every ok ticker in the manifest."""
    ok = manifest[manifest["status"] == "ok"]
    for cat, group in ok.groupby("category", sort=False):
        cols = {}
        for t in group["ticker"]:
            path = DATA_DIR / cat / f"{safe_name(t)}.csv"
            if path.exists():
                cols[t] = pd.read_csv(path, index_col="date", parse_dates=True)["adj_close"]
        if cols:
            pd.DataFrame(cols).sort_index().to_csv(DATA_DIR / f"closes_{cat}.csv", float_format="%.6f")


def merge_manifest(new: pd.DataFrame, path: Path) -> pd.DataFrame:
    """Update re-downloaded tickers in place, keep the others and append new ones (order is preserved)."""
    if not path.exists():
        return new
    old = pd.read_csv(path)
    order = list(old["ticker"]) + [t for t in new["ticker"] if t not in set(old["ticker"])]
    rank = {t: i for i, t in enumerate(order)}
    merged = pd.concat([old[~old["ticker"].isin(new["ticker"])], new], ignore_index=True)
    return merged.sort_values("ticker", key=lambda col: col.map(rank)).reset_index(drop=True)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Download daily closing prices")
    p.add_argument("--config", default=str(ROOT / "tickers.yaml"))
    p.add_argument("--category", nargs="*", help="only download these categories")
    p.add_argument("--tickers", nargs="*", help="only download these tickers (category is 'custom' unless found in the config)")
    p.add_argument("--start", help="start date YYYY-MM-DD, inclusive; default is the full history")
    p.add_argument("--end", help="end date YYYY-MM-DD, inclusive; default is the latest data")
    args = p.parse_args(argv)

    cats = load_tickers(Path(args.config))
    partial = bool(args.category or args.tickers)
    if args.category:
        unknown = set(args.category) - set(cats)
        if unknown:
            print(f"Unknown categories: {sorted(unknown)}; available: {sorted(cats)}", file=sys.stderr)
            return 2
        cats = {c: cats[c] for c in args.category}
    if args.tickers:
        picked: dict[str, dict[str, str]] = {}
        for t in args.tickers:
            cat = next((c for c, ts in cats.items() if t in ts), "custom")
            picked.setdefault(cat, {})[t] = cats.get(cat, {}).get(t, t)
        cats = picked

    DATA_DIR.mkdir(exist_ok=True)
    manifest = download(cats, args.start, args.end)
    mpath = DATA_DIR / "manifest.csv"
    if partial:
        manifest = merge_manifest(manifest, mpath)
    else:
        for path in prune_stale_files(manifest):
            print(f"Removed stale file {path.relative_to(DATA_DIR.parent)}")
    manifest.to_csv(mpath, index=False)
    write_wide_tables(manifest)
    bad = manifest[manifest["status"] != "ok"]
    print(f"\nDone: {(manifest['status'] == 'ok').sum()} ok, {len(bad)} failed. See {mpath}")
    if len(bad):
        print(bad[["ticker", "status"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
