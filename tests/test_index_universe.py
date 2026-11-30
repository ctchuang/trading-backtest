import gzip
import json

import numpy as np
import pandas as pd
import pytest

import download
import edgar
import index_backtest
import index_universe

# ---- edgar.py ----


class FakeResponse:
    def __init__(self, body: bytes, gzipped: bool = False):
        self.body = gzip.compress(body) if gzipped else body
        self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_edgar_requires_user_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(SystemExit, match="SEC_USER_AGENT"):
        edgar.get("https://example.com/x", opener=lambda req, timeout: FakeResponse(b""))


def test_edgar_sends_user_agent_and_caches(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    monkeypatch.setattr(edgar, "MIN_INTERVAL", 0.0)
    monkeypatch.setenv("SEC_USER_AGENT", "test-agent contact@example.com")
    calls = []

    def opener(req, timeout):
        calls.append(req.get_header("User-agent"))
        return FakeResponse(b"hello", gzipped=True)

    assert edgar.get("https://example.com/x", opener=opener) == b"hello"
    assert edgar.get("https://example.com/x", opener=opener) == b"hello"
    assert calls == ["test-agent contact@example.com"]  # second call served from the cache


# ---- index_universe.py: parsing ----

REPORT = """
<table>
<tr><td>Common Stocks</td><td>Shares</td><td>Value</td></tr>
<tr><td>Apple, Inc.</td><td>100</td><td>$ 5,000</td></tr>
<tr><td>Alphabet, Inc., Class A</td><td>10</td><td>2,000</td></tr>
<tr><td>Alphabet, Inc., Class C (b)</td><td>10</td><td>1,900</td></tr>
<tr><td>-</td><td>9,999</td><td>9,999</td></tr>
<tr><td>Total Common Stocks</td><td>1</td><td>8,900</td></tr>
</table>
<table><tr><td>40</td><td>Celgene Corp.*</td><td>3,000</td></tr></table>
"""


def test_parse_holdings_handles_both_layouts_and_skips_noise():
    rows = index_universe.parse_holdings(REPORT)
    assert [(r["name"], r["value"]) for r in rows] == [
        ("Apple, Inc.", 5000),
        ("Alphabet, Inc., Class A", 2000),
        ("Alphabet, Inc., Class C", 1900),
        ("Celgene Corp.", 3000),  # shares, name, value layout (2016-2018 reports)
    ]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Apple Computer, Inc.", ("Apple", "AAPL")),
        ("Apple, Inc.", ("Apple", "AAPL")),
        ("Google, Inc., Class A", ("Alphabet", "GOOGL")),
        ("Facebook, Inc., Class A", ("Meta", "META")),
        ("priceline.com, Inc.", ("Booking", "BKNG")),
        ("Celgene Corp.", ("Celgene", None)),
        ("Dell, Inc.", ("Dell (old)", None)),  # today's DELL is a different listing
        ("Unknown Widgets, Inc.", (None, None)),
    ],
)
def test_company_of(name, expected):
    assert index_universe.company_of(name) == expected


def holdings_frame():
    rows = [
        ("2020-09-30", "Apple, Inc.", 500),
        ("2020-09-30", "Alphabet, Inc., Class A", 200),
        ("2020-09-30", "Alphabet, Inc., Class C", 190),
        ("2020-09-30", "Celgene Corp.", 300),
        ("2020-09-30", "Microsoft Corp.", 100),
        ("2020-09-30", "Intel Corp.", 50),
        ("2021-09-30", "Microsoft Corp.", 600),
        ("2021-09-30", "Apple, Inc.", 400),
        ("2021-09-30", "Intel Corp.", 10),
    ]
    return pd.DataFrame(rows, columns=["report_date", "name", "value"]).assign(shares=1)


def test_ranked_combines_share_classes():
    r = index_universe.ranked(holdings_frame())
    first = r[r["report_date"] == "2020-09-30"]
    assert list(first["company"]) == ["Apple", "Alphabet", "Celgene", "Microsoft", "Intel"]
    assert first.loc[first["company"] == "Alphabet", "value"].item() == 390


def test_yearly_top_fills_gaps_and_keeps_them_visible():
    top = index_universe.yearly_top(index_universe.ranked(holdings_frame()), 3, {"AAPL", "GOOGL", "MSFT", "INTC"})
    y2020 = top[top["report_date"] == "2020-09-30"]
    assert list(y2020.loc[y2020["included"], "ticker"]) == ["AAPL", "GOOGL", "MSFT"]
    assert list(y2020.loc[~y2020["included"], "company"]) == ["Celgene"]


def test_yearly_top_rejects_unmapped_companies_that_would_be_picked():
    h = holdings_frame()
    h.loc[0, "name"] = "Unknown Widgets, Inc."
    with pytest.raises(ValueError, match="Unknown Widgets"):
        index_universe.yearly_top(index_universe.ranked(h), 3, {"AAPL", "GOOGL", "MSFT", "INTC"})


def test_membership_switches_on_the_list_date():
    top = pd.DataFrame(
        {
            "report_date": ["2020-09-30", "2020-09-30", "2021-09-30", "2021-09-30"],
            "ticker": ["AAPL", "INTC", "AAPL", "MSFT"],
            "included": [True, True, True, True],
        }
    )
    idx = pd.bdate_range("2020-09-29", "2021-10-01")
    m = index_universe.membership(top, idx)
    assert not m.loc["2020-09-29"].any()  # before the first list
    assert m.loc["2020-09-30", ["AAPL", "INTC"]].all() and not m.loc["2020-09-30", "MSFT"]
    assert m.loc["2021-09-30", ["AAPL", "MSFT"]].all() and not m.loc["2021-09-30", "INTC"]


