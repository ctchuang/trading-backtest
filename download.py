"""Download daily closing prices (Yahoo Finance via yfinance).

Usage:
    uv run download.py                       # every ticker in tickers.yaml
    uv run download.py --category fx         # one category only
    uv run download.py --tickers AAPL GC=F   # specific tickers
    uv run download.py --start 2000-01-01    # start date (default: full history)

Output:
    data/<category>/<ticker>.csv   columns: date, close, adj_close
    data/closes_<category>.csv     one wide table per category (rows=dates, cols=tickers), adj_close
    data/manifest.csv              rows, first/last date and status per ticker
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"


def load_tickers(path: Path) -> dict[str, dict[str, str]]:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return {cat: {str(k): str(v) for k, v in (items or {}).items()} for cat, items in cfg.items()}


def safe_name(ticker: str) -> str:
    """Turn a ticker into a safe file name (^GSPC -> IDX_GSPC, GC=F -> GC_F)."""
    return ticker.replace("^", "IDX_").replace("=", "_").replace("/", "_")


def fetch_yahoo(ticker: str, start: str | None, end: str | None) -> pd.DataFrame:
    """Return a DataFrame indexed by date with columns close, adj_close."""
    import yfinance as yf

    kwargs = {"interval": "1d", "auto_adjust": False, "actions": False}
    if start:
        kwargs["start"] = start
        if end:
            kwargs["end"] = end
    else:
        kwargs["period"] = "max"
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


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["close"])
    df = df[df["close"] > 0]
    return df


def download(cats: dict[str, dict[str, str]], start, end, fetch=fetch_yahoo, pause=0.5) -> pd.DataFrame:
    rows = []
    for cat, tickers in cats.items():
        out_dir = DATA_DIR / cat
        out_dir.mkdir(parents=True, exist_ok=True)
        wide = {}
        for ticker, desc in tickers.items():
            print(f"[{cat}] {ticker} ({desc}) ...", end=" ", flush=True)
            status = "ok"
            df = pd.DataFrame()
            for attempt in range(3):
                try:
                    df = clean(fetch(ticker, start, end))
                    break
                except Exception as e:  # network errors etc.; retry
                    status = f"error: {e}"
                    time.sleep(2 * (attempt + 1))
            if df.empty:
                status = status if status != "ok" else "empty"
                print(status)
            else:
                status = "ok"
                df.to_csv(out_dir / f"{safe_name(ticker)}.csv", float_format="%.6f")
                wide[ticker] = df["adj_close"]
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
        if wide:
            pd.DataFrame(wide).sort_index().to_csv(DATA_DIR / f"closes_{cat}.csv", float_format="%.6f")
    return pd.DataFrame(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Download daily closing prices")
    p.add_argument("--config", default=str(ROOT / "tickers.yaml"))
    p.add_argument("--category", nargs="*", help="only download these categories")
    p.add_argument("--tickers", nargs="*", help="only download these tickers (category is 'custom' unless found in the config)")
    p.add_argument("--start", help="start date YYYY-MM-DD; default is the full history")
    p.add_argument("--end", help="end date YYYY-MM-DD (exclusive)")
    args = p.parse_args(argv)

    cats = load_tickers(Path(args.config))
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
    if mpath.exists() and (args.category or args.tickers):
        old = pd.read_csv(mpath)
        old = old[~old["ticker"].isin(manifest["ticker"])]
        manifest = pd.concat([old, manifest], ignore_index=True)
    manifest.to_csv(mpath, index=False)
    bad = manifest[manifest["status"] != "ok"]
    print(f"\nDone: {(manifest['status'] == 'ok').sum()} ok, {len(bad)} failed. See {mpath}")
    if len(bad):
        print(bad[["ticker", "status"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
