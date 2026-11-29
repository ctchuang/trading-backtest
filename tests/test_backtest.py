import numpy as np
import pandas as pd
import pytest

import backtest
import download
from backtest import parse_params, run_backtest

NAN = np.nan


def series(values, start="2020-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


# ---- run_backtest: fill timing and returns ----


def test_buy_executes_at_next_day_close():
    close = series([100, 100, 110, 121, 121])
    sig = series([NAN, 1, NAN, NAN, NAN])  # buy signal after day 1's close
    r = run_backtest(close, sig)
    # bought at day 2's close (110), held to the end (121) -> +10%
    assert r["strategy_%"] == pytest.approx(10.0)
    # buy-and-hold starts at the first signal day (day 1, 100) -> +21%
    assert r["buy_hold_%"] == pytest.approx(21.0)
    assert r["trades"] == 1
    assert r["holding_now"] is True


def test_sell_executes_at_next_day_close():
    close = series([100, 110, 121, 133.1, 50])
    sig = series([1, NAN, 0, NAN, NAN])
    r = run_backtest(close, sig)
    # bought on day 1 at 110, sold on day 3 at 133.1 -> +21%; the later crash does not count
    assert r["strategy_%"] == pytest.approx(21.0)
    assert r["trades"] == 2
    assert r["holding_now"] is False


def test_signal_on_last_day_is_not_traded():
    close = series([100, 110, 120])
    sig = series([0, NAN, 1])
    r = run_backtest(close, sig)
    assert r["strategy_%"] == pytest.approx(0.0)
    assert r["trades"] == 0
    # a single signal on the very last day leaves nothing to measure
    assert run_backtest(close, series([NAN, NAN, 1])) is None


def test_always_flat_earns_zero():
    close = series([100, 50, 200, 10])
    sig = series([0, 0, 0, 0])
    r = run_backtest(close, sig)
    assert r["strategy_%"] == pytest.approx(0.0)
    assert r["strategy_mdd_%"] == pytest.approx(0.0)
    assert r["in_market_%"] == pytest.approx(0.0)


def test_always_long_matches_buy_hold_after_two_day_lag():
    rng = np.random.default_rng(0)
    close = series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))))
    sig = series([1.0] * 300)
    r = run_backtest(close, sig)
    # signal on day 0, bought at day 1's close, so return = close[-1] / close[1]
    assert r["strategy_%"] == pytest.approx((close.iloc[-1] / close.iloc[1] - 1) * 100)
    assert r["buy_hold_%"] == pytest.approx((close.iloc[-1] / close.iloc[0] - 1) * 100)


def test_period_starts_at_first_signal():
    close = series([1, 2, 3, 100, 100, 110])
    sig = series([NAN, NAN, NAN, 1, NAN, NAN])
    r = run_backtest(close, sig)
    assert r["start"] == close.index[3].date()
    assert r["buy_hold_%"] == pytest.approx(10.0)


def test_max_drawdown():
    close = series([100, 100, 200, 100, 150])
    sig = series([1, NAN, NAN, NAN, NAN])
    r = run_backtest(close, sig)
    # bought on day 1 at 100: 100 -> 200 -> 100 -> 150, max drawdown -50%
    assert r["strategy_mdd_%"] == pytest.approx(-50.0)
    assert r["buy_hold_mdd_%"] == pytest.approx(-50.0)


def test_volatility_and_sharpe():
    # Alternating +1% / -1% daily returns
    rets = [0.01, -0.01] * 50
    close = series(100 * np.cumprod([1.0] + [1 + r for r in rets]))
    sig = series([1.0] + [NAN] * len(rets))
    r = run_backtest(close, sig)
    # Annualized with the series' own frequency: business days -> about 261 observations a year
    per_year = len(rets) / ((close.index[-1] - close.index[0]).days / 365.25)
    assert 255 < per_year < 265
    b_daily = pd.Series(rets)
    assert r["buy_hold_vol_%"] == pytest.approx(b_daily.std() * np.sqrt(per_year) * 100)
    assert r["buy_hold_sharpe"] == pytest.approx(b_daily.mean() / b_daily.std() * np.sqrt(per_year))
    # The strategy is flat on day 1 (fills at day 1's close), then fully invested
    s_daily = pd.Series([0.0] + rets[1:])
    assert r["strategy_vol_%"] == pytest.approx(s_daily.std() * np.sqrt(per_year) * 100)


