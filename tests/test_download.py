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
    manifest = download.download({"etfs": {"AAA": "Fund A"}}, None, None, fetch=lambda t, s, e: next(results), pause=0)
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
