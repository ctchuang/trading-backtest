"""Helpers for reading downloaded data, used by the backtester.

    from load import load_close, load_category
    spy = load_close("SPY")              # pd.Series, adj_close by default
    fx = load_category("fx")             # wide DataFrame
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from download import DATA_DIR, safe_name


def load_close(ticker: str, adjusted: bool = True) -> pd.Series:
    matches = list(DATA_DIR.glob(f"*/{safe_name(ticker)}.csv"))
    if not matches:
        raise FileNotFoundError(f"No data for {ticker}; run `uv run download.py` first")
    df = pd.read_csv(matches[0], index_col="date", parse_dates=True)
    s = df["adj_close" if adjusted else "close"]
    s.name = ticker
    return s


def load_category(category: str) -> pd.DataFrame:
    return pd.read_csv(DATA_DIR / f"closes_{category}.csv", index_col=0, parse_dates=True)
