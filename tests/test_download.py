import sys
import types

import pandas as pd
import pytest

import download
from download import fetch_csindex, safe_name


def csi_payload(rows):
    return {"code": "200", "msg": "Success", "data": [{"tradeDate": d, "close": c} for d, c in rows]}


def test_fetch_csindex_parses_rows_and_drops_placeholder():
    calls = []

    def fake_get_json(url):
        calls.append(url)
        # The real API returns a 1990-01-01 placeholder row before the actual start
        return csi_payload([("19900101", 1000.0), ("20031231", 1000.0), ("20040102", 1011.35), ("20040105", 1020.0)])

    df = fetch_csindex("H00016", None, None, get_json=fake_get_json)
    assert list(df.index) == list(pd.to_datetime(["2003-12-31", "2004-01-02", "2004-01-05"]))
    assert df.index.name == "date"
    assert list(df["close"]) == [1000.0, 1011.35, 1020.0]
    assert (df["adj_close"] == df["close"]).all()
    assert "indexCode=H00016" in calls[0] and "startDate=19900101" in calls[0]


def test_fetch_csindex_passes_dates():
    calls = []
    fetch_csindex("H00016", "2020-01-01", "2020-06-30", get_json=lambda url: calls.append(url) or csi_payload([]))
    assert "startDate=20200101" in calls[0] and "endDate=20200630" in calls[0]


def test_fetch_csindex_empty():
    df = fetch_csindex("H00016", None, None, get_json=lambda url: {"data": []})
    assert df.empty


def test_fetch_dispatches_by_prefix(monkeypatch):
    seen = []
    monkeypatch.setattr(download, "fetch_csindex", lambda code, s, e: seen.append(("csindex", code)) or pd.DataFrame())
    monkeypatch.setattr(download, "fetch_yahoo", lambda t, s, e: seen.append(("yahoo", t)) or pd.DataFrame())
    download.fetch("csindex:H00016", None, None)
    download.fetch("^SP500TR", None, None)
    assert seen == [("csindex", "H00016"), ("yahoo", "^SP500TR")]


@pytest.mark.parametrize(
    "ticker, expected",
    [("^SP500TR", "IDX_SP500TR"), ("GC=F", "GC_F"), ("csindex:H00016", "csindex_H00016"), ("BRK-B", "BRK-B")],
)
def test_safe_name(ticker, expected):
    assert safe_name(ticker) == expected


