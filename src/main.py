import argparse
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import bhavcopy
import buffer_poster
import chart
import db

IST = timezone(timedelta(hours=5, minutes=30))
PENDING_FILE = Path("data/pending_posts.json")
WINDOW_DAYS = 90
BASELINE_EXTRA_DAYS = 35  # Looks 35 days earlier to separate old stocks from new IPOs


def today_ist() -> date:
    return datetime.now(IST).date()


def ingest_day(target_date: date, is_baseline: bool = False, is_backfill: bool = False) -> bool:
    df = bhavcopy.fetch_combined_day(target_date)
    if df.empty:
        return False

    t_str = target_date.isoformat()
    known = db.load_known_isins()
    watchlist = db.load_watchlist_isins()

    with db.get_conn() as conn:
        for row in df.itertuples(index=False):
            if row.isin not in known:
                conn.execute(
                    "INSERT OR IGNORE INTO known_isins (isin, first_seen) VALUES (?, ?)",
                    (row.isin, t_str),
                )
                known.add(row.isin)

                if not is_baseline:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO ipo_watchlist
                        (isin, symbol, company_name, segment, listing_date, listing_high)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (row.isin, row.symbol, row.company_name, row.segment, t_str, row.high),
                    )
                    watchlist.add(row.isin)

            if row.isin in watchlist:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO daily_ohlc
                    (isin, trade_date, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (row.isin, t_str, row.open, row.high, row.low, row.close, row.volume),
                )

        if is_backfill and not is_baseline:
            conn.execute(
                """
                UPDATE ipo_watchlist
                SET alerted_on = ?
                WHERE alerted_on IS NULL
                  AND listing_date < ?
                  AND isin IN (
                      SELECT o.isin FROM daily_ohlc o
                      JOIN ipo_watchlist w ON o.isin = w.isin
                      WHERE o.trade_date = ? AND o.close > w.listing_high
                  )
                """,
                (t_str, t_str, t_str),
            )

    print(f"[{t_str}] Ingested {len(df)} stocks (baseline={is_baseline}).")
    return True


def run_backfill():
    end_dt = today_ist()
    start_dt = end_dt - timedelta(days=WINDOW_DAYS + BASELINE_EXTRA_DAYS)
    active_cutoff = end_dt - timedelta(days=WINDOW_DAYS)

    print(f"Starting one-time backfill from {start_dt} to {end_dt}...")
    cur = start_dt
    while cur <= end_dt:
        if cur.weekday() < 5:
            is_baseline = cur < active_cutoff
            ingest_day(cur, is_baseline=is_baseline, is_backfill=True)
            time.sleep(0.3)
        cur += timedelta(days=1)

    with db.get_conn() as conn:
        total_ipos = conn.execute("SELECT COUNT(*) FROM ipo_watchlist").fetchone()[0]
        active_unalerted = conn.execute(
            "SELECT COUNT(*) FROM ipo_watchlist WHERE alerted_on IS NULL AND listing_date >= ?",
            (active_cutoff.isoformat(),),
        ).fetchone()[0]
    print(f"Backfill complete! Found {total_ipos} recent IPOs ({active_unalerted} watching for breakout).")


def run_daily_scan():
    t_date = today_ist()
    if not ingest_day(t_date, is_baseline=False, is_backfill=False):
        print(f"[{t_date}] No Bhavcopy available today (holiday or not published yet).")
        PENDING_FILE.write_text("[]")
        return

    t_str = t_date.isoformat()
    cutoff = (t_date - timedelta(days=WINDOW_DAYS)).isoformat()

    query = """
    SELECT
        w.isin, w.symbol, w.company_name, w.segment,
        w.listing_date, w.listing_high,
        o.trade_date, o.open, o.high, o.low, o.close, o.volume
    FROM ipo_watchlist w
    JOIN daily_ohlc o
      ON w.isin = o.isin AND o.trade_date = ?
    WHERE w.listing_date >= ?
      AND w.listing_date < ?
      AND w.alerted_on IS NULL
      AND o.close > w.listing_high
    """
    with db.get_conn() as conn:
        signals = [dict(r) for r in conn.execute(query, (t_str, cutoff, t_str)).fetchall()]

    pending = []
    for sig in signals:
        chart_path = chart.generate_breakout_chart(sig)
        pending.append({"signal": sig, "chart_path": chart_path.as_posix()})
        print(f"Breakout detected: {sig['symbol']} ({sig['segment']}) -> {chart_path}")

    PENDING_FILE.write_text(json.dumps(pending, indent=2))
    print(f"Total breakouts queued today: {len(pending)}")


