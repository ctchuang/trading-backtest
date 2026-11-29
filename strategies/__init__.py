"""Trading strategies.

Each strategy is a module (e.g. strategies/sma_band.py) that provides:

    DESCRIPTION: str                      # one-line description
    PARAMS: dict                          # default parameters, overridable with --param key=value
    def signals(close: pd.Series, **params) -> pd.Series:
        # Return a series with the same index as `close`, giving the desired
        # position after that day's close:
        #   1   = long
        #   0   = flat
        #   NaN = no new signal, keep the current position
        # Use only data up to and including that day; the backtester fills
        # at the next trading day's close.

Optionally, for rotation.py (switching one holding among several tickers):

    def score(close: pd.Series, **params) -> pd.Series:
        # Strength of each day's buy case; the highest score wins when several
        # tickers give a new buy signal on the same day.

To add a strategy: copy sma_band.py to a new file, edit it, and run the
backtest with --strategy <file name>.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType


def available() -> list[str]:
    return sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))


def get(name: str) -> ModuleType:
    if name not in available():
        raise ValueError(f"Unknown strategy {name!r}; available: {available()}")
    return importlib.import_module(f"{__name__}.{name}")
