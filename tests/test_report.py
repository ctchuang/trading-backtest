import pandas as pd
import pytest

import report


def results():
    rows = [
        # category, ticker, name, strat %, bh %, strat cagr, bh cagr, strat mdd, bh mdd, strat vol, bh vol, strat sharpe, bh sharpe
        ("etfs", "SPY", "SPDR S&P 500 ETF Trust", 300, 500, 7.0, 10.0, -25, -55, 12, 19, 0.70, 0.60),
        ("etfs", "EWT", "iShares MSCI Taiwan ETF", 200, 250, 8.0, 9.0, -30, -60, 18, 28, 0.50, 0.45),
        ("fx", "EURUSD=X", "Euro / US Dollar", 10, -10, 0.5, -0.5, -20, -40, 7, 10, 0.10, -0.05),
    ]
    cols = [
        "category",
        "ticker",
        "name",
        "strategy_%",
        "buy_hold_%",
        "strategy_cagr_%",
        "buy_hold_cagr_%",
        "strategy_mdd_%",
        "buy_hold_mdd_%",
        "strategy_vol_%",
        "buy_hold_vol_%",
        "strategy_sharpe",
        "buy_hold_sharpe",
    ]
    df = pd.DataFrame(rows, columns=cols)
    df["start"] = "2007-01-03"
    df["end"] = "2026-11-27"
    df["trades"] = 40
    df["in_market_%"] = 65.0
    df["beat_bh"] = df["strategy_%"] > df["buy_hold_%"]
    return df


def test_category_table_has_one_row_per_category_plus_total():
    table = report.category_table(results())
    lines = table.splitlines()
    assert len(lines) == 2 + 2 + 1  # header, separator, ETFs, FX, All
    assert lines[2].startswith("| ETFs | 2 | 2 | 0 | 7.5% / 9.5% |")
    assert lines[3].startswith("| FX | 1 | 1 | 1 |")
    assert lines[4].startswith("| **All** | **3** |")


def test_selected_table_skips_unknown_tickers_and_marks_winners():
    table = report.selected_table(results(), ["EURUSD=X", "NOPE", "SPY"])
    lines = table.splitlines()[2:]
    assert len(lines) == 2
    assert lines[0].startswith("| `EURUSD=X` | Euro / US Dollar | +10% / -10% |") and lines[0].endswith("| ✅ |")
    assert lines[1].startswith("| `SPY` | SPDR S&P 500 ETF Trust |") and lines[1].endswith("|  |")


def test_key_numbers():
    text = report.key_numbers(results())
    assert "Beat buy-and-hold on total return: **1 of 3**" in text
    assert "Lower volatility: **3 of 3**" in text
    assert "Higher Sharpe ratio: **3 of 3**" in text
    assert "`SPY` -3.0" in text


def test_excluded_line(tmp_path):
    manifest = tmp_path / "manifest.csv"
    pd.DataFrame({"ticker": ["SPY", "EWT", "EURUSD=X", "META", "BAD"], "status": ["ok", "ok", "ok", "ok", "error"]}).to_csv(
        manifest, index=False
    )
    assert report.excluded_line(results(), manifest) == (
        "3 tickers are included; not included because their data does not cover the window: `META`."
    )
    assert report.excluded_line(results(), tmp_path / "missing.csv") == ""


def test_replace_block_keeps_surrounding_text():
    text = f"intro\n{report.START_MARK}\nold\n{report.END_MARK}\noutro\n"
    assert report.replace_block(text, "new") == f"intro\n{report.START_MARK}\nnew\n{report.END_MARK}\noutro\n"
    with pytest.raises(ValueError):
        report.replace_block("no markers", "new")


def test_main_updates_readme(tmp_path):
    csv = tmp_path / "results.csv"
    results().to_csv(csv, index=False)
    readme = tmp_path / "README.md"
    readme.write_text(f"# Title\n\n{report.START_MARK}\nPLACEHOLDER\n{report.END_MARK}\n\nTail\n")
    assert report.main([str(csv), "--readme", str(readme), "--manifest", str(tmp_path / "none.csv")]) == 0
    text = readme.read_text()
    assert text.startswith("# Title") and text.endswith("Tail\n")
    assert "PLACEHOLDER" not in text
    assert "evaluated 2007-01-03 to 2026-11-27" in text
    assert "| **All** | **3** |" in text
