"""下載日收盤價（Yahoo Finance，透過 yfinance）。

用法：
    uv run download.py                       # 下載 tickers.yaml 裡全部標的
    uv run download.py --category fx         # 只下載某一類
    uv run download.py --tickers AAPL GC=F   # 只下載指定代號
    uv run download.py --start 2000-01-01    # 指定起始日（預設抓全部歷史）

輸出：
    data/<類別>/<代號>.csv   欄位：date, close, adj_close
    data/closes_<類別>.csv   每類一張寬表（列=日期，欄=代號），用 adj_close
    data/manifest.csv        每個代號的筆數、起訖日、狀態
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
    """把代號轉成可當檔名的字串（^GSPC -> IDX_GSPC，GC=F -> GC_F）。"""
    return ticker.replace("^", "IDX_").replace("=", "_").replace("/", "_")


def fetch_yahoo(ticker: str, start: str | None, end: str | None) -> pd.DataFrame:
    """回傳 index=date，欄位 close, adj_close 的 DataFrame。"""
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
    # 去掉時區，只留日期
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
                except Exception as e:  # 網路錯誤等，重試
                    status = f"error: {e}"
                    time.sleep(2 * (attempt + 1))
            if df.empty:
                status = status if status != "ok" else "empty"
                print(status)
            else:
                status = "ok"
                df.to_csv(out_dir / f"{safe_name(ticker)}.csv", float_format="%.6f")
                wide[ticker] = df["adj_close"]
                print(f"{len(df)} 筆 {df.index[0].date()} ~ {df.index[-1].date()}")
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
    p = argparse.ArgumentParser(description="下載日收盤價")
    p.add_argument("--config", default=str(ROOT / "tickers.yaml"))
    p.add_argument("--category", nargs="*", help="只下載這些類別")
    p.add_argument("--tickers", nargs="*", help="只下載這些代號（類別記為 custom，除非在設定檔中找得到）")
    p.add_argument("--start", help="起始日 YYYY-MM-DD，預設抓全部歷史")
    p.add_argument("--end", help="結束日 YYYY-MM-DD（不含）")
    args = p.parse_args(argv)

    cats = load_tickers(Path(args.config))
    if args.category:
        unknown = set(args.category) - set(cats)
        if unknown:
            print(f"未知類別：{sorted(unknown)}，可用：{sorted(cats)}", file=sys.stderr)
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
    print(f"\n完成：{(manifest['status'] == 'ok').sum()} 成功，{len(bad)} 失敗。清單見 {mpath}")
    if len(bad):
        print(bad[["ticker", "status"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
