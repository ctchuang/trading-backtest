"""Backtest strategies on a point-in-time index top-20 universe (see index_universe.py).

Usage:
    uv run index_universe.py --index ndx                     # once: build data/ndx/ (needs SEC_USER_AGENT)
    uv run index_backtest.py --index ndx                     # results table, 2007-01-01 to today
    uv run index_backtest.py --index spx --readme README.md  # also write the tables into README.md
    uv run index_backtest.py --index ndx --picks point-in-time-C   # what strategy C holds after the latest close

--picks needs the strategy name and refuses to run on prices that are not up to date.

Every strategy only picks from that year's top 20 (the list dated Sept 30 applies from that
day until the next list), signals use each stock's full history, decisions after a close are
filled at the next close, and a stock that leaves the universe is sold at the next close.
"""

from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

import pandas as pd

import index_universe
import market_calendar
import portfolio
from metrics import performance
from report import replace_block


def marks(index: str) -> tuple[str, str]:
    """README markers of an index's generated block, e.g. <!-- spx:start --> ... <!-- spx:end -->."""
    return f"<!-- {index}:start -->", f"<!-- {index}:end -->"


SPLIT = "2017-01-01"  # second-half start for the sub-period columns
COST = 0.001  # 0.1% per buy or sell for the cost column


def _lookbacks(spec: str) -> tuple[int, ...]:
    return tuple(int(x) for x in spec.split("/"))


# Strategy kinds: default parameters and how to build target weights from them.
KINDS = {
    "momentum": {
        "defaults": {"lookback": 252, "k": 1, "freq": "W"},
        "build": lambda c, m, start, p: portfolio.momentum(c, m, p["lookback"], p["k"], p["freq"]),
    },
    "blend": {
        "defaults": {"lookbacks": "63/126/252", "k": 1, "freq": "W"},
        "build": lambda c, m, start, p: portfolio.blend_momentum(c, m, _lookbacks(p["lookbacks"]), p["k"], p["freq"]),
    },
    "rotation": {
        "defaults": {"window": 150, "band": 0.01, "days": 3},
        "build": lambda c, m, start, p: portfolio.rotation(c, m, start, p["window"], p["band"], p["days"]),
    },
    "equal": {
        "defaults": {"freq": "M"},
        "build": lambda c, m, start, p: portfolio.equal_weight(c, m, p["freq"]),
    },
}

# The strategies of the results table: name -> (label, kind, parameters different from the defaults).
PRESETS = {
    "rotation": ("Rotation, SMA 150 (switch on every buy signal)", "rotation", {}),
    "A": ("A: momentum 12 months, top 1, weekly", "momentum", {}),
    "B": ("B: blended momentum 3/6/12 months, top 1, weekly", "blend", {"k": 1}),
    # C held 2 stocks until a holding-count sweep (see c_by_holdings) showed 3-5 holdings with a
    # clearly higher Sharpe ratio and smaller event losses on the Nasdaq-100 at about the same return.
    "C": ("C: blended momentum 3/6/12 months, top 4, weekly", "blend", {"k": 4}),
    "equal": ("Equal weight top 20, monthly", "equal", {}),
}


def resolve(name: str) -> tuple[str, dict]:
    """(kind, parameters) of a strategy of the results table: A, B, C, rotation or equal."""
    if name not in PRESETS:
        raise SystemExit(f"Unknown strategy {name!r}; use one of {list(PRESETS)}")
    _, kind, preset = PRESETS[name]
    return kind, {**KINDS[kind]["defaults"], **preset}


def build(kind: str, params: dict, closes, member, start) -> pd.DataFrame:
    return KINDS[kind]["build"](closes, member, start, params)


def strategies(closes, member, start) -> dict[str, pd.DataFrame]:
    out = {}
    for name, (label, _, _) in PRESETS.items():
        kind, params = resolve(name)
        out[label] = build(kind, params, closes, member, start)
    return out


