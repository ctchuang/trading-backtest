# trading-backtest

Rule-based trading backtests: simulate trading rules on historical **daily closing prices** (US stocks, ETFs, indices, FX, commodities), see how much each rule makes or loses over the full history, and compare it with buy-and-hold. All equity data includes reinvested dividends. No real orders are placed.

```bash
uv sync                  # install dependencies (including pytest)
uv run download.py       # 1. download data into data/
uv run backtest.py       # 2. backtest the default strategy on every ticker
uv run pytest            # run the tests
```

## Project layout

| Path | Purpose |
|---|---|
| `tickers.yaml` | Tickers to download |
| `download.py` | Downloads daily closes (Yahoo Finance, China Securities Index) |
| `load.py` | Reads downloaded data |
| `backtest.py` | Backtest runner |
| `strategies/` | Trading strategies, one file per strategy |
| `tests/` | Tests (pytest) |
| `data/` | Downloaded data (not in git) |

## Installation

Requires [uv](https://docs.astral.sh/uv/) (`brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`).

```bash
uv sync
```

## Downloading data

```bash
uv run download.py                          # all tickers, full history
uv run download.py --category fx commodities
uv run download.py --tickers AAPL GC=F csindex:H00016
uv run download.py --start 2000-01-01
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

In file names, `^` becomes `IDX_`, and `=` and `:` become `_` (e.g. `^SP500TR` → `IDX_SP500TR.csv`, `GC=F` → `GC_F.csv`, `csindex:H00016` → `csindex_H00016.csv`).

Loading:

```python
from load import load_close, load_category
spy = load_close("SPY")            # adj_close by default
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
- **Bad prints are removed**: a close that jumps more than 20% away from both neighbouring days and then snaps back (neighbours within 5% of each other) is dropped as a data error, e.g. `TWD=X` 29.25 → 1.8 → 30.11 on 2011-10-25 and `^RUTTR` -26% / +33% on 2015-10-20. Real crashes that do not bounce straight back are kept.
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
- With `--start` / `--end`, **every ticker is measured over the same window**, so results from different markets cover the same market period. Signals are still computed on the full history (indicators are warmed up at `--start`), and a position already held at `--start` counts as bought at that day's close. Tickers whose data does not cover the whole window are skipped and listed in the output.
- Tickers with too little data to produce any signal are skipped.
- Volatility and Sharpe use daily returns annualized with 252 trading days. While flat, the strategy's daily return is 0, which lowers its volatility.

### Output columns

| Column | Meaning |
|---|---|
| `category`, `ticker`, `name` | Category, symbol and full name (from `tickers.yaml`) |
| `start`, `end`, `years` | Comparison period |
| `strategy_%`, `buy_hold_%` | Total return (%) |
| `strategy_cagr_%`, `buy_hold_cagr_%` | Annualized return (%) |
| `strategy_mdd_%`, `buy_hold_mdd_%` | Maximum drawdown (%): the largest peak-to-trough fall in equity |
| `strategy_vol_%`, `buy_hold_vol_%` | Annualized volatility (%): standard deviation of daily returns × √252 |
| `strategy_sharpe`, `buy_hold_sharpe` | Sharpe ratio: annualized mean daily return ÷ annualized volatility, 0% risk-free rate; higher means more return per unit of risk |
| `trades` | Number of trades (buys and sells each count once) |
| `in_market_%` | Share of time holding a position |
| `holding_now` | Whether a position is held on the last day |
| `beat_bh` | Whether the strategy's total return beat buy-and-hold |

A summary is printed at the end: how many tickers were profitable and beat buy-and-hold, the median CAGR, max drawdown, volatility and Sharpe of each, and how many tickers have a higher Sharpe than buy-and-hold.

### Built-in strategies

- **`sma_band`**: buy after `days` consecutive closes above the `window`-day SMA × (1 + `band`); sell (go flat) after `days` consecutive closes below SMA × (1 − `band`). Defaults: `window=150`, `band=0.01`, `days=3`. Nothing happens while the price is between the two thresholds.

### Example results: `sma_band` (default parameters), 2007–2026

`uv run backtest.py --start 2007-01-01`, with data through 2026-11-27. **Every ticker is measured over the same window**, from the first trading day of 2007 to the last day of data, so all results come from the same market period (the 2008 financial crisis, the 2020 COVID crash, the 2022 rate hikes and the bull markets in between). Signals use the full history, so the 150-day SMA is already warmed up on 2007-01-01. `META`, `DBA` and `BZ=F` are excluded because their data does not cover the whole window; the other 54 tickers are included. **All equity results include reinvested dividends** (see "Data source and caveats"). Zero costs, long only.

Each metric cell shows **strategy / buy-and-hold**.

**By category** (medians):

| Category | Tickers | Strategy profitable | Beat buy-and-hold | CAGR | Max drawdown | Volatility | Sharpe | Higher Sharpe | Time in market |
|---|---|---|---|---|---|---|---|---|---|
| US stocks | 11 | 11 | 1 | 10.0% / 13.5% | -40% / -61% | 20% / 28% | 0.62 / 0.68 | 5 | 72% |
| ETFs | 16 | 16 | 3 | 3.7% / 5.1% | -33% / -60% | 15% / 23% | 0.33 / 0.33 | 7 | 65% |
| Total-return indices | 5 | 4 | 1 | 3.8% / 6.9% | -36% / -59% | 16% / 25% | 0.32 / 0.43 | 2 | 69% |
| FX | 9 | 6 | 5 | 0.4% / -0.8% | -22% / -39% | 7% / 10% | 0.10 / -0.01 | 5 | 51% |
| Commodity futures | 13 | 7 | 1 | 1.1% / 3.3% | -73% / -72% | 23% / 32% | 0.15 / 0.26 | 2 | 51% |
| **All** | **54** | **44** | **11** | **3.1% / 4.7%** | **-36% / -59%** | **16% / 24%** | **0.30 / 0.33** | **21** |  |

**Selected tickers**:

| Ticker | Name | Total return | CAGR | Max drawdown | Volatility | Sharpe | Trades | Beat |
|---|---|---|---|---|---|---|---|---|
| `SPY` | SPDR S&P 500 ETF Trust | +326% / +638% | 7.6% / 10.6% | -23% / -55% | 12% / 20% | 0.66 / 0.61 | 44 |  |
| `QQQ` | Invesco QQQ Trust (Nasdaq-100) | +604% / +1,659% | 10.3% / 15.5% | -32% / -53% | 16% / 22% | 0.68 / 0.76 | 48 |  |
| `^SP500TR` | S&P 500 Total Return Index | +356% / +651% | 7.9% / 10.7% | -23% / -55% | 12% / 20% | 0.68 / 0.61 | 42 |  |
| `^RUTTR` | Russell 2000 Total Return Index | +111% / +358% | 3.8% / 7.9% | -36% / -59% | 16% / 25% | 0.32 / 0.43 | 64 |  |
| `^GDAXI` | DAX Performance Index (Germany, total return) | +103% / +281% | 3.6% / 6.9% | -33% / -55% | 14% / 21% | 0.32 / 0.42 | 63 |  |
| `csindex:H00016` | SSE 50 Total Return Index (Shanghai) | +369% / +154% | 8.1% / 4.8% | -42% / -72% | 18% / 25% | 0.55 / 0.32 | 46 | ✅ |
| `EWT` | iShares MSCI Taiwan ETF | +372% / +546% | 8.1% / 9.8% | -31% / -63% | 19% / 26% | 0.51 / 0.49 | 54 |  |
| `EWJ` | iShares MSCI Japan ETF | +26% / +120% | 1.2% / 4.0% | -28% / -54% | 13% / 21% | 0.15 / 0.30 | 54 |  |
| `EWH` | iShares MSCI Hong Kong ETF | +104% / +160% | 3.7% / 4.9% | -28% / -64% | 15% / 24% | 0.31 / 0.32 | 59 |  |
| `AAPL` | Apple Inc. | +6,283% / +14,216% | 23.2% / 28.3% | -42% / -61% | 24% / 31% | 0.98 / 0.96 | 43 |  |
| `NVDA` | NVIDIA Corporation | +28,756% / +27,260% | 32.9% / 32.6% | -52% / -85% | 37% / 49% | 0.95 / 0.82 | 52 | ✅ |
| `MSFT` | Microsoft Corporation | +704% / +2,253% | 11.0% / 17.2% | -32% / -58% | 20% / 28% | 0.62 / 0.70 | 47 |  |
| `TLT` | iShares 20+ Year Treasury Bond ETF | +84% / +71% | 3.1% / 2.7% | -27% / -48% | 12% / 15% | 0.32 / 0.25 | 46 | ✅ |
| `GLD` | SPDR Gold Shares | +377% / +437% | 8.2% / 8.8% | -36% / -46% | 14% / 18% | 0.62 / 0.55 | 44 |  |
| `USO` | United States Oil Fund | +83% / -65% | 3.1% / -5.2% | -71% / -98% | 23% / 38% | 0.25 / 0.05 | 59 | ✅ |
| `EURUSD=X` | Euro / US Dollar | +6% / -17% | 0.3% / -0.9% | -22% / -40% | 7% / 11% | 0.07 / -0.03 | 38 | ✅ |

**Observations**:

- **Returns mostly trail buy-and-hold**: only 11 of 54 tickers beat it, and the median CAGR is 3.1% vs 4.7%. Assets with long uptrends lag the most (AMZN's CAGR is 10.1 points lower, MSFT's 6.2), because after selling the strategy often misses the early part of the rebound.
- **Risk is clearly lower**: volatility is lower than buy-and-hold for all 54 tickers (median 16% vs 24%), and max drawdown is smaller for 45 of 54. The S&P 500 total return's max drawdown drops from -55% to -23%, mostly by being out of the market for much of the 2008 crash.
- **Risk-adjusted, it depends on the market**: the strategy has the higher Sharpe ratio on 21 of 54 tickers (median 0.30 vs 0.33). Among the 15 equity ETFs and total-return indices it wins on 6: US large caps (`^SP500TR` 0.68 vs 0.61, `SPY`, `DIA`), emerging markets (`EEM`), Taiwan (`EWT`) and the SSE 50; it loses on US small caps, the Nasdaq-100, Japan, the UK and Germany. It also wins on 5 of 9 FX pairs.
- **Most useful in sideways or falling markets**: the winners are mostly markets without a long one-way uptrend, such as the SSE 50 (8.1% vs 4.8% CAGR, with dividends), crude oil (`USO`, `CL=F`) and most FX pairs.
- **Dividends matter for the comparison**: the strategy is out of the market about a third of the time and misses those dividends. An earlier version used the price-only Taiwan Weighted Index, where the strategy appeared to beat buy-and-hold; with dividends included, Taiwan (`EWT`) trails buy-and-hold (8.1% vs 9.8% CAGR here).
- Commodity futures are distorted by rollover jumps, and `^VIX` cannot be traded directly (the strategy loses 100%); treat both as reference only.
- None of this includes **trading costs or taxes**; real results would be worse, especially for tickers with many trades.

To reproduce: `uv run backtest.py --start 2007-01-01 --out results.csv` (numbers change as the data is updated).

### Adding a strategy

Add a file to `strategies/` (e.g. `strategies/my_rule.py`) that provides three things:

```python
import numpy as np
import pandas as pd

DESCRIPTION = "One-line description"
PARAMS = {"window": 50}          # default parameters; override with --param window=100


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
- Continuous futures contracts jump at rollover, which can create false signals.
- Indices such as `^VIX` cannot be bought directly; treat their results as reference only.
- Individual stocks carry survivorship bias (see "Data source and caveats" above).

## Tests

```bash
uv run pytest
```

The tests use synthetic data only: no network access and no downloaded data needed.

- `tests/test_strategies.py`: for **every** strategy in `strategies/`, checks the interface, that outputs are only 1/0/NaN, and that there is no look-ahead; plus hand-computed cases for `sma_band`.
- `tests/test_backtest.py`: fill timing (t+1 close), returns, max drawdown, volatility and Sharpe, zero costs, the `--start`/`--end` evaluation window, parameter parsing, and an end-to-end run of the whole command against a fake `data/` directory.
- `tests/test_download.py`: China Securities Index parsing (with a fake API response), data-source dispatch by prefix, file names, retrying empty downloads, and removal of one-day bad prints.

After adding a strategy, run `uv run pytest`; the generic checks cover the new strategy automatically.