def test_annualization_follows_data_frequency():
    # Same daily returns, but one series trades every calendar day and the other only on weekdays
    rng = np.random.default_rng(5)
    rets = rng.normal(0, 0.01, 400)
    px = 100 * np.cumprod(1 + rets)
    daily = pd.Series(px, index=pd.date_range("2020-01-01", periods=400))
    weekdays = pd.Series(px, index=pd.bdate_range("2020-01-01", periods=400))
    sig = [1.0] + [NAN] * 399
    r_daily = run_backtest(daily, pd.Series(sig, index=daily.index))
    r_week = run_backtest(weekdays, pd.Series(sig, index=weekdays.index))
    # More observations per year -> larger annualized volatility for the same daily moves
    assert r_daily["buy_hold_vol_%"] / r_week["buy_hold_vol_%"] == pytest.approx(np.sqrt(365.25 / 261), rel=0.02)


def test_always_flat_has_zero_vol_and_no_sharpe():
    close = series([100, 50, 200, 10])
    r = run_backtest(close, series([0, 0, 0, 0]))
    assert r["strategy_vol_%"] == pytest.approx(0.0)
    assert np.isnan(r["strategy_sharpe"])


def test_flat_periods_lower_volatility():
    rng = np.random.default_rng(3)
    close = series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 400))))
    sig = series([1.0 if (i // 50) % 2 == 0 else 0.0 for i in range(400)])  # in the market half the time
    r = run_backtest(close, sig)
    assert r["strategy_vol_%"] < r["buy_hold_vol_%"]


def test_zero_cost_round_trips():
    """With a flat price, many round trips must not lose money (zero trading costs)."""
    close = series([100.0] * 20)
    sig = series([1, 0] * 10)
    r = run_backtest(close, sig)
    assert r["strategy_%"] == pytest.approx(0.0)
    assert r["trades"] > 10


def test_missing_prices_are_dropped():
    close = series([100, NAN, 100, 110, 121])
    sig = series([1, NAN, NAN, NAN, NAN])
    r = run_backtest(close, sig)
    # after dropping NaNs, bought on trading day 1 (100) -> 121
    assert r["strategy_%"] == pytest.approx(21.0)


# ---- parse_params ----


def test_parse_params_overrides_and_casts_types():
    defaults = {"window": 150, "band": 0.01, "days": 3}
    p = parse_params(["window=200", "band=0.02"], defaults)
    assert p == {"window": 200, "band": 0.02, "days": 3}
    assert isinstance(p["window"], int) and isinstance(p["band"], float)
    assert defaults["window"] == 150  # the defaults dict is not mutated


def test_parse_params_none_returns_defaults():
    assert parse_params(None, {"a": 1}) == {"a": 1}


def test_parse_params_unknown_key():
    with pytest.raises(SystemExit):
        parse_params(["nope=1"], {"a": 1})


# ---- end to end with a fake data directory ----


@pytest.fixture
def fake_data(tmp_path, monkeypatch):
    rng = np.random.default_rng(42)
    idx = pd.bdate_range("2010-01-01", periods=400)
    for cat, ticker, n in [("etfs", "AAA", 400), ("indices", "^BBB", 400), ("etfs", "SHORT", 50)]:
        d = tmp_path / cat
        d.mkdir(exist_ok=True)
        px = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.01, n)))
        df = pd.DataFrame({"close": px, "adj_close": px}, index=pd.Index(idx[:n], name="date"))
        df.to_csv(d / f"{ticker.replace('^', 'IDX_')}.csv")
    pd.DataFrame(
        {
            "category": ["etfs", "indices", "etfs", "fx"],
            "ticker": ["AAA", "^BBB", "SHORT", "BAD"],
            "description": ["Fund A", "Index B", "Short history", "Broken"],
            "status": ["ok", "ok", "ok", "error: x"],
        }
    ).to_csv(tmp_path / "manifest.csv", index=False)
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    return tmp_path


