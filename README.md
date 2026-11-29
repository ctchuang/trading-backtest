# trading-backtest

Rule-based trading backtests: simulate trading rules on historical **daily closing prices** (US stocks, ETFs, indices, FX, commodities), see how much each rule makes or loses over the full history, and compare it with buy-and-hold. No real orders are placed.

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
| `download.py` | Downloads daily closes from Yahoo Finance |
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
uv run download.py --tickers AAPL GC=F ^TWII
uv run download.py --start 2000-01-01
```

The ticker list lives in `tickers.yaml`; edit it to add or remove tickers. Output goes to `data/` (ignored by git):

| File | Contents |
|---|---|
| `data/<category>/<ticker>.csv` | `date, close, adj_close` |
| `data/closes_<category>.csv` | Wide table of `adj_close` for every ticker in the category |
| `data/manifest.csv` | Row count, first/last date and status for each ticker |

In file names, `^` becomes `IDX_` and `=` becomes `_` (e.g. `^GSPC` → `IDX_GSPC.csv`, `GC=F` → `GC_F.csv`).

Loading:

```python
from load import load_close, load_category
spy = load_close("SPY")            # adj_close by default
gold = load_close("GC=F", adjusted=False)
fx = load_category("fx")
```

## Data source and caveats

- Data comes from Yahoo Finance (via `yfinance`): free, but an unofficial API that occasionally changes format or rate-limits. Failed tickers are listed in `manifest.csv`; re-run them individually.
- **adj_close**: adjusted for dividends and splits for stocks and ETFs. Use it for backtests, otherwise ex-dividend dates create false signals. For indices, FX and futures, adj_close equals close.
- **Commodities are continuous futures contracts** (`GC=F` etc.). Prices can jump at rollover and are not spot prices. For long-run spot prices consider FRED (e.g. `DCOILWTICO` for crude oil).
- **Survivorship bias**: free sources only cover companies that are still listed; delisted stocks are missing.
- FX quoting: `JPY=X` is yen per US dollar; `EURUSD=X` is US dollars per euro.
- Trading calendars differ across tickers (holidays, time zones), so the wide tables contain NaNs; handle them as needed.

## Backtesting

```bash
uv run backtest.py                                  # default strategy sma_band, all downloaded tickers
uv run backtest.py --strategy sma_band              # pick a strategy
uv run backtest.py --tickers SPY QQQ ^TWII          # specific tickers
uv run backtest.py --category etfs indices          # specific categories
uv run backtest.py --param window=200 --param band=0.02 --param days=5   # override strategy parameters
uv run backtest.py --list                           # list available strategies
uv run backtest.py --out results.csv                # save results to CSV
```

### Backtest rules

- Daily closes only; `adj_close` for stocks and ETFs.
- A signal generated after day t's close is filled at the **close of trading day t+1**.
- Long or flat only: no shorting, no leverage; always all in or all out.
- Zero trading costs and no slippage; cash earns no interest while flat.
- Buy-and-hold is measured over the **same period**: from the strategy's first signal (once indicators have warmed up) to the last day.
- Tickers with too little data to produce any signal are skipped.
- Volatility and Sharpe use daily returns annualized with 252 trading days. While flat, the strategy's daily return is 0, which lowers its volatility.

### Output columns

| Column | Meaning |
|---|---|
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

### Example results: `sma_band` (default parameters)

`uv run backtest.py` on all 60 tickers under `data/`, with data through 2026-11-27. Each ticker uses its own full history. Zero costs, long only.

Each metric cell shows **strategy / buy-and-hold**.

**By category** (medians):

| Category | Tickers | Strategy profitable | Beat buy-and-hold | CAGR | Max drawdown | Volatility | Sharpe | Higher Sharpe | Time in market |
|---|---|---|---|---|---|---|---|---|---|
| US stocks | 12 | 12 | 1 | 13.2% / 20.2% | -62% / -69% | 22% / 32% | 0.63 / 0.72 | 2 | 70% |
| ETFs | 14 | 14 | 2 | 5.1% / 7.4% | -36% / -62% | 15% / 22% | 0.43 / 0.42 | 10 | 67% |
| Indices | 11 | 10 | 3 | 5.7% / 6.2% | -42% / -72% | 14% / 21% | 0.50 / 0.42 | 7 | 67% |
| FX | 9 | 6 | 6 | 0.5% / -0.4% | -22% / -48% | 7% / 10% | 0.13 / 0.01 | 6 | 51% |
| Commodity futures | 14 | 9 | 2 | 1.7% / 4.6% | -66% / -73% | 24% / 32% | 0.20 / 0.32 | 2 | 54% |
| **All** | **60** | **51** | **14** | **4.6% / 6.4%** | **-47% / -67%** | **17% / 23%** | **0.39 / 0.41** | **27** |  |

**Selected tickers**:

| Ticker | Period | Total return | CAGR | Max drawdown | Volatility | Sharpe | Trades | Beat |
|---|---|---|---|---|---|---|---|---|
| `SPY` | 1993–2026 | +1,219% / +2,735% | 8.1% / 10.6% | -31% / -55% | 12% / 19% | 0.69 / 0.63 | 70 |  |
| `QQQ` | 1999–2026 | +786% / +1,161% | 8.4% / 9.8% | -55% / -83% | 18% / 27% | 0.54 / 0.48 | 70 |  |
| `^GSPC` | 1928–2026 | +22,492% / +37,342% | 5.7% / 6.2% | -54% / -86% | 13% / 19% | 0.50 / 0.41 | 206 |  |
| `^TWII` | 1998–2026 | +469% / +335% | 6.2% / 5.2% | -28% / -66% | 15% / 22% | 0.50 / 0.35 | 72 | ✅ |
| `000001.SS` | 1998–2026 | +566% / +194% | 6.8% / 3.8% | -44% / -72% | 16% / 23% | 0.51 / 0.28 | 68 | ✅ |
| `AAPL` | 1981–2026 | +98,332% / +437,951% | 16.4% / 20.3% | -87% / -82% | 31% / 43% | 0.64 / 0.65 | 127 |  |
| `NVDA` | 1999–2026 | +479,310% / +303,638% | 36.5% / 34.2% | -54% / -90% | 44% / 59% | 0.92 / 0.79 | 72 | ✅ |
| `MSFT` | 1986–2026 | +27,767% / +669,297% | 15.1% / 24.6% | -69% / -69% | 26% / 33% | 0.67 / 0.83 | 109 |  |
| `TLT` | 2003–2026 | +99% / +102% | 3.0% / 3.0% | -27% / -48% | 11% / 14% | 0.32 / 0.28 | 54 |  |
| `GLD` | 2005–2026 | +497% / +662% | 8.7% / 9.9% | -36% / -46% | 15% / 19% | 0.64 / 0.61 | 48 |  |
| `USO` | 2006–2026 | +83% / -67% | 3.1% / -5.4% | -71% / -98% | 23% / 38% | 0.25 / 0.04 | 59 | ✅ |
| `EURUSD=X` | 2004–2026 | +17% / -9% | 0.7% / -0.4% | -22% / -40% | 7% / 11% | 0.14 / 0.02 | 42 | ✅ |

**Observations**:

- **Returns mostly trail buy-and-hold**: only 14 of 60 tickers beat it, and the median CAGR is about 1.8 percentage points lower. Assets with long uptrends (large US stocks, US indices) lag the most; MSFT's CAGR is 9.5 points lower, because after selling the strategy often misses the early part of the rebound.
- **Risk is clearly lower**: volatility is lower than buy-and-hold for all 60 tickers (median 17% vs 23%), and max drawdown is smaller for 50 of 60, including all 14 ETFs; SPY's max drawdown goes from -55% to -31%.
- **Risk-adjusted, it is roughly a tie overall**: the strategy has the higher Sharpe ratio on 27 of 60 tickers (median 0.39 vs 0.41). It wins on most ETFs and indices (17 of 25, e.g. SPY 0.69 vs 0.63, `^GSPC` 0.50 vs 0.41) and FX (6 of 9), and loses on most individual stocks and commodity futures, where whipsaws cost more than the volatility saved.
- **Most useful in sideways or falling markets**: the winners are mostly markets without a long one-way uptrend, such as Taiwan, Shanghai, Hang Seng, crude oil (USO) and FX.
- Commodity futures are distorted by rollover jumps, and `^VIX` cannot be traded directly (the strategy loses 100%); treat both as reference only.
- None of this includes **trading costs or taxes**; real results would be worse, especially for tickers with many trades.

To reproduce: `uv run backtest.py --out results.csv` (numbers change as the data is updated).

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
- `tests/test_backtest.py`: fill timing (t+1 close), returns, max drawdown, volatility and Sharpe, zero costs, parameter parsing, and an end-to-end run of the whole command against a fake `data/` directory.

After adding a strategy, run `uv run pytest`; the generic checks cover the new strategy automatically.
