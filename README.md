# trading-backtest

Rule-based trading backtests: simulate trading rules on historical **daily closing prices** (US stocks, ETFs, indices, FX, commodities), see how much each rule makes or loses, and compare it with buy-and-hold. All equity data includes reinvested dividends. No real orders are placed.

```bash
uv sync                                                # install dependencies (including dev tools)
uv run download.py                                     # 1. download data into data/
uv run backtest.py --start 2007-01-01 --out results.csv   # 2. backtest every ticker over 2007 to today
uv run report.py results.csv --readme README.md        # 3. refresh the result tables in this README
uv run pytest                                          # run the tests
```

## Project layout

| Path | Purpose |
|---|---|
| `tickers.yaml` | Tickers to download, with full names |
| `download.py` | Downloads daily closes (Yahoo Finance, China Securities Index) |
| `load.py` | Reads downloaded data |
| `backtest.py` | Backtest runner |
| `strategies/` | Trading strategies, one file per strategy |
| `rotation.py` | Rotation backtest: hold one ticker at a time and switch on buy signals |
| `metrics.py` | Performance metrics shared by the backtests |
| `portfolio.py` | Multi-stock backtests driven by target weights: momentum, equal weight, rotation |
| `edgar.py` | Minimal SEC EDGAR client (needs `SEC_USER_AGENT`) |
| `index_universe.py` | Builds yearly Nasdaq-100 / S&P 500 top-20 universes from QQQ / SPY annual reports |
| `index_backtest.py` | Runs the strategies on those point-in-time universes; `--picks` shows current holdings |
| `market_calendar.py` | NYSE trading days, used to check that prices are up to date |
| `report.py` | Turns a results CSV into Markdown tables (used for this README) |
| `tests/` | Tests (pytest, synthetic data only) |
| `.github/workflows/test.yml` | CI: lint, format check and tests on every push |
| `data/` | Downloaded data (not in git) |

## Installation

