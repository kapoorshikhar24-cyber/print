"""Storage stats, safe file cleanup, and online SQLite backup helpers."""
from __future__ import annotations

import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def backup_sqlite_db(db_path: Path, backup_dir: Path, keep_last: int = 10) -> dict[str, Any]:
    """Create a safe online SQLite backup and prune old backup snapshots."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"printflow_backup_{ts}.db"

    src_conn = sqlite3.connect(db_path)
    dst_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    backups = sorted(backup_dir.glob("printflow_backup_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    pruned = 0
    for old in backups[max(1, keep_last):]:
        try:
            old.unlink(missing_ok=True)
            pruned += 1
        except OSError:
            pass

    return {
        "ok": True,
        "backup_file": dest.name,
        "bytes": dest.stat().st_size if dest.exists() else 0,
        "pruned": pruned,
    }


def disk_free_info(path: Path) -> dict[str, int]:
    try:
        usage = shutil.disk_usage(path)
        return {"total": usage.total, "used": usage.used, "free": usage.free}
    except OSError:
        return {"total": 0, "used": 0, "free": 0}