def test_pick_tickers_skips_failed_downloads(fake_data):
    assert backtest.pick_tickers(None, None) == [
        ("etfs", "AAA", "Fund A"),
        ("indices", "^BBB", "Index B"),
        ("etfs", "SHORT", "Short history"),
    ]
    assert backtest.pick_tickers(["indices"], None) == [("indices", "^BBB", "Index B")]
    assert backtest.pick_tickers(None, ["AAA"]) == [("etfs", "AAA", "Fund A")]


def test_main_runs_all_and_writes_csv(fake_data, tmp_path, capsys):
    out = tmp_path / "res.csv"
    assert backtest.main(["--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "Skipping SHORT" in text  # shorter than SMA150
    res = pd.read_csv(out)
    assert list(res["ticker"]) == ["AAA", "^BBB"]
    assert list(res["name"]) == ["Fund A", "Index B"]
    assert "Fund A" in text
    for col in [
        "strategy_%",
        "buy_hold_%",
        "strategy_cagr_%",
        "strategy_mdd_%",
        "strategy_vol_%",
        "buy_hold_vol_%",
        "strategy_sharpe",
        "buy_hold_sharpe",
        "trades",
        "beat_bh",
    ]:
        assert col in res.columns


def test_main_param_override(fake_data, tmp_path):
    out = tmp_path / "res.csv"
    assert backtest.main(["--tickers", "SHORT", "--param", "window=10", "--out", str(out)]) == 0
    assert list(pd.read_csv(out)["ticker"]) == ["SHORT"]


def test_main_list(capsys):
    assert backtest.main(["--list"]) == 0
    assert "sma_band" in capsys.readouterr().out


def test_main_unknown_strategy():
    with pytest.raises(ValueError):
        backtest.main(["--strategy", "nope"])


# ---- evaluation window (--start / --end) ----


def test_window_uses_warmed_up_signals_and_starts_in_position():
    close = series([100, 100, 110, 121, 121, 133.1])
    sig = series([1, NAN, NAN, NAN, NAN, NAN])  # long since day 1
    r = run_backtest(close, sig, start=close.index[3])
    # Already long at the window start: counted as one buy at day 3's close (121) -> 133.1
    assert r["start"] == close.index[3].date()
    assert r["strategy_%"] == pytest.approx(10.0)
    assert r["buy_hold_%"] == pytest.approx(10.0)
    assert r["trades"] == 1


def test_window_end_cuts_data():
    close = series([100, 100, 110, 121, 50])
    sig = series([1, NAN, NAN, NAN, NAN])
    r = run_backtest(close, sig, end=close.index[3])
    assert r["end"] == close.index[3].date()
    assert r["strategy_%"] == pytest.approx(21.0)  # bought at 100 on day 1, the crash on day 4 is outside


def test_window_without_data_returns_none():
    close = series([100, 110, 120])
    assert run_backtest(close, series([1, NAN, NAN]), start="2030-01-01") is None


def test_covers_window():
    r = {"start": pd.Timestamp("2003-01-02").date(), "end": pd.Timestamp("2026-11-27").date()}
    assert backtest.covers_window(r, "2003-01-01", None)
    assert backtest.covers_window(r, "2003-01-01", "2026-11-30")
    late = {**r, "start": pd.Timestamp("2004-08-18").date()}
    assert not backtest.covers_window(late, "2003-01-01", None)
    assert backtest.covers_window(late, None, None)


def test_main_skips_tickers_that_do_not_cover_the_window(fake_data, tmp_path, capsys):
    out = tmp_path / "res.csv"
    # fake data starts 2010-01-01; SMA150 warm-up ends around 2010-08
    assert backtest.main(["--start", "2010-03-01", "--out", str(out)]) == 1
    assert "not the whole period" in capsys.readouterr().out
    assert backtest.main(["--start", "2010-09-01", "--out", str(out)]) == 0
    res = pd.read_csv(out)
    assert set(res["start"]) == {"2010-09-01"}
