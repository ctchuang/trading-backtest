"""Build a point-in-time universe: an index's 20 largest companies, every year.

Source: the annual reports of the index's oldest ETF on SEC EDGAR, which list every holding
with its market value on September 30:
    ndx  Nasdaq-100  Invesco QQQ Trust (Form N-30B-2)
    spx  S&P 500     SPDR S&P 500 ETF Trust, SPY (Form N-30D; plain-text reports until 2009)
The ETF holds the index at index weights, so ranking its holdings gives the index's largest
members on that date.

Usage (needs SEC_USER_AGENT, see edgar.py):
    uv run index_universe.py --index ndx   # parse reports, rank companies, download prices
    uv run index_universe.py --index spx
    uv run index_universe.py --index ndx --top 20

Output in data/<index>/:
    holdings.csv     every ETF holding on every report date (name, shares, value)
    top20.csv        per report date: the top companies with their Yahoo ticker; companies
                     without usable prices are listed with included=False and the next ranks
                     fill in
    prices/<t>.csv   daily closes from Yahoo Finance (date, close, adj_close), up to the latest
                     completed US trading session (never an unfinished intraday price)
    manifest.csv     download status of every price file

Rankings use ETF holding values, i.e. index weights. The S&P 500 is float-adjusted market-cap
weighted; the Nasdaq-100 is modified market-cap weighted, which can reorder the very largest
names but rarely changes which companies are in the top 20.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

import pandas as pd

import download
import edgar
import market_calendar

INDEXES = {
    "ndx": {
        "name": "Nasdaq-100",
        "cik": "1067839",
        "form": "N-30B-2",
        "date_from": "report",
        "benchmark": "QQQ",
        "etf": "Invesco QQQ Trust",
    },
    "spx": {
        "name": "S&P 500",
        "cik": "884394",
        "form": "N-30D",
        "date_from": "filing",
        "benchmark": "SPY",
        "etf": "SPDR S&P 500 ETF Trust",
    },
}
FIRST_REPORT = "2006-09-30"
NUM = re.compile(r"^\(?[\d,]+\)?$")
SKIP_WORDS = ("total", "net assets", "investments", "cash", "liabilities", "receivable", "payable")

# (regex on the holding name, company, Yahoo ticker or None when Yahoo has no usable history)
MAP: list[tuple[str, str, str | None]] = [
    (r"^Activision", "Activision Blizzard", None),  # acquired by Microsoft 2023
    (r"^Adobe", "Adobe", "ADBE"),
    (r"^Advanced Micro", "AMD", "AMD"),
    (r"^(Alphabet|Google)", "Alphabet", "GOOGL"),
    (r"^Amazon", "Amazon", "AMZN"),
    (r"^Amgen", "Amgen", "AMGN"),
    (r"^AppLovin", "AppLovin", "APP"),
    (r"^Apple(,| Computer| Inc)", "Apple", "AAPL"),
    (r"^Applied Materials", "Applied Materials", "AMAT"),
    (r"^Automatic Data", "ADP", "ADP"),
    (r"^Baidu", "Baidu", "BIDU"),
    (r"^Bed Bath", "Bed Bath & Beyond", None),  # bankrupt 2023
    (r"^Biogen", "Biogen", "BIIB"),
    (r"^(Booking|Priceline|priceline)", "Booking", "BKNG"),
    (r"^(Broadcom|Avago)", "Broadcom", "AVGO"),
    (r"^Celgene", "Celgene", None),  # acquired by BMS 2019
    (r"^Charter", "Charter", "CHTR"),
    (r"^Cisco", "Cisco", "CSCO"),
    (r"^Cognizant", "Cognizant", "CTSH"),
    (r"^Comcast", "Comcast", "CMCSA"),
    (r"^Costco", "Costco", "COST"),
    (r"^DIRECTV", "DIRECTV", None),  # acquired by AT&T 2015
    (r"^Dell", "Dell (old)", None),  # taken private 2013; today's DELL is a different listing
    (r"^Electronic Arts", "Electronic Arts", None),  # taken private 2026
    (r"^Express Scripts", "Express Scripts", None),  # acquired by Cigna 2018
    (r"^(Facebook|Meta Platforms)", "Meta", "META"),
    (r"^Fiserv", "Fiserv", "FISV"),
    (r"^Garmin", "Garmin", "GRMN"),
    (r"^Genzyme", "Genzyme", None),  # acquired by Sanofi 2011
    (r"^Gilead", "Gilead", "GILD"),
    (r"^Honeywell", "Honeywell", "HON"),
    (r"^Intel ", "Intel", "INTC"),
    (r"^Intuit(,| Inc)", "Intuit", "INTU"),
    (r"^Intuitive Surgical", "Intuitive Surgical", "ISRG"),
    (r"^(Kraft Foods|Mondelez)", "Mondelez (Kraft Foods)", "MDLZ"),
    (r"^Kraft Heinz", "Kraft Heinz", "KHC"),
    (r"^Lam Research", "Lam Research", "LRCX"),
    (r"^Linde", "Linde", "LIN"),
    (r"^Micron", "Micron", "MU"),
    (r"^Microsoft", "Microsoft", "MSFT"),
    (r"^Moderna", "Moderna", "MRNA"),
    (r"^NVIDIA", "NVIDIA", "NVDA"),
    (r"^(NetApp|Network Appliance)", "NetApp", "NTAP"),
    (r"^Net[Ff]lix", "Netflix", "NFLX"),
    (r"^(News Corp|Twenty-First Century Fox)", "21st Century Fox (old News Corp)", None),  # acquired by Disney 2019
    (r"^Novellus", "Novellus", None),  # acquired by Lam 2012
    (r"^Oracle", "Oracle", "ORCL"),
    (r"^PACCAR", "PACCAR", "PCAR"),
    (r"^Palantir", "Palantir", "PLTR"),
    (r"^Pay[Pp]al", "PayPal", "PYPL"),
    (r"^PepsiCo", "PepsiCo", "PEP"),
    (r"^QUALCOMM", "Qualcomm", "QCOM"),
    (r"^Regeneron", "Regeneron", "REGN"),
    (r"^Research In Motion", "BlackBerry (Research In Motion)", "BB"),
    (r"^Sears", "Sears Holdings", None),  # bankrupt 2018
    (r"^Shopify", "Shopify", "SHOP"),
    (r"^Starbucks", "Starbucks", "SBUX"),
    (r"^Symantec", "Gen Digital (Symantec)", "GEN"),
    (r"^T-Mobile", "T-Mobile US", "TMUS"),
    (r"^Tesla", "Tesla", "TSLA"),
    (r"^Teva", "Teva", "TEVA"),
    (r"^Texas Instruments", "Texas Instruments", "TXN"),
    (r"^Viacom", "Viacom", None),  # merged into ViacomCBS/Paramount
    (r"^Vodafone", "Vodafone", "VOD"),
    (r"^Walgreens", "Walgreens", None),  # taken private 2025
    (r"^Wynn", "Wynn Resorts", "WYNN"),
    (r"^Yahoo", "Yahoo", None),  # sold to Verizon 2017, remainder liquidated
    (r"^Zoom", "Zoom", "ZM"),
    # S&P 500 names
    (r"^AT&T", "AT&T", "T"),
    (r"^AbbVie", "AbbVie", "ABBV"),
    (r"^Abbott", "Abbott Laboratories", "ABT"),
    (r"^Accenture", "Accenture", "ACN"),
    (r"^Altria", "Altria", "MO"),
    (r"^American International Group", "AIG", "AIG"),
    (r"^Bank of America", "Bank of America", "BAC"),
    (r"^Berkshire Hathaway", "Berkshire Hathaway", "BRK-B"),
    (r"^(The )?Boeing", "Boeing", "BA"),
    (r"^Caterpillar", "Caterpillar", "CAT"),
    (r"^Chevron", "Chevron", "CVX"),
    (r"^Citigroup", "Citigroup", "C"),
    (r"^(The )?Coca-Cola", "Coca-Cola", "KO"),
    (r"^ConocoPhillips", "ConocoPhillips", "COP"),
    (r"^DowDuPont", "DowDuPont", None),  # 2017-2019; split into Dow, DuPont and Corteva
    (r"^(Eli )?Lilly", "Eli Lilly", "LLY"),
    (r"^Exxon", "Exxon Mobil", "XOM"),
    (r"^General Electric", "General Electric", "GE"),
    (r"^(The )?Goldman Sachs", "Goldman Sachs", "GS"),
    (r"^Hewlett[- ]Packard", "HP (Hewlett-Packard)", "HPQ"),
    (r"^(The )?Home Depot", "Home Depot", "HD"),
    (r"^International Business Machines", "IBM", "IBM"),
    (r"^J\.?P\.? ?Morgan", "JPMorgan Chase", "JPM"),
    (r"^Johnson & Johnson", "Johnson & Johnson", "JNJ"),
    (r"^Master[Cc]ard", "Mastercard", "MA"),
    (r"^McDonald", "McDonald's", "MCD"),
    (r"^Merck", "Merck", "MRK"),
    (r"^Pfizer", "Pfizer", "PFE"),
    (r"^Philip Morris", "Philip Morris International", "PM"),
    (r"^(The )?Procter", "Procter & Gamble", "PG"),
    (r"^[Ss]alesforce", "Salesforce", "CRM"),
    (r"^Schlumberger", "Schlumberger (SLB)", "SLB"),
    (r"^Thermo Fisher", "Thermo Fisher", "TMO"),
    (r"^UnitedHealth", "UnitedHealth", "UNH"),
    (r"^Verizon", "Verizon", "VZ"),
    (r"^Visa", "Visa", "V"),
    (r"^Wal-?[Mm]art", "Walmart", "WMT"),
    (r"^(The )?Walt Disney", "Walt Disney", "DIS"),
    (r"^Wells Fargo", "Wells Fargo", "WFC"),
    (r"^BellSouth", "BellSouth", None),  # acquired by AT&T 2006
    (r"^Morgan Stanley", "Morgan Stanley", "MS"),
    (r"^United Parcel Service", "UPS", "UPS"),
    (r"^Wachovia", "Wachovia", None),  # acquired by Wells Fargo 2008
    (r"^Wyeth", "Wyeth", None),  # acquired by Pfizer 2009
    (r"^Alexion", "Alexion", None),  # acquired by AstraZeneca 2021
    (r"^Analog Devices", "Analog Devices", "ADI"),
    (r"^Apollo Group", "Apollo Group", None),  # taken private 2017
    (r"^CSX", "CSX", "CSX"),
    (r"^Citrix", "Citrix", None),  # taken private 2022
    (r"^First Solar", "First Solar", "FSLR"),
    (r"^Green Mountain", "Green Mountain Coffee", None),  # taken private 2016
    (r"^JD\.com", "JD.com", "JD"),
    (r"^KLA", "KLA", "KLAC"),
    (r"^Linear Technology", "Linear Technology", None),  # acquired by Analog Devices 2017
    (r"^Maxim", "Maxim Integrated", None),  # acquired by Analog Devices 2021
    (r"^MercadoLibre", "MercadoLibre", "MELI"),
    (r"^NII Holdings", "NII Holdings", None),  # bankrupt 2014
    (r"^Palo Alto", "Palo Alto Networks", "PANW"),
    (r"^Paychex", "Paychex", "PAYX"),
    (r"^Sirius", "Sirius XM", None),  # 2024 reorganization replaced the old listing
    (r"^Staples", "Staples", None),  # taken private 2017
    (r"^Vertex", "Vertex", "VRTX"),
    (r"^Whole Foods", "Whole Foods", None),  # acquired by Amazon 2017
    (r"^eBay", "eBay", "EBAY"),
]


def index_dir(index: str) -> Path:
    if index not in INDEXES:
        raise ValueError(f"Unknown index {index!r}; available: {list(INDEXES)}")
    return download.DATA_DIR / index


# ---- ETF annual reports ----


def reports(index: str) -> list[dict]:
    """Annual reports (Sept 30) from FIRST_REPORT on: report date and document URL.
    SPY's filings are dated by filing date (Oct-Dec filings are the Sept 30 annual report),
    because one of them carries the wrong report date on EDGAR."""
    cfg = INDEXES[index]
    # The filing list changes when a new report is filed, so it is refreshed daily.
    sub = json.loads(edgar.get(f"https://data.sec.gov/submissions/CIK{int(cfg['cik']):010d}.json", max_age=edgar.ONE_DAY))
    rec = sub["filings"]["recent"]
    out = {}
    for form, filed, report, acc, doc in zip(
        rec["form"], rec["filingDate"], rec["reportDate"], rec["accessionNumber"], rec["primaryDocument"], strict=True
    ):
        if form != cfg["form"] or not doc:
            continue
        if cfg["date_from"] == "filing":
            if filed[5:7] not in ("10", "11", "12"):
                continue  # semi-annual report
            report = f"{filed[:4]}-09-30"
        if report >= FIRST_REPORT:
            out[report] = {
                "report_date": report,
                "url": f"https://www.sec.gov/Archives/edgar/data/{cfg['cik']}/{acc.replace('-', '')}/{doc}",
            }
    return [out[d] for d in sorted(out)]


def table_rows(raw: str) -> list[list[str]]:
    """Non-empty text cells of every HTML table row ('$' signs removed)."""
    rows = []
    for tr in re.findall(r"<tr.*?</tr>", raw, flags=re.S | re.I):
        tds = re.findall(r"<td.*?</td>", tr, flags=re.S | re.I)
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip().lstrip("$").strip() for c in tds]
        cells = [c for c in cells if c]
        if cells:
            rows.append(cells)
    return rows


TEXT_ROW = re.compile(r"^(?P<name>.*?)[ .]*\s(?P<shares>[\d,]+)\s+\$?\s*(?P<value>[\d,]{3,})\s*$")


def parse_text_holdings(raw: str) -> list[dict]:
    """Holdings of a plain-text report (SPY until 2009): 'Name ..... shares value' lines in the
    tables captioned COMMON STOCKS, where a long name can continue on an indented line."""
    out, pending = [], ""
    tables = re.findall(r"<Table>(.*?)</Table>", raw, flags=re.S | re.I)
    lines = [ln for t in tables if "COMMON STOCKS" in t.split("<S>")[0].upper() for ln in t.splitlines()]
    for line in lines:
        if line.lstrip().startswith("<") or not line.strip():
            pending = ""
            continue
        m = TEXT_ROW.match(line)
        if m is None:
            pending = line.strip().rstrip(".").strip() if not line[0].isspace() else ""
            continue
        name = m.group("name").strip().rstrip(".").strip()
        if line[0].isspace() and pending:
            name = f"{pending} {name}"
        pending = ""
        name = re.sub(r"\s+", " ", name).rstrip("*† ").strip()
        if not re.search(r"[A-Za-z]{2}", name) or any(w in name.lower() for w in SKIP_WORDS):
            continue
        out.append({"name": name, "shares": int(m.group("shares").replace(",", "")), "value": int(m.group("value").replace(",", ""))})
    return out


def parse_holdings(raw: str) -> list[dict]:
    """Holdings rows of a report: name, shares, value. Handles HTML tables in both column orders
    (name, shares, value) and (shares, name, value, used in 2016-2018), and plain-text reports."""
    if not re.search(r"<tr", raw, flags=re.I):
        return parse_text_holdings(raw)
    out = []
    for cells in table_rows(raw):
        if len(cells) == 3 and NUM.match(cells[0]) and not NUM.match(cells[1]) and NUM.match(cells[2]):
            cells = [cells[1], cells[0], cells[2]]
        if len(cells) != 3 or not NUM.match(cells[1]) or not NUM.match(cells[2]) or NUM.match(cells[0]):
            continue
        name = re.sub(r"(\s*\((a|b|c)\))+$", "", cells[0]).rstrip("*† ").strip()
        if not re.search(r"[A-Za-z]{2}", name) or any(w in name.lower() for w in SKIP_WORDS):
            continue  # money-market lines, totals, balance-sheet items
        out.append({"name": name, "shares": int(cells[1].replace(",", "")), "value": int(cells[2].replace(",", ""))})
    return out


def build_holdings(index: str) -> pd.DataFrame:
    frames = []
    for r in reports(index):
        h = pd.DataFrame(parse_holdings(edgar.get(r["url"]).decode("latin-1"))).drop_duplicates("name")
        h.insert(0, "report_date", r["report_date"])
        print(f"{r['report_date']}: {len(h)} holdings, ${h['value'].sum() / 1e9:,.1f}B")
        frames.append(h)
    return pd.concat(frames, ignore_index=True)


# ---- companies and tickers ----


def company_of(name: str) -> tuple[str | None, str | None]:
    for pattern, company, ticker in MAP:
        if re.search(pattern, name):
            return company, ticker
    return None, None


def ranked(holdings: pd.DataFrame, depth: int = 40) -> pd.DataFrame:
    """Companies ranked by holding value on each report date, share classes combined.
    Holdings missing from MAP keep their own name as company, with no ticker and mapped=False."""
    h = holdings.sort_values("value", ascending=False).groupby("report_date").head(depth + 10).copy()
    mapped = [company_of(n) for n in h["name"]]
    h["mapped"] = [c is not None for c, _ in mapped]
    h["company"] = [c if c is not None else n for (c, _), n in zip(mapped, h["name"], strict=True)]
    h["ticker"] = [t for _, t in mapped]
    g = h.groupby(["report_date", "company"], as_index=False, dropna=False).agg(
        value=("value", "sum"), ticker=("ticker", "first"), mapped=("mapped", "all")
    )
    g["rank"] = g.groupby("report_date")["value"].rank(ascending=False, method="first").astype(int)
    return g[g["rank"] <= depth].sort_values(["report_date", "rank"]).reset_index(drop=True)


def yearly_top(ranks: pd.DataFrame, n: int, available: set[str]) -> pd.DataFrame:
    """The n highest-ranked companies with prices on each report date. Companies ranked in the
    top n without prices are kept with included=False; the next ranks fill their places."""
    rows = []
    for _, grp in ranks.groupby("report_date"):
        taken = 0
        for _, r in grp.iterrows():
            if taken < n and not r["mapped"]:
                raise ValueError(f"{r['report_date']}: '{r['company']}' (#{r['rank']}) is not in MAP in index_universe.py; add it")
            usable = isinstance(r["ticker"], str) and r["ticker"] in available
            if usable and taken < n:
                rows.append({**r, "included": True})
                taken += 1
            elif not usable and r["rank"] <= n:
                rows.append({**r, "included": False})
    return pd.DataFrame(rows)


def membership(top: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """date x ticker: True when the ticker is in the latest list dated on or before that day."""
    top = top[top["included"]]
    dates = sorted(top["report_date"].unique())
    member = pd.DataFrame(False, index=index, columns=sorted(set(top["ticker"])))
    for i, d in enumerate(dates):
        rows = index >= pd.Timestamp(d)
        if i + 1 < len(dates):
            rows &= index < pd.Timestamp(dates[i + 1])
        member.loc[rows, list(top.loc[top["report_date"] == d, "ticker"])] = True
    return member


def load_prices(index: str, tickers) -> pd.DataFrame:
    """adj_close of every ticker from data/<index>/prices/ (dividends reinvested)."""
    out = {}
    for t in tickers:
        df = pd.read_csv(index_dir(index) / "prices" / f"{download.safe_name(t)}.csv", index_col="date", parse_dates=True)
        out[t] = df["adj_close"]
    return pd.DataFrame(out).sort_index()


def download_prices(index: str, tickers: dict[str, str], end: str | None = None) -> pd.DataFrame:
    """Download into data/<index>/prices/ by pointing download.py at data/<index> for the call.
    Prices stop at `end` (default: the latest completed US trading session), so a download
    during market hours never stores an unfinished intraday price."""
    end = end or market_calendar.last_completed_session().strftime("%Y-%m-%d")
    saved = download.DATA_DIR
    try:
        download.DATA_DIR = index_dir(index)
        return download.download({"prices": tickers}, None, end, pause=0.3)
    finally:
        download.DATA_DIR = saved


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Build an index's yearly top-N universe from its ETF's annual reports")
    p.add_argument("--index", default="ndx", choices=list(INDEXES), help="ndx (Nasdaq-100) or spx (S&P 500); default ndx")
    p.add_argument("--top", type=int, default=20, help="companies per year (default 20)")
    p.add_argument("--check", action="store_true", help="only parse reports and list holdings near the top that MAP does not know")
    args = p.parse_args(argv)
    cfg = INDEXES[args.index]

    out = index_dir(args.index)
    out.mkdir(parents=True, exist_ok=True)
    holdings = build_holdings(args.index)
    holdings.to_csv(out / "holdings.csv", index=False)
    ranks = ranked(holdings)
    if args.check:
        near = ranks[~ranks["mapped"] & (ranks["rank"] <= args.top + 10)]
        print("Not in MAP:", sorted(set(near["company"])) or "none")
        return 0
    wanted = {t: c for t, c, ok in zip(ranks["ticker"], ranks["company"], ranks["mapped"], strict=True) if ok and isinstance(t, str)}
    wanted[cfg["benchmark"]] = cfg["etf"]
    manifest = download_prices(args.index, wanted)
    manifest.to_csv(out / "manifest.csv", index=False)
    available = set(manifest.loc[manifest["status"] == "ok", "ticker"])
    top = yearly_top(ranks, args.top, available)
    top.to_csv(out / f"top{args.top}.csv", index=False)

    for date, grp in top.groupby("report_date"):
        missing = grp[~grp["included"]]
        note = ", ".join(f"{c} (#{r})" for c, r in zip(missing["company"], missing["rank"], strict=True)) or "none"
        print(f"{date[:4]}: {' '.join(grp.loc[grp['included'], 'ticker'])} | no prices: {note}")
    failed = manifest[manifest["status"] != "ok"]
    if len(failed):
        print("\nPrice downloads that failed (treated as unavailable):", ", ".join(failed["ticker"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
