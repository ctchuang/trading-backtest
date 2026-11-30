from datetime import datetime

import pandas as pd
import pytest

import market_calendar as mc


def ny(text):
    return datetime.fromisoformat(text).replace(tzinfo=mc.NEW_YORK)


@pytest.mark.parametrize(
    "day, expected",
    [
        ("2026-11-27", True),  # day after Thanksgiving (half day, but open)
        ("2026-11-26", False),  # Thanksgiving
        ("2026-04-03", False),  # Good Friday 2026
        ("2026-07-03", False),  # Independence Day observed (July 4 is a Saturday)
        ("2026-06-19", False),  # Juneteenth
        ("2026-10-12", True),  # Columbus Day: a federal holiday, but the market is open
        ("2026-11-28", False),  # Saturday
    ],
)
def test_is_trading_day(day, expected):
    assert mc.is_trading_day(day) is expected


@pytest.mark.parametrize(
    "now, expected",
    [
        ("2026-11-30 12:08", "2026-11-27"),  # Monday during the session -> Friday
        ("2026-11-30 16:30", "2026-11-30"),  # Monday after the close
        ("2026-11-28 10:00", "2026-11-27"),  # Saturday
        ("2026-11-27 09:00", "2026-11-25"),  # Friday before the open; Thursday was Thanksgiving
        ("2026-12-01 00:30", "2026-11-30"),  # just after midnight
    ],
)
def test_last_completed_session(now, expected):
    assert mc.last_completed_session(ny(now)) == pd.Timestamp(expected)


def test_stale_tickers_finds_old_and_intraday_prices():
    last = pd.Series({"OK": "2026-11-27", "OLD": "2026-11-25", "LIVE": "2026-11-30"})
    expected, bad = mc.stale_tickers(last, ny("2026-11-30 12:00"))
    assert expected == pd.Timestamp("2026-11-27")
    assert sorted(bad.index) == ["LIVE", "OLD"]
