import numpy as np
import pandas as pd
import pytest

import portfolio
from backtest import run_backtest
from rotation import run_rotation
from strategies import sma_band

NAN = np.nan
DATES = pd.bdate_range("2020-01-01", periods=6)


def frame(**cols):
    return pd.DataFrame({k: [float(x) for x in v] for k, v in cols.items()}, index=DATES)


CLOSES = frame(A=[100, 110, 121, 121, 121, 121], B=[100, 100, 100, 110, 121, 133.1])


# ---- run_weights ----


def test_next_day_fill_and_drift():
    w = frame(A=[1, NAN, 0, NAN, NAN, NAN], B=[0, NAN, 1, NAN, NAN, NAN])
    res = portfolio.run_weights(CLOSES, w, DATES[1])
    # held A from day 0's decision: +10% on day 2; switch decided day 2, filled at day 3's close; B +10% x2 after
    assert list(res["equity"].round(6)) == [1.0, 1.1, 1.1, 1.21, 1.331]


def test_partial_weights_leave_cash_and_drift():
    w = frame(A=[0.5, NAN, NAN, NAN, NAN, NAN], B=[0, NAN, NAN, NAN, NAN, NAN])
    res = portfolio.run_weights(CLOSES, w, DATES[0])
    # half in A from day 1's close (filled after day 0's decision), half in cash
    assert res["equity"].iloc[-1] == pytest.approx(0.5 + 0.5 * 121 / 110)


def test_costs_are_charged_on_traded_value():
    w = frame(A=[1, NAN, NAN, NAN, NAN, NAN], B=[0, NAN, NAN, NAN, NAN, NAN])
    free = portfolio.run_weights(CLOSES, w, DATES[0])["equity"].iloc[-1]
    paid = portfolio.run_weights(CLOSES, w, DATES[0], cost=0.01)["equity"].iloc[-1]
    assert paid == pytest.approx(free * 0.99)


def test_single_asset_matches_backtest():
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2015-01-01", periods=700)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, 700))), index=idx)
    sig = sma_band.signals(close)
    first = sig.first_valid_index()
    w = sig.ffill().fillna(0.0).to_frame("X")
    w.loc[w.index < first] = np.nan
    w.loc[w.index[w.index.get_loc(first) - 1]] = 0.0  # in cash until the first signal is filled
    eq = portfolio.run_weights(close.to_frame("X"), w, first)["equity"]
    assert (eq.iloc[-1] - 1) * 100 == pytest.approx(run_backtest(close, sig)["strategy_%"])


def test_not_enough_data():
    with pytest.raises(ValueError):
        portfolio.run_weights(CLOSES, frame(A=[1] * 6, B=[0] * 6), "2030-01-01")


# ---- calendars and helpers ----


def test_period_ends():
    idx = pd.bdate_range("2024-01-25", "2024-02-09")
    assert list(portfolio.period_ends(idx, "M").strftime("%m-%d")) == ["01-31", "02-09"]
    assert list(portfolio.period_ends(idx, "W").strftime("%m-%d")) == ["01-26", "02-02", "02-09"]
    with pytest.raises(ValueError):
        portfolio.period_ends(idx, "Q")


def test_change_days():
    member = frame(A=[1, 1, 0, 0, 1, 1], B=[1, 1, 1, 1, 1, 1]).astype(bool)
    assert list(portfolio.change_days(member)) == [DATES[2], DATES[4]]


def test_top_k_leaves_unfilled_slots_in_cash():
    score = frame(A=[0.3] * 6, B=[0.1] * 6)
    eligible = frame(A=[1] * 6, B=[0] * 6).astype(bool)
    assert list(portfolio.top_k(score, eligible, 2).iloc[0]) == [0.5, 0.0]


# ---- strategies ----


def momentum_prices():
    idx = pd.bdate_range("2020-01-01", periods=300)
    return pd.DataFrame({"UP": 100 * 1.002 ** np.arange(300), "FLAT": [100.0] * 300, "DOWN": 100 * 0.999 ** np.arange(300)}, index=idx)


def test_momentum_holds_the_strongest_member():
    closes = momentum_prices()
    w = portfolio.momentum(closes, lookback=60, k=1, freq="W").dropna(how="all")
    assert (w["UP"].iloc[-5:] == 1).all()
    member = pd.DataFrame(True, index=closes.index, columns=closes.columns)
    member["UP"] = False
    w = portfolio.momentum(closes, member, lookback=60, k=1, freq="W").dropna(how="all")
    assert (w["FLAT"].iloc[-5:] == 1).all() and (w["UP"] == 0).all()


def test_blend_momentum_and_equal_weight():
    closes = momentum_prices()
    w = portfolio.blend_momentum(closes, lookbacks=(20, 60), k=2, freq="M").dropna(how="all")
    assert list(w.iloc[-1]) == [0.5, 0.5, 0.0]
    eq = portfolio.equal_weight(closes, freq="M").dropna(how="all")
    assert np.allclose(eq.iloc[-1], 1 / 3)


def test_strategies_rebalance_when_the_universe_changes():
    closes = momentum_prices()
    member = pd.DataFrame(True, index=closes.index, columns=closes.columns)
    member.loc["2020-06-10":, "UP"] = False  # leaves mid-week
    w = portfolio.momentum(closes, member, lookback=60, k=1, freq="M")
    assert w.loc["2020-06-10", "UP"] == 0 and w.loc["2020-06-10", "FLAT"] == 1


def test_rotation_matches_rotation_py_when_everything_is_a_member():
    rng = np.random.default_rng(11)
    idx = pd.bdate_range("2012-01-01", periods=1200)
    closes = pd.DataFrame({t: 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, 1200))) for t in "ABCD"}, index=idx)
    start = idx[400]
    eq = portfolio.run_weights(closes, portfolio.rotation(closes, None, start), start)["equity"]
    sig = pd.DataFrame({t: sma_band.signals(closes[t]) for t in closes})
    sc = pd.DataFrame({t: sma_band.score(closes[t]) for t in closes})
    ref = run_rotation(closes, sig, sc, start, None)["equity"]
    assert np.allclose(eq.to_numpy(), ref.to_numpy())


def test_rotation_sells_a_stock_that_leaves_the_universe():
    idx = pd.bdate_range("2020-01-01", periods=400)
    up = 100 * 1.003 ** np.arange(400)
    closes = pd.DataFrame({"A": up, "B": [100.0] * 400}, index=idx)
    member = pd.DataFrame(True, index=idx, columns=["A", "B"])
    w_in = portfolio.rotation(closes, member, idx[100])
    member.loc[idx[300] :, "A"] = False
    w_out = portfolio.rotation(closes, member, idx[100])
    assert (w_in["A"].iloc[300:] == 1).all()
    assert (w_out["A"].iloc[300:] == 0).all()
