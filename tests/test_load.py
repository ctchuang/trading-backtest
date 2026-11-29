import pandas as pd
import pytest

import download
from load import load_category, load_close


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    (tmp_path / "etfs").mkdir()
    df = pd.DataFrame(
        {"close": [10.0, 11.0], "adj_close": [9.0, 10.5]},
        index=pd.Index(pd.to_datetime(["2020-01-01", "2020-01-02"]), name="date"),
    )
    df.to_csv(tmp_path / "etfs" / "SPY.csv")
    df.to_csv(tmp_path / "etfs" / "IDX_SP500TR.csv")
    df[["adj_close"]].rename(columns={"adj_close": "SPY"}).to_csv(tmp_path / "closes_etfs.csv")
    return tmp_path


def test_load_close_adjusted_by_default(data_dir):
    s = load_close("SPY")
    assert list(s) == [9.0, 10.5]
    assert s.name == "SPY"
    assert isinstance(s.index, pd.DatetimeIndex)


def test_load_close_raw_close(data_dir):
    assert list(load_close("SPY", adjusted=False)) == [10.0, 11.0]


def test_load_close_maps_symbol_to_file_name(data_dir):
    assert list(load_close("^SP500TR")) == [9.0, 10.5]


def test_load_close_missing(data_dir):
    with pytest.raises(FileNotFoundError, match="download.py"):
        load_close("NOPE")


def test_load_close_ambiguous_category(data_dir):
    (data_dir / "custom").mkdir()
    (data_dir / "etfs" / "SPY.csv").rename(data_dir / "custom" / "SPY.csv")
    pd.read_csv(data_dir / "custom" / "SPY.csv").to_csv(data_dir / "etfs" / "SPY.csv", index=False)
    with pytest.raises(ValueError, match="several categories"):
        load_close("SPY")


def test_load_category(data_dir):
    df = load_category("etfs")
    assert list(df.columns) == ["SPY"]
    assert list(df["SPY"]) == [9.0, 10.5]
