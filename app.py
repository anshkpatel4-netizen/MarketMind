from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import sqlite3

import pandas as pd
import plotly.express as px
import streamlit as st
import yfinance as yf

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "data" / "marketmind.sqlite3"
STARTING_CASH = 100_000.0
WATCHLIST = ["SPY", "QQQ", "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "TSLA", "META"]

st.set_page_config(
    page_title="MarketMind | Portfolio Intelligence",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------- Design system: custom CSS layered over Streamlit ----------
def load_css() -> None:
    css_path = BASE_DIR / "assets" / "style.css"
    st.markdown(f"<style>{css_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


# ---------- SQL database ----------
def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db() -> None:
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS app_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS trades (
            trade_id INTEGER PRIMARY KEY AUTOINCREMENT,
            executed_at TEXT NOT NULL,
            ticker TEXT NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('BUY', 'SELL')),
            shares REAL NOT NULL CHECK(shares > 0),
            execution_price REAL NOT NULL CHECK(execution_price > 0),
            thesis TEXT NOT NULL,
            target_price REAL,
            stop_price REAL,
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS daily_snapshots (
            snapshot_date TEXT PRIMARY KEY,
            cash REAL NOT NULL,
            holdings_value REAL NOT NULL,
            portfolio_value REAL NOT NULL,
            spy_close REAL,
            data_timestamp TEXT NOT NULL
        );
        """)
        con.execute(
            "INSERT OR IGNORE INTO app_settings(setting_key, setting_value) VALUES (?, ?)",
            ("starting_cash", str(STARTING_CASH)),
        )


def read_trades() -> pd.DataFrame:
    with db() as con:
        return pd.read_sql_query(
            "SELECT * FROM trades ORDER BY executed_at, trade_id", con
        )


def read_snapshots() -> pd.DataFrame:
    with db() as con:
        return pd.read_sql_query(
            "SELECT * FROM daily_snapshots ORDER BY snapshot_date", con
        )


# ---------- Market data ----------
@st.cache_data(ttl=60 * 30, show_spinner=False)
def fetch_daily_closes(symbols: tuple[str, ...]) -> tuple[dict[str, float], str | None]:
    try:
        data = yf.download(
            tickers=list(symbols),
            period="10d",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=True,
        )
        if data.empty or "Close" not in data:
            return {}, None

        close = data["Close"]
        if isinstance(close, pd.Series):
            close = close.to_frame()

        result: dict[str, float] = {}
        for symbol in symbols:
            if symbol in close.columns:
                series = close[symbol].dropna()
                if not series.empty:
                    result[symbol] = float(series.iloc[-1])

        timestamp = str(close.dropna(how="all").index[-1]) if not close.dropna(how="all").empty else None
        return result, timestamp
    except Exception:
        return {}, None


# ---------- Portfolio ledger ----------
def replay_ledger(trades: pd.DataFrame) -> tuple[float, dict[str, dict[str, float]], float]:
    """Replay trade history using weighted-average cost and realized P&L."""
    cash = STARTING_CASH
    positions: dict[str, dict[str, float]] = {}
    realized_pnl = 0.0

    if trades.empty:
        return cash, positions, realized_pnl

    for row in trades.itertuples(index=False):
        ticker = row.ticker
        qty = float(row.shares)
        price = float(row.execution_price)
        pos = positions.setdefault(ticker, {"shares": 0.0, "avg_cost": 0.0})

        if row.side == "BUY":
            old_qty = pos["shares"]
            new_qty = old_qty + qty
            pos["avg_cost"] = ((old_qty * pos["avg_cost"]) + (qty * price)) / new_qty
            pos["shares"] = new_qty
            cash -= qty * price
        else:
            realized_pnl += qty * (price - pos["avg_cost"])
            pos["shares"] -= qty
            cash += qty * price
            if abs(pos["shares"]) < 1e-8:
                pos["shares"] = 0.0
                pos["avg_cost"] = 0.0

    positions = {symbol: pos for symbol, pos in positions.items() if pos["shares"] > 1e-8}
    return cash, positions, realized_pnl


def portfolio_view(trades: pd.DataFrame, prices: dict[str, float]):
    cash, positions, realized = replay_ledger(trades)
    rows = []
    holdings_value = 0.0
    priced_value_complete = True

    for ticker, pos in sorted(positions.items()):
        latest = prices.get(ticker)
        market_value = pos["shares"] * latest if latest is not None else None
        if market_value is None:
            priced_value_complete = False
        else:
            holdings_value += market_value
        unrealized = (
            pos["shares"] * (latest - pos["avg_cost"])
            if latest is not None else None
        )
        rows.append({
            "Ticker": ticker,
            "Shares": pos["shares"],
            "Average cost": pos["avg_cost"],
            "Latest close": latest,
            "Market value": market_value,
            "Unrealized P&L": unrealized,
        })

    portfolio_value = cash + holdings_value if priced_value_complete else None
    unrealized_total = sum(
        row["Unrealized P&L"] for row in rows
        if row["Unrealized P&L"] is not None
    )
    return cash, rows, holdings_value, portfolio_value, realized, unrealized_total, priced_value_complete


def validate_trade(trades: pd.DataFrame, ticker: str, side: str, shares: float, price: float) -> str | None:
    if not ticker or len(ticker) > 10 or not ticker.replace(".", "").replace("-", "").isalnum():
        return "Enter a valid ticker symbol."
    if shares <= 0 or price <= 0:
        return "Shares and execution price must be greater than zero."

    cash, positions, _ = replay_ledger(trades)
    held = positions.get(ticker, {}).get("shares", 0.0)

    if side == "BUY" and shares * price > cash + 1e-6:
        return f"Insufficient simulated cash. Available cash: ${cash:,.2f}."
    if side == "SELL" and shares > held + 1e-8:
        return f"You hold {held:g} shares of {ticker}; you cannot sell {shares:g}."
    return None


def record_snapshot(cash, holdings_value, portfolio_value, spy_price, data_timestamp):
    if portfolio_value is None:
        return
    with db() as con:
        con.execute("""
            INSERT OR REPLACE INTO daily_snapshots
            (snapshot_date, cash, holdings_value, portfolio_value, spy_close, data_timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            date.today().isoformat(), cash, holdings_value, portfolio_value,
            spy_price, f"{data_timestamp or 'Unknown'} | captured {datetime.now().isoformat(timespec='seconds')}"
        ))


# ---------- UI ----------
load_css()
init_db()

with st.sidebar:
    st.markdown('<div class="brand-lockup"><div class="brand-mark">M</div><div><div class="brand-name">MARKETMIND</div><div class="brand-sub">PORTFOLIO INTELLIGENCE</div></div></div>', unsafe_allow_html=True)
    st.markdown("---")
    page = st.radio(
        "WORKSPACE",
        ["Overview", "Holdings", "Paper Trading", "Trade Journal", "Market Watch"],
        label_visibility="visible",
    )
    st.markdown("---")
    st.markdown('<div class="sidebar-label">ACCOUNT MODE</div><div class="mode-pill">● SIMULATION ONLY</div>', unsafe_allow_html=True)
    if st.button("↻ Refresh market data", use_container_width=True):
        fetch_daily_closes.clear()
        st.rerun()
    st.caption("Prices are daily market data, not guaranteed real-time quotes.")
    st.markdown("---")
    st.caption("MarketMind v1.1 · Educational research project")

trades = read_trades()
portfolio_tickers = sorted(trades["ticker"].unique().tolist()) if not trades.empty else []
symbols = tuple(sorted(set(WATCHLIST + portfolio_tickers)))
with st.spinner("Synchronizing latest available daily closes..."):
    prices, market_timestamp = fetch_daily_closes(symbols)

cash, holdings, holdings_value, portfolio_value, realized_pnl, unrealized_pnl, fully_priced = portfolio_view(trades, prices)
spy_price = prices.get("SPY")
record_snapshot(cash, holdings_value, portfolio_value, spy_price, market_timestamp)

# Header
st.markdown(
    '<div class="topline"><div><div class="eyebrow">QUANTITATIVE RESEARCH WORKSPACE</div>'
    '<h1>Portfolio <span>Intelligence</span></h1><div class="subhead">Track simulated capital. Measure performance. Learn from the data.</div></div>'
    '<div class="live-chip">● PAPER TRADING</div></div>',
    unsafe_allow_html=True,
)

if not fully_priced:
    st.warning("At least one holding has no available market price. Portfolio value is temporarily incomplete rather than guessing a price.")

if page == "Overview":
    st.markdown('<div class="section-heading">PORTFOLIO SNAPSHOT</div>', unsafe_allow_html=True)
    if portfolio_value is None:
        value_text, return_text, return_pct = "Unavailable", "Unavailable", None
    else:
        total_return = portfolio_value - STARTING_CASH
        return_pct = total_return / STARTING_CASH * 100
        value_text = f"${portfolio_value:,.2f}"
        return_text = f"${total_return:+,.2f} ({return_pct:+.2f}%)"

    cols = st.columns(4)
    metrics = [
        ("TOTAL PORTFOLIO VALUE", value_text, "Starting capital: $100,000"),
        ("AVAILABLE CASH", f"${cash:,.2f}", "Uninvested simulated cash"),
        ("INVESTED VALUE", f"${holdings_value:,.2f}", "Based on latest available closes"),
        ("OPEN POSITIONS", str(len(holdings)), "Distinct assets currently held"),
    ]
    for col, (label, value, note) in zip(cols, metrics):
        with col:
            st.markdown(f'<div class="metric-card"><div class="metric-label">{label}</div><div class="metric-value">{value}</div><div class="metric-note">{note}</div></div>', unsafe_allow_html=True)

    col_left, col_right = st.columns([1.65, 1])
    with col_left:
        st.markdown('<div class="panel-title">PORTFOLIO VALUE HISTORY</div>', unsafe_allow_html=True)
        history = read_snapshots()
        if not history.empty:
            fig = px.line(history, x="snapshot_date", y="portfolio_value", markers=True)
            fig.add_hline(y=STARTING_CASH, line_dash="dot", line_color="#A3FF12")
            fig.update_traces(line_color="#A3FF12", line_width=3, marker_size=7)
            fig.update_layout(
                template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)", margin=dict(l=10, r=10, t=15, b=10),
                xaxis_title="", yaxis_title="Portfolio value ($)",
                font=dict(color="#A1A1AA"), showlegend=False,
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.markdown('<div class="empty-state">Your performance chart will appear after the first successful daily snapshot.</div>', unsafe_allow_html=True)
        st.caption("Snapshots are recorded when the dashboard runs. A scheduled job is needed for unattended daily capture.")
    with col_right:
        st.markdown('<div class="panel-title">PERFORMANCE METRICS</div>', unsafe_allow_html=True)
        metrics2 = [
            ("Total return", return_text),
            ("Realized P&L", f"${realized_pnl:+,.2f}"),
            ("Unrealized P&L", f"${unrealized_pnl:+,.2f}"),
            ("Benchmark", "SPY price available" if spy_price is not None else "SPY data unavailable"),
        ]
        for label, value in metrics2:
            st.markdown(f'<div class="metric-row"><span>{label}</span><strong>{value}</strong></div>', unsafe_allow_html=True)
        st.markdown('<div class="risk-note"><strong>Risk analytics coming next</strong><br/>Drawdown, volatility, beta and SPY-relative returns will be added after the daily history engine is expanded.</div>', unsafe_allow_html=True)

    st.markdown('<div class="section-heading">CURRENT HOLDINGS</div>', unsafe_allow_html=True)
    if holdings:
        st.dataframe(pd.DataFrame(holdings), use_container_width=True, hide_index=True)
    else:
        st.markdown('<div class="empty-state">No open positions. Your portfolio is currently 100% simulated cash.</div>', unsafe_allow_html=True)

elif page == "Holdings":
    st.markdown('<div class="section-heading">OPEN POSITIONS</div>', unsafe_allow_html=True)
    if holdings:
        st.dataframe(pd.DataFrame(holdings), use_container_width=True, hide_index=True)
    else:
        st.markdown('<div class="empty-state">No holdings yet. Record a simulated purchase in Paper Trading.</div>', unsafe_allow_html=True)
    st.caption("Market values use the latest available adjusted daily close. Unavailable prices are left blank.")

elif page == "Paper Trading":
    st.markdown('<div class="section-heading">SIMULATED ORDER TICKET</div>', unsafe_allow_html=True)
    st.markdown('<div class="risk-note">Before recording a trade, write down the reason for entering. The app checks available cash and shares held. No real orders are placed.</div>', unsafe_allow_html=True)
    with st.form("trade_ticket", clear_on_submit=True):
        a, b, c = st.columns(3)
        ticker = a.text_input("Ticker symbol", "NVDA").strip().upper()
        side = b.selectbox("Trade direction", ["BUY", "SELL"])
        shares = c.number_input("Shares", min_value=0.0001, value=1.0, step=1.0, format="%.4f")
        d, e = st.columns(2)
        suggested = float(prices.get(ticker, 1.0)) if ticker in prices else 1.0
        execution_price = d.number_input("Simulated execution price ($)", min_value=0.01, value=max(0.01, suggested), step=0.01)
        target_price = e.number_input("Target reference ($, optional)", min_value=0.0, value=0.0, step=0.5)
        stop_price = st.number_input("Stop reference ($, optional)", min_value=0.0, value=0.0, step=0.5)
        thesis = st.text_area("Trade thesis (required)", placeholder="What evidence supports this simulated trade? What would prove your idea wrong?")
        notes = st.text_input("Additional notes (optional)")
        submitted = st.form_submit_button("Record simulated trade", use_container_width=True)
    if submitted:
        error = validate_trade(trades, ticker, side, shares, execution_price)
        if not thesis.strip():
            st.error("A trade thesis is required before recording the trade.")
        elif error:
            st.error(error)
        else:
            with db() as con:
                con.execute("""
                    INSERT INTO trades
                    (executed_at, ticker, side, shares, execution_price, thesis, target_price, stop_price, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    datetime.now().isoformat(timespec="seconds"), ticker, side,
                    shares, execution_price, thesis.strip(),
                    target_price or None, stop_price or None, notes
                ))
            st.success(f"Recorded simulated {side} of {shares:g} {ticker}.")
            st.rerun()

elif page == "Trade Journal":
    st.markdown('<div class="section-heading">RESEARCH & TRADE LOG</div>', unsafe_allow_html=True)
    if trades.empty:
        st.markdown('<div class="empty-state">Your trade journal is empty. Every simulated trade will be stored in the SQL database.</div>', unsafe_allow_html=True)
    else:
        journal = trades.copy()
        journal["executed_at"] = pd.to_datetime(journal["executed_at"]).dt.strftime("%Y-%m-%d %H:%M")
        st.dataframe(journal, use_container_width=True, hide_index=True)
        st.download_button(
            "Download trade journal CSV",
            trades.to_csv(index=False).encode("utf-8"),
            "marketmind_trade_journal.csv",
            "text/csv",
        )

elif page == "Market Watch":
    st.markdown('<div class="section-heading">MARKET WATCHLIST</div>', unsafe_allow_html=True)
    watch = pd.DataFrame([
        {"Ticker": symbol, "Latest available close ($)": prices.get(symbol)}
        for symbol in WATCHLIST
    ])
    st.dataframe(watch, use_container_width=True, hide_index=True)
    st.caption(f"Latest daily-bar timestamp returned by provider: {market_timestamp or 'Unavailable'}. Data may be delayed and is not guaranteed real-time.")

st.markdown('<div class="footer">MARKETMIND · DATA-DRIVEN LEARNING · SIMULATED PORTFOLIO ONLY</div>', unsafe_allow_html=True)