Requires [uv](https://docs.astral.sh/uv/) (`brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`).

```bash
uv sync
```

## What is covered

57 tickers in `tickers.yaml`:

| Asset class | Count | Tickers |
|---|---|---|
| Individual stocks | 12 | All US: AAPL, MSFT, NVDA, AMZN, GOOGL, META, BRK-B, JPM, XOM, JNJ, KO, WMT |
| Equity ETFs | 11 | US 5 (SPY, QQQ, DIA, IWM, VNQ REITs); Taiwan EWT, Japan EWJ, Hong Kong EWH, UK EWU; multi-country EFA (developed ex-US), EEM (emerging markets) |
| Equity indices (total return) | 4 | US 2 (`^SP500TR`, `^RUTTR`); Germany `^GDAXI`; China `csindex:H00016` (SSE 50) |
| Volatility index | 1 | `^VIX` (US) |
| Bond ETFs | 2 | US Treasuries: TLT (20+ years), IEF (7–10 years) |
| Commodity ETFs | 4 | GLD (gold), SLV (silver), USO (crude oil), DBA (agriculture) |
| Commodity futures | 14 | Metals 4 (gold, silver, copper, platinum); energy 3 (WTI, Brent, natural gas); grains 3 (corn, wheat, soybeans); softs 3 (coffee, sugar, cocoa); livestock 1 (live cattle) |
| FX | 9 | 8 currencies against the US dollar (EUR, GBP, AUD, JPY, TWD, CNY, CHF, CAD) and the US Dollar Index (DXY) |

Equity exposure by country: **US** 19 (12 stocks, 5 ETFs, 2 indices), **Taiwan**, **Japan**, **Hong Kong**, **UK**, **Germany** and **China** 1 each, plus 2 multi-country ETFs.

## Downloading data

```bash
uv run download.py                                  # all tickers, full history
uv run download.py --category fx commodities        # some categories only
uv run download.py --tickers AAPL GC=F csindex:H00016   # some tickers only
uv run download.py --start 2000-01-01 --end 2020-12-31  # date range, both ends inclusive
```

The ticker list lives in `tickers.yaml` as `symbol: full name`; edit it to add or remove tickers. The full name is shown in backtest output. The data source is chosen by the symbol prefix:

| Prefix | Source | Example |
|---|---|---|
| (none) | Yahoo Finance via `yfinance` | `SPY`, `^SP500TR`, `GC=F` |
| `csindex:` | [China Securities Index Co.](https://www.csindex.com.cn) | `csindex:H00016` (SSE 50 Total Return) |

Output goes to `data/` (ignored by git):

| File | Contents |
|---|---|
| `data/<category>/<ticker>.csv` | `date, close, adj_close` |
| `data/closes_<category>.csv` | Wide table of `adj_close` for every ticker in the category |
| `data/manifest.csv` | Row count, first/last date and status for each ticker |

- A **partial run** (`--category` / `--tickers`) updates only those tickers; everything else in `data/` is kept, and the wide tables and manifest are rebuilt from all files.
- A **full run** makes `data/` match `tickers.yaml`: files of tickers no longer listed are removed.
- In file names, `^` becomes `IDX_`, and `=` and `:` become `_` (e.g. `^SP500TR` → `IDX_SP500TR.csv`, `GC=F` → `GC_F.csv`, `csindex:H00016` → `csindex_H00016.csv`).

Loading:

```python
from load import load_close, load_category

spy = load_close("SPY")  # adj_close by default
gold = load_close("GC=F", adjusted=False)
fx = load_category("fx")
```

## Data source and caveats

- **Dividends are always included for equities**, so strategy and buy-and-hold are compared on total return:
  - Stocks and ETFs use Yahoo's `adj_close`, which is adjusted for dividends (reinvested) and splits. Use it for backtests; raw `close` drops on ex-dividend dates and creates false signals.
  - Indices are **total-return indices** only: `^SP500TR`, `^RUTTR`, `^GDAXI` (DAX is a performance index, dividends included) and `csindex:H00016`. Price-only indices such as `^GSPC`, `^DJI`, `^N225` are not used because they understate buy-and-hold by the dividend yield (2–4% a year); markets without a free total-return index are covered by ETFs instead (`DIA`, `QQQ`, `EWJ`, `EWH`, `EWU`, `EWT`).
  - Total-return indices have shorter histories than their price versions (e.g. `^SP500TR` starts in 1988, `^GSPC` in 1927).
- Yahoo Finance is free but unofficial; it occasionally changes format, rate-limits or returns empty data. Downloads retry errors and empty results; failed tickers are listed in `manifest.csv`.
- The China Securities Index API can be slow (tens of seconds per request).
- **Bad prints are removed**: a close that jumps more than 20% away from both neighbouring days and then snaps back (neighbours within 5% of each other) is dropped as a data error, e.g. `TWD=X` 29.25 → 1.8 → 30.11 on 2011-10-25 and `^RUTTR` -26% / +33% on 2015-10-20. Real crashes that do not bounce straight back are kept. The first and last day of a series cannot be checked this way (they have only one neighbour), so a bad print on the latest day stays until the next download.
- **FX is spot only**: interest-rate carry (the FX equivalent of dividends) is not included.
- **Commodities are continuous futures contracts** (`GC=F` etc.). Prices can jump at rollover and are not spot prices. For long-run spot prices consider FRED (e.g. `DCOILWTICO` for crude oil).
- **Survivorship bias**: free sources only cover companies that are still listed; delisted stocks are missing.
- FX quoting: `JPY=X` is yen per US dollar; `EURUSD=X` is US dollars per euro.
- Trading calendars differ across tickers (holidays, time zones), so the wide tables contain NaNs; handle them as needed.

## Backtesting

```bash
uv run backtest.py                                  # default strategy sma_band, all downloaded tickers
uv run backtest.py --strategy sma_band              # pick a strategy
uv run backtest.py --tickers SPY QQQ EWT            # specific tickers
uv run backtest.py --category etfs indices          # specific categories
uv run backtest.py --start 2007-01-01 --end 2020-12-31   # same evaluation window for every ticker
uv run backtest.py --param window=200 --param band=0.02 --param days=5   # override strategy parameters
uv run backtest.py --list                           # list available strategies
uv run backtest.py --out results.csv                # save results to CSV
```

### Backtest rules

- Daily closes only; `adj_close` (dividends reinvested) for stocks and ETFs, total-return indices for indices.
- A signal generated after day t's close is filled at the **close of trading day t+1**.
- Long or flat only: no shorting, no leverage; always all in or all out.
- Zero trading costs and no slippage; cash earns no interest while flat.
- Buy-and-hold is measured over the **same period** as the strategy: by default from the strategy's first signal (once indicators have warmed up) to the last day, so each ticker uses its own history.
- With `--start` / `--end` (both inclusive), **every ticker is measured over the same window**, so results from different markets cover the same market period. Signals are still computed on the full history (indicators are warmed up at `--start`), and a position already held at `--start` counts as bought at that day's close. Tickers whose data does not cover the whole window are skipped and listed in the output.
- Tickers with too little data to produce any signal are skipped.
- Volatility and Sharpe are annualized with each ticker's own number of observations per year (about 252 for US markets, 260 for FX, 243 for China), so markets with different trading calendars are comparable. While flat, the strategy's daily return is 0, which lowers its volatility.

### Output columns

| Column | Meaning |
|---|---|
| `category`, `ticker`, `name` | Category, symbol and full name (from `tickers.yaml`) |
| `start`, `end`, `years` | Comparison period |
| `strategy_%`, `buy_hold_%` | Total return (%) |
| `strategy_cagr_%`, `buy_hold_cagr_%` | Annualized return (%) |
| `strategy_mdd_%`, `buy_hold_mdd_%` | Maximum drawdown (%): the largest peak-to-trough fall in equity |
| `strategy_vol_%`, `buy_hold_vol_%` | Annualized volatility (%): standard deviation of daily returns × √(observations per year) |
| `strategy_sharpe`, `buy_hold_sharpe` | Sharpe ratio: annualized mean daily return ÷ annualized volatility, 0% risk-free rate; higher means more return per unit of risk |
| `trades` | Number of trades (buys and sells each count once) |
| `in_market_%` | Share of time holding a position |
| `holding_now` | Whether a position is held on the last day |
| `beat_bh` | Whether the strategy's total return beat buy-and-hold |

A summary is printed at the end: how many tickers were profitable and beat buy-and-hold, the median CAGR, max drawdown, volatility and Sharpe of each, and how many tickers have a higher Sharpe than buy-and-hold.

### Built-in strategies

- **`sma_band`**: buy after `days` consecutive closes above the `window`-day SMA × (1 + `band`); sell (go flat) after `days` consecutive closes below SMA × (1 − `band`). Defaults: `window=150`, `band=0.01`, `days=3`. Nothing happens while the price is between the two thresholds.

### Example results: `sma_band` (default parameters), 2007–2026

**Every ticker is measured over the same window**, from the first trading day of 2007 to the latest data, so all results come from the same market period (the 2008 financial crisis, the 2020 COVID crash, the 2022 rate hikes and the bull markets in between). Signals use the full history, so the 150-day SMA is already warmed up on 2007-01-01. **All equity results include reinvested dividends** (see "Data source and caveats"). Zero costs, long only.

The tables and key numbers below are generated; refresh them with:

```bash
uv run backtest.py --start 2007-01-01 --out results.csv
uv run report.py results.csv --readme README.md
```

<!-- report:start -->
_Generated by `report.py` from 54 tickers, evaluated 2007-01-01 to 2026-11-29. Each metric cell shows **strategy / buy-and-hold**._

54 tickers are included; not included because their data does not cover the window: `META`, `DBA`, `BZ=F`.

**By category** (medians):

| Category | Tickers | Strategy profitable | Beat buy-and-hold | CAGR | Max drawdown | Volatility | Sharpe | Higher Sharpe | Time in market |
|---|---|---|---|---|---|---|---|---|---|
| US stocks | 11 | 11 | 1 | 10.0% / 13.5% | -40% / -61% | 20% / 28% | 0.62 / 0.68 | 5 | 72% |
| ETFs | 16 | 16 | 3 | 3.7% / 5.1% | -33% / -60% | 15% / 23% | 0.33 / 0.33 | 7 | 65% |
| Total-return indices | 5 | 4 | 1 | 3.8% / 6.9% | -36% / -59% | 16% / 25% | 0.33 / 0.43 | 2 | 69% |
| FX | 9 | 6 | 5 | 0.4% / -0.8% | -22% / -39% | 7% / 10% | 0.10 / -0.01 | 5 | 51% |
| Commodity futures | 13 | 7 | 1 | 1.1% / 3.3% | -73% / -72% | 23% / 32% | 0.15 / 0.26 | 2 | 51% |
| **All** | **54** | **44** | **11** | **3.1% / 4.7%** | **-36% / -59%** | **16% / 24%** | **0.30 / 0.33** | **21** | **61%** |

**Selected tickers**:

| Ticker | Name | Total return | CAGR | Max drawdown | Volatility | Sharpe | Trades | Beat |
|---|---|---|---|---|---|---|---|---|
| `SPY` | SPDR S&P 500 ETF Trust | +326% / +638% | 7.6% / 10.6% | -23% / -55% | 12% / 20% | 0.66 / 0.61 | 44 |  |
| `QQQ` | Invesco QQQ Trust (Nasdaq-100) | +604% / +1,659% | 10.3% / 15.5% | -32% / -53% | 16% / 22% | 0.68 / 0.76 | 48 |  |
| `^SP500TR` | S&P 500 Total Return Index | +356% / +651% | 7.9% / 10.7% | -23% / -55% | 12% / 20% | 0.68 / 0.61 | 42 |  |
| `^RUTTR` | Russell 2000 Total Return Index | +111% / +358% | 3.8% / 7.9% | -36% / -59% | 16% / 25% | 0.32 / 0.43 | 64 |  |
| `^GDAXI` | DAX Performance Index (Germany, total return) | +103% / +281% | 3.6% / 6.9% | -33% / -55% | 14% / 21% | 0.33 / 0.42 | 63 |  |
| `csindex:H00016` | SSE 50 Total Return Index (Shanghai) | +369% / +154% | 8.1% / 4.8% | -42% / -72% | 17% / 25% | 0.54 / 0.31 | 46 | ✅ |
| `EWT` | iShares MSCI Taiwan ETF | +372% / +546% | 8.1% / 9.8% | -31% / -63% | 19% / 26% | 0.51 / 0.49 | 54 |  |
| `EWJ` | iShares MSCI Japan ETF | +26% / +120% | 1.2% / 4.0% | -28% / -54% | 13% / 21% | 0.15 / 0.29 | 54 |  |
| `EWH` | iShares MSCI Hong Kong ETF | +104% / +160% | 3.7% / 4.9% | -28% / -64% | 15% / 24% | 0.31 / 0.32 | 59 |  |
| `AAPL` | Apple Inc. | +6,283% / +14,216% | 23.2% / 28.3% | -42% / -61% | 24% / 31% | 0.98 / 0.96 | 43 |  |
| `NVDA` | NVIDIA Corporation | +28,756% / +27,260% | 32.9% / 32.6% | -52% / -85% | 37% / 49% | 0.95 / 0.82 | 52 | ✅ |
| `MSFT` | Microsoft Corporation | +704% / +2,253% | 11.0% / 17.2% | -32% / -58% | 20% / 28% | 0.62 / 0.70 | 47 |  |
| `TLT` | iShares 20+ Year Treasury Bond ETF | +84% / +71% | 3.1% / 2.7% | -27% / -48% | 12% / 15% | 0.32 / 0.25 | 46 | ✅ |
| `GLD` | SPDR Gold Shares | +377% / +437% | 8.2% / 8.8% | -36% / -46% | 14% / 18% | 0.62 / 0.55 | 44 |  |
| `USO` | United States Oil Fund | +83% / -65% | 3.1% / -5.2% | -71% / -98% | 23% / 38% | 0.25 / 0.05 | 59 | ✅ |
| `EURUSD=X` | Euro / US Dollar | +6% / -17% | 0.3% / -0.9% | -22% / -40% | 7% / 11% | 0.07 / -0.03 | 38 | ✅ |

**Key numbers**:

- Beat buy-and-hold on total return: **11 of 54**; median CAGR 3.1% vs 4.7%.
- Lower volatility: **54 of 54** (median 16% vs 24%); smaller max drawdown: **45 of 54** (median -36% vs -59%).
- Higher Sharpe ratio: **21 of 54** (median 0.30 vs 0.33).
- Largest CAGR shortfall vs buy-and-hold (percentage points): `^VIX` -47.5, `AMZN` -10.1, `WMT` -8.9.
- Largest CAGR advantage: `USO` +8.2, `csindex:H00016` +3.3, `CL=F` +2.7.
<!-- report:end -->

**Observations** (written by hand; see the tables above for the current numbers):

- **Returns mostly trail buy-and-hold.** Assets with long uptrends lag the most (large US stocks such as AMZN and MSFT), because after selling the strategy often misses the early part of the rebound.
- **Risk is clearly lower.** Volatility is lower for every ticker and max drawdown for most; for the S&P 500 the strategy was out of the market for much of the 2008 crash.
- **Risk-adjusted, it depends on the market.** The Sharpe ratio is higher for US large caps (`^SP500TR`, `SPY`), emerging markets, Taiwan, the SSE 50 and most FX pairs, but lower for US small caps, the Nasdaq-100, Japan, the UK, Germany, most individual stocks and most commodity futures, where whipsaws cost more than the volatility saved.
- **Most useful in sideways or falling markets**, such as the SSE 50, crude oil and most FX pairs.
- **Dividends matter for the comparison.** The strategy is out of the market about a third of the time and misses those dividends. An earlier version used the price-only Taiwan Weighted Index, where the strategy appeared to beat buy-and-hold; with dividends included, Taiwan (`EWT`) trails buy-and-hold.
- Commodity futures are distorted by rollover jumps, and `^VIX` cannot be traded directly; treat both as reference only.
- None of this includes **trading costs or taxes**; real results would be worse, especially for tickers with many trades.

### Adding a strategy

Add a file to `strategies/` (e.g. `strategies/my_rule.py`) that provides three things:

```python
import numpy as np
import pandas as pd

DESCRIPTION = "One-line description"
PARAMS = {"window": 50}  # default parameters; override with --param window=100


def signals(close: pd.Series, window: int = 50) -> pd.Series:
    """Return a series with the same index as `close`, giving the desired
    position after each day's close: 1 = long, 0 = flat, NaN = no new signal
    (keep the current position). Use only data up to and including that day."""
    sma = close.rolling(window).mean()
    sig = pd.Series(np.nan, index=close.index)
    sig[close > sma] = 1.0
    sig[close < sma] = 0.0
    return sig
```

Then run `uv run backtest.py --strategy my_rule`. `backtest.py` handles fill timing and performance metrics; a strategy only decides the signals.

### Caveats when reading results

- The zero-cost assumption flatters strategies that trade often; be careful with tickers that have many trades.
- Cash earns no interest while the strategy is flat, which understates the strategy (see TODO).
- Only one parameter set has been tested, so the results may depend on that choice (see TODO).
- **Hindsight in the ticker list**: the stocks were picked in 2026 and include today's winners (NVDA, AAPL, MSFT). An investor in 2007 could not have known to buy them, so their buy-and-hold results flatter buy-and-hold. See "Point-in-time universes" below for the same strategies without this bias.
- Continuous futures contracts jump at rollover, which can create false signals.
- Indices such as `^VIX` cannot be bought directly; treat their results as reference only.
- Individual stocks carry survivorship bias (see "Data source and caveats" above).

## Rotation backtest

`rotation.py` runs a portfolio that holds **at most one ticker at a time** and moves between tickers on their signals, instead of testing each ticker on its own.

```bash
uv run rotation.py                                   # the 12 US stocks, start in MSFT, 2007-01-01 to today
uv run rotation.py --sweep window=50,150,200         # compare several SMA windows
uv run rotation.py --initial cash --start 2015-01-01
uv run rotation.py --tickers AAPL MSFT NVDA --log trades.csv   # save every switch
```

Rules:

- Signals come from a per-ticker strategy (default `sma_band`, 150-day SMA, 1% band, 3 days) on each ticker's full history. A **new buy signal** is the day a ticker flips from flat to long; a **sell signal** is the day it flips from long to flat.
- Start fully invested in `--initial` (default MSFT) at the close of the first trading day on or after `--start`.
- **Switch on every buy signal**: whenever any ticker gives a new buy signal, sell the holding and buy that ticker, even if the holding is still in an uptrend. If the holding gives a sell signal and nothing gives a buy signal that day, go to cash.
- Several new buy signals on the same day: buy the one with the highest strategy `score()` (for `sma_band`, the largest % above its SMA).
- Fills at the next trading day's close, zero costs, 0% interest on cash.
- Benchmarks: buy-and-hold of the initial ticker, an equal-weight buy-and-hold of every ticker that has a price on the first day (no rebalancing), and `SPY`.
- Output: total return, CAGR, max drawdown, volatility, Sharpe, switches per year, time in cash, and the share of days each ticker was held.

An alternative rule, buying only while in cash (ignore buy signals while holding a stock and wait for its own sell signal), was tried and removed: it did far worse than switching on every buy signal for every start year and initial stock tested.

### Results: 50- to 200-day SMA, 2007–2026

The 12 US stocks, starting in MSFT on 2007-01-01; only the SMA window changes (1% band and 3 days stay the same). The tables are generated; refresh them with:

```bash
uv run rotation.py --sweep window=50,125,140,150,160,175,200 --readme README.md
```

<!-- rotation:start -->
_Generated by `rotation.py`: 12 tickers, 2007-01-03 to 2026-11-27._

| Portfolio | Total return | CAGR | Max drawdown | Volatility | Sharpe | Switches / year | Time in cash |
|---|---|---|---|---|---|---|---|
| **Rotation, window=50** | +2,739% | 18.3% | -62% | 27% | 0.75 | 31.4 | 13% |
| **Rotation, window=125** | +2,510% | 17.8% | -61% | 27% | 0.75 | 19.2 | 11% |
| **Rotation, window=140** | +2,524% | 17.8% | -48% | 26% | 0.76 | 18.0 | 10% |
| **Rotation, window=150** | +7,813% | 24.6% | -32% | 26% | 0.97 | 17.3 | 13% |
| **Rotation, window=160** | +3,004% | 18.8% | -37% | 26% | 0.80 | 16.7 | 14% |
| **Rotation, window=175** | +1,833% | 16.0% | -44% | 24% | 0.74 | 15.1 | 16% |
| **Rotation, window=200** | +1,204% | 13.8% | -41% | 24% | 0.66 | 14.4 | 22% |
| MSFT buy-and-hold | +2,253% | 17.2% | -58% | 28% | 0.70 |  |  |
| Equal-weight buy-and-hold (11 stocks) | +5,772% | 22.7% | -48% | 25% | 0.94 |  |  |
| SPY buy-and-hold | +638% | 10.6% | -55% | 20% | 0.61 |  |  |

The equal-weight benchmark buys every stock with a price on the first day and never rebalances; META had no price yet and is not in it.

Share of days each stock was held (%):

| Holding | window=50 | window=125 | window=140 | window=150 | window=160 | window=175 | window=200 |
|---|---|---|---|---|---|---|---|
| cash | 13 | 11 | 10 | 13 | 14 | 16 | 22 |
| AMZN | 8 | 13 | 8 | 8 | 9 | 6 | 9 |
| XOM | 11 | 9 | 12 | 11 | 10 | 11 | 11 |
| WMT | 9 | 7 | 9 | 10 | 9 | 12 | 8 |
| JPM | 8 | 10 | 11 | 10 | 8 | 10 | 7 |
| KO | 8 | 7 | 9 | 7 | 8 | 9 | 10 |
| AAPL | 6 | 7 | 8 | 9 | 8 | 5 | 5 |
| NVDA | 8 | 8 | 8 | 8 | 6 | 6 | 4 |
| GOOGL | 6 | 7 | 7 | 7 | 6 | 3 | 4 |
| BRK-B | 7 | 7 | 4 | 5 | 7 | 7 | 6 |
| JNJ | 7 | 6 | 4 | 5 | 5 | 4 | 5 |
| META | 6 | 4 | 4 | 4 | 4 | 5 | 6 |
| MSFT | 4 | 5 | 6 | 4 | 5 | 5 | 4 |
<!-- rotation:end -->

**Observations** (written by hand; see the tables above for the current numbers):

- **150 days is a lucky outlier, not a robust optimum.** It beats every benchmark, but its neighbours 140 and 160 days do far worse, in line with 125 and 175 days. A result that collapses when the window moves by 10 days is most likely luck in the exact timing of a few switches.
- **Typical windows trail the equal-weight benchmark.** Apart from 150 days, the rotation's CAGR and Sharpe ratio are both below simply holding all the stocks.
- **Shorter windows trade much more.** 50 days switches about twice as often as 150 days and has the deepest drawdown; 200 days trades least but sits in cash much longer and earns the least. With trading costs, the 50-day version would fall further behind.
- **Holdings are spread out.** No single stock dominates; the portfolio cycles through all 12, with defensive names (XOM, WMT, JPM, KO) held about as often as the tech winners.
- **Hindsight decides this result.** The 12 stocks were picked in 2026, which flatters both the rotation and the equal-weight benchmark. On point-in-time universes (the Nasdaq-100's and S&P 500's top 20 each year, see below) the same rotation trails the index, so do not rely on these numbers.

## Point-in-time universes: Nasdaq-100 and S&P 500 top 20

The 12 stocks above were picked with hindsight. To test the strategies without that bias, `index_universe.py` rebuilds the universe every year from what was known at the time: the **20 largest companies of an index on September 30** of each year, taken from the annual reports of the index's oldest ETF on SEC EDGAR. Each list is used from that day until the next one, so strategies only pick from companies that were top 20 when they traded.

| `--index` | Index | Source (annual report) | Benchmark |
|---|---|---|---|
| `ndx` | Nasdaq-100 | Invesco QQQ Trust (Form N-30B-2) | QQQ |
| `spx` | S&P 500 | SPDR S&P 500 ETF Trust (Form N-30D; plain-text reports until 2009) | SPY |

```bash
export SEC_USER_AGENT="trading-backtest your-email@example.com"   # SEC requires a contact; set your own
uv run index_universe.py --index ndx            # parse the reports, rank companies, download prices into data/ndx/
uv run index_universe.py --index spx            # same for the S&P 500, into data/spx/
uv run index_universe.py --index spx --check    # only list large holdings that MAP does not know yet
uv run index_backtest.py --index ndx            # results, 2007-01-01 to today
uv run index_backtest.py --index ndx --readme README.md   # refresh the generated blocks below
uv run index_backtest.py --index spx --readme README.md
```

How the universes are built:

- EDGAR responses are cached in `data/edgar_cache/`: filed reports for good, the ETF's list of filings for one day, so a new annual report is picked up by the next run.
- The ETF's annual report lists every holding with its market value on September 30. The ETF holds the index at index weights, so ranking its holdings gives the index's largest members. Share classes of one company (e.g. Alphabet A and C, Berkshire A and B) are combined.
- Holding names are mapped to Yahoo tickers in `index_universe.py` (`MAP`), including renames (Facebook → META, priceline → BKNG, Wal-Mart → WMT) and listings whose ticker now belongs to a different company (the old Dell and News Corp), which are treated as unavailable. A holding that ranks high enough to be picked but is not in `MAP` stops the build with an error, so no large company is dropped silently.
- Companies without usable Yahoo prices (acquired, taken private or bankrupt) are left out and the next ranks fill in; the generated blocks list every gap. Yahoo's `adj_close` handles spin-offs correctly for the S&P names checked (e.g. Altria / Philip Morris, AT&T / WBD, GE / GE HealthCare / GE Vernova).

Strategies (all on that year's top 20, next-day fills, dividends included via `adj_close`, zero costs unless noted):

- **Rotation**: the rotation from the previous section (switch on every new `sma_band` buy signal; cash on the holding's sell signal), restricted to members; a holding that leaves the top 20 is sold.
- **A: momentum**: every week, hold the member with the highest 12-month (252 trading days) return.
- **B: blended momentum, top 1**: every week, rank members by 3-, 6- and 12-month return, average the three percentile ranks and hold the best one, so no single lookback decides.
- **C: blended momentum, top 4**: as B, holding the best four at 25% each. C held two until the holding-count table in the results below showed that 3–5 holdings give a clearly higher Sharpe ratio and smaller event losses on the Nasdaq-100 at about the same return; that choice was made after seeing the results.
- **Equal weight top 20**: rebalanced monthly. Benchmark: buy-and-hold of the index ETF.

### Current picks

`--picks point-in-time-C` shows what strategy C (blended 3/6/12-month momentum, top 4, weekly) holds after the latest close on the point-in-time universe, with the ranking behind it:

```bash
uv run index_universe.py --index ndx                              # refresh the lists and prices first
uv run index_backtest.py --index ndx --picks point-in-time-C      # strategy C on the Nasdaq-100 top 20
```

- The strategy name is required (`--picks` alone fails), and `point-in-time-C` is the only one offered: it is the one result that held up in the backtests, with its tested parameters. The full name avoids clashing with other strategies called "C" later.
- **Prices must be up to date.** `--picks` stops with an error unless every current member's latest price is the latest completed US trading session (NYSE calendar, New York time), and also when a price is from a session that has not closed yet. `index_universe.py` only stores prices up to the latest completed session, so a download during market hours gives the previous close.
- The output names the list date and the latest close. C decides on the last trading day of each week; when the latest close is that day, the pick is the strategy's decision and is filled at the next close, otherwise it is marked provisional.
- `--index spx` works too, but C did not beat SPY after costs in the S&P 500 backtest, so the output marks those picks as reference only.
- This applies the backtest rules to today's data; it is not investment advice.

### Nasdaq-100 top 20, 2007–2026

<!-- ndx:start -->
_Generated by `index_backtest.py --index ndx`: yearly Nasdaq-100 top 20, 2007-01-03 to 2026-11-30._

| Strategy | Total return | CAGR | Max drawdown | Volatility | Sharpe | CAGR 2007–2016 | CAGR 2017– | CAGR with 0.1% costs |
|---|---|---|---|---|---|---|---|---|
| Rotation, SMA 150 (switch on every buy signal) | +1% | 0.1% | -61% | 27% | 0.14 | -1.2% | 1.3% | -4.8% |
| A: momentum 12 months, top 1, weekly | +6,528% | 23.5% | -65% | 46% | 0.69 | 24.4% | 22.7% | 21.2% |
| B: blended momentum 3/6/12 months, top 1, weekly | +6,315% | 23.2% | -62% | 43% | 0.70 | 17.9% | 28.9% | 19.9% |
| C: blended momentum 3/6/12 months, top 4, weekly | +7,238% | 24.1% | -54% | 28% | 0.90 | 16.3% | 32.5% | 21.7% |
| Equal weight top 20, monthly | +1,904% | 16.3% | -51% | 23% | 0.78 | 12.9% | 19.6% | 16.2% |
| QQQ buy-and-hold (Nasdaq-100) | +1,679% | 15.6% | -53% | 22% | 0.76 | 11.6% | 19.6% |  |

Momentum robustness, CAGR by lookback (trading days) and number of stocks held:

| Rebalance | Lookback | top 1 | top 2 | top 3 | top 5 |
|---|---|---|---|---|---|
| weekly | 63 | 14.9% | 20.0% | 20.7% | 19.3% |
| weekly | 126 | 22.3% | 16.7% | 20.0% | 19.1% |
| weekly | 189 | 24.2% | 24.4% | 20.2% | 18.8% |
| weekly | 252 | 23.5% | 30.1% | 25.0% | 21.6% |
| monthly | 63 | 13.9% | 13.7% | 19.8% | 20.6% |
| monthly | 126 | 18.9% | 24.9% | 21.5% | 21.0% |
| monthly | 189 | 32.4% | 24.2% | 23.5% | 19.7% |
| monthly | 252 | 22.1% | 24.6% | 26.3% | 22.9% |

Strategy C by number of stocks held (C uses 4):

| Stocks held | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 |
|---|---|---|---|---|---|---|---|---|
| CAGR | 23.2% | 24.8% | 23.4% | 24.1% | 22.5% | 19.6% | 19.0% | 18.6% |
| Max drawdown | -62% | -45% | -53% | -54% | -56% | -55% | -55% | -52% |
| Volatility | 43% | 35% | 31% | 28% | 27% | 26% | 25% | 24% |
| Sharpe | 0.70 | 0.81 | 0.84 | 0.90 | 0.89 | 0.82 | 0.83 | 0.83 |

Rotation by SMA window, CAGR: 50 days 5.8%, 100 days -1.6%, 125 days 3.5%, 150 days 0.1%, 175 days 0.6%, 200 days 2.3%.

Companies ranked in the top 20 without usable prices (acquired, taken private or bankrupt), and the next ranks that took their place:

| List date | Not included (rank) | Filled in by (rank) |
|---|---|---|
| 2006-09-30 | Sears Holdings (13), Genzyme (14), Dell (old) (19), Electronic Arts (20) | BIIB (22), PCAR (23), NTAP (26), AMAT (27) |
| 2007-09-30 | Celgene (15), Dell (old) (20) | BIIB (21), WYNN (25) |
| 2008-09-30 | Celgene (12), Genzyme (14), DIRECTV (16), Activision Blizzard (19) | BIIB (22), PCAR (23), SBUX (24), COST (25) |
| 2009-09-30 | Celgene (13), DIRECTV (17), Genzyme (18), Express Scripts (19), 21st Century Fox (old News Corp) (20) | ADBE (21), BIIB (22), PCAR (23), GEN (25), ADP (26) |
| 2010-09-30 | DIRECTV (13), Celgene (14), Express Scripts (19), Genzyme (20) | PCAR (21), CTSH (22), NTAP (24), BKNG (25) |
| 2011-09-30 | DIRECTV (13), Celgene (16), 21st Century Fox (old News Corp) (17), Dell (old) (20) | ADP (21), VOD (22), BIIB (23), BKNG (24) |
| 2012-09-30 | Express Scripts (13), 21st Century Fox (old News Corp) (17), Celgene (19), DIRECTV (20) | BIDU (21), TXN (22), BKNG (23), ADP (24) |
| 2013-09-30 | Celgene (14), 21st Century Fox (old News Corp) (18), Express Scripts (19) | TXN (21), BIDU (22), VOD (24) |
| 2014-09-30 | Celgene (14), Express Scripts (20) | TXN (21), AVGO (23) |
| 2015-09-30 | Walgreens (11), Celgene (13) | TXN (23), REGN (24) |
| 2016-09-30 | Walgreens (13), Celgene (14) | AVGO (21), COST (22) |
| 2017-09-30 | Celgene (10), Walgreens (18) | PYPL (21), QCOM (22) |
<!-- ndx:end -->

### S&P 500 top 20, 2007–2026

<!-- spx:start -->
_Generated by `index_backtest.py --index spx`: yearly S&P 500 top 20, 2007-01-03 to 2026-11-30._

| Strategy | Total return | CAGR | Max drawdown | Volatility | Sharpe | CAGR 2007–2016 | CAGR 2017– | CAGR with 0.1% costs |
|---|---|---|---|---|---|---|---|---|
| Rotation, SMA 150 (switch on every buy signal) | +248% | 6.5% | -55% | 27% | 0.37 | -5.7% | 20.1% | 1.2% |
| A: momentum 12 months, top 1, weekly | +301% | 7.2% | -83% | 37% | 0.37 | 8.1% | 6.3% | 5.3% |
| B: blended momentum 3/6/12 months, top 1, weekly | +377% | 8.2% | -71% | 34% | 0.40 | 7.3% | 8.8% | 4.9% |
| C: blended momentum 3/6/12 months, top 4, weekly | +608% | 10.3% | -57% | 23% | 0.55 | 3.0% | 18.1% | 8.1% |
| Equal weight top 20, monthly | +535% | 9.7% | -61% | 21% | 0.55 | 5.9% | 13.6% | 9.6% |
| SPY buy-and-hold (S&P 500) | +643% | 10.6% | -55% | 20% | 0.61 | 6.9% | 14.4% |  |

Momentum robustness, CAGR by lookback (trading days) and number of stocks held:

| Rebalance | Lookback | top 1 | top 2 | top 3 | top 5 |
|---|---|---|---|---|---|
| weekly | 63 | 9.9% | 10.5% | 9.8% | 8.4% |
| weekly | 126 | -0.7% | 1.1% | 3.8% | 10.2% |
| weekly | 189 | 15.1% | 6.8% | 3.4% | 8.1% |
| weekly | 252 | 7.2% | 13.5% | 14.2% | 11.5% |
| monthly | 63 | 13.6% | 12.7% | 10.1% | 7.8% |
| monthly | 126 | 6.2% | 4.1% | 3.1% | 8.2% |
| monthly | 189 | 12.0% | 6.0% | 6.5% | 8.8% |
| monthly | 252 | 10.4% | 13.8% | 12.1% | 9.8% |

Strategy C by number of stocks held (C uses 4):

| Stocks held | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 |
|---|---|---|---|---|---|---|---|---|
| CAGR | 8.2% | 12.9% | 11.4% | 10.3% | 10.5% | 10.0% | 8.2% | 9.0% |
| Max drawdown | -71% | -53% | -58% | -57% | -59% | -60% | -60% | -55% |
| Volatility | 34% | 28% | 25% | 23% | 22% | 21% | 21% | 20% |
| Sharpe | 0.40 | 0.58 | 0.56 | 0.55 | 0.56 | 0.55 | 0.49 | 0.53 |

Rotation by SMA window, CAGR: 50 days 1.4%, 100 days -2.4%, 125 days -2.0%, 150 days 6.5%, 175 days 8.0%, 200 days 2.3%.

Companies ranked in the top 20 without usable prices (acquired, taken private or bankrupt), and the next ranks that took their place:

None: every top-20 company on every list has prices.
<!-- spx:end -->

### Observations

Written by hand; see the tables above for the current numbers.

- **The rotation does not work on either universe.** On the Nasdaq-100 it earns roughly nothing over 20 years and loses money after costs; on the S&P 500 it trails SPY, and on both its result swings widely with the SMA window. With 20 stocks there are about twice as many new buy signals as with the 12 hand-picked stocks, so it switches every couple of weeks and gets whipsawed. Its strong result on the 12 stocks came from hindsight and luck.
- **Momentum worked on the Nasdaq-100 top 20.** All three momentum strategies beat QQQ and the equal-weight top 20 by a wide margin, in both halves of the period and after 0.1% costs, and most lookback / stock-count combinations in its robustness table beat QQQ too. C (four stocks) beats QQQ on both return and Sharpe with a similar max drawdown; holding one stock (A, B) roughly doubles volatility.
- **Holding 3–5 stocks is the sweet spot for C on the Nasdaq-100.** Sharpe ratios are highest there, volatility falls steadily as more stocks are held, and losses in the COVID crash, the 2022 bear market and the Oct–Nov 2026 semiconductor sell-off were smaller than with two. Two stocks had the smallest max drawdown, but its neighbours (one and three) did much worse, so that looks like luck. Beyond six stocks the return drifts down towards the equal-weight top 20.
- **Momentum did not work on the S&P 500 top 20.** Holding one stock (A, B) trails SPY with drawdowns of -70% to -85%. C trails SPY even before costs and on Sharpe, and no number of stocks held beats SPY after 0.1% costs; only about a quarter of the robustness-table combinations beat SPY at all.
- **So read the Nasdaq-100 result narrowly.** 2007–2026 was a long tech bull market, and the Nasdaq-100's largest companies are almost all tech, so following the strongest of them kept the portfolio in the leaders. The S&P 500's top 20 mixes banks, energy, pharma and consumer stocks whose leadership rotates more, and momentum kept buying near the top. The evidence supports "momentum among Nasdaq-100 leaders worked in this period", not a general rule.
- **Hindsight inflated the earlier numbers.** The same strategies earned far more on the 12 hand-picked stocks; the difference is roughly the size of the selection bias.

Limitations:

- The Nasdaq-100 lists for 2006–2017 miss 2–5 companies a year that Yahoo cannot price (mostly acquisitions such as Celgene, Express Scripts and DIRECTV; Sears went bankrupt), see its gaps table. Acquired companies usually ended at a premium, so the gaps do not obviously favour any strategy, but early-year numbers carry extra uncertainty. The S&P 500 lists have no gaps.
- Ranks use index weights: modified market cap for the Nasdaq-100 and float-adjusted market cap for the S&P 500, which can differ slightly from pure market-cap ranks near 20th place.
- A new list is only available once the ETF's report is on EDGAR (SPY files in November, QQQ as late as January), so in December the S&P 500 universe can be one list ahead of the Nasdaq-100 one.
- Momentum turns the portfolio over 18–30 times a year; real costs (spreads, taxes) would reduce returns more than the 0.1% column shows.

## Tests and development

```bash
uv run pytest               # tests
uv run ruff check .         # lint
uv run ruff format .        # format
```

The tests use synthetic data only: no network access and no downloaded data needed. CI (`.github/workflows/test.yml`) runs the lint, format check and tests on every push to `main` and on pull requests.

- `tests/test_strategies.py`: for **every** strategy in `strategies/`, checks the interface, that outputs are only 1/0/NaN, and that there is no look-ahead; plus hand-computed cases for `sma_band`.
- `tests/test_backtest.py`: fill timing (t+1 close), returns, max drawdown, volatility and Sharpe (including per-market annualization), zero costs, the `--start`/`--end` evaluation window, parameter parsing, and an end-to-end run of the whole command against a fake `data/` directory.
- `tests/test_download.py`: China Securities Index parsing (with a fake API response), data-source dispatch by prefix, file names, inclusive date ranges, retrying empty downloads, partial runs keeping other tickers, removal of tickers dropped from `tickers.yaml`, and removal of one-day bad prints.
- `tests/test_load.py`: loading adjusted and raw closes, symbol-to-file mapping, missing and ambiguous tickers, wide tables.
- `tests/test_report.py`: the generated tables and key numbers, and rewriting only the marked block of the README.
- `tests/test_rotation.py`: the switching rule, next-day fills, going to cash, picking the highest score among same-day buys, parameter sweeps, writing the README block, and a check that a one-ticker rotation matches the single-ticker backtest exactly.
- `tests/test_portfolio.py`: the weights engine (next-day fills, drift, cash, costs, matching the single-ticker backtest), rebalance calendars, momentum / blended momentum / equal weight, rebalancing when the universe changes, and the rotation matching `rotation.py`.
- `tests/test_index_universe.py`: the EDGAR client (User-Agent, caching), parsing ETF reports (both HTML table layouts and plain text with wrapped names), dating SPY reports by filing date, mapping names to tickers, ranking and gap filling, yearly membership, strategy presets, `--picks` matching the strategy's weights and refusing missing names, old prices or unfinished intraday prices, downloads stopping at the latest completed session, and end-to-end runs of `index_backtest.py` on fake data.
- `tests/test_market_calendar.py`: NYSE holidays (Good Friday, observed holidays, Juneteenth) and the latest completed session before and after the close, on weekends and around holidays.

After adding a strategy, run `uv run pytest`; the generic checks cover the new strategy automatically.

## TODO

- **Interest on cash while flat**: every backtest (`backtest.py`, `rotation.py` and the weights engine in `portfolio.py`) earns 0% on cash and uses a 0% risk-free rate in the Sharpe ratio. The single-ticker strategy is out of the market about a third of the time and the rotation 10–20%, so this understates them. Use the 13-week US Treasury bill yield (`^IRX` on Yahoo Finance) as the return on cash and as the risk-free rate. This matters most after 2022, when T-bill yields were 4–5%.
- **Parameter sweeps**:
  - Done: `rotation.py --sweep` compares SMA windows on the 12 stocks; `index_backtest.py` reports a momentum grid (lookback x stocks held x weekly/monthly) and rotation SMA windows on both point-in-time universes.
  - Done: strategy C's number of stocks held (1–10) on both universes; it now holds 4 (see the results tables).
  - Still open: C's lookback set (3/6/12 months) and weekly rebalancing have only been tested at their defaults. Sweep lookback sets (e.g. 1/3/6, 3/6/12, 6/12) and weekly vs monthly rebalancing on both universes.
  - Still open: `backtest.py` still uses a single parameter set (150-day SMA, 1% band, 3 days); add a grid (e.g. window 50/100/150/200, band 0/1%/2%, days 1/3/5).
- **Stock-pool selection bias (partly solved)**:
  - Done: yearly Nasdaq-100 and S&P 500 top-20 universes from QQQ and SPY annual reports (see "Point-in-time universes") test the strategies without hindsight in the stock list.
  - Still open: the Nasdaq-100 lists for 2006–2017 miss 2–5 companies a year that were later acquired, taken private or went bankrupt, because Yahoo Finance has no prices for delisted stocks. Filling them needs a data vendor with delisted prices and historical index membership (e.g. Norgate Data, CRSP).
  - Still open: ranks use index weights rather than pure market cap; historical shares outstanding (e.g. from SEC XBRL filings, from about 2009) would allow true market-cap ranks.
  - Still open: the results on the 12 hand-picked stocks (single-ticker examples and the rotation section) keep their hindsight bias; read them together with the point-in-time results.
  - Idea: momentum held on the Nasdaq-100 but not on the S&P 500. Test other periods and universes to see where, if anywhere, it holds: SPY's annual reports on EDGAR go back to 1997, which would cover the dot-com crash (QQQ's only go back to 2004); other universes could be the Dow 30 or the top 20 of a non-US index.
- **Unfinished intraday prices in `download.py`**: Yahoo returns a row for the current session while the market is open, priced at the latest intraday trade. `index_universe.py` already stops at the latest completed US session (`market_calendar.py`), but `download.py` does not, so running it during trading hours can store an unfinished last row for stocks, ETFs, indices, FX and futures. It needs a per-market close (US stocks and ETFs, European and Chinese indices, nearly round-the-clock FX and futures), or a simpler rule such as dropping a row dated today in the market's own time zone.
