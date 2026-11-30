"""US stock market (NYSE) trading days, to check that downloaded prices are up to date."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
)
from pandas.tseries.offsets import CustomBusinessDay

NEW_YORK = ZoneInfo("America/New_York")
CLOSE = time(16, 0)  # regular session close, New York time


class NYSEHolidays(AbstractHolidayCalendar):
    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=nearest_workday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


TRADING_DAY = CustomBusinessDay(calendar=NYSEHolidays())


def is_trading_day(day) -> bool:
    day = pd.Timestamp(day).normalize()
    return bool(TRADING_DAY.is_on_offset(day))


def last_completed_session(now: datetime | None = None) -> pd.Timestamp:
    """The latest trading day whose regular session has closed, as of `now` (default: now)."""
    now = (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK)
    today = pd.Timestamp(now.date())
    if is_trading_day(today):
        return today if now.time() >= CLOSE else today - TRADING_DAY
    return TRADING_DAY.rollback(today)  # weekend or holiday: the previous trading day


def stale_tickers(last_dates: pd.Series, now: datetime | None = None) -> tuple[pd.Timestamp, pd.Series]:
    """Tickers whose latest price is not the latest completed session: older (not downloaded yet)
    or newer (an unfinished intraday price). Returns (expected session, offending last dates)."""
    expected = last_completed_session(now)
    last = pd.to_datetime(last_dates).dt.normalize()
    return expected, last[last != expected]
