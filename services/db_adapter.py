"""Unified Database Adapter: Neon PostgreSQL (via DATABASE_URL) with seamless SQLite fallback.

When DATABASE_URL or POSTGRES_URL is set (e.g. Vercel + Neon PostgreSQL), all
queries automatically run against PostgreSQL with SSL, translating SQLite `?`
placeholders and minor DDL/UPSERT syntax transparently.

When unset (local Windows PC, portable EXE, pytest), standard SQLite is used.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence


def get_database_url() -> str:
    """Return PostgreSQL URL from common Vercel / Neon / Marketplace environment variables."""
    preferred = (
        "DATABASE_URL",
        "POSTGRES_URL",
        "POSTGRES_PRISMA_URL",
        "NEON_DATABASE_URL",
        "DATABASE_URL_UNPOOLED",
        "POSTGRES_URL_NON_POOLING",
        "POSTGRES_URL_NO_SSL",
    )
    for var in preferred:
        val = (os.environ.get(var) or "").strip()
        if val.startswith("postgres://"):
            return "postgresql://" + val[len("postgres://"):]
        if val.startswith("postgresql://"):
            return val
    # Fallback: detect any prefixed Neon/Marketplace env var (e.g. PRINT_DATABASE_URL)
    for k, v in os.environ.items():
        if any(tok in k.upper() for tok in ("DATABASE_URL", "POSTGRES_URL")):
            val = (v or "").strip()
            if val.startswith("postgres://"):
                return "postgresql://" + val[len("postgres://"):]
            if val.startswith("postgresql://"):
                return val
    return ""


def is_postgres() -> bool:
    return bool(get_database_url())


def _translate_qmarks(sql: str) -> str:
    """Convert SQLite `?` parameter placeholders to PostgreSQL `%s` safely."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql_for_postgres(sql: str) -> tuple[str, bool]:
    """Translate SQLite-flavored SQL into Neon PostgreSQL syntax.

    Returns (translated_sql, is_pragma_table_info).
    """
    raw = (sql or "").strip()
    m_pragma = re.fullmatch(r"PRAGMA\s+table_info\((['\"]?)([A-Za-z0-9_]+)\1\)\s*;?", raw, flags=re.IGNORECASE)
    if m_pragma:
        tbl = m_pragma.group(2).lower()
        return (
            "SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type, "
            "CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull, "
            "column_default AS dflt_value, 0 AS pk "
            "FROM information_schema.columns "
            f"WHERE table_schema = 'public' AND table_name = '{tbl}' "
            "ORDER BY ordinal_position",
            True,
        )

    # DDL translations
    s = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "SERIAL PRIMARY KEY", sql, flags=re.IGNORECASE)
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s, flags=re.IGNORECASE)

    # INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)
    if re.search(r"INSERT\s+OR\s+IGNORE\s+INTO\s+", s, flags=re.IGNORECASE):
        s = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO\s+", "INSERT INTO ", s, flags=re.IGNORECASE)
        if "ON CONFLICT" not in s.upper():
            s = s.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

    s = _translate_qmarks(s)
    return s, False


class PgRow:
    """SQLite-Row-compatible wrapper supporting both index (row[0]) and key (row['col']) access."""

    def __init__(self, columns: Sequence[str], values: Sequence[Any]):
        self._cols = tuple(columns)
        self._vals = tuple(values)
        self._map = {c: v for c, v in zip(self._cols, self._vals)}

    def __getitem__(self, key: int | str) -> Any:
        if isinstance(key, int):
            return self._vals[key]
        return self._map[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)

    def keys(self) -> list[str]:
        return list(self._cols)

    def __iter__(self):
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)


class PgCursor:
    def __init__(self, cur: Any):
        self._cur = cur

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cur, "rowcount", 0) or 0)

    def _wrap(self, row: Any) -> PgRow | None:
        if row is None:
            return None
        desc = getattr(self._cur, "description", None) or []
        cols = [d.name if hasattr(d, "name") else d[0] for d in desc]
        return PgRow(cols, row)

    def fetchone(self) -> PgRow | None:
        return self._wrap(self._cur.fetchone())

    def fetchall(self) -> list[PgRow]:
        desc = getattr(self._cur, "description", None) or []
        cols = [d.name if hasattr(d, "name") else d[0] for d in desc]
        return [PgRow(cols, r) for r in self._cur.fetchall()]


class PgConnection:
    """Drop-in subset of sqlite3.Connection backed by Neon PostgreSQL (psycopg v3)."""

    row_factory = None

    def __init__(self, conn: Any):
        self._conn = conn

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> PgCursor:
        pg_sql, _ = translate_sql_for_postgres(sql)
        cur = self._conn.cursor()
        try:
            if params is None:
                cur.execute(pg_sql)
            else:
                cur.execute(pg_sql, tuple(params))
        except Exception as exc:
            # Handle simultaneous cold-start CREATE TABLE IF NOT EXISTS race in Postgres
            msg = str(exc)
            if "CREATE TABLE IF NOT EXISTS" in pg_sql.upper() and ("pg_type_typname_nsp_index" in msg or "already exists" in msg):
                self._conn.rollback()
                return PgCursor(self._conn.cursor())
            raise
        return PgCursor(cur)

    def executescript(self, script: str) -> None:
        for stmt in script.split(";"):
            clean = stmt.strip()
            if clean:
                self.execute(clean)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def connect_db(sqlite_path: Path) -> Any:
    """Return a Neon PostgreSQL connection when DATABASE_URL is configured, else SQLite."""
    url = get_database_url()
    if url:
        import psycopg
        conn = psycopg.connect(url)
        return PgConnection(conn)
    conn = sqlite3.connect(sqlite_path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_job_files_table(sqlite_path: Path) -> None:
    """Create shared job_files table so uploaded PDFs survive across Vercel serverless instances."""
    conn = connect_db(sqlite_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_files (
            stored_filename TEXT PRIMARY KEY,
            data_b64 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def store_file_in_db(db: Any, stored_filename: str, data: bytes) -> None:
    """Persist PDF bytes (up to 4 MB) in shared DB (Neon PostgreSQL / SQLite)."""
    import base64
    from datetime import datetime, timezone
    if not data or len(data) > 5 * 1024 * 1024:
        return
    b64 = base64.b64encode(data).decode("ascii")
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO job_files (stored_filename, data_b64, size_bytes, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(stored_filename) DO UPDATE SET data_b64 = excluded.data_b64, size_bytes = excluded.size_bytes
        """,
        (stored_filename, b64, len(data), now),
    )


def load_file_from_db(db: Any, stored_filename: str) -> bytes | None:
    """Load persisted PDF bytes from shared DB when missing from ephemeral /tmp disk."""
    import base64
    row = db.execute("SELECT data_b64 FROM job_files WHERE stored_filename = ?", (stored_filename,)).fetchone()
    if row is None or not row["data_b64"]:
        return None
    try:
        return base64.b64decode(row["data_b64"])
    except Exception:
        return None
