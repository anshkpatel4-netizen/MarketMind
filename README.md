# MarketMind v1.1 — Streamlit + HTML/CSS + SQL

A custom-styled portfolio intelligence dashboard for an educational $100,000 paper-trading portfolio.

## Stack
- **Streamlit**: Python application framework and interactive UI
- **HTML/CSS**: custom brand styling and dashboard layout
- **SQLite + SQL**: persistent trades and daily portfolio snapshots
- **Pandas**: data processing and portfolio calculations
- **Plotly**: interactive performance chart
- **yfinance**: retrieval of daily market price history

## Run on macOS

Open Terminal in this project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

If the `streamlit` command is not found, use `python -m streamlit run app.py` as shown above.

## Database
SQLite database file: `data/marketmind.sqlite3`

Tables:
- `app_settings`: initial account settings
- `trades`: simulated buys and sells, execution prices, thesis, target and stop references
- `daily_snapshots`: one portfolio valuation per calendar day when the app runs successfully

## Current capabilities
- $100,000 starting simulated cash
- Buy and sell paper-trade recording
- Trade-thesis requirement
- Cash and position validation
- Weighted-average cost basis
- Realized and unrealized P&L
- Holdings table
- Market watchlist
- Portfolio history chart
- CSV trade-journal export
- Manual market-data refresh

## Data and accounting limitations
- Market data comes from Yahoo Finance through yfinance. It may be delayed, adjusted, incomplete, or unavailable. It is not a guaranteed real-time feed.
- The app fetches daily bars, not intraday quotes.
- Daily snapshots are recorded when the app runs. For unattended daily snapshots, deploy a separate scheduled process.
- This version uses weighted-average cost accounting and does not yet model commissions, taxes, dividends, splits, or other corporate actions.
- The app should be tested before relying on its calculations for any research conclusions.
- This is paper trading only. No brokerage integration or real-money orders exist.

## Next milestones
1. Add automated daily snapshot scheduler.
2. Add SPY benchmark-relative return series.
3. Add maximum drawdown, volatility, beta, and exposure.
4. Add unit tests for trade ledger and portfolio calculations.
5. Add configurable watchlists and a research/experiment notebook.