def run_test_tweet():
    """Creates a sample candlestick chart and queues 1 test post for Buffer/X."""
    import mplfinance as mpf
    import pandas as pd

    dates = pd.bdate_range(end=today_ist(), periods=12)
    sample_ohlc = [
        (140.0, 150.0, 136.0, 145.0, 180000),  # Listing day (LDH = 150)
        (144.0, 147.0, 138.0, 140.0, 95000),
        (140.0, 143.0, 134.0, 136.0, 72000),
        (136.0, 139.0, 131.0, 133.0, 64000),
        (133.0, 138.0, 132.0, 137.0, 58000),
        (137.0, 141.0, 135.0, 139.5, 61000),
        (139.5, 144.0, 138.0, 142.0, 75000),
        (142.0, 145.5, 140.0, 143.5, 81000),
        (143.5, 147.5, 141.5, 146.0, 90000),
        (146.0, 149.0, 144.0, 147.5, 110000),
        (147.5, 149.5, 145.5, 148.8, 125000),
        (149.5, 160.2, 149.0, 158.4, 240000),  # Breakout day
    ]
    df = pd.DataFrame(sample_ohlc, index=dates, columns=["Open", "High", "Low", "Close", "Volume"])

    ldh = 150.0
    sig = {
        "isin": "TEST_ISIN",
        "symbol": "TESTIPO",
        "company_name": "Sample Test Breakout (Delete Me)",
        "segment": "NSE_SME",
        "listing_date": dates[0].date().isoformat(),
        "listing_high": ldh,
        "trade_date": dates[-1].date().isoformat(),
        "close": 158.4,
    }

    marker_vals = [float("nan")] * (len(df) - 1) + [df["High"].iloc[-1] * 1.02]
    ap = mpf.make_addplot(marker_vals, type="scatter", markersize=90, marker="v", color="#00e676")
    mc = mpf.make_marketcolors(up="#26a69a", down="#ef5350", edge="inherit", wick="inherit", volume="in")
    style = mpf.make_mpf_style(
        base_mpf_style="nightclouds",
        marketcolors=mc,
        gridstyle=":",
        facecolor="#0e1117",
        figcolor="#0e1117",
    )

    out_path = chart.CHARTS_DIR / f"TESTIPO_{int(time.time())}.png"
    mpf.plot(
        df,
        type="candle",
        volume=True,
        style=style,
        hlines=dict(hlines=[ldh], colors=["#ffca28"], linestyle="--", linewidths=1.6),
        addplot=ap,
        title=f"TESTIPO (NSE SME) — TEST Breakout Chart\nListed: {sig['listing_date']} | LDH: Rs 150.00 | Close: Rs 158.40 (+5.60%)",
        figsize=(11, 6.5),
        tight_layout=True,
        savefig=dict(fname=str(out_path), dpi=160, bbox_inches="tight"),
    )

    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    PENDING_FILE.write_text(json.dumps([{"signal": sig, "chart_path": out_path.as_posix()}], indent=2))
    print(f"Queued test breakout chart: {out_path}")


def run_publish(dry_run: bool = False):
    if not PENDING_FILE.exists():
        print("No pending posts file found.")
        return

    pending = json.loads(PENDING_FILE.read_text())
    if not pending:
        print("No breakouts to publish today.")
        return

    remaining = []
    for item in pending:
        sig = item["signal"]
        chart_path = item["chart_path"]
        if dry_run:
            print(f"[DRY RUN] Would post to X:\n{buffer_poster.format_post_text(sig)}\nChart: {chart_path}\n---")
            continue

        try:
            post_id = buffer_poster.post_via_buffer(sig, chart_path)
            db.mark_alerted(sig["isin"], sig["trade_date"])
            print(f"Published {sig['symbol']} via Buffer! Post ID: {post_id}")
            time.sleep(2)
        except Exception as e:
            print(f"Failed to publish {sig['symbol']}: {e}")
            remaining.append(item)

    PENDING_FILE.write_text(json.dumps(remaining, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channels", action="store_true")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--test-tweet", action="store_true")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    db.init_db()
    if args.channels:
        buffer_poster.list_buffer_channels()
    elif args.backfill:
        run_backfill()
    elif args.scan:
        run_daily_scan()
    elif args.test_tweet:
        run_test_tweet()
    elif args.publish:
        run_publish(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
