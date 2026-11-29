"""SMA band breakout:
close above SMA * (1 + band) for N consecutive days -> buy;
close below SMA * (1 - band) for N consecutive days -> sell (go flat, no shorting).
Defaults: 150-day SMA, 1% band, 3 consecutive days.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

DESCRIPTION = "Buy after `days` closes above SMA(window) by more than `band`; sell after `days` closes below it by more than `band`"
PARAMS = {"window": 150, "band": 0.01, "days": 3}


def signals(close: pd.Series, window: int = 150, band: float = 0.01, days: int = 3) -> pd.Series:
    sma = close.rolling(window).mean()
    above = close > sma * (1 + band)
    below = close < sma * (1 - band)
    # True on `days` consecutive days (above/below are False while the SMA is still NaN)
    buy = above.astype(int).rolling(days).sum() == days
    sell = below.astype(int).rolling(days).sum() == days
    sig = pd.Series(np.nan, index=close.index)
    sig[buy] = 1.0
    sig[sell] = 0.0
    return sig


def score(close: pd.Series, window: int = 150, band: float = 0.01, days: int = 3) -> pd.Series:
    """How far the close is above its SMA (0.05 = 5% above). Used by rotation.py to pick
    the strongest stock when several give a buy signal on the same day."""
    return close / close.rolling(window).mean() - 1
