"""Build a point-in-time universe: the Nasdaq-100's 20 largest companies, every year.

Source: the annual reports of the Invesco QQQ Trust (Form N-30B-2 on SEC EDGAR), which list
every holding with its market value on September 30. QQQ holds the Nasdaq-100 at index weights,
so ranking its holdings gives the index's largest members on that date.

Usage (needs SEC_USER_AGENT, see edgar.py):
    uv run ndx_universe.py            # parse reports, rank companies, download prices
    uv run ndx_universe.py --top 20   # size of the universe (default 20)

Output in data/ndx/:
    holdings.csv     every QQQ holding on every report date (name, shares, value)
    top20.csv        per report date: the top companies with their Yahoo ticker; companies
                     without usable prices are listed with included=False and the next ranks
                     fill in
    prices/<t>.csv   daily closes from Yahoo Finance (date, close, adj_close)
    manifest.csv     download status of every price file

Rankings use QQQ holding values, i.e. Nasdaq-100 index weights. The index is modified
market-cap weighted, which can reorder the very largest names but rarely changes which
companies are in the top 20.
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

QQQ_CIK = "1067839"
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


def ndx_dir() -> Path:
    return download.DATA_DIR / "ndx"


# ---- QQQ annual reports ----


def reports() -> list[dict]:
    """Annual reports (N-30B-2) from FIRST_REPORT on: report date and document URL."""
    sub = json.loads(edgar.get(f"https://data.sec.gov/submissions/CIK{int(QQQ_CIK):010d}.json"))
    rec = sub["filings"]["recent"]
    out = []
    for form, report, acc, doc in zip(rec["form"], rec["reportDate"], rec["accessionNumber"], rec["primaryDocument"], strict=True):
        if form == "N-30B-2" and report >= FIRST_REPORT:
            out.append({"report_date": report, "url": f"https://www.sec.gov/Archives/edgar/data/{QQQ_CIK}/{acc.replace('-', '')}/{doc}"})
    return sorted(out, key=lambda r: r["report_date"])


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


def parse_holdings(raw: str) -> list[dict]:
    """Holdings rows of a report: name, shares, value. Handles both column orders
    (name, shares, value) and (shares, name, value, used in 2016-2018)."""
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


def build_holdings() -> pd.DataFrame:
    frames = []
    for r in reports():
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
                raise ValueError(f"{r['report_date']}: '{r['company']}' (#{r['rank']}) is not in MAP in ndx_universe.py; add it")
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


def load_prices(tickers) -> pd.DataFrame:
    """adj_close of every ticker from data/ndx/prices/ (dividends reinvested)."""
    out = {}
    for t in tickers:
        df = pd.read_csv(ndx_dir() / "prices" / f"{download.safe_name(t)}.csv", index_col="date", parse_dates=True)
        out[t] = df["adj_close"]
    return pd.DataFrame(out).sort_index()


def download_prices(tickers: dict[str, str]) -> pd.DataFrame:
    """Download into data/ndx/prices/ by pointing download.py at data/ndx for the call."""
    saved = download.DATA_DIR
    try:
        download.DATA_DIR = ndx_dir()
        return download.download({"prices": tickers}, None, None, pause=0.3)
    finally:
        download.DATA_DIR = saved


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Build the yearly Nasdaq-100 top-N universe from QQQ annual reports")
    p.add_argument("--top", type=int, default=20, help="companies per year (default 20)")
    args = p.parse_args(argv)

    out = ndx_dir()
    out.mkdir(parents=True, exist_ok=True)
    holdings = build_holdings()
    holdings.to_csv(out / "holdings.csv", index=False)
    ranks = ranked(holdings)
    wanted = {t: c for t, c, ok in zip(ranks["ticker"], ranks["company"], ranks["mapped"], strict=True) if ok and isinstance(t, str)}
    wanted["QQQ"] = "Invesco QQQ Trust"
    manifest = download_prices(wanted)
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
