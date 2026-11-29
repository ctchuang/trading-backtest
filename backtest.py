"""Backtest a trading strategy over the full history (strategies live in strategies/).

Usage:
    uv run backtest.py                                   # default strategy sma_band, all downloaded tickers
    uv run backtest.py --strategy sma_band --category etfs indices
    uv run backtest.py --tickers SPY QQQ ^TWII
    uv run backtest.py --param window=200 --param band=0.02
    uv run backtest.py --list                            # list strategies
    uv run backtest.py --out results.csv                 # save results

Rules:
    - Daily closes only (adj_close for stocks/ETFs).
    - A signal after day t's close is filled at the close of trading day t+1.
    - Long or flat only, zero trading costs, no interest on cash.
    - Buy-and-hold is measured over the same period as the strategy: from the
      strategy's first signal to the last day.
    - Volatility and Sharpe are annualized from daily returns with 252 trading
      days per year; Sharpe assumes a 0% risk-free rate.
"""
from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd

import strategies

TRADING_DAYS = 252
from download import DATA_DIR
from load import load_close


def run_backtest(close: pd.Series, sig: pd.Series) -> dict:
    """close: closing prices; sig: strategy signals (1/0/NaN). Returns performance metrics."""
    close = close.dropna()
    sig = sig.reindex(close.index)
    target = sig.ffill().fillna(0.0)          # desired position after day t's close
    pos = target.shift(1).fillna(0.0)          # actual position held after the fill at day t's close
    ret = close.pct_change().fillna(0.0)
    strat_ret = pos.shift(1).fillna(0.0) * ret  # day t's return comes from the position held at day t-1's close

    # Comparison period starts at the first signal (skip indicator warm-up so buy-and-hold is compared fairly)
    start = sig.first_valid_index()
    if start is None:
        start = close.index[0]
    period = close.loc[start:]
    sr = strat_ret.loc[start:]
    equity = (1 + sr).cumprod()
    bh = period / period.iloc[0]

    years = (period.index[-1] - period.index[0]).days / 365.25
    trades = int((pos.loc[start:].diff().abs() > 0).sum())

    def cagr(x):
        return x.iloc[-1] ** (1 / years) - 1 if years > 0 and x.iloc[-1] > 0 else np.nan

    def mdd(x):
        return (x / x.cummax() - 1).min()

    def vol(daily):
        return daily.std() * np.sqrt(TRADING_DAYS)

    def sharpe(daily):
        sd = daily.std()
        return daily.mean() / sd * np.sqrt(TRADING_DAYS) if sd > 0 else np.nan

    s_daily = sr.iloc[1:]                     # daily returns inside the period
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
        "trades": trades,                      # buys and sells each count once
        "in_market_%": pos.loc[start:].mean() * 100,
        "holding_now": bool(pos.iloc[-1]),
    }


def pick_tickers(categories, tickers) -> list[tuple[str, str]]:
    manifest = pd.read_csv(DATA_DIR / "manifest.csv")
    manifest = manifest[manifest["status"] == "ok"]
    if categories:
        manifest = manifest[manifest["category"].isin(categories)]
    if tickers:
        manifest = manifest[manifest["ticker"].isin(tickers)]
        missing = set(tickers) - set(manifest["ticker"])
        if missing:
            print(f"Warning: no data for {sorted(missing)}; run `uv run download.py --tickers ...` first", file=sys.stderr)
    return list(manifest[["category", "ticker"]].itertuples(index=False, name=None))


def parse_params(items: list[str], defaults: dict) -> dict:
    params = dict(defaults)
    for item in items or []:
        key, _, val = item.partition("=")
        if key not in defaults:
            raise SystemExit(f"Unknown parameter {key!r}; this strategy accepts: {list(defaults)}")
        params[key] = type(defaults[key])(val)
    return params


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Backtest a trading strategy over the full history")
    p.add_argument("--strategy", default="sma_band", help="module name under strategies/")
    p.add_argument("--param", action="append", help="override a strategy parameter, e.g. --param window=200")
    p.add_argument("--category", nargs="*", help="only these categories")
    p.add_argument("--tickers", nargs="*", help="only these tickers")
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
    print(f"Description: {strat.DESCRIPTION}\n")

    rows = []
    for cat, ticker in pick_tickers(args.category, args.tickers):
        close = load_close(ticker).dropna()
        sig = strat.signals(close, **params)
        if sig.notna().sum() == 0:
            print(f"Skipping {ticker}: not enough data, no signals")
            continue
        rows.append({"category": cat, "ticker": ticker, **run_backtest(close, sig)})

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
