"""Performance metrics shared by backtest.py and rotation.py."""

from __future__ import annotations

import numpy as np
import pandas as pd


def performance(equity: pd.Series) -> dict:
    """Metrics of an equity curve that starts at the first day's close.

    Returns total return, CAGR, max drawdown and annualized volatility (all in %) and the
    Sharpe ratio (0% risk-free rate). Volatility and Sharpe are annualized with the curve's
    own number of observations per year, so markets with different calendars compare fairly.
    """
    equity = equity / equity.iloc[0]
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    daily = equity.pct_change().iloc[1:]
    per_year = len(daily) / years if years > 0 else np.nan
    end = equity.iloc[-1]
    sd = daily.std()
    return {
        "total_%": (end - 1) * 100,
        "cagr_%": (end ** (1 / years) - 1) * 100 if years > 0 and end > 0 else np.nan,
        "mdd_%": (equity / equity.cummax() - 1).min() * 100,
        "vol_%": sd * np.sqrt(per_year) * 100,
        "sharpe": daily.mean() / sd * np.sqrt(per_year) if sd > 0 else np.nan,
    }
