"""Backtest a trading strategy on every downloaded ticker (strategies live in strategies/).

Usage:
    uv run backtest.py                                   # default strategy sma_band, all downloaded tickers
    uv run backtest.py --strategy sma_band --category etfs indices
    uv run backtest.py --tickers SPY QQQ EWT
    uv run backtest.py --start 2007-01-01                # same window for every ticker: 2007 to the latest data
    uv run backtest.py --param window=200 --param band=0.02
    uv run backtest.py --list                            # list strategies
    uv run backtest.py --out results.csv                 # save results

Rules:
    - Daily closes only (adj_close for stocks/ETFs).
    - A signal after day t's close is filled at the close of trading day t+1.
    - Long or flat only, zero trading costs, no interest on cash.
    - Buy-and-hold is measured over the same period as the strategy: from the
      strategy's first signal (or --start, whichever is later) to the last day
      (or --end).
    - Signals are always computed on the full history, so indicators are warmed
      up at --start; a position held at --start counts as bought at that close.
    - With --start/--end every ticker is measured over the same window: tickers
      whose data (after indicator warm-up) does not cover the whole window are
      skipped, so all results come from the same market period.
    - Volatility and Sharpe are annualized with each ticker's own number of
      observations per year (about 252 for US stocks, 260 for FX, 243 for China);
      Sharpe assumes a 0% risk-free rate.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd

import download
import strategies
from load import load_close

WINDOW_SLACK_DAYS = 7  # allowed gap between the requested window and the first/last trading day


def run_backtest(close: pd.Series, sig: pd.Series, start=None, end=None) -> dict | None:
    """close: closing prices; sig: strategy signals (1/0/NaN) computed on the full history.
    start/end: optional evaluation window. Returns performance metrics, or None if the
    window contains fewer than two days after the first signal."""
    close = close.dropna()
    if end is not None:
        close = close.loc[:end]
    sig = sig.reindex(close.index)
    target = sig.ffill().fillna(0.0)  # desired position after day t's close
    pos = target.shift(1).fillna(0.0)  # actual position held after the fill at day t's close
    ret = close.pct_change().fillna(0.0)
    strat_ret = pos.shift(1).fillna(0.0) * ret  # day t's return comes from the position held at day t-1's close

    # Comparison period starts at the first signal (skip indicator warm-up so buy-and-hold is
    # compared fairly), or at the requested start date if that is later.
    first = sig.first_valid_index()
    if first is None:
        first = close.index[0]
    if start is not None:
        first = max(first, pd.Timestamp(start))
    period = close.loc[first:]
    if len(period) < 2:
        return None
    start = period.index[0]
    sr = strat_ret.loc[start:].copy()
    sr.iloc[0] = 0.0  # both curves start at the first day's close
    equity = (1 + sr).cumprod()
    bh = period / period.iloc[0]

    years = (period.index[-1] - period.index[0]).days / 365.25
    in_window = pos.loc[start:]
    # a position already held at the start counts as one buy at that close
    trades = int((in_window.diff().abs() > 0).sum()) + int(in_window.iloc[0] != 0)

    def cagr(x):
        return x.iloc[-1] ** (1 / years) - 1 if years > 0 and x.iloc[-1] > 0 else np.nan

    def mdd(x):
        return (x / x.cummax() - 1).min()

    # annualize with this ticker's own data frequency (trading calendars differ by market)
    per_year = (len(period) - 1) / years if years > 0 else np.nan

    def vol(daily):
        return daily.std() * np.sqrt(per_year)

    def sharpe(daily):
        sd = daily.std()
        return daily.mean() / sd * np.sqrt(per_year) if sd > 0 else np.nan

    s_daily = sr.iloc[1:]  # daily returns inside the period
    b_daily = period.pct_change().iloc[1:]

    return {
        "start": period.index[0].date(),
        "end": period.index[-1].date(),
        "years": round(years, 1),
        "strategy_%": (equity.iloc[-1] - 1) * 100,
        "buy_hold_%": (bh.iloc[-1] - 1) * 100,
        "strategy_cagr_%": cagr(equity) * 100,
        "buy_hold_cagr_%": cagr(bh) * 100,
        "strategy_mdd_%": mdd(equity) * 100,
        "buy_hold_mdd_%": mdd(bh) * 100,
        "strategy_vol_%": vol(s_daily) * 100,
        "buy_hold_vol_%": vol(b_daily) * 100,
        "strategy_sharpe": sharpe(s_daily),
        "buy_hold_sharpe": sharpe(b_daily),
        "trades": trades,  # buys and sells each count once
        "in_market_%": in_window.mean() * 100,
        "holding_now": bool(pos.iloc[-1]),
    }


def covers_window(result: dict, start, end) -> bool:
    """True if the evaluated period spans the requested --start/--end window."""
    slack = pd.Timedelta(days=WINDOW_SLACK_DAYS)
    if start is not None and pd.Timestamp(result["start"]) > pd.Timestamp(start) + slack:
        return False
    if end is not None and pd.Timestamp(result["end"]) < pd.Timestamp(end) - slack:
        return False
    return True


def pick_tickers(categories, tickers) -> list[tuple[str, str, str]]:
    """Return (category, ticker, full name) for every successfully downloaded ticker."""
    manifest = pd.read_csv(download.DATA_DIR / "manifest.csv")
    manifest = manifest[manifest["status"] == "ok"]
    if categories:
        manifest = manifest[manifest["category"].isin(categories)]
    if tickers:
        manifest = manifest[manifest["ticker"].isin(tickers)]
        missing = set(tickers) - set(manifest["ticker"])
        if missing:
            print(f"Warning: no data for {sorted(missing)}; run `uv run download.py --tickers ...` first", file=sys.stderr)
    return list(manifest[["category", "ticker", "description"]].itertuples(index=False, name=None))


def parse_params(items: list[str], defaults: dict) -> dict:
    params = dict(defaults)
    for item in items or []:
        key, _, val = item.partition("=")
        if key not in defaults:
            raise SystemExit(f"Unknown parameter {key!r}; this strategy accepts: {list(defaults)}")
        params[key] = type(defaults[key])(val)
    return params


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Backtest a trading strategy on every downloaded ticker")
    p.add_argument("--strategy", default="sma_band", help="module name under strategies/")
    p.add_argument("--param", action="append", help="override a strategy parameter, e.g. --param window=200")
    p.add_argument("--category", nargs="*", help="only these categories")
    p.add_argument("--tickers", nargs="*", help="only these tickers")
    p.add_argument(
        "--start",
        help="evaluate every ticker from this date, YYYY-MM-DD, inclusive; tickers without data covering it are skipped "
        "(default: each ticker's first signal)",
    )
    p.add_argument("--end", help="evaluate every ticker up to this date, YYYY-MM-DD, inclusive (default: last day)")
    p.add_argument("--out", help="save results to CSV")
    p.add_argument("--list", action="store_true", help="list available strategies")
    args = p.parse_args(argv)

    if args.list:
        for name in strategies.available():
            print(f"{name}: {strategies.get(name).DESCRIPTION}")
        return 0

    strat = strategies.get(args.strategy)
    params = parse_params(args.param, strat.PARAMS)
    print(f"Strategy: {args.strategy}  params: {params}")
    print(f"Description: {strat.DESCRIPTION}")
    print(f"Period: {args.start or 'first signal'} ~ {args.end or 'last day'}\n")

    rows = []
    for cat, ticker, name in pick_tickers(args.category, args.tickers):
        close = load_close(ticker).dropna()
        sig = strat.signals(close, **params)
        if sig.notna().sum() == 0:
            print(f"Skipping {ticker}: not enough data, no signals")
            continue
        result = run_backtest(close, sig, args.start, args.end)
        if result is None:
            print(f"Skipping {ticker}: no data in the requested period")
            continue
        if not covers_window(result, args.start, args.end):
            print(f"Skipping {ticker}: history only covers {result['start']} ~ {result['end']}, not the whole period")
            continue
        rows.append({"category": cat, "ticker": ticker, "name": name, **result})

    if not rows:
        print("No tickers to backtest")
        return 1
    df = pd.DataFrame(rows)
    df["beat_bh"] = df["strategy_%"] > df["buy_hold_%"]
    with pd.option_context("display.max_rows", None, "display.width", 200, "display.float_format", "{:,.1f}".format):
        print(df.to_string(index=False, formatters={c: "{:.2f}".format for c in ("strategy_sharpe", "buy_hold_sharpe")}))
    print(
        f"\n{len(df)} tickers; strategy profitable on {(df['strategy_%'] > 0).sum()}, "
        f"beat buy-and-hold on {df['beat_bh'].sum()}."
        f"\nMedian CAGR: strategy {df['strategy_cagr_%'].median():.1f}% vs buy-and-hold {df['buy_hold_cagr_%'].median():.1f}%"
        f"\nMedian max drawdown: strategy {df['strategy_mdd_%'].median():.1f}% vs buy-and-hold {df['buy_hold_mdd_%'].median():.1f}%"
        f"\nMedian volatility: strategy {df['strategy_vol_%'].median():.1f}% vs buy-and-hold {df['buy_hold_vol_%'].median():.1f}%"
        f"\nMedian Sharpe: strategy {df['strategy_sharpe'].median():.2f} vs buy-and-hold {df['buy_hold_sharpe'].median():.2f}"
        f"\nHigher Sharpe than buy-and-hold on {(df['strategy_sharpe'] > df['buy_hold_sharpe']).sum()} of {len(df)}."
    )
    if args.out:
        df.to_csv(args.out, index=False)
        print(f"Results saved to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