def ranking(kind: str, params: dict, closes: pd.DataFrame, member: pd.DataFrame) -> pd.DataFrame:
    """The members on the latest close with the numbers the strategy ranks them by."""
    last = closes.index[-1]
    members = list(member.columns[member.loc[last]])
    px = closes[members]
    if kind == "momentum":
        lb = params["lookback"]
        df = pd.DataFrame({f"return {lb}d %": (px.iloc[-1] / px.shift(lb).iloc[-1] - 1) * 100})
        df["score"] = df.iloc[:, 0]
    elif kind == "blend":
        df = pd.DataFrame({f"return {lb}d %": (px.iloc[-1] / px.shift(lb).iloc[-1] - 1) * 100 for lb in _lookbacks(params["lookbacks"])})
        df["score"] = sum(df[c].rank(pct=True) for c in df.columns) / len(df.columns)
    elif kind == "rotation":
        from strategies import sma_band

        df = pd.DataFrame(
            {
                f"% above SMA {params['window']}": {t: sma_band.score(px[t].dropna(), params["window"]).iloc[-1] * 100 for t in members},
                "signal": {
                    t: {1.0: "long", 0.0: "flat"}.get(
                        sma_band.signals(px[t].dropna(), params["window"], params["band"], params["days"]).ffill().iloc[-1], "none"
                    )
                    for t in members
                },
            }
        )
        df["score"] = df.iloc[:, 0]
    else:
        df = pd.DataFrame({"score": 1.0}, index=members)
    return df.sort_values("score", ascending=False)


# Strategies offered by --picks: CLI name -> preset of the results table. Only C, the one result that
# held up on the Nasdaq-100, is offered; the full name avoids clashing with other strategies later.
PICK_STRATEGIES = {"point-in-time-C": "C"}


def check_fresh(closes: pd.DataFrame, member: pd.DataFrame, index: str, now=None) -> None:
    """Stop unless every current member's latest price is the latest completed trading session."""
    last_day = closes.index[-1]
    current = list(member.columns[member.loc[last_day]])
    last_dates = pd.Series({t: closes[t].last_valid_index() for t in current})
    expected, bad = market_calendar.stale_tickers(last_dates, now)
    if bad.empty:
        return
    old = bad[bad < expected]
    new = bad[bad > expected]
    lines = [f"Prices are not up to date: the latest completed trading session is {expected.date()}."]
    if len(old):
        lines.append("Older prices: " + ", ".join(f"{t} ({d.date()})" for t, d in old.items()) + ".")
    if len(new):
        lines.append("Unfinished intraday prices: " + ", ".join(f"{t} ({d.date()})" for t, d in new.items()) + ".")
    lines.append(f"Run `uv run index_universe.py --index {index}` after the market close, then try again.")
    raise SystemExit("\n".join(lines))


def picks(name: str, closes, member, start="2007-01-01") -> dict:
    """Holdings of a strategy after the latest close, plus the ranking behind them."""
    kind, params = resolve(name)
    w = build(kind, params, closes, member, start).dropna(how="all")
    latest = w.iloc[-1]
    return {
        "name": name,
        "kind": kind,
        "params": params,
        "decision_date": w.index[-1],
        "last_close": closes.index[-1],
        "holdings": latest[latest > 0].sort_values(ascending=False),
        "ranking": ranking(kind, params, closes, member),
    }


def print_picks(res: dict, top: pd.DataFrame, index: str) -> None:
    names = dict(zip(top["ticker"], top["company"], strict=True))
    cfg = index_universe.INDEXES[index]
    print(f"{cfg['name']} top 20, list dated {top['report_date'].max()}; latest close {res['last_close'].date()}")
    print(f"Strategy: {PRESETS[res['name']][0]}\n")
    if res["holdings"].empty:
        print(f"Holdings after the {res['decision_date'].date()} close: cash")
    else:
        held = ", ".join(f"{t} ({names.get(t, t)}) {w:.0%}" for t, w in res["holdings"].items())
        print(f"Holdings after the {res['decision_date'].date()} close: {held}")
    r = res["ranking"].copy()
    r.insert(0, "company", [names.get(t, t) for t in r.index])
    with pd.option_context("display.width", 200, "display.float_format", "{:,.2f}".format):
        print("\nRanking on the latest close:")
        print(r.head(10).to_string())
    if index == "spx":
        print("\nNote: in the S&P 500 backtest this strategy did not beat SPY after costs; treat the pick as reference only.")
    if res["kind"] == "rotation":
        print("\nThe rotation holds the stock with the most recent new buy signal, not the top of this list; the % above")
        print("the SMA only breaks ties between buy signals on the same day.")
    last = res["last_close"]
    fill = (last + market_calendar.TRADING_DAY).date()
    if res["params"].get("freq") == "W":
        if (last + market_calendar.TRADING_DAY).isocalendar().week != last.isocalendar().week:
            print(f"\n{last.date()} is the last trading day of its week, so this is the strategy's decision;")
            print(f"it is filled at the {fill} close.")
        else:
            print(f"\nThe strategy decides on the last trading day of each week; {last.date()} is not, so this pick is provisional")
            print("and can change by the end of the week.")
    else:
        print(f"\nFilled at the {fill} close.")
    print("Not investment advice.")


