# trading-backtest

規則式交易回測練習。第一步：下載歷史**日收盤價**（美股、ETF、指數、匯率、商品）。

## 安裝

需要 [uv](https://docs.astral.sh/uv/)（`brew install uv` 或 `curl -LsSf https://astral.sh/uv/install.sh | sh`）。

```bash
uv sync
```

## 下載資料

```bash
uv run download.py                          # 全部標的、全部歷史
uv run download.py --category fx commodities
uv run download.py --tickers AAPL GC=F ^TWII
uv run download.py --start 2000-01-01
```

標的清單在 `tickers.yaml`，直接改就能增減。結果寫到 `data/`（預設不進 git）：

| 檔案 | 內容 |
|---|---|
| `data/<類別>/<代號>.csv` | `date, close, adj_close` |
| `data/closes_<類別>.csv` | 該類別所有代號的 `adj_close` 寬表 |
| `data/manifest.csv` | 每個代號的筆數、起訖日、成功與否 |

檔名中 `^` 改成 `IDX_`、`=` 改成 `_`（例：`^GSPC` → `IDX_GSPC.csv`，`GC=F` → `GC_F.csv`）。

讀取：

```python
from load import load_close, load_category
spy = load_close("SPY")            # 預設 adj_close
gold = load_close("GC=F", adjusted=False)
fx = load_category("fx")
```

## 資料來源與注意事項

- 來源是 Yahoo Finance（透過 `yfinance`），免費但非官方 API，偶爾會改格式或限流；失敗的代號會列在 `manifest.csv`，重跑該代號即可。
- **adj_close**：股票與 ETF 已調整配息與分割，做回測請用這欄，否則除權息會產生假訊號。指數、匯率、期貨的 adj_close 與 close 相同。
- **商品是期貨連續合約**（`GC=F` 等），換月時價格可能跳動，不是現貨價。若要長期現貨價可考慮 FRED（例如 `DCOILWTICO` 原油）。
- **倖存者偏差**：免費來源只有目前仍上市的公司，已下市的個股不會出現。
- 匯率代號 `JPY=X` 代表 1 美元兌多少日圓；`EURUSD=X` 代表 1 歐元兌多少美元。
- 各標的的交易日不同（假日、時區），寬表裡會有空值，使用時請依需求處理。
