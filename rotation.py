"""Rotation backtest: hold at most one ticker at a time and switch on buy signals.

Usage:
    uv run rotation.py                                   # US stocks, start with MSFT, 2007-01-01 to today
    uv run rotation.py --sweep window=50,150,200         # compare several SMA windows
    uv run rotation.py --sweep window=50,150,200 --readme README.md   # write the tables into README.md
    uv run rotation.py --initial AAPL --start 2010-01-01
    uv run rotation.py --tickers AAPL MSFT NVDA --log trades.csv

Rules:
    - Signals come from a per-ticker strategy (default sma_band) computed on each ticker's full
      history. A "new buy signal" is the day a ticker's desired position flips from flat to long;
      a "sell signal" is the day it flips from long to flat.
    - Start fully invested in --initial at the close of the first day on or after --start.
    - Whenever any ticker gives a new buy signal, switch everything into it (even if the current
      holding is still in an uptrend). If the holding gives a sell signal and nothing gives a
      buy signal that day, go to cash.
    - Several new buy signals on the same day: pick the highest strategy score (for sma_band,
      the largest % above the SMA).
    - A decision made after day t's close is filled at the close of trading day t+1.
    - Zero trading costs, 0% interest on cash.

An earlier version also had a "when-flat" rule (ignore buy signals while holding a stock and
wait for its own sell signal). It did far worse in every test and was removed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import download
import strategies
from backtest import parse_params
from load import load_close
from metrics import performance
from report import replace_block

START_MARK = "<!-- rotation:start -->"
END_MARK = "<!-- rotation:end -->"


def decide(prev: str | None, buys: list[str], sell: bool, score_row: pd.Series) -> str | None:
    """Holding wanted after today's close, given yesterday's decision and today's signals.
    buys: tickers with a new buy signal today; sell: the current holding gave a sell signal."""
    if buys:
        return max(buys, key=lambda t: score_row.get(t, -np.inf))
    return None if sell else prev


def run_rotation(closes: pd.DataFrame, signals: pd.DataFrame, scores: pd.DataFrame, start, initial: str | None, end=None) -> dict:
    """closes/signals/scores: date x ticker tables on the full history (NaN before a ticker's data).
    Returns the equity curve, the daily holding and the trade log."""
    closes = closes.loc[:end] if end is not None else closes
    signals, scores = signals.reindex(closes.index), scores.reindex(closes.index)
    state = signals.ffill().fillna(0.0)
    prev_state = state.shift(1).fillna(0.0)
    new_buy = (state == 1) & (prev_state == 0) & closes.notna()
    sell = (state == 0) & (prev_state == 1)

    dates = closes.loc[start:].index
    if len(dates) < 2:
        raise ValueError("not enough data after --start")
    if initial is not None and pd.isna(closes.at[dates[0], initial]):
        raise ValueError(f"{initial} has no price on {dates[0].date()}")

    # pos[t]: holding after the fill at day t's close; decision: holding wanted after day t's close
    pos = {}
    decision = initial
    for i, d in enumerate(dates):
        pos[d] = initial if i == 0 else decision
        buys = list(new_buy.columns[new_buy.loc[d].to_numpy()])
        held_sells = decision is not None and bool(sell.at[d, decision])
        decision = decide(decision, buys, held_sells, scores.loc[d])

    holding = pd.Series(pos, dtype=object)
    rets = closes.ffill().pct_change().loc[dates]
    daily = pd.Series(0.0, index=dates)
    for i in range(1, len(dates)):
        held = holding.iloc[i - 1]
        if held is not None:
            daily.iloc[i] = rets.at[dates[i], held]
    equity = (1 + daily.fillna(0.0)).cumprod()

    changes = holding.ne(holding.shift(1))
    changes.iloc[0] = initial is not None

    def name(t):
        return "cash" if t is None else t

    log = pd.DataFrame(
        {
            "date": [d.date() for d in holding.index[changes]],
            "from": ["cash" if i == 0 else name(holding.iloc[i - 1]) for i in np.flatnonzero(changes)],
            "to": [name(t) for t in holding[changes]],
        }
    )
    return {"equity": equity, "holding": holding, "log": log}


def summarize(label: str, equity: pd.Series, holding: pd.Series | None = None) -> dict:
    row = {"portfolio": label, **performance(equity)}
    if holding is not None:
        years = (equity.index[-1] - equity.index[0]).days / 365.25
        row["switches_per_year"] = holding.ne(holding.shift(1)).iloc[1:].sum() / years
        row["cash_%"] = holding.isna().mean() * 100
    return row


def parse_sweep(spec: str | None, defaults: dict) -> tuple[str | None, list]:
    """'window=50,150,200' -> ('window', [50, 150, 200]), cast to the default's type."""
    if not spec:
        return None, [None]
    key, _, values = spec.partition("=")
    if key not in defaults or not values:
        raise SystemExit(f"--sweep must look like name=v1,v2,... with a name in {list(defaults)}")
    return key, [type(defaults[key])(v) for v in values.split(",")]


def markdown(table: pd.DataFrame, shares: pd.DataFrame, dates: pd.DatetimeIndex, tickers: list[str], note: str) -> str:
    def pct(x, digits=1):
        return "" if pd.isna(x) else f"{x:,.{digits}f}%"

    lines = [
        f"_Generated by `rotation.py`: {len(tickers)} tickers, {dates[0].date()} to {dates[-1].date()}._",
        "",
        "| Portfolio | Total return | CAGR | Max drawdown | Volatility | Sharpe | Switches / year | Time in cash |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for label, r in table.iterrows():
        bold = label.startswith("Rotation")
        name = f"**{label}**" if bold else label
        lines.append(
            f"| {name} | {r['total_%']:+,.0f}% | {pct(r['cagr_%'])} | {pct(r['mdd_%'], 0)} | {pct(r['vol_%'], 0)} | "
            f"{r['sharpe']:.2f} | {'' if pd.isna(r.get('switches_per_year')) else f'{r.switches_per_year:.1f}'} | "
            f"{pct(r.get('cash_%'), 0)} |"
        )
    if note:
        lines += ["", note]
    lines += ["", "Share of days each stock was held (%):", ""]
    lines.append("| Holding | " + " | ".join(shares.columns) + " |")
    lines.append("|---|" + "---|" * len(shares.columns))
    for t, r in shares.iterrows():
        lines.append(f"| {t} | " + " | ".join(f"{v:.0f}" for v in r) + " |")
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Rotation backtest: hold one ticker at a time, switch on buy signals")
    p.add_argument("--tickers", nargs="*", help="tickers to rotate among (default: every downloaded US stock)")
    p.add_argument("--initial", default="MSFT", help="ticker held at the start (default: MSFT); 'cash' to start in cash")
    p.add_argument("--start", default="2007-01-01", help="start date, YYYY-MM-DD (default: 2007-01-01)")
    p.add_argument("--end", help="end date, YYYY-MM-DD, inclusive (default: latest data)")
    p.add_argument("--strategy", default="sma_band", help="per-ticker signal strategy under strategies/")
    p.add_argument("--param", action="append", help="override a strategy parameter, e.g. --param band=0.02")
    p.add_argument("--sweep", help="run several values of one parameter, e.g. window=50,150,200")
    p.add_argument("--benchmark", default="SPY", help="extra buy-and-hold benchmark (default: SPY)")
    p.add_argument("--log", help="save the trade log of every run to this CSV")
    p.add_argument("--readme", help="write the results tables into this file between the rotation markers")
    args = p.parse_args(argv)

    strat = strategies.get(args.strategy)
    if not hasattr(strat, "score"):
        raise SystemExit(f"Strategy {args.strategy!r} has no score() function, which rotation needs")
    params = parse_params(args.param, strat.PARAMS)
    sweep_key, sweep_values = parse_sweep(args.sweep, strat.PARAMS)
    manifest = pd.read_csv(download.DATA_DIR / "manifest.csv")
    manifest = manifest[manifest["status"] == "ok"]
    tickers = args.tickers or list(manifest.loc[manifest["category"] == "us_stocks", "ticker"])
    initial = None if args.initial.lower() == "cash" else args.initial
    if initial is not None and initial not in tickers:
        tickers = [initial, *tickers]
    closes = pd.DataFrame({t: load_close(t) for t in tickers}).sort_index()

    print(f"Rotation among {len(tickers)} tickers: {', '.join(tickers)}")
    print(f"Signals: {args.strategy} {params}; start in {initial or 'cash'} on {args.start}\n")

    rows, logs, shares = [], [], {}
    for value in sweep_values:
        run_params = params if sweep_key is None else {**params, sweep_key: value}
        label = "Rotation" if sweep_key is None else f"Rotation, {sweep_key}={value}"
        signals = pd.DataFrame({t: strat.signals(closes[t].dropna(), **run_params) for t in tickers}).reindex(closes.index)
        scores = pd.DataFrame({t: strat.score(closes[t].dropna(), **run_params) for t in tickers}).reindex(closes.index)
        res = run_rotation(closes, signals, scores, args.start, initial, args.end)
        rows.append(summarize(label, res["equity"], res["holding"]))
        shares[label.removeprefix("Rotation, ") if sweep_key else label] = res["holding"].fillna("cash").value_counts(normalize=True) * 100
        logs.append(res["log"].assign(run=label))
    dates = res["equity"].index

    window = closes.loc[dates]
    if initial is not None:
        rows.append(summarize(f"{initial} buy-and-hold", window[initial]))
    present = [t for t in tickers if pd.notna(window.at[dates[0], t])]
    equal = (window[present].ffill() / window[present].iloc[0]).mean(axis=1)
    rows.append(summarize(f"Equal-weight buy-and-hold ({len(present)} stocks)", equal))
    if args.benchmark:
        bench = load_close(args.benchmark).reindex(dates).ffill()
        rows.append(summarize(f"{args.benchmark} buy-and-hold", bench))

    table = pd.DataFrame(rows).set_index("portfolio")
    share_table = pd.DataFrame(shares).fillna(0.0)
    share_table = share_table.loc[share_table.max(axis=1).sort_values(ascending=False).index]
    missing = sorted(set(tickers) - set(present))
    note = (
        f"The equal-weight benchmark buys every stock with a price on the first day and never rebalances; "
        f"{', '.join(missing)} had no price yet and {'is' if len(missing) == 1 else 'are'} not in it."
        if missing
        else "The equal-weight benchmark buys every stock on the first day and never rebalances."
    )

    print(f"Period: {dates[0].date()} ~ {dates[-1].date()}")
    with pd.option_context("display.width", 200, "display.float_format", "{:,.2f}".format):
        print(table.to_string(na_rep=""))
        print(f"\n{note}\n\nShare of days held (%):")
        print(share_table.round(1).to_string())

    if args.log:
        pd.concat(logs, ignore_index=True).to_csv(args.log, index=False)
        print(f"\nTrade log saved to {args.log}")
    if args.readme:
        path = Path(args.readme)
        block = markdown(table, share_table, dates, tickers, note)
        path.write_text(replace_block(path.read_text(encoding="utf-8"), block, START_MARK, END_MARK), encoding="utf-8")
        print(f"\nUpdated {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