def sub_cagr(equity: pd.Series) -> float:
    return performance(equity)["cagr_%"] if len(equity) > 1 else float("nan")


def summarize(label: str, equity: pd.Series, turnover=None, cost_cagr=None) -> dict:
    p = performance(equity)
    return {
        "strategy": label,
        "total_%": p["total_%"],
        "cagr_%": p["cagr_%"],
        "mdd_%": p["mdd_%"],
        "vol_%": p["vol_%"],
        "sharpe": p["sharpe"],
        "cagr_first_half_%": sub_cagr(equity[equity.index < SPLIT]),
        "cagr_second_half_%": sub_cagr(equity[equity.index >= SPLIT]),
        "cagr_with_cost_%": cost_cagr,
        "turnover_per_year": turnover,
    }


def run_all(closes, member, benchmark: pd.Series, start, end=None, benchmark_label="Benchmark buy-and-hold") -> pd.DataFrame:
    rows = []
    for label, w in strategies(closes, member, start).items():
        res = portfolio.run_weights(closes, w, start, end)
        with_cost = portfolio.run_weights(closes, w, start, end, cost=COST)
        rows.append(summarize(label, res["equity"], res["turnover_per_year"], performance(with_cost["equity"])["cagr_%"]))
    bench = benchmark.loc[start:end] if end else benchmark.loc[start:]
    rows.append(summarize(benchmark_label, bench))
    return pd.DataFrame(rows).set_index("strategy")


def momentum_grid(closes, member, start, end=None) -> pd.DataFrame:
    rows = []
    for freq, lb, k in itertools.product(["W", "M"], [63, 126, 189, 252], [1, 2, 3, 5]):
        eq = portfolio.run_weights(closes, portfolio.momentum(closes, member, lb, k, freq), start, end)["equity"]
        rows.append({"rebalance": {"W": "weekly", "M": "monthly"}[freq], "lookback": lb, "k": k, "cagr_%": performance(eq)["cagr_%"]})
    return pd.DataFrame(rows).pivot_table(index=["rebalance", "lookback"], columns="k", values="cagr_%", sort=False)


C_HOLDINGS = (1, 2, 3, 4, 5, 6, 8, 10)


def c_by_holdings(closes, member, start, end=None, holdings=C_HOLDINGS) -> pd.DataFrame:
    """Strategy C (blended 3/6/12-month momentum, weekly) holding k stocks, for each k."""
    rows = {}
    for k in holdings:
        eq = portfolio.run_weights(closes, portfolio.blend_momentum(closes, member, k=k, freq="W"), start, end)["equity"]
        p = performance(eq)
        rows[k] = {"cagr_%": p["cagr_%"], "mdd_%": p["mdd_%"], "vol_%": p["vol_%"], "sharpe": p["sharpe"]}
    return pd.DataFrame(rows).T


def rotation_windows(closes, member, start, end=None, windows=(50, 100, 125, 150, 175, 200)) -> pd.Series:
    out = {}
    for win in windows:
        eq = portfolio.run_weights(closes, portfolio.rotation(closes, member, start, win), start, end)["equity"]
        out[win] = performance(eq)["cagr_%"]
    return pd.Series(out)


def gaps_table(top: pd.DataFrame) -> str:
    lines = ["| List date | Not included (rank) | Filled in by (rank) |", "|---|---|---|"]
    for date, grp in top.groupby("report_date"):
        missing = grp[~grp["included"]]
        if missing.empty:
            continue
        filled = grp[grp["included"] & (grp["rank"] > len(grp[grp["included"]]))]
        lines.append(
            f"| {date} | {', '.join(f'{c} ({r})' for c, r in zip(missing['company'], missing['rank'], strict=True))} | "
            f"{', '.join(f'{t} ({r})' for t, r in zip(filled['ticker'], filled['rank'], strict=True))} |"
        )
    if len(lines) == 2:
        return "None: every top-20 company on every list has prices."
    return "\n".join(lines)


