import sqlite3
from pathlib import Path

DB_PATH = Path("data/ipo_tracker.db")


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS known_isins (
                isin        TEXT PRIMARY KEY,
                first_seen  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ipo_watchlist (
                isin          TEXT PRIMARY KEY,
                symbol        TEXT NOT NULL,
                company_name  TEXT NOT NULL,
                segment       TEXT NOT NULL,   -- NSE, NSE_SME, BSE, BSE_SME
                listing_date  TEXT NOT NULL,   -- YYYY-MM-DD
                listing_high  REAL NOT NULL,
                alerted_on    TEXT DEFAULT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_ohlc (
                isin        TEXT NOT NULL,
                trade_date  TEXT NOT NULL,     -- YYYY-MM-DD
                open        REAL NOT NULL,
                high        REAL NOT NULL,
                low         REAL NOT NULL,
                close       REAL NOT NULL,
                volume      INTEGER NOT NULL,
                PRIMARY KEY (isin, trade_date)
            );
            """
        )


def load_known_isins() -> set[str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT isin FROM known_isins").fetchall()
        return {r["isin"] for r in rows}


def load_watchlist_isins() -> set[str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT isin FROM ipo_watchlist").fetchall()
        return {r["isin"] for r in rows}


def mark_alerted(isin: str, trade_date: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE ipo_watchlist SET alerted_on = ? WHERE isin = ?",
            (trade_date, isin),
        )
