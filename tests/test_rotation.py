import numpy as np
import pandas as pd
import pytest

import download
import rotation
from backtest import run_backtest
from rotation import decide, run_rotation
from strategies import sma_band

NAN = np.nan
DATES = pd.bdate_range("2020-01-01", periods=8)


def frame(**cols):
    return pd.DataFrame({k: [float(x) for x in v] for k, v in cols.items()}, index=DATES)


def growth(rate):
    return [100 * (1 + rate) ** i for i in range(len(DATES))]


CLOSES = frame(A=growth(0.01), B=growth(0.02), C=growth(0.03))
FLAT_SCORE = frame(A=[0] * 8, B=[0] * 8, C=[0] * 8)


def equity_end(res):
    return res["equity"].iloc[-1]


# ---- decide(): the switching rule ----


def test_decide_switches_on_any_buy():
    scores = pd.Series({"A": 0.0, "B": 0.1})
    assert decide("A", ["B"], False, scores) == "B"  # switch even though A is still held
    assert decide("A", [], True, scores) is None  # sell, nothing to buy -> cash
    assert decide("A", ["B"], True, scores) == "B"  # sell and buy on the same day -> switch
    assert decide(None, ["B"], False, scores) == "B"
    assert decide("A", [], False, scores) == "A"
    assert decide(None, [], False, scores) is None


def test_decide_picks_highest_score():
    scores = pd.Series({"A": 0.02, "B": 0.10, "C": 0.05})
    assert decide(None, ["A", "B", "C"], False, scores) == "B"


# ---- run_rotation(): fills, returns, cash ----


def test_switches_with_next_day_fill():
    signals = frame(A=[1] + [NAN] * 7, B=[0, 0, 1] + [NAN] * 5, C=[0] * 8)
    res = run_rotation(CLOSES, signals, FLAT_SCORE, DATES[0], "A")
    # B's buy signal after day 2's close is filled at day 3's close: A earns days 1-3, B days 4-7
    assert equity_end(res) == pytest.approx(1.01**3 * 1.02**4)
    assert list(res["holding"]) == ["A", "A", "A", "B", "B", "B", "B", "B"]
    assert list(res["log"]["to"]) == ["A", "B"]


def test_sell_without_buy_goes_to_cash():
    signals = frame(A=[1, NAN, NAN, NAN, NAN, 0, NAN, NAN], B=[0] * 8, C=[0] * 8)
    res = run_rotation(CLOSES, signals, FLAT_SCORE, DATES[0], "A")
    # A's sell after day 5 -> cash from day 6's close: A earns days 1-6, cash days 7
    assert equity_end(res) == pytest.approx(1.01**6)
    assert list(res["holding"])[-3:] == ["A", None, None]
    assert list(res["log"]["to"]) == ["A", "cash"]


def test_same_day_buys_pick_the_highest_score():
    signals = frame(A=[0] * 8, B=[0, 1] + [NAN] * 6, C=[0, 1] + [NAN] * 6)
    scores = frame(A=[0] * 8, B=[0.10] * 8, C=[0.05] * 8)
    res = run_rotation(CLOSES, signals, scores, DATES[0], None)
    assert res["holding"].iloc[2] == "B"


def test_start_in_cash():
    signals = frame(A=[0] * 8, B=[0] * 8, C=[0] * 8)
    res = run_rotation(CLOSES, signals, FLAT_SCORE, DATES[0], None)
    assert equity_end(res) == pytest.approx(1.0)
    assert res["log"].empty


def test_initial_without_price_raises():
    closes = CLOSES.copy()
    closes.loc[DATES[0], "A"] = NAN
    with pytest.raises(ValueError, match="no price"):
        run_rotation(closes, frame(A=[0] * 8, B=[0] * 8, C=[0] * 8), FLAT_SCORE, DATES[0], "A")


def test_single_ticker_matches_backtest():
    """With one ticker and a start in cash, the rotation reduces to the single-ticker backtest."""
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2015-01-01", periods=900)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, 900))), index=idx)
    sig = sma_band.signals(close)
    res = run_rotation(close.to_frame("X"), sig.to_frame("X"), sma_band.score(close).to_frame("X"), sig.first_valid_index(), None)
    assert (equity_end(res) - 1) * 100 == pytest.approx(run_backtest(close, sig)["strategy_%"])


def test_parse_sweep():
    defaults = {"window": 150, "band": 0.01}
    assert rotation.parse_sweep("window=50,150,200", defaults) == ("window", [50, 150, 200])
    assert rotation.parse_sweep("band=0,0.02", defaults) == ("band", [0.0, 0.02])
    assert rotation.parse_sweep(None, defaults) == (None, [None])
    with pytest.raises(SystemExit):
        rotation.parse_sweep("nope=1", defaults)


# ---- main() end to end ----


@pytest.fixture
def fake_data(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    rng = np.random.default_rng(1)
    idx = pd.Index(pd.bdate_range("2010-01-01", periods=600), name="date")
    rows = []
    for cat, t in [("us_stocks", "AAA"), ("us_stocks", "BBB"), ("us_stocks", "CCC"), ("etfs", "SPY")]:
        (tmp_path / cat).mkdir(exist_ok=True)
        px = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, len(idx))))
        pd.DataFrame({"close": px, "adj_close": px}, index=idx).to_csv(tmp_path / cat / f"{t}.csv")
        rows.append({"category": cat, "ticker": t, "description": t, "status": "ok"})
    pd.DataFrame(rows).to_csv(tmp_path / "manifest.csv", index=False)
    return tmp_path


def test_main_sweep_and_log(fake_data, capsys):
    log = fake_data / "log.csv"
    args = ["--initial", "AAA", "--start", "2011-01-03", "--sweep", "window=50,100", "--log", str(log)]
    assert rotation.main(args) == 0
    out = capsys.readouterr().out
    for label in [
        "Rotation, window=50",
        "Rotation, window=100",
        "AAA buy-and-hold",
        "Equal-weight buy-and-hold (3 stocks)",
        "SPY buy-and-hold",
    ]:
        assert label in out
    assert set(pd.read_csv(log)["run"]) == {"Rotation, window=50", "Rotation, window=100"}


def test_main_writes_readme_block(fake_data):
    readme = fake_data / "README.md"
    readme.write_text(f"Intro\n{rotation.START_MARK}\nPLACEHOLDER\n{rotation.END_MARK}\nTail\n")
    assert rotation.main(["--initial", "AAA", "--start", "2011-01-03", "--sweep", "window=50,100", "--readme", str(readme)]) == 0
    text = readme.read_text()
    assert "PLACEHOLDER" not in text and text.startswith("Intro") and text.endswith("Tail\n")
    assert "| **Rotation, window=50** |" in text
    assert "| Holding | window=50 | window=100 |" in text