def test_download_retries_empty_results(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    monkeypatch.setattr(download.time, "sleep", lambda s: None)
    good = pd.DataFrame({"close": [1.0, 2.0], "adj_close": [1.0, 2.0]}, index=pd.to_datetime(["2020-01-01", "2020-01-02"]))
    results = iter([pd.DataFrame(columns=["close", "adj_close"]), good])
    manifest = download.download({"etfs": {"AAA": "Fund A"}}, None, None, fetcher=lambda t, s, e: next(results), pause=0)
    assert manifest.loc[0, "status"] == "ok"
    assert manifest.loc[0, "rows"] == 2
    assert (tmp_path / "etfs" / "AAA.csv").exists()


def prices(values):
    idx = pd.bdate_range("2020-01-01", periods=len(values))
    return pd.DataFrame({"close": values, "adj_close": values}, index=idx)


def test_clean_drops_one_day_bad_prints():
    df = download.clean(prices([30.0, 29.25, 1.8, 30.11, 30.0, 30.2, 45.0, 30.1, 30.0]))
    assert list(df["close"]) == [30.0, 29.25, 30.11, 30.0, 30.2, 30.1, 30.0]


def test_clean_keeps_real_crashes():
    # A real crash does not bounce straight back to the previous level
    crash = [100.0, 105.0, 75.0, 72.0, 77.0]
    assert list(download.clean(prices(crash))["close"]) == crash
    # A sharp drop and partial rebound (like EWT in Nov 2026) is kept as well
    volatile = [88.7, 84.0, 74.8, 88.2, 84.6]
    assert list(download.clean(prices(volatile))["close"]) == volatile


# ---- date windows ----


def test_clean_trims_to_inclusive_window():
    df = download.clean(prices([1.0, 2.0, 3.0, 4.0, 5.0]), "2020-01-02", "2020-01-06")
    assert list(df["close"]) == [2.0, 3.0, 4.0]  # 2020-01-02 .. 2020-01-06 (a Monday), both ends included


def test_fetch_yahoo_end_is_inclusive(monkeypatch):
    seen = {}

    class FakeTicker:
        def __init__(self, ticker):
            pass

        def history(self, **kwargs):
            seen.update(kwargs)
            return pd.DataFrame()

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    download.fetch_yahoo("SPY", "2020-01-01", "2020-12-31")
    assert seen["start"] == "2020-01-01" and seen["end"] == "2021-01-01"  # Yahoo's end is exclusive
    seen.clear()
    download.fetch_yahoo("SPY", None, "2020-12-31")
    assert seen["period"] == "max"  # the tail is trimmed by clean()


# ---- main(): partial runs, end-only runs, pruning ----


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    """data/ in a temp dir, a two-category config and a fake data source."""
    monkeypatch.setattr(download, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(download.time, "sleep", lambda s: None)
    cfg = tmp_path / "tickers.yaml"
    cfg.write_text("etfs:\n  AAA: Fund A\n  BBB: Fund B\nfx:\n  CCC=X: Pair C\n")
    idx = pd.bdate_range("2020-01-01", periods=10)
    monkeypatch.setattr(
        download, "fetch", lambda t, s, e: pd.DataFrame({"close": range(1, 11), "adj_close": range(1, 11)}, index=idx, dtype=float)
    )
    return tmp_path, cfg


def test_partial_run_keeps_other_tickers(fake_env):
    tmp_path, cfg = fake_env
    assert download.main(["--config", str(cfg)]) == 0
    assert download.main(["--config", str(cfg), "--tickers", "AAA"]) == 0
    data = tmp_path / "data"
    assert list(pd.read_csv(data / "closes_etfs.csv", index_col=0).columns) == ["AAA", "BBB"]
    assert set(pd.read_csv(data / "manifest.csv")["ticker"]) == {"AAA", "BBB", "CCC=X"}


def test_end_without_start_trims_the_tail(fake_env):
    tmp_path, cfg = fake_env
    assert download.main(["--config", str(cfg), "--end", "2020-01-07"]) == 0
    df = pd.read_csv(tmp_path / "data" / "etfs" / "AAA.csv", index_col="date", parse_dates=True)
    assert df.index[-1] == pd.Timestamp("2020-01-07")


def test_full_run_removes_tickers_dropped_from_config(fake_env):
    tmp_path, cfg = fake_env
    assert download.main(["--config", str(cfg)]) == 0
    cfg.write_text("etfs:\n  AAA: Fund A\n")
    assert download.main(["--config", str(cfg)]) == 0
    data = tmp_path / "data"
    assert (data / "etfs" / "AAA.csv").exists()
    assert not (data / "etfs" / "BBB.csv").exists()
    assert not (data / "fx" / "CCC_X.csv").exists()
    assert not (data / "closes_fx.csv").exists()
    assert list(pd.read_csv(data / "closes_etfs.csv", index_col=0).columns) == ["AAA"]


def test_spike_filter_keeps_first_and_last_rows():
    # Edge rows have only one neighbour, so a bad first/last print is NOT removed (documented limitation)
    df = download.clean(prices([1.8, 30.0, 30.1, 30.2, 1.8]))
    assert list(df["close"]) == [1.8, 30.0, 30.1, 30.2, 1.8]


def test_full_run_keeps_reserved_folders(fake_env):
    tmp_path, cfg = fake_env
    ndx = tmp_path / "data" / "ndx"
    ndx.mkdir(parents=True)
    (ndx / "AAPL.csv").write_text("date,close,adj_close\n")
    assert download.main(["--config", str(cfg)]) == 0
    assert (ndx / "AAPL.csv").exists()


def test_fetch_yahoo_keeps_yfinance_noise_quiet(monkeypatch, capsys):
    class NoisyTicker:
        def __init__(self, ticker):
            pass

        def history(self, **kwargs):
            print("$MSFT: possibly delisted; no price data found")
            print("Cookie/crumb fetch failed", file=sys.stderr)
            return pd.DataFrame()

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=NoisyTicker))
    assert download.fetch_yahoo("MSFT", None, None).empty
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_download_reports_retries_and_failures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    monkeypatch.setattr(download.time, "sleep", lambda s: None)

    def always_fails(t, s, e):
        raise ConnectionError("Yahoo is down\nsecond line")

    manifest = download.download({"etfs": {"AAA": "Fund A"}}, None, None, fetcher=always_fails, pause=0)
    out = capsys.readouterr().out
    assert "retry 1/2 (error: Yahoo is down)" in out and "retry 2/2" in out
    assert "FAILED: error: Yahoo is down" in out and "second line" not in out
    assert manifest.loc[0, "status"] == "error: Yahoo is down"
