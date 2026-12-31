from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import pandas as pd
import mplfinance as mpf
from db import get_conn

CHARTS_DIR = Path("charts")
CHARTS_DIR.mkdir(exist_ok=True)


def generate_breakout_chart(signal: dict) -> Path:
    with get_conn() as conn:
        df = pd.read_sql_query(
            """
            SELECT trade_date, open, high, low, close, volume
            FROM daily_ohlc
            WHERE isin = ?
            ORDER BY trade_date ASC
            """,
            conn,
            params=(signal["isin"],),
        )

    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df.set_index("trade_date", inplace=True)
    df.columns = ["Open", "High", "Low", "Close", "Volume"]

    ldh = signal["listing_high"]
    pct_above = ((signal["close"] - ldh) / ldh) * 100

    # Green arrow highlighting the breakout candle
    marker_vals = [float("nan")] * (len(df) - 1) + [df["High"].iloc[-1] * 1.02]
    ap = mpf.make_addplot(
        marker_vals, type="scatter", markersize=90, marker="v", color="#00e676"
    )

    mc = mpf.make_marketcolors(
        up="#26a69a", down="#ef5350", edge="inherit", wick="inherit", volume="in"
    )
    style = mpf.make_mpf_style(
        base_mpf_style="nightclouds",
        marketcolors=mc,
        gridstyle=":",
        facecolor="#0e1117",
        figcolor="#0e1117",
    )

    seg_label = signal["segment"].replace("_", " ")
    title = (
        f"{signal['symbol']} ({seg_label}) — IPO Listing Day High Breakout\n"
        f"Listed: {signal['listing_date']} | LDH: Rs {ldh:,.2f} | "
        f"Close: Rs {signal['close']:,.2f} (+{pct_above:.2f}%)"
    )

    safe_sym = "".join(ch for ch in signal["symbol"] if ch.isalnum() or ch in "-_")
    out_path = CHARTS_DIR / f"{safe_sym}_{signal['trade_date']}.png"

    mpf.plot(
        df,
        type="candle",
        volume=True,
        style=style,
        hlines=dict(hlines=[ldh], colors=["#ffca28"], linestyle="--", linewidths=1.6),
        addplot=ap,
        title=title,
        figsize=(11, 6.5),
        tight_layout=True,
        savefig=dict(fname=str(out_path), dpi=160, bbox_inches="tight"),
    )
    return out_path
