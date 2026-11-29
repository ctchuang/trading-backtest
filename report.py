"""Turn a backtest results CSV into Markdown tables, optionally written into README.md.

Usage:
    uv run backtest.py --start 2007-01-01 --out results.csv
    uv run report.py results.csv                      # print Markdown
    uv run report.py results.csv --readme README.md   # replace the generated block in README.md

The README block sits between these two lines and is overwritten on every run:
    <!-- report:start -->
    <!-- report:end -->
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

import download

START_MARK = "<!-- report:start -->"
END_MARK = "<!-- report:end -->"

CATEGORY_LABELS = {
    "us_stocks": "US stocks",
    "etfs": "ETFs",
    "indices": "Total-return indices",
    "fx": "FX",
    "commodities": "Commodity futures",
}

DEFAULT_SELECTED = [
    "SPY",
    "QQQ",
    "^SP500TR",
    "^RUTTR",
    "^GDAXI",
    "csindex:H00016",
    "EWT",
    "EWJ",
    "EWH",
    "AAPL",
    "NVDA",
    "MSFT",
    "TLT",
    "GLD",
    "USO",
    "EURUSD=X",
]


def pair(a, b, fmt: str) -> str:
    return f"{fmt.format(a)} / {fmt.format(b)}"


def category_table(df: pd.DataFrame) -> str:
    lines = [
        "| Category | Tickers | Strategy profitable | Beat buy-and-hold | CAGR | Max drawdown | Volatility | Sharpe"
        " | Higher Sharpe | Time in market |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def row(label: str, d: pd.DataFrame, total: bool = False) -> str:
        m = d.median(numeric_only=True)
        cells = [
            label,
            len(d),
            int((d["strategy_%"] > 0).sum()),
            int(d["beat_bh"].sum()),
            pair(m["strategy_cagr_%"], m["buy_hold_cagr_%"], "{:.1f}%"),
            pair(m["strategy_mdd_%"], m["buy_hold_mdd_%"], "{:.0f}%"),
            pair(m["strategy_vol_%"], m["buy_hold_vol_%"], "{:.0f}%"),
            pair(m["strategy_sharpe"], m["buy_hold_sharpe"], "{:.2f}"),
            int((d["strategy_sharpe"] > d["buy_hold_sharpe"]).sum()),
            f"{m['in_market_%']:.0f}%",
        ]
        return "| " + " | ".join(f"**{c}**" if total else str(c) for c in cells) + " |"

    for cat, d in df.groupby("category", sort=False):
        lines.append(row(CATEGORY_LABELS.get(cat, cat), d))
    lines.append(row("All", df, total=True))
    return "\n".join(lines)


def selected_table(df: pd.DataFrame, tickers: list[str]) -> str:
    lines = [
        "| Ticker | Name | Total return | CAGR | Max drawdown | Volatility | Sharpe | Trades | Beat |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    by_ticker = df.set_index("ticker")
    for t in tickers:
        if t not in by_ticker.index:
            continue
        r = by_ticker.loc[t]
        lines.append(
            f"| `{t}` | {r['name']} | {pair(r['strategy_%'], r['buy_hold_%'], '{:+,.0f}%')} | "
            f"{pair(r['strategy_cagr_%'], r['buy_hold_cagr_%'], '{:.1f}%')} | "
            f"{pair(r['strategy_mdd_%'], r['buy_hold_mdd_%'], '{:.0f}%')} | "
            f"{pair(r['strategy_vol_%'], r['buy_hold_vol_%'], '{:.0f}%')} | "
            f"{pair(r['strategy_sharpe'], r['buy_hold_sharpe'], '{:.2f}')} | {r['trades']} | {'✅' if r['beat_bh'] else ''} |"
        )
    return "\n".join(lines)


def key_numbers(df: pd.DataFrame) -> str:
    n = len(df)
    m = df.median(numeric_only=True)
    gap = df["strategy_cagr_%"] - df["buy_hold_cagr_%"]
    worst = df.loc[gap.nsmallest(3).index]
    best = df.loc[gap.nlargest(3).index]

    def fmt(d: pd.DataFrame) -> str:
        return ", ".join(f"`{t}` {g:+.1f}" for t, g in zip(d["ticker"], gap[d.index], strict=True))

    sharpe_wins = df["strategy_sharpe"] > df["buy_hold_sharpe"]
    return "\n".join(
        [
            f"- Beat buy-and-hold on total return: **{int(df['beat_bh'].sum())} of {n}**; "
            f"median CAGR {m['strategy_cagr_%']:.1f}% vs {m['buy_hold_cagr_%']:.1f}%.",
            f"- Lower volatility: **{int((df['strategy_vol_%'] < df['buy_hold_vol_%']).sum())} of {n}** "
            f"(median {m['strategy_vol_%']:.0f}% vs {m['buy_hold_vol_%']:.0f}%); smaller max drawdown: "
            f"**{int((df['strategy_mdd_%'] > df['buy_hold_mdd_%']).sum())} of {n}** "
            f"(median {m['strategy_mdd_%']:.0f}% vs {m['buy_hold_mdd_%']:.0f}%).",
            f"- Higher Sharpe ratio: **{int(sharpe_wins.sum())} of {n}** "
            f"(median {m['strategy_sharpe']:.2f} vs {m['buy_hold_sharpe']:.2f}).",
            f"- Largest CAGR shortfall vs buy-and-hold (percentage points): {fmt(worst)}.",
            f"- Largest CAGR advantage: {fmt(best)}.",
        ]
    )


def excluded_line(df: pd.DataFrame, manifest_path: Path) -> str:
    if not manifest_path.exists():
        return ""
    manifest = pd.read_csv(manifest_path)
    missing = [t for t in manifest.loc[manifest["status"] == "ok", "ticker"] if t not in set(df["ticker"])]
    if not missing:
        return f"All {len(df)} downloaded tickers are included."
    names = ", ".join(f"`{t}`" for t in missing)
    return f"{len(df)} tickers are included; not included because their data does not cover the window: {names}."


def render(df: pd.DataFrame, selected: list[str], manifest_path: Path) -> str:
    start, end = df["start"].min(), df["end"].max()
    parts = [
        f"_Generated by `report.py` from {len(df)} tickers, evaluated {start} to {end}. "
        "Each metric cell shows **strategy / buy-and-hold**._",
        excluded_line(df, manifest_path),
        "**By category** (medians):",
        category_table(df),
        "**Selected tickers**:",
        selected_table(df, selected),
        "**Key numbers**:",
        key_numbers(df),
    ]
    return "\n\n".join(p for p in parts if p)


def replace_block(text: str, block: str, start_mark: str = START_MARK, end_mark: str = END_MARK) -> str:
    """Replace everything between start_mark and end_mark (the marks are kept)."""
    pattern = re.compile(re.escape(start_mark) + r".*?" + re.escape(end_mark), re.DOTALL)
    if not pattern.search(text):
        raise ValueError(f"{start_mark} ... {end_mark} not found")
    return pattern.sub(lambda _: f"{start_mark}\n{block}\n{end_mark}", text, count=1)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Render backtest results as Markdown")
    p.add_argument("results", help="CSV written by `backtest.py --out`")
    p.add_argument("--readme", help="write the tables into this file between the report markers")
    p.add_argument("--select", nargs="*", default=DEFAULT_SELECTED, help="tickers for the 'Selected tickers' table")
    p.add_argument("--manifest", default=str(download.DATA_DIR / "manifest.csv"), help="used to list excluded tickers")
    args = p.parse_args(argv)

    df = pd.read_csv(args.results)
    block = render(df, args.select, Path(args.manifest))
    if args.readme:
        path = Path(args.readme)
        path.write_text(replace_block(path.read_text(encoding="utf-8"), block), encoding="utf-8")
        print(f"Updated {path}")
    else:
        print(block)
    return 0


if __name__ == "__main__":
    sys.exit(main())