def test_reports_lists_annual_reports(tmp_path, monkeypatch):
    sub = {
        "filings": {
            "recent": {
                "form": ["N-30B-2", "497", "N-30B-2", "N-30B-2"],
                "filingDate": ["2021-12-29", "2021-08-01", "2006-04-25", "2020-12-23"],
                "reportDate": ["2021-09-30", "2021-06-30", "2005-09-30", "2020-09-30"],
                "accessionNumber": ["0001-21-000001", "x", "y", "0001-20-000002"],
                "primaryDocument": ["a.htm", "b.htm", "c.txt", "d.htm"],
            }
        }
    }
    monkeypatch.setattr(edgar, "get", lambda url: json.dumps(sub).encode())
    r = index_universe.reports("ndx")
    assert [x["report_date"] for x in r] == ["2020-09-30", "2021-09-30"]
    assert r[0]["url"].endswith("/1067839/000120000002/d.htm")


# ---- index_backtest.py end to end on fake data ----


@pytest.fixture
def fake_index_data(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DATA_DIR", tmp_path)
    prices = tmp_path / "ndx" / "prices"
    prices.mkdir(parents=True)
    rng = np.random.default_rng(5)
    idx = pd.Index(pd.bdate_range("2018-01-01", periods=900), name="date")
    for t in ["AAA", "BBB", "CCC", "DDD", "QQQ"]:
        px = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, len(idx))))
        pd.DataFrame({"close": px, "adj_close": px}, index=idx).to_csv(prices / f"{t}.csv")
    top = pd.DataFrame(
        {
            "report_date": ["2018-09-30"] * 4 + ["2019-09-30"] * 3,
            "company": ["A", "B", "C", "Gone", "A", "C", "D"],
            "ticker": ["AAA", "BBB", "CCC", None, "AAA", "CCC", "DDD"],
            "rank": [1, 2, 4, 3, 1, 2, 3],
            "value": [4, 3, 1, 2, 3, 2, 1],
            "included": [True, True, True, False, True, True, True],
        }
    )
    top.to_csv(tmp_path / "ndx" / "top20.csv", index=False)
    return tmp_path


def test_index_backtest_end_to_end(fake_index_data, capsys):
    readme = fake_index_data / "README.md"
    start, end = index_backtest.marks("ndx")
    readme.write_text(f"Intro\n{start}\nPLACEHOLDER\n{end}\nTail\n")
    assert index_backtest.main(["--index", "ndx", "--start", "2019-01-02", "--readme", str(readme)]) == 0
    out = capsys.readouterr().out
    assert "C: blended momentum 3/6/12 months, top 2, weekly" in out and "QQQ buy-and-hold (Nasdaq-100)" in out
    text = readme.read_text()
    assert "PLACEHOLDER" not in text and text.startswith("Intro") and text.endswith("Tail\n")
    assert "| 2018-09-30 | Gone (3) | CCC (4) |" in text
    assert "Momentum robustness" in text


TEXT_REPORT = """
<Table>
<Caption>
         COMMON STOCKS              SHARES          VALUE
<S>                               <C>          <C>
Exxon Mobil Corp. ..............  28,433,797   $ 1,907,907,779
Electronic Data Systems
  Corp. ........................   2,467,684        60,507,612
Fiserv, Inc. *..................     835,897        39,362,390
</Table>

<Table>
<Caption>
                                  FOR THE YEAR ENDED
<S>                               <C>
NET INVESTMENT INCOME.............    995,302,694
</Table>
"""


def test_parse_text_holdings():
    rows = index_universe.parse_holdings(TEXT_REPORT)
    assert [(r["name"], r["shares"], r["value"]) for r in rows] == [
        ("Exxon Mobil Corp", 28433797, 1907907779),
        ("Electronic Data Systems Corp", 2467684, 60507612),  # name wrapped onto a second line
        ("Fiserv, Inc.", 835897, 39362390),
    ]


def test_spy_reports_are_dated_by_filing_date(monkeypatch):
    sub = {
        "filings": {
            "recent": {
                "form": ["N-30D", "N-30D", "N-30D", "N-30D"],
                "filingDate": ["2015-11-30", "2015-06-03", "2014-12-01", "2013-11-29"],
                "reportDate": ["2015-09-30", "2015-03-31", "2013-09-30", "2013-09-30"],  # 2014 filing mislabeled on EDGAR
                "accessionNumber": ["a-1", "b-2", "c-3", "d-4"],
                "primaryDocument": ["x.htm", "y.htm", "z.htm", "w.htm"],
            }
        }
    }
    monkeypatch.setattr(edgar, "get", lambda url: json.dumps(sub).encode())
    r = index_universe.reports("spx")
    assert [x["report_date"] for x in r] == ["2013-09-30", "2014-09-30", "2015-09-30"]
    assert r[1]["url"].endswith("/884394/c3/z.htm")


def test_unknown_index():
    with pytest.raises(ValueError):
        index_universe.index_dir("dax")


def test_gaps_table_without_gaps():
    top = pd.DataFrame({"report_date": ["2020-09-30"], "company": ["A"], "ticker": ["AAA"], "rank": [1], "included": [True]})
    assert index_backtest.gaps_table(top).startswith("None")
