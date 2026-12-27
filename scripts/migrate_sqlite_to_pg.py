"""One-command SQLite -> PostgreSQL migration helper for PrintFlow Express.

Usage:
    python scripts/migrate_sqlite_to_pg.py --sqlite printflow.db --pg postgresql://user:pass@localhost:5432/printflow
"""
from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, text


PG_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS print_jobs (
        id INTEGER PRIMARY KEY,
        token TEXT UNIQUE NOT NULL,
        customer_name TEXT NOT NULL,
        customer_phone TEXT NOT NULL DEFAULT '',
        customer_email TEXT NOT NULL DEFAULT '',
        station TEXT NOT NULL DEFAULT 'Counter 1',
        notes TEXT NOT NULL DEFAULT '',
        original_filename TEXT NOT NULL,
        stored_filename TEXT NOT NULL,
        file_size INTEGER NOT NULL,
        total_pages INTEGER NOT NULL,
        selected_pages INTEGER NOT NULL,
        page_range TEXT NOT NULL DEFAULT 'all',
        copies INTEGER NOT NULL DEFAULT 1,
        color_mode TEXT NOT NULL DEFAULT 'bw',
        sides TEXT NOT NULL DEFAULT 'single',
        paper_size TEXT NOT NULL DEFAULT 'A4',
        orientation TEXT NOT NULL DEFAULT 'portrait',
        finishing TEXT NOT NULL DEFAULT 'none',
        estimated_cost DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        status TEXT NOT NULL DEFAULT 'queued',
        print_method TEXT NOT NULL DEFAULT '',
        printed_to TEXT NOT NULL DEFAULT '',
        print_error TEXT NOT NULL DEFAULT '',
        output_file TEXT NOT NULL DEFAULT '',
        priority INTEGER NOT NULL DEFAULT 0,
        payment_status TEXT NOT NULL DEFAULT 'unpaid',
        owner_admin TEXT NOT NULL DEFAULT 'admin',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS print_logs (
        id INTEGER PRIMARY KEY,
        token TEXT NOT NULL,
        event TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        printer TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS coupons (
        code TEXT PRIMARY KEY,
        discount_percent DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        discount_fixed DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        active INTEGER NOT NULL DEFAULT 1,
        usage_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS saas_users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'admin',
        parent_admin TEXT NOT NULL DEFAULT '',
        assigned_station TEXT NOT NULL DEFAULT '',
        is_active INTEGER NOT NULL DEFAULT 1,
        qr_payment_enabled INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stations (
        id INTEGER PRIMARY KEY,
        slug TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        owner_admin TEXT NOT NULL DEFAULT 'admin',
        assigned_sub_user TEXT NOT NULL DEFAULT '',
        printer_name TEXT NOT NULL DEFAULT '',
        fixed_qr_url TEXT NOT NULL DEFAULT '',
        is_active INTEGER NOT NULL DEFAULT 1,
        require_heartbeat INTEGER NOT NULL DEFAULT 0,
        last_heartbeat TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS customer_sessions (
        token TEXT PRIMARY KEY,
        customer_name TEXT NOT NULL,
        customer_phone TEXT NOT NULL DEFAULT '',
        station TEXT NOT NULL DEFAULT 'Counter 1',
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )
    """,
]

TABLES = ("settings", "print_jobs", "print_logs", "coupons", "saas_users", "stations", "customer_sessions")


def migrate(sqlite_path: Path, pg_url: str) -> dict[str, int]:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")

    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    engine = create_engine(pg_url)
    copied: dict[str, int] = {}

    try:
        with engine.begin() as pg:
            for ddl in PG_SCHEMA:
                pg.execute(text(ddl))

            existing_tables = {
                r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for table in TABLES:
                if table not in existing_tables:
                    copied[table] = 0
                    continue
                rows = src.execute(f"SELECT * FROM {table}").fetchall()
                if not rows:
                    copied[table] = 0
                    continue
                cols = list(rows[0].keys())
                col_list = ", ".join(cols)
                val_list = ", ".join(f":{c}" for c in cols)
                stmt = text(f"INSERT INTO {table} ({col_list}) VALUES ({val_list}) ON CONFLICT DO NOTHING")
                pg.execute(stmt, [dict(r) for r in rows])
                copied[table] = len(rows)
    finally:
        src.close()
        engine.dispose()

    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate PrintFlow Express SQLite data into PostgreSQL")
    parser.add_argument("--sqlite", default="printflow.db", help="Path to SQLite database")
    parser.add_argument("--pg", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL SQLAlchemy URL")
    args = parser.parse_args()
    if not args.pg:
        parser.error("Provide --pg postgresql://... or set DATABASE_URL")
    counts = migrate(Path(args.sqlite), args.pg)
    for tbl, cnt in counts.items():
        print(f"  {tbl}: {cnt} row(s)")
    print("Migration complete!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
