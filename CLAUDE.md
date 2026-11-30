# Project notes (for Claude Code)

- Goal: simulate rule-based trading on historical data (no real orders) and see how much a rule makes or loses.
- Use **daily closing prices** only; no intraday or minute data.
- No train/eval/test split for now.
- Example rule: buy when the close is above the 150-day SMA for 3 consecutive days, sell when it is below for 3 consecutive days. Rules will change, so keep them easy to swap in the backtester.
- Use `adj_close` for stocks/ETFs; fill at the **next trading day's close** after a signal; compare against buy-and-hold.
- Use uv for packages and running (`uv add`, `uv run`); do not use pip.
- Download data: `uv run download.py`; load it with `load.py`. The ticker list is in `tickers.yaml` (`symbol: full name`; `csindex:` prefix = China Securities Index, otherwise Yahoo).
- Equity results must include reinvested dividends: `adj_close` for stocks/ETFs, total-return indices only (no price-only indices).
- Backtest: `uv run backtest.py --strategy <name>`; strategies live in `strategies/` (interface in `strategies/__init__.py`).
- Rotation (one holding at a time, switch into every new buy signal): `uv run rotation.py`; needs a strategy with `score()`. Its README tables are generated with `uv run rotation.py --sweep window=50,125,140,150,160,175,200 --readme README.md` (rotation markers). The 'buy only while in cash' variant was removed because it did far worse. Metrics shared via `metrics.py`.
- Tests: `uv run pytest` (`tests/`, synthetic data only); lint/format: `uv run ruff check .` and `uv run ruff format .`. CI runs all three, so run them before committing.
- README result tables are generated: `uv run backtest.py --start 2007-01-01 --out results.csv` then `uv run report.py results.csv --readme README.md` (rewrites only the block between the report markers). Do not hand-edit numbers inside that block; keep hand-written observations free of numbers that go stale.
- Point-in-time universes: `uv run index_universe.py --index ndx|spx` builds the yearly Nasdaq-100 / S&P 500 top 20 from QQQ / SPY annual reports on SEC EDGAR into `data/<index>/` (needs the `SEC_USER_AGENT` env var; never hard-code a contact address; `--check` lists large holdings missing from `MAP`), then `uv run index_backtest.py --index ndx|spx --readme README.md` refreshes its README block (`<index>:start/end` markers). Multi-stock weights backtests live in `portfolio.py`. `uv run index_backtest.py --index ndx --picks point-in-time-C` shows what strategy C holds now (the only strategy offered; the name is required) and refuses prices that are not the latest completed NYSE session (`market_calendar.py`); `index_universe.py` never stores unfinished intraday prices. Presets are defined once in `index_backtest.py` (`PRESETS`, `KINDS`) and shared by the results table and `--picks`.
- Results on the 12 hand-picked stocks carry hindsight bias; prefer the point-in-time universes when judging a strategy, and check both indexes before calling a result general.
- Open ideas are tracked in the README's TODO section.
- Everything written into the repo (docs, comments, docstrings, CLI output, config descriptions) must be in English, no Chinese.
- The user chats in Traditional Chinese; reply to them in Traditional Chinese.
