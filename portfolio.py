"""Multi-asset portfolio backtests driven by target weights.

A strategy produces a date x ticker table of target weights, decided after that day's close
(NaN rows mean "no rebalance"). Each row is filled at the next trading day's close; between
fills, positions drift with prices. Weights in a row sum to at most 1; the rest is cash at 0%.

Strategies here take an optional `member` table (date x ticker, True when the ticker may be
held that day) so they can run on a universe that changes over time, such as the yearly
Nasdaq-100 or S&P 500 top 20 from index_universe.py. Rebalance days always include the days the universe
changes, so a stock that leaves the universe is sold at the next close.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from strategies import sma_band


def run_weights(closes: pd.DataFrame, weights: pd.DataFrame, start, end=None, cost: float = 0.0) -> dict:
    """Equity curve (1.0 at the start close) and turnover per year of a weights table.
    The position at the start close is the latest decision before `start` (or cash).
    `cost` is charged on traded value (0.001 = 0.1% per buy or sell)."""
    closes = closes.loc[:end] if end is not None else closes
    weights = weights.reindex(index=closes.index, columns=closes.columns)
    rets = closes.ffill().pct_change().fillna(0.0).to_numpy()
    decided = weights.notna().any(axis=1).to_numpy()
    w = weights.fillna(0.0).to_numpy()
    dates = closes.index
    i0 = dates.searchsorted(pd.Timestamp(start))
    if i0 >= len(dates) - 1:
        raise ValueError("not enough data after start")

    prior = np.flatnonzero(decided[:i0])
    vals = w[prior[-1]].copy() if len(prior) else np.zeros(len(closes.columns))
    cash = 1.0 - vals.sum()
    equity = np.empty(len(dates) - i0)
    traded_total, pending = 0.0, None
    for k, i in enumerate(range(i0, len(dates))):
        if k > 0:
            vals = vals * (1 + rets[i])
        if pending is not None:
            total = vals.sum() + cash
            traded = np.abs(total * pending - vals).sum()
            traded_total += traded / total
            total -= cost * traded
            vals, cash = total * pending, total * (1 - pending.sum())
            pending = None
        equity[k] = vals.sum() + cash
        if decided[i]:
            pending = w[i]
    eq = pd.Series(equity, index=dates[i0:])
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    return {"equity": eq, "turnover_per_year": traded_total / years if years > 0 else np.nan}


# ---- rebalance calendars ----


def period_ends(index: pd.DatetimeIndex, freq: str) -> pd.DatetimeIndex:
    """Last trading day of each week ('W') or month ('M'), or every day ('D')."""
    if freq == "D":
        return index
    s = pd.Series(index, index=index)
    if freq == "M":
        keys = [index.year, index.month]
    elif freq == "W":
        iso = index.isocalendar()
        keys = [iso.year.to_numpy(), iso.week.to_numpy()]
    else:
        raise ValueError(f"freq must be D, W or M, not {freq!r}")
    return pd.DatetimeIndex(s.groupby(keys).max().to_numpy())


def change_days(member: pd.DataFrame) -> pd.DatetimeIndex:
    """Days on which the universe membership changes."""
    changed = member.ne(member.shift(1)).any(axis=1)
    changed.iloc[0] = False
    return member.index[changed.to_numpy()]


def on_days(w: pd.DataFrame, days) -> pd.DataFrame:
    """Keep only the rows of `days`; other rows become NaN (no rebalance)."""
    out = pd.DataFrame(np.nan, index=w.index, columns=w.columns)
    days = w.index.intersection(days)
    out.loc[days] = w.loc[days]
    return out


def _member(closes: pd.DataFrame, member: pd.DataFrame | None) -> pd.DataFrame:
    m = pd.DataFrame(True, index=closes.index, columns=closes.columns) if member is None else member
    return m.reindex(index=closes.index, columns=closes.columns).fillna(False).astype(bool)


def _rebalance(closes, member, freq):
    days = period_ends(closes.index, freq)
    return days if member is None else days.union(change_days(_member(closes, member)))


def top_k(score: pd.DataFrame, eligible: pd.DataFrame, k: int) -> pd.DataFrame:
    """1/k in each of the k highest scores among eligible tickers; unfilled slots stay in cash."""
    pick = score.where(eligible).rank(axis=1, ascending=False, method="first") <= k
    return pick.astype(float) / k


# ---- strategies ----


def momentum(closes, member=None, lookback: int = 252, k: int = 1, freq: str = "W") -> pd.DataFrame:
    """Hold the k members with the best `lookback`-day return, rebalanced every `freq`."""
    score = closes / closes.shift(lookback) - 1
    eligible = _member(closes, member) & score.notna()
    return on_days(top_k(score, eligible, k), _rebalance(closes, member, freq))


def blend_momentum(closes, member=None, lookbacks=(63, 126, 252), k: int = 1, freq: str = "W") -> pd.DataFrame:
    """Like momentum(), ranked by the average percentile rank of several lookback returns
    (3, 6 and 12 months by default), so no single lookback decides."""
    m = _member(closes, member)
    ranks = [(closes / closes.shift(lb) - 1).where(m).rank(axis=1, pct=True) for lb in lookbacks]
    score = sum(ranks) / len(ranks)
    eligible = m & closes.shift(max(lookbacks)).notna()
    return on_days(top_k(score, eligible, k), _rebalance(closes, member, freq))


def equal_weight(closes, member=None, freq: str = "M") -> pd.DataFrame:
    """Equal weight in every member with a price, rebalanced every `freq`."""
    held = (_member(closes, member) & closes.notna()).astype(float)
    w = held.div(held.sum(axis=1).where(lambda n: n > 0), axis=0).fillna(0.0)
    return on_days(w, _rebalance(closes, member, freq))


def rotation(closes, member=None, start=None, window: int = 150, band: float = 0.01, days: int = 3) -> pd.DataFrame:
    """The rotation of rotation.py as weights, starting in cash at `start`: switch into every new
    sma_band buy signal among members (highest % above the SMA wins ties); go to cash on the
    holding's sell signal or when the holding leaves the universe."""
    m = _member(closes, member).to_numpy()
    sig = pd.DataFrame({t: sma_band.signals(closes[t].dropna(), window, band, days) for t in closes}).reindex(closes.index)
    score = pd.DataFrame({t: sma_band.score(closes[t].dropna(), window, band, days) for t in closes}).reindex(closes.index).to_numpy()
    state = sig.ffill().fillna(0.0)
    prev = state.shift(1).fillna(0.0)
    new_buy = ((state == 1) & (prev == 0)).to_numpy() & m
    sell = ((state == 0) & (prev == 1)).to_numpy()
    i0 = closes.index.searchsorted(pd.Timestamp(start)) if start is not None else 0
    w = np.full(closes.shape, np.nan)
    if i0 > 0:
        w[i0 - 1] = 0.0
    held = None
    for i in range(i0, len(closes)):
        buys = np.flatnonzero(new_buy[i])
        if len(buys):
            held = buys[np.nanargmax(np.where(np.isnan(score[i, buys]), -np.inf, score[i, buys]))]
        elif held is not None and (sell[i, held] or not m[i, held]):
            held = None
        w[i] = 0.0
        if held is not None:
            w[i, held] = 1.0
    return pd.DataFrame(w, index=closes.index, columns=closes.columns)
