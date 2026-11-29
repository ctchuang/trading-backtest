"""Helpers for reading downloaded data, used by the backtester.

from load import load_close, load_category
spy = load_close("SPY")              # pd.Series, adj_close by default
fx = load_category("fx")             # wide DataFrame
"""

from __future__ import annotations

import pandas as pd

import download
from download import safe_name


def load_close(ticker: str, adjusted: bool = True) -> pd.Series:
    """Daily closes for one ticker (adj_close by default, i.e. dividends reinvested for stocks/ETFs)."""
    matches = sorted(download.DATA_DIR.glob(f"*/{safe_name(ticker)}.csv"))
    if not matches:
        raise FileNotFoundError(f"No data for {ticker}; run `uv run download.py` first")
    if len(matches) > 1:
        found = ", ".join(str(m.relative_to(download.DATA_DIR)) for m in matches)
        raise ValueError(f"{ticker} exists in several categories ({found}); run a full `uv run download.py` to clean up")
    df = pd.read_csv(matches[0], index_col="date", parse_dates=True)
    s = df["adj_close" if adjusted else "close"]
    s.name = ticker
    return s


def load_category(category: str) -> pd.DataFrame:
    """Wide table of adj_close for every ticker in a category (rows=dates, cols=tickers)."""
    return pd.read_csv(download.DATA_DIR / f"closes_{category}.csv", index_col=0, parse_dates=True)