def markdown(
    table: pd.DataFrame,
    grid: pd.DataFrame,
    windows: pd.Series,
    top: pd.DataFrame,
    dates,
    index: str = "ndx",
    by_k: pd.DataFrame | None = None,
) -> str:
    def pct(x, d=1):
        return "" if pd.isna(x) else f"{x:,.{d}f}%"

    lines = [
        f"_Generated by `index_backtest.py --index {index}`: yearly {index_universe.INDEXES[index]['name']} top 20, "
        f"{dates[0].date()} to {dates[-1].date()}._",
        "",
        "| Strategy | Total return | CAGR | Max drawdown | Volatility | Sharpe | CAGR 2007–2016 | CAGR 2017– | CAGR with 0.1% costs |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for label, r in table.iterrows():
        lines.append(
            f"| {label} | {r['total_%']:+,.0f}% | {pct(r['cagr_%'])} | {pct(r['mdd_%'], 0)} | {pct(r['vol_%'], 0)} | {r['sharpe']:.2f} | "
            f"{pct(r['cagr_first_half_%'])} | {pct(r['cagr_second_half_%'])} | {pct(r['cagr_with_cost_%'])} |"
        )
    lines += ["", "Momentum robustness, CAGR by lookback (trading days) and number of stocks held:", ""]
    ks = list(grid.columns)
    lines.append("| Rebalance | Lookback | " + " | ".join(f"top {k}" for k in ks) + " |")
    lines.append("|---|---|" + "---|" * len(ks))
    for (freq, lb), r in grid.iterrows():
        lines.append(f"| {freq} | {lb} | " + " | ".join(pct(v) for v in r) + " |")
    if by_k is not None:
        lines += ["", "Strategy C by number of stocks held (C uses 4):", ""]
        lines.append("| Stocks held | " + " | ".join(str(k) for k in by_k.index) + " |")
        lines.append("|---|" + "---|" * len(by_k))
        lines.append("| CAGR | " + " | ".join(pct(v) for v in by_k["cagr_%"]) + " |")
        lines.append("| Max drawdown | " + " | ".join(pct(v, 0) for v in by_k["mdd_%"]) + " |")
        lines.append("| Volatility | " + " | ".join(pct(v, 0) for v in by_k["vol_%"]) + " |")
        lines.append("| Sharpe | " + " | ".join(f"{v:.2f}" for v in by_k["sharpe"]) + " |")
    lines += ["", "Rotation by SMA window, CAGR: " + ", ".join(f"{w} days {pct(v)}" for w, v in windows.items()) + "."]
    lines += [
        "",
        "Companies ranked in the top 20 without usable prices (acquired, taken private or bankrupt), "
        "and the next ranks that took their place:",
        "",
    ]
    lines.append(gaps_table(top))
    return "\n".join(lines)


def load(index: str = "ndx", top_n: int = 20):
    top = pd.read_csv(index_universe.index_dir(index) / f"top{top_n}.csv")
    included = sorted(set(top.loc[top["included"], "ticker"]))
    closes = index_universe.load_prices(index, included)
    member = index_universe.membership(top, closes.index)
    bench = index_universe.INDEXES[index]["benchmark"]
    benchmark = index_universe.load_prices(index, [bench])[bench]
    return top, closes, member, benchmark


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Backtest strategies on an index's yearly top-20 universe")
    p.add_argument("--index", default="ndx", choices=list(index_universe.INDEXES), help="ndx (Nasdaq-100) or spx (S&P 500); default ndx")
    p.add_argument("--start", default="2007-01-01", help="start date (default 2007-01-01)")
    p.add_argument("--end", help="end date, inclusive (default: latest data)")
    p.add_argument("--readme", help="write the tables into this file between the <index>:start/end markers")
    p.add_argument(
        "--picks",
        choices=list(PICK_STRATEGIES),
        help="show what a strategy holds after the latest close instead of the results; needs up-to-date prices",
    )
    args = p.parse_args(argv)

    cfg = index_universe.INDEXES[args.index]
    top, closes, member, benchmark = load(args.index)
    if args.picks:
        check_fresh(closes, member, args.index)
        print_picks(picks(PICK_STRATEGIES[args.picks], closes, member, args.start), top, args.index)
        return 0
    table = run_all(closes, member, benchmark, args.start, args.end, f"{cfg['benchmark']} buy-and-hold ({cfg['name']})")
    grid = momentum_grid(closes, member, args.start, args.end)
    windows = rotation_windows(closes, member, args.start, args.end)
    by_k = c_by_holdings(closes, member, args.start, args.end)
    window = closes.loc[args.start : args.end] if args.end else closes.loc[args.start :]

    with pd.option_context("display.width", 220, "display.float_format", "{:,.2f}".format):
        print(table.to_string(na_rep=""))
        print("\nMomentum CAGR % by lookback and stocks held:")
        print(grid.to_string())
        print("\nStrategy C by number of stocks held:")
        print(by_k.to_string())
        print("\nRotation CAGR % by SMA window:", windows.round(1).to_dict())
    if args.readme:
        path = Path(args.readme)
        block = markdown(table, grid, windows, top, window.index, args.index, by_k)
        path.write_text(replace_block(path.read_text(encoding="utf-8"), block, *marks(args.index)), encoding="utf-8")
        print(f"\nUpdated {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
