import numpy as np
import pandas as pd
import pytest

import strategies
from strategies import sma_band


def series(values, start="2020-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


# ---- strategy registry ----


def test_available_lists_sma_band():
    assert "sma_band" in strategies.available()


def test_get_unknown_strategy_raises():
    with pytest.raises(ValueError, match="Unknown strategy"):
        strategies.get("no_such_strategy")


@pytest.mark.parametrize("name", strategies.available())
def test_strategy_interface(name):
    mod = strategies.get(name)
    assert isinstance(mod.DESCRIPTION, str) and mod.DESCRIPTION
    assert isinstance(mod.PARAMS, dict)
    assert callable(mod.signals)


@pytest.mark.parametrize("name", strategies.available())
def test_strategy_has_no_lookahead(name):
    """Signals computed from the first k days must equal the first k signals computed from all data."""
    mod = strategies.get(name)
    rng = np.random.default_rng(0)
    close = series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 600))))
    full = mod.signals(close, **mod.PARAMS)
    for k in (200, 350, 500):
        part = mod.signals(close.iloc[:k], **mod.PARAMS)
        pd.testing.assert_series_equal(part, full.iloc[:k], check_names=False)


@pytest.mark.parametrize("name", strategies.available())
def test_strategy_output_values(name):
    mod = strategies.get(name)
    rng = np.random.default_rng(1)
    close = series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 600))))
    sig = mod.signals(close, **mod.PARAMS)
    assert sig.index.equals(close.index)
    assert set(sig.dropna().unique()) <= {0.0, 1.0}


# ---- sma_band ----


def test_sma_band_defaults():
    assert sma_band.PARAMS == {"window": 150, "band": 0.01, "days": 3}


def test_sma_band_no_signal_during_warmup():
    close = series(np.linspace(100, 200, 160))  # rising the whole time
    sig = sma_band.signals(close)
    # SMA150 first exists on day 150 (index 149); the signal needs 3 consecutive days after that
    assert sig.iloc[:151].isna().all()
    assert sig.iloc[151] == 1.0


def test_sma_band_buy_needs_consecutive_days_above_band():
    # window=2 so it can be checked by hand; 1% band, 2 consecutive days
    close = series([100, 100, 105, 100, 105, 110, 115])
    # SMA2:      nan 100 102.5 102.5 102.5 107.5 112.5
    # >SMA*1.01:  F   F    T     F     T     T     T
    sig = sma_band.signals(close, window=2, band=0.01, days=2)
    expected = series([np.nan, np.nan, np.nan, np.nan, np.nan, 1, 1])
    pd.testing.assert_series_equal(sig, expected, check_names=False)


def test_sma_band_inside_band_is_no_signal():
    # above the SMA but by less than 1%: no buy
    close = series([100, 100, 100.4, 100.8, 101.2, 101.6])
    sig = sma_band.signals(close, window=2, band=0.01, days=2)
    assert sig.isna().all()


def test_sma_band_sell_needs_consecutive_days_below_band():
    close = series([100, 100, 95, 90, 85])
    # SMA2: nan 100 97.5 92.5 87.5; <SMA*0.99: F F T T T
    sig = sma_band.signals(close, window=2, band=0.01, days=2)
    expected = series([np.nan, np.nan, np.nan, 0, 0])
    pd.testing.assert_series_equal(sig, expected, check_names=False)


def test_sma_band_band_parameter_matters():
    close = series([100, 100, 103, 106, 109])
    # about 1.5% above SMA2: buys with a 1% band, not with a 5% band
    assert (sma_band.signals(close, window=2, band=0.01, days=2) == 1).any()
    assert sma_band.signals(close, window=2, band=0.05, days=2).isna().all()
