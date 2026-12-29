from __future__ import annotations

import io
import logging
import math
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
import qrcode
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None
    ImageOps = None

try:
    from pypdf import PdfReader, PdfWriter
except ImportError:  # pragma: no cover
    PdfReader = None
    PdfWriter = None

try:
    import win32api
    import win32print
except ImportError:  # pragma: no cover
    win32api = None
    win32print = None

import config

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = config.UPLOAD_DIR
PRINTED_DIR = config.PRINTED_DIR
DB_PATH = config.DB_PATH

for _d in (UPLOAD_DIR, PRINTED_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

ALLOWED_EXTENSIONS = {"pdf"}
ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp"}
IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
VALID_STATUSES = ("queued", "printing", "ready", "completed", "cancelled")
VALID_COLOR_MODES = ("bw", "color")
VALID_SIDES = ("single", "duplex-long", "duplex-short")
VALID_PAPER_SIZES = ("A4", "A3", "Letter", "Legal")
VALID_ORIENTATIONS = ("portrait", "landscape")
VALID_FINISHING = ("none", "stapled", "spiral")

DEFAULT_SETTINGS: dict[str, Any] = {
    "shop_name": "PrintFlow Express",
    "tagline": "Scan · Upload · Preview · Print",
    "currency": "₹",
    "bw_single_rate": 2.0,
    "bw_duplex_rate": 3.0,
    "color_single_rate": 10.0,
    "color_duplex_rate": 16.0,
    "staple_fee": 5.0,
    "spiral_binding_fee": 40.0,
    "a3_multiplier": 2.0,
    "default_station": "Counter 1",
    "selected_printer": "",
    "auto_print": "1",
    "open_output_after_print": "1",
    "upi_id": "",
    "upi_name": "",
    "qr_payment_enabled": "0",
    "qr_base_url": "",
    "require_payment_before_print": "0",
    "print_mode": "server",
    "agent_key": "",
    "agent_name": "",
    "agent_last_seen": "",
    "queue_paused": "0",
    "shop_open": "1",
    "shop_closed_message": "We are currently closed. Please check back shortly.",
    "admin_username": "admin",
    "admin_pin_hash": "",
    "retention_hours": 24.0,
    "est_base_seconds": 30.0,
    "est_seconds_per_sheet": 15.0,
}

logger = logging.getLogger("printflow")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="[printflow] %(levelname)s: %(message)s")

if getattr(sys, "frozen", False):
    _bundle_dir = Path(getattr(sys, "_MEIPASS", BASE_DIR))
    app = Flask(
        __name__,
        template_folder=str(_bundle_dir / "templates"),
        static_folder=str(_bundle_dir / "static"),
    )
else:
    app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB max PDF
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if config.IS_VERCEL:
    app.config["SESSION_COOKIE_SECURE"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400  # 24h static asset cache


@app.after_request
def add_performance_and_security_headers(resp):
    """Add browser caching for static assets and standard security headers."""
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.path.startswith("/static/") and resp.status_code == 200:
        resp.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return resp


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    if "db" not in g:
        from services.db_adapter import connect_db
        g.db = connect_db(DB_PATH)
    return g.db


@app.teardown_appcontext
def close_db(_exc: BaseException | None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    from services.db_adapter import connect_db
    conn = connect_db(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS print_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            estimated_cost REAL NOT NULL DEFAULT 0.0,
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
        """
    )
    existing_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(print_jobs)").fetchall()
    }
    for col_name, col_def in (
        ("print_method", "TEXT NOT NULL DEFAULT ''"),
        ("printed_to", "TEXT NOT NULL DEFAULT ''"),
        ("print_error", "TEXT NOT NULL DEFAULT ''"),
        ("output_file", "TEXT NOT NULL DEFAULT ''"),
        ("priority", "INTEGER NOT NULL DEFAULT 0"),
        ("payment_status", "TEXT NOT NULL DEFAULT 'unpaid'"),
        ("owner_admin", "TEXT NOT NULL DEFAULT 'admin'"),
    ):
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE print_jobs ADD COLUMN {col_name} {col_def}")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS print_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT NOT NULL,
            event TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            printer TEXT NOT NULL DEFAULT '',
            method TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS customer_sessions (
            token TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL DEFAULT '',
            station TEXT NOT NULL DEFAULT 'Counter 1',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS drafts (
            id TEXT PRIMARY KEY,
            station TEXT NOT NULL DEFAULT 'Counter 1',
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            total_pages INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            (k, str(v)),
        )
    conn.commit()
    conn.close()


def get_settings() -> dict[str, Any]:
    db = get_db()
    rows = db.execute("SELECT key, value FROM settings").fetchall()
    data = dict(DEFAULT_SETTINGS)
    numeric_keys = {
        "bw_single_rate",
        "bw_duplex_rate",
        "color_single_rate",
        "color_duplex_rate",
        "staple_fee",
        "spiral_binding_fee",
        "a3_multiplier",
        "retention_hours",
        "est_base_seconds",
        "est_seconds_per_sheet",
    }
    for row in rows:
        k, v = row["key"], row["value"]
        if k in numeric_keys:
            try:
                data[k] = float(v)
            except ValueError:
                pass
        else:
            data[k] = v
    return data


# ---------------------------------------------------------------------------
# PDF, pricing, and network utilities
# ---------------------------------------------------------------------------

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def is_image_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in IMAGE_EXTENSIONS


def convert_image_to_pdf(image_stream: io.BytesIO | Any, dest_pdf: Path) -> None:
    """Convert an uploaded JPG/PNG/WEBP image into a clean single-page PDF."""
    if Image is None:
        raise ValueError("Image support requires Pillow to be installed.")
    img = Image.open(image_stream)
    if ImageOps is not None:
        img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        rgb = bg
    else:
        rgb = img.convert("RGB")
    rgb.save(dest_pdf, "PDF", resolution=150.0)


def save_uploaded_as_pdf(file_storage: Any, dest_pdf: Path) -> tuple[str, int, int]:
    """Validate and save an uploaded PDF or image as a PDF on disk.

    Returns (original_filename, file_size, total_pages).
    """
    raw_name = file_storage.filename or "document.pdf"
    safe_name = secure_filename(raw_name) or "document.pdf"
    if is_image_file(raw_name):
        try:
            convert_image_to_pdf(file_storage.stream, dest_pdf)
        except Exception as exc:
            dest_pdf.unlink(missing_ok=True)
            raise ValueError(f"Could not convert image to PDF: {exc}")
        stem = safe_name.rsplit(".", 1)[0] if "." in safe_name else safe_name
        return f"{stem}.pdf", dest_pdf.stat().st_size, 1

    header = file_storage.read(5)
    file_storage.seek(0)
    if header != b"%PDF-":
        raise ValueError("Invalid PDF file. Please upload a valid PDF or image (JPG/PNG/WEBP).")
    file_storage.save(dest_pdf)
    return safe_name, dest_pdf.stat().st_size, detect_pdf_pages(dest_pdf)


def log_print_event(
    conn: sqlite3.Connection,
    token: str,
    event: str,
    detail: str = "",
    printer: str = "",
    method: str = "",
) -> None:
    """Append an audit entry to print_logs."""
    try:
        conn.execute(
            """
            INSERT INTO print_logs (token, event, detail, printer, method, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                token,
                event,
                detail[:300],
                printer[:120],
                method[:80],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    except Exception:
        logger.debug("Could not write print log for %s", token)


# Simple in-memory login rate limiter (5 failed attempts -> 60s lockout per IP)
_login_attempts: dict[str, list[float]] = {}
_LOGIN_MAX_ATTEMPTS = 5
_LOGIN_LOCKOUT_SECONDS = 60.0


def _check_login_locked(ip: str) -> int:
    now = time.monotonic()
    recent = [t for t in _login_attempts.get(ip, []) if now - t < _LOGIN_LOCKOUT_SECONDS]
    _login_attempts[ip] = recent
    if len(recent) >= _LOGIN_MAX_ATTEMPTS:
        return max(1, int(_LOGIN_LOCKOUT_SECONDS - (now - recent[0])))
    return 0


def _record_login_failure(ip: str) -> None:
    _login_attempts.setdefault(ip, []).append(time.monotonic())


def _clear_login_failures(ip: str) -> None:
    _login_attempts.pop(ip, None)


def is_admin_pin_enabled(settings: dict[str, Any] | None = None) -> bool:
    if settings is None:
        settings = get_settings()
    return bool(str(settings.get("admin_pin_hash") or "").strip())


def is_admin_authed() -> bool:
    # Fail closed: admin panel ALWAYS requires an authenticated session.
    return is_admin_pin_enabled() and session.get("admin_authed") is True


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if is_admin_authed():
            return fn(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Admin login required."}), 401
        return redirect(url_for("admin_login"))

    return wrapper


def _dir_stats(folder: Path) -> dict[str, Any]:
    count = 0
    total_bytes = 0
    if folder.exists():
        for p in folder.iterdir():
            if p.is_file():
                count += 1
                try:
                    total_bytes += p.stat().st_size
                except OSError:
                    pass
    return {"files": count, "bytes": total_bytes}


def get_storage_stats(db: sqlite3.Connection, settings: dict[str, Any]) -> dict[str, Any]:
    uploads = _dir_stats(UPLOAD_DIR)
    printed = _dir_stats(PRINTED_DIR)
    db_bytes = DB_PATH.stat().st_size if DB_PATH.exists() else 0
    active_jobs = db.execute("SELECT COUNT(*) FROM print_jobs WHERE status IN ('queued', 'printing')").fetchone()[0]
    finished_jobs = db.execute("SELECT COUNT(*) FROM print_jobs WHERE status IN ('ready', 'completed', 'cancelled')").fetchone()[0]
    drafts_count = db.execute("SELECT COUNT(*) FROM drafts").fetchone()[0]
    return {
        "uploads": uploads,
        "printed_output": printed,
        "db_bytes": db_bytes,
        "total_bytes": uploads["bytes"] + printed["bytes"] + db_bytes,
        "active_jobs": active_jobs,
        "finished_jobs": finished_jobs,
        "drafts": drafts_count,
        "retention_hours": float(settings.get("retention_hours", 24.0)),
    }


def cleanup_old_files(
    max_age_hours: float | None = None,
    clear_finished: bool = False,
) -> dict[str, Any]:
    """Delete expired drafts, old finished jobs, and orphaned files."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    removed_jobs = 0
    removed_drafts = 0
    removed_files = 0
    freed_bytes = 0

    def _rm_file(path: Path) -> None:
        nonlocal removed_files, freed_bytes
        try:
            if path.exists() and path.is_file():
                sz = path.stat().st_size
                path.unlink(missing_ok=True)
                removed_files += 1
                freed_bytes += sz
        except OSError:
            pass

    try:
        now = datetime.now(timezone.utc)
        if max_age_hours is None:
            row = conn.execute("SELECT value FROM settings WHERE key = 'retention_hours'").fetchone()
            try:
                max_age_hours = float(row["value"]) if row else 24.0
            except (TypeError, ValueError):
                max_age_hours = 24.0

        # 1. Expired drafts (> 2 hours old)
        draft_cutoff = (now - timedelta(hours=2)).isoformat()
        old_drafts = conn.execute("SELECT * FROM drafts WHERE created_at < ?", (draft_cutoff,)).fetchall()
        for d in old_drafts:
            _rm_file((UPLOAD_DIR / d["stored_filename"]).resolve())
            conn.execute("DELETE FROM drafts WHERE id = ?", (d["id"],))
            removed_drafts += 1

        # 2. Old finished jobs or explicit clear_finished
        jobs_to_delete: list[sqlite3.Row] = []
        if clear_finished:
            jobs_to_delete = conn.execute(
                "SELECT * FROM print_jobs WHERE status IN ('completed', 'cancelled')"
            ).fetchall()
        elif max_age_hours > 0:
            cutoff = (now - timedelta(hours=max_age_hours)).isoformat()
            jobs_to_delete = conn.execute(
                "SELECT * FROM print_jobs WHERE status IN ('ready', 'completed', 'cancelled') AND updated_at < ?",
                (cutoff,),
            ).fetchall()

        for j in jobs_to_delete:
            _rm_file((UPLOAD_DIR / j["stored_filename"]).resolve())
            if j["output_file"]:
                out_p = Path(j["output_file"]).resolve()
                if out_p.parent == PRINTED_DIR.resolve():
                    _rm_file(out_p)
            conn.execute("DELETE FROM print_jobs WHERE id = ?", (j["id"],))
            removed_jobs += 1

        conn.commit()

        # 3. Orphaned files in uploads/ and printed_output/
        live_uploads = {
            r[0] for r in conn.execute("SELECT stored_filename FROM print_jobs").fetchall()
        } | {
            r[0] for r in conn.execute("SELECT stored_filename FROM drafts").fetchall()
        }
        for p in UPLOAD_DIR.iterdir():
            if p.is_file() and p.name not in live_uploads:
                age_sec = time.time() - p.stat().st_mtime
                if age_sec > 300:  # Leave fresh temp files alone
                    _rm_file(p)

        live_outputs = {
            Path(r[0]).name
            for r in conn.execute("SELECT output_file FROM print_jobs WHERE output_file != ''").fetchall()
        }
        for p in PRINTED_DIR.iterdir():
            if p.is_file() and p.name not in live_outputs:
                _rm_file(p)

        if removed_jobs or removed_drafts or removed_files:
            log_print_event(
                conn,
                "SYSTEM",
                "cleanup",
                f"Removed {removed_jobs} job(s), {removed_drafts} draft(s), {removed_files} file(s) ({round(freed_bytes / 1024, 1)} KB freed)",
            )
            conn.commit()
    finally:
        conn.close()

    return {
        "removed_jobs": removed_jobs,
        "removed_drafts": removed_drafts,
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
    }


def detect_pdf_pages(file_path: Path) -> int:
    if PdfReader is None:
        return 1
    try:
        reader = PdfReader(str(file_path))
        if reader.is_encrypted:
            return 1
        return max(1, len(reader.pages))
    except Exception:
        return 1


def parse_page_range(range_str: str, total_pages: int) -> tuple[str, int]:
    """Parse a page range string like '1-3, 5' and return (normalized_str, page_count)."""
    cleaned = (range_str or "").strip().lower()
    if not cleaned or cleaned == "all":
        return "all", total_pages

    pages: set[int] = set()
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    if not parts:
        raise ValueError("Invalid page range format.")

    for part in parts:
        m_single = re.fullmatch(r"(\d+)", part)
        m_range = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m_single:
            p = int(m_single.group(1))
            if p < 1 or p > total_pages:
                raise ValueError(f"Page {p} is out of range (1–{total_pages}).")
            pages.add(p)
        elif m_range:
            start, end = int(m_range.group(1)), int(m_range.group(2))
            if start < 1 or end < 1 or start > end or end > total_pages:
                raise ValueError(f"Range '{part}' is out of bounds (1–{total_pages}).")
            pages.update(range(start, end + 1))
        else:
            raise ValueError(f"Invalid page token '{part}'. Use formats like '1-3, 5'.")

    if not pages:
        raise ValueError("No valid pages selected.")
    return cleaned, len(pages)


def calculate_cost(
    selected_pages: int,
    copies: int,
    color_mode: str,
    sides: str,
    paper_size: str,
    finishing: str,
    settings: dict[str, Any],
) -> dict[str, float]:
    size_mult = float(settings["a3_multiplier"]) if paper_size == "A3" else 1.0
    is_duplex = sides in ("duplex-long", "duplex-short")

    if color_mode == "color":
        sheet_rate = float(settings["color_duplex_rate" if is_duplex else "color_single_rate"])
    else:
        sheet_rate = float(settings["bw_duplex_rate" if is_duplex else "bw_single_rate"])

    if is_duplex:
        full_pairs = selected_pages // 2
        remainder = selected_pages % 2
        single_rate = float(settings["color_single_rate" if color_mode == "color" else "bw_single_rate"])
        per_copy_print = (full_pairs * sheet_rate + remainder * single_rate) * size_mult
        sheets_per_copy = math.ceil(selected_pages / 2)
    else:
        per_copy_print = selected_pages * sheet_rate * size_mult
        sheets_per_copy = selected_pages

    finishing_fee = 0.0
    if finishing == "stapled":
        finishing_fee = float(settings["staple_fee"]) * copies
    elif finishing == "spiral":
        finishing_fee = float(settings["spiral_binding_fee"]) * copies

    print_subtotal = round(per_copy_print * copies, 2)
    total = round(print_subtotal + finishing_fee, 2)
    return {
        "sheets_per_copy": sheets_per_copy,
        "total_sheets": sheets_per_copy * copies,
        "print_subtotal": print_subtotal,
        "finishing_fee": round(finishing_fee, 2),
        "total": total,
    }


def generate_token(db: sqlite3.Connection) -> str:
    for _ in range(20):
        num = secrets.randbelow(9000) + 1000
        token = f"PQ-{num}"
        exists = db.execute("SELECT 1 FROM print_jobs WHERE token = ?", (token,)).fetchone()
        if not exists:
            return token
    return f"PQ-{uuid.uuid4().hex[:6].upper()}"


def get_lan_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


def has_qt_pdf_printer() -> bool:
    try:
        import importlib.util
        return (
            (BASE_DIR / "qt_print.py").is_file()
            and importlib.util.find_spec("PySide6") is not None
        )
    except Exception:
        return False


def get_printer_health(printer_name: str = "") -> dict[str, Any]:
    """Query live Windows print spooler status for the selected/default printer."""
    target = (printer_name or "").strip()
    if win32print is not None:
        try:
            if not target:
                target = win32print.GetDefaultPrinter()
        except Exception:
            target = ""
        if not target:
            return {"ok": False, "state": "offline", "label": "No printer found", "printer": "", "jobs_in_spooler": 0}
        handle = None
        try:
            handle = win32print.OpenPrinter(target)
            info = win32print.GetPrinter(handle, 2)
            status_bits = int(info.get("Status", 0) or 0)
            attrs = int(info.get("Attributes", 0) or 0)
            jobs_count = int(info.get("cJobs", 0) or 0)
            is_work_offline = bool(attrs & getattr(win32print, "PRINTER_ATTRIBUTE_WORK_OFFLINE", 0x00000400))

            if status_bits & getattr(win32print, "PRINTER_STATUS_PAPER_OUT", 0x00000010):
                state, label = "error", "Paper Out"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PAPER_JAM", 0x00000008):
                state, label = "error", "Paper Jam"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_DOOR_OPEN", 0x00400000):
                state, label = "error", "Door Open"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_ERROR", 0x00000002):
                state, label = "error", "Printer Error"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_NO_TONER", 0x00040000):
                state, label = "error", "No Toner / Ink"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_OFFLINE", 0x00000080) or is_work_offline:
                state, label = "offline", "Offline"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PAUSED", 0x00000001):
                state, label = "warning", "Paused"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PRINTING", 0x00000400) or jobs_count > 0:
                state, label = "busy", f"Printing ({jobs_count} in spooler)"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_TONER_LOW", 0x00020000):
                state, label = "warning", "Toner Low"
            else:
                state, label = "online", "Online · Ready"
            return {
                "ok": state in ("online", "busy", "warning"),
                "state": state,
                "label": label,
                "printer": target,
                "jobs_in_spooler": jobs_count,
                "status_code": status_bits,
            }
        except Exception as exc:
            return {"ok": False, "state": "offline", "label": f"Unavailable ({exc})"[:60], "printer": target, "jobs_in_spooler": 0}
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass
    return {"ok": True, "state": "online", "label": "Ready (non-Windows)", "printer": target or "Default", "jobs_in_spooler": 0}


def list_system_printers() -> dict[str, Any]:
    """Return installed printers and the current default printer."""
    default_printer = ""
    printers: list[str] = []

    if win32print is not None:
        try:
            default_printer = win32print.GetDefaultPrinter()
        except Exception:
            default_printer = ""
        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            printers = sorted({p[2] for p in win32print.EnumPrinters(flags) if p and len(p) > 2})
        except Exception:
            printers = []
    elif shutil.which("lpstat"):
        try:
            out = subprocess.check_output(["lpstat", "-a"], text=True, timeout=3)
            printers = [line.split()[0] for line in out.splitlines() if line.strip()]
            d_out = subprocess.check_output(["lpstat", "-d"], text=True, timeout=3)
            if ":" in d_out:
                default_printer = d_out.split(":", 1)[1].strip()
        except Exception:
            pass

    sumatra_path = find_sumatra_pdf()
    qt_ok = has_qt_pdf_printer()
    has_lp = shutil.which("lp") is not None
    engine_ready = bool(sumatra_path or qt_ok or has_lp)
    engine_warning = ""
    if not engine_ready:
        engine_warning = (
            "No silent PDF print engine found on this PC. Install SumatraPDF "
            "(or place portable SumatraPDF.exe inside the 'tools\\' folder) for reliable silent printing."
        )

    return {
        "default_printer": default_printer,
        "printers": printers,
        "platform": sys.platform,
        "sumatra_installed": sumatra_path is not None,
        "sumatra_path": sumatra_path or "",
        "qt_pdf_available": qt_ok,
        "print_engine_ready": engine_ready,
        "print_engine_warning": engine_warning,
    }


def find_sumatra_pdf() -> str | None:
    """Locate SumatraPDF executable on Windows (checks bundled tools\\ folder first)."""
    if sys.platform != "win32":
        return None
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        str(BASE_DIR / "tools" / "SumatraPDF.exe"),
        str(BASE_DIR / "tools" / "SumatraPDF-32.exe"),
        str(BASE_DIR / "SumatraPDF.exe"),
        str(BASE_DIR / "SumatraPDF-32.exe"),
        shutil.which("SumatraPDF.exe"),
        str(Path(local_app) / "SumatraPDF" / "SumatraPDF.exe") if local_app else None,
        r"C:\Program Files\SumatraPDF\SumatraPDF.exe",
        r"C:\Program Files (x86)\SumatraPDF\SumatraPDF.exe",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None


def _expand_page_indices(range_str: str, total_pages: int) -> list[int]:
    cleaned = (range_str or "").strip().lower()
    if not cleaned or cleaned == "all":
        return list(range(total_pages))
    indices: set[int] = set()
    for part in (p.strip() for p in cleaned.split(",") if p.strip()):
        if "-" in part:
            a_s, b_s = part.split("-", 1)
            for p in range(int(a_s.strip()), int(b_s.strip()) + 1):
                if 1 <= p <= total_pages:
                    indices.add(p - 1)
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= total_pages:
                indices.add(p - 1)
    return sorted(indices) or list(range(total_pages))


def prepare_print_file(source_path: Path, page_range: str, total_pages: int) -> tuple[Path, bool]:
    """If a custom page range is requested, write a temporary subset PDF."""
    cleaned = (page_range or "").strip().lower()
    if not cleaned or cleaned == "all" or PdfReader is None or PdfWriter is None:
        return source_path, False

    indices = _expand_page_indices(cleaned, total_pages)
    if len(indices) == total_pages:
        return source_path, False

    reader = PdfReader(str(source_path))
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    tmp_path = UPLOAD_DIR / f"_print_{uuid.uuid4().hex}.pdf"
    with tmp_path.open("wb") as fh:
        writer.write(fh)
    return tmp_path, True


def is_virtual_file_printer(name: str) -> bool:
    """Return True for printers that normally open a Windows Save As dialog."""
    low = (name or "").strip().lower()
    if not low:
        return False
    markers = (
        "print to pdf",
        "xps document writer",
        "save as pdf",
        "pdfcreator",
        "foxit pdf",
        "cutepdf",
        "dopdf",
        "pdf writer",
    )
    return any(m in low for m in markers)


def wait_for_spooler_completion(printer_name: str, timeout: float = 180.0) -> bool:
    """Wait until the Windows print spooler confirms there are no active/pending jobs."""
    if sys.platform != "win32" or win32print is None or not printer_name:
        return True
    deadline = time.monotonic() + max(5.0, timeout)
    idle_streak = 0
    while time.monotonic() < deadline:
        handle = None
        try:
            handle = win32print.OpenPrinter(printer_name)
            jobs = win32print.EnumJobs(handle, 0, -1, 1)
            if not jobs:
                idle_streak += 1
                if idle_streak >= 2:
                    return True
            else:
                idle_streak = 0
        except Exception:
            return True
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass
        time.sleep(0.5)
    return False


def dispatch_print_job(job_row: sqlite3.Row, printer_name: str = "") -> dict[str, Any]:
    """Trigger the OS print command and WAIT until the print is confirmed completed."""
    source_path = (UPLOAD_DIR / job_row["stored_filename"]).resolve()
    if not source_path.exists():
        return {"ok": False, "error": "PDF file not found on disk."}

    target_printer = (printer_name or "").strip()
    if not target_printer and win32print is not None:
        try:
            target_printer = win32print.GetDefaultPrinter()
        except Exception:
            target_printer = ""

    print_path, is_temp = prepare_print_file(
        source_path,
        job_row["page_range"],
        int(job_row["total_pages"]),
    )

    copies = max(1, int(job_row["copies"]))
    color_mode = job_row["color_mode"]
    sides = job_row["sides"]
    orientation = job_row["orientation"]

    def _cleanup_temp() -> None:
        if is_temp and print_path.exists():
            try:
                print_path.unlink(missing_ok=True)
            except Exception:
                pass

    # Prepare automatic output path for virtual PDF/XPS printers (eliminates Save As dialog)
    output_file_arg = ""
    if is_virtual_file_printer(target_printer):
        safe_orig = secure_filename(job_row["original_filename"]) or "document.pdf"
        if not safe_orig.lower().endswith(".pdf"):
            safe_orig += ".pdf"
        PRINTED_DIR.mkdir(parents=True, exist_ok=True)
        output_file_arg = str((PRINTED_DIR / f"{job_row['token']}_{safe_orig}").resolve())

    # 1. Native silent printing via PySide6 QtPdf + QPrinter when using a virtual PDF/XPS printer
    #    (supports setOutputFileName to completely bypass Windows "Save Print Output As" dialog)
    def _run_qt_pdf() -> dict[str, Any]:
        import json as _json

        if getattr(sys, "frozen", False):
            cmd_prefix = [sys.executable, "--qt-print"]
        else:
            qt_script = str(BASE_DIR / "qt_print.py")
            cmd_prefix = [sys.executable, qt_script]
        cmd = [
            *cmd_prefix,
            "--file",
            str(print_path),
            "--printer",
            target_printer,
            "--copies",
            str(copies),
            "--color",
            color_mode,
            "--sides",
            sides,
            "--paper",
            job_row["paper_size"],
            "--orientation",
            orientation,
            "--wait-spooler",
        ]
        if output_file_arg:
            cmd.extend(["--output", output_file_arg])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            stdout = (proc.stdout or "").strip()
            last_line = stdout.splitlines()[-1] if stdout else ""
            parsed = _json.loads(last_line) if last_line.startswith("{") else {}
            if proc.returncode == 0 and parsed.get("ok"):
                out_saved = parsed.get("output_file") or ""
                confirmed = bool(parsed.get("confirmed", True))
                return {
                    "ok": True,
                    "confirmed": confirmed,
                    "method": "QtPdf Direct Print",
                    "printer": parsed.get("printer") or target_printer or "System Default",
                    "output_file": out_saved,
                    "pages": parsed.get("pages"),
                    "copies": parsed.get("copies"),
                    "message": (
                        f"Saved directly to {Path(out_saved).name} (no Save As dialog)."
                        if out_saved
                        else f"Confirmed printed {parsed.get('pages', 1)} page(s) × {copies} on {parsed.get('printer') or target_printer or 'default printer'}."
                    ),
                }
            return {
                "ok": False,
                "fallback": "browser_print",
                "preview_url": url_for("serve_job_file", token=job_row["token"]),
                "error": parsed.get("error") or (proc.stderr or "QtPdf print failed.").strip()[:200],
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "fallback": "browser_print",
                "preview_url": url_for("serve_job_file", token=job_row["token"]),
                "error": f"Printer '{target_printer or 'System Default'}' timed out waiting for completion.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "fallback": "browser_print",
                "preview_url": url_for("serve_job_file", token=job_row["token"]),
                "error": f"QtPdf print failed: {exc}",
            }
        finally:
            _cleanup_temp()

    # For virtual PDF/XPS printers, always use QtPdf first so we bypass the Save As dialog
    if output_file_arg and has_qt_pdf_printer():
        return _run_qt_pdf()

    # 2. Silent exact printing via SumatraPDF (if installed on Windows)
    sumatra = find_sumatra_pdf()
    if sumatra:
        ps_parts = [f"{copies}x"]
        ps_parts.append("color" if color_mode == "color" else "monochrome")
        if sides == "duplex-long":
            ps_parts.append("duplexlong")
        elif sides == "duplex-short":
            ps_parts.append("duplexshort")
        else:
            ps_parts.append("simplex")
        ps_parts.append(orientation if orientation in ("portrait", "landscape") else "portrait")
        ps_parts.append("fit")

        cmd = [sumatra, "-silent"]
        if target_printer:
            cmd.extend(["-print-to", target_printer])
        else:
            cmd.append("-print-to-default")
        cmd.extend(["-print-settings", ",".join(ps_parts), str(print_path)])
        try:
            proc = subprocess.run(cmd, timeout=180)
            if proc.returncode != 0:
                return {"ok": False, "error": f"SumatraPDF exited with code {proc.returncode}."}
            confirmed = wait_for_spooler_completion(target_printer, timeout=180.0)
            return {
                "ok": True,
                "confirmed": confirmed,
                "method": "SumatraPDF (silent)",
                "printer": target_printer or "System Default",
                "output_file": "",
                "settings": ",".join(ps_parts),
                "message": f"Confirmed printed on {target_printer or 'default printer'}.",
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "SumatraPDF timed out waiting for print completion."}
        except Exception as exc:
            return {"ok": False, "error": f"SumatraPDF failed: {exc}"}
        finally:
            _cleanup_temp()

    # 3. Native silent printing via PySide6 QtPdf + QPrinter (works without Adobe/SumatraPDF!)
    if has_qt_pdf_printer():
        return _run_qt_pdf()

    # 4. Native Windows print command via ShellExecute (when a PDF handler registers 'printto')
    if sys.platform == "win32" and win32api is not None:
        try:
            for _ in range(copies):
                if target_printer:
                    win32api.ShellExecute(0, "printto", str(print_path), f'"{target_printer}"', ".", 0)
                else:
                    win32api.ShellExecute(0, "print", str(print_path), None, ".", 0)
            confirmed = wait_for_spooler_completion(target_printer, timeout=180.0)
            return {
                "ok": True,
                "confirmed": confirmed,
                "method": "Windows ShellExecute",
                "printer": target_printer or "System Default",
                "output_file": "",
                "copies_dispatched": copies,
                "message": f"Triggered and completed Windows print on {target_printer or 'default printer'}.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "fallback": "browser_print",
                "preview_url": url_for("serve_job_file", token=job_row["token"]),
                "error": (
                    "No silent PDF print engine found. Install SumatraPDF "
                    "(or copy portable SumatraPDF.exe into the 'tools\\' folder), "
                    f"then click Retry. (Windows detail: {exc})"
                ),
            }

    # 3. CUPS fallback (macOS / Linux)
    lp_bin = shutil.which("lp")
    if lp_bin:
        cmd = [lp_bin, "-n", str(copies)]
        if target_printer:
            cmd.extend(["-d", target_printer])
        if sides in ("duplex-long", "duplex-short"):
            cmd.extend(["-o", "sides=two-sided-long-edge" if sides == "duplex-long" else "sides=two-sided-short-edge"])
        cmd.append(str(print_path))
        try:
            subprocess.run(cmd, check=True, timeout=10)
            return {
                "ok": True,
                "method": "CUPS lp",
                "printer": target_printer or "System Default",
                "message": f"Sent to {target_printer or 'default printer'} via lp.",
            }
        except Exception as exc:
            return {"ok": False, "error": f"lp command failed: {exc}"}
        finally:
            _cleanup_temp()

    _cleanup_temp()
    return {"ok": False, "error": "No supported print handler found on this computer."}


def estimate_job_seconds(row: sqlite3.Row, settings: dict[str, Any]) -> int:
    """Estimate how long a print job takes based on sheets, copies, and configured printer speed."""
    base = float(settings.get("est_base_seconds", 30.0))
    per_sheet = float(settings.get("est_seconds_per_sheet", 15.0))
    selected = int(row["selected_pages"] or 1)
    copies = int(row["copies"] or 1)
    is_duplex = row["sides"] in ("duplex-long", "duplex-short")
    sheets = math.ceil(selected / 2) if is_duplex else selected
    total_sheets = max(1, sheets * copies)
    color_factor = 1.35 if row["color_mode"] == "color" else 1.0
    return int(round(base + total_sheets * per_sheet * color_factor))


def format_eta_range(seconds: int) -> str:
    """Return a friendly range like '2–3 min' or '< 1 min'."""
    if seconds <= 0:
        return "Starting now"
    if seconds < 45:
        return "< 1 min"
    low_min = max(1, math.floor(seconds / 60))
    high_min = max(low_min + 1, math.ceil((seconds + 45) / 60))
    return f"{low_min}–{high_min} min"


def compute_queue_metadata(db: sqlite3.Connection, settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Calculate live per-shop queue position, ETA seconds, and clear delay reasons (FIFO)."""
    rows = db.execute(
        """
        SELECT * FROM print_jobs
        WHERE status IN ('printing', 'queued')
        ORDER BY CASE WHEN status = 'printing' THEN 0 ELSE 1 END, priority DESC, id ASC
        """
    ).fetchall()

    now_utc = datetime.now(timezone.utc)
    meta: dict[str, dict[str, Any]] = {}
    cumulative_by_shop: dict[str, int] = {}
    pos_by_shop: dict[str, int] = {}

    for row in rows:
        est = estimate_job_seconds(row, settings)
        token = row["token"]
        shop_key = str((row["owner_admin"] if "owner_admin" in row.keys() else "") or "").strip().lower()
        print_err = str((row["print_error"] if "print_error" in row.keys() else "") or "").strip()
        if shop_key not in cumulative_by_shop:
            cumulative_by_shop[shop_key] = 0
            pos_by_shop[shop_key] = 0

        if row["status"] == "printing":
            try:
                started = datetime.fromisoformat(row["updated_at"])
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                elapsed = max(0, int((now_utc - started).total_seconds()))
            except Exception:
                elapsed = 0
            raw_rem = est - elapsed
            remaining = max(0, raw_rem)
            overdue = raw_rem <= 0
            if print_err:
                reason = f"Printer issue: {print_err}"
            elif overdue:
                reason = "Taking longer than estimated — waiting for printer spooler to confirm completion."
            else:
                reason = ""
            meta[token] = {
                "queue_position": 0,
                "eta_seconds": remaining,
                "eta_label": "finishing up" if overdue else format_eta_range(remaining),
                "job_est_seconds": est,
                "eta_overdue": overdue,
                "eta_reason": reason,
            }
            cumulative_by_shop[shop_key] += max(0, remaining)
        else:
            pos_by_shop[shop_key] += 1
            pos = pos_by_shop[shop_key]
            eta = max(0, cumulative_by_shop[shop_key])
            overdue = eta == 0
            if print_err:
                reason = f"Printer issue: {print_err}"
            elif pos == 1 and eta == 0:
                reason = "Next in line — waiting for the shop PC/print agent to pick up your job."
            elif pos > 1:
                reason = f"{pos - 1} job(s) ahead of you in this shop's queue."
            else:
                reason = ""
            meta[token] = {
                "queue_position": pos,
                "eta_seconds": eta,
                "eta_label": "starting soon" if overdue else format_eta_range(eta),
                "job_est_seconds": est,
                "eta_overdue": overdue,
                "eta_reason": reason,
            }
            cumulative_by_shop[shop_key] += est

    return meta


def serialize_job(row: sqlite3.Row, queue_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "token": row["token"],
        "customer_name": row["customer_name"],
        "customer_phone": row["customer_phone"],
        "customer_email": row["customer_email"],
        "station": row["station"],
        "notes": row["notes"],
        "original_filename": row["original_filename"],
        "file_size": row["file_size"],
        "total_pages": row["total_pages"],
        "selected_pages": row["selected_pages"],
        "page_range": row["page_range"],
        "copies": row["copies"],
        "color_mode": row["color_mode"],
        "sides": row["sides"],
        "paper_size": row["paper_size"],
        "orientation": row["orientation"],
        "finishing": row["finishing"],
        "estimated_cost": row["estimated_cost"],
        "status": row["status"],
        "print_method": row["print_method"] if "print_method" in row.keys() else "",
        "printed_to": row["printed_to"] if "printed_to" in row.keys() else "",
        "print_error": row["print_error"] if "print_error" in row.keys() else "",
        "output_file": row["output_file"] if "output_file" in row.keys() else "",
        "priority": int(row["priority"]) if "priority" in row.keys() else 0,
        "payment_status": row["payment_status"] if "payment_status" in row.keys() else "unpaid",
        "owner_admin": row["owner_admin"] if "owner_admin" in row.keys() else "admin",
        "output_url": (
            url_for("serve_job_output", token=row["token"])
            if ("output_file" in row.keys() and row["output_file"] and Path(row["output_file"]).exists())
            else ""
        ),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "preview_url": url_for("serve_job_file", token=row["token"]),
        "download_url": url_for("serve_job_file", token=row["token"], download=1),
        "status_url": url_for("status_page", token=row["token"]),
    }
    if queue_meta:
        data.update(queue_meta)
    else:
        data.update({"queue_position": None, "eta_seconds": 0, "eta_label": ""})
    return data


# Sequential background print queue worker so jobs print one at a time
_queue_lock = threading.Lock()
_queue_wake = threading.Event()
_worker_started = False


def _run_print_queue_worker() -> None:
    """Strictly sequential print worker.

    Only ONE job is dispatched to the printer at a time. The worker waits until
    dispatch_print_job() confirms printing has actually completed (output PDF
    written for virtual PDF printers, and Windows spooler queue cleared for
    physical printers) before marking the job 'ready' and picking the next job.
    """
    last_cleanup = 0.0
    while True:
        _queue_wake.wait(timeout=2.0)
        _queue_wake.clear()
        if time.monotonic() - last_cleanup > 3600.0:
            last_cleanup = time.monotonic()
            try:
                cleanup_old_files()
            except Exception as exc:
                logger.warning("Scheduled cleanup error: %s", exc)
        while True:
            with _queue_lock:
                conn = None
                try:
                    conn = sqlite3.connect(DB_PATH)
                    conn.row_factory = sqlite3.Row
                    settings_rows = conn.execute("SELECT key, value FROM settings").fetchall()
                    s = dict(DEFAULT_SETTINGS)
                    for r in settings_rows:
                        k, v = r["key"], r["value"]
                        if k in ("est_base_seconds", "est_seconds_per_sheet", "retention_hours"):
                            try:
                                s[k] = float(v)
                            except ValueError:
                                pass
                        else:
                            s[k] = v

                    if str(s.get("auto_print", "1")) != "1" or str(s.get("queue_paused", "0")) == "1":
                        break

                    # In 'agent' mode, the remote designated print-station PC claims jobs via /api/agent/next
                    if str(s.get("print_mode", "server")) == "agent":
                        break

                    # If another job is currently marked 'printing' (e.g. manual Print button),
                    # wait for it to finish before selecting the next queued job.
                    active = conn.execute(
                        "SELECT token FROM print_jobs WHERE status = 'printing' ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                    if active is not None:
                        break

                    pay_clause = "AND payment_status = 'paid' " if str(s.get("require_payment_before_print", "0")) == "1" else ""
                    next_job = conn.execute(
                        f"SELECT * FROM print_jobs WHERE status = 'queued' AND print_error = '' {pay_clause}"
                        "ORDER BY priority DESC, id ASC LIMIT 1"
                    ).fetchone()
                    if next_job is None:
                        break

                    token = next_job["token"]
                    now = datetime.now(timezone.utc).isoformat()
                    conn.execute(
                        "UPDATE print_jobs SET status = 'printing', print_error = '', updated_at = ? WHERE token = ?",
                        (now, token),
                    )
                    log_print_event(conn, token, "printing", "Dispatched to printer", str(s.get("selected_printer", "")))
                    conn.commit()
                    logger.info("Printing job %s (waiting for completion confirmation)...", token)

                    # Release DB connection while blocking on the actual print completion
                    conn.close()
                    conn = None

                    with app.app_context():
                        res = dispatch_print_job(next_job, str(s.get("selected_printer", "")))

                    conn = sqlite3.connect(DB_PATH)
                    conn.row_factory = sqlite3.Row
                    done_at = datetime.now(timezone.utc).isoformat()
                    if res.get("ok") and res.get("confirmed", True):
                        conn.execute(
                            """
                            UPDATE print_jobs
                            SET status = 'ready',
                                print_method = ?,
                                printed_to = ?,
                                output_file = ?,
                                print_error = '',
                                updated_at = ?
                            WHERE token = ?
                            """,
                            (
                                str(res.get("method", "")),
                                str(res.get("printer", "")),
                                str(res.get("output_file", "")),
                                done_at,
                                token,
                            ),
                        )
                        log_print_event(
                            conn,
                            token,
                            "completed",
                            str(res.get("message", "Print confirmed completed.")),
                            str(res.get("printer", "")),
                            str(res.get("method", "")),
                        )
                        conn.commit()
                        try:
                            from services.notification_service import notify_job_ready
                            notify_job_ready(
                                token=token,
                                customer_name=str(next_job["customer_name"] or "Customer"),
                                phone=str(next_job["customer_phone"] or ""),
                                email=str(next_job["customer_email"] or ""),
                                shop_name=str(s.get("shop_name") or "PrintFlow Express"),
                            )
                        except Exception as n_exc:
                            logger.debug("Notification error for %s: %s", token, n_exc)
                        logger.info(
                            "CONFIRMED completed %s on %s (via %s)%s",
                            token,
                            res.get("printer"),
                            res.get("method"),
                            f" -> {res.get('output_file')}" if res.get("output_file") else "",
                        )
                        out_saved = str(res.get("output_file") or "")
                        if (
                            out_saved
                            and sys.platform == "win32"
                            and str(s.get("open_output_after_print", "1")) == "1"
                            and Path(out_saved).exists()
                        ):
                            try:
                                os.startfile(out_saved)
                            except Exception as open_exc:
                                logger.warning("Could not auto-open output PDF %s: %s", out_saved, open_exc)
                        # Continue loop immediately to select the next queued job
                        continue
                    else:
                        if res.get("ok") and not res.get("confirmed", True):
                            err_msg = f"Printer '{res.get('printer', '')}' did not confirm completion (spooler timed out or printer is offline)."
                        else:
                            err_msg = str(res.get("error", "Print dispatch failed."))
                        conn.execute(
                            "UPDATE print_jobs SET status = 'queued', print_error = ?, updated_at = ? WHERE token = ?",
                            (err_msg, done_at, token),
                        )
                        log_print_event(conn, token, "failed", err_msg, str(s.get("selected_printer", "")))
                        conn.commit()
                        logger.warning("Auto-print failed for %s: %s", token, err_msg)
                        # Continue loop so other valid jobs aren't permanently blocked
                        continue
                except Exception as exc:
                    logger.exception("Queue worker error: %s", exc)
                    break
                finally:
                    if conn is not None:
                        conn.close()


def _auto_dispatch_job(
    db: sqlite3.Connection,
    row: sqlite3.Row,
    settings: dict[str, Any],
) -> tuple[sqlite3.Row, dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Queue the job and wake the strict sequential print worker immediately."""
    token = row["token"]
    qmeta_map = compute_queue_metadata(db, settings)
    if str(settings.get("auto_print", "1")) != "1":
        return row, qmeta_map, None

    meta = qmeta_map.get(token, {})
    active_other = db.execute(
        "SELECT token FROM print_jobs WHERE status = 'printing' AND token != ? LIMIT 1",
        (token,),
    ).fetchone()
    _queue_wake.set()
    if active_other is not None:
        return row, qmeta_map, {
            "ok": True,
            "queued": True,
            "printer_busy_with": active_other["token"],
            "queue_position": meta.get("queue_position", 1),
            "eta_label": meta.get("eta_label", "2–3 min"),
            "message": f"Queued behind {active_other['token']} — will start automatically once printing completes.",
        }
    return row, qmeta_map, {
        "ok": True,
        "queued": False,
        "message": "Print automation triggered — sending to printer now.",
    }


def ensure_queue_worker() -> None:
    global _worker_started
    if config.IS_VERCEL:
        # Serverless cloud mode: remote print_agent.py stations pull jobs over HTTPS.
        return
    if not _worker_started:
        _worker_started = True
        t = threading.Thread(target=_run_print_queue_worker, name="printflow-queue", daemon=True)
        t.start()


# ---------------------------------------------------------------------------
# HTML Page Routes
# ---------------------------------------------------------------------------

def get_public_base_url() -> str:
    """Return the reachable public base URL for QR codes (HTTPS Vercel domain in cloud, LAN IP locally)."""
    if config.IS_VERCEL:
        proto = request.headers.get("X-Forwarded-Proto") or request.scheme or "https"
        host = request.headers.get("X-Forwarded-Host") or request.host
        return f"{proto}://{host}".rstrip("/")
    lan_ip = get_lan_ip()
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    return f"{request.scheme}://{lan_ip}:{port}".rstrip("/")


@app.route("/")
def index() -> str:
    settings = get_settings()
    default_qr_url = f"{get_public_base_url()}/print?station={settings['default_station'].replace(' ', '%20')}"
    return render_template(
        "index.html",
        settings=settings,
        default_qr_url=default_qr_url,
    )


def _shop_is_open(settings: dict[str, Any] | None = None) -> bool:
    if settings is None:
        settings = get_settings()
    if str(settings.get("shop_open", "1")) != "1":
        return False
    try:
        from routes.saas_routes import check_global_schedule_open
        ok, _ = check_global_schedule_open(settings)
        if not ok:
            return False
    except Exception:
        pass
    return True


def _portal_context(settings: dict[str, Any], station: str) -> tuple[dict[str, Any], bool, str]:
    """Return (branding, is_open, closed_message) for the customer portal."""
    db = get_db()
    branding = {"shop_name": settings.get("shop_name", "PrintFlow Express"), "tagline": settings.get("tagline", ""), "brand_color": "#4f46e5", "brand_accent": "#0f172a", "brand_logo_url": "", "qr_pattern": "rounded"}
    try:
        from routes.saas_routes import check_global_schedule_open, get_shop_branding, is_schedule_open
        branding = get_shop_branding(db, settings, station_slug=station)
        if str(settings.get("shop_open", "1")) != "1":
            return branding, False, str(settings.get("shop_closed_message") or "We are currently not accepting print orders.")
        g_ok, g_msg = check_global_schedule_open(settings)
        if not g_ok:
            return branding, False, g_msg
        if branding.get("owner_admin"):
            owner = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?)", (branding["owner_admin"],)).fetchone()
            if owner is not None:
                s_ok, s_hint = is_schedule_open(
                    bool(owner["schedule_enabled"]),
                    owner["online_time"],
                    owner["offline_time"],
                    owner["open_days"],
                )
                if not s_ok:
                    msg = (owner["offline_message"] or "").strip() or "This shop is currently offline."
                    return branding, False, f"{msg} ({s_hint})".strip()
    except Exception:
        if str(settings.get("shop_open", "1")) != "1":
            return branding, False, str(settings.get("shop_closed_message") or "We are currently not accepting print orders.")
    return branding, True, ""


@app.route("/out-of-range")
def out_of_range_page() -> str:
    """Dedicated page shown when a customer tries to print from outside the shop's geofence radius."""
    settings = get_settings()
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    from_mode = request.args.get("from", "print").strip().lower()
    try:
        dist_m = max(0.0, float(request.args.get("dist", 0) or 0))
    except ValueError:
        dist_m = 0.0
    try:
        limit_m = max(5, int(float(request.args.get("limit", settings.get("geofence_radius_m", 50)) or 50)))
    except ValueError:
        limit_m = 50
    branding, _, _ = _portal_context(settings, station)
    return_url = url_for("express_print_portal", station=station) if from_mode == "express" else url_for("print_portal", station=station)
    return render_template(
        "out_of_range.html",
        settings=settings,
        branding=branding,
        station=station,
        dist_m=dist_m,
        limit_m=limit_m,
        return_url=return_url,
    ), 403


@app.route("/express")
def express_print_portal() -> str:
    """Single-screen Upload-First Express Print portal for fast walk-ins & repeat customers."""
    settings = get_settings()
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    branding, is_open, closed_msg = _portal_context(settings, station)
    if not is_open:
        return render_template("shop_closed.html", settings=settings, branding=branding, station=station, closed_message=closed_msg)
    return render_template("express_print.html", settings=settings, branding=branding, station=station)


@app.route("/print")
def print_portal() -> str:
    settings = get_settings()
    admin_q = (request.args.get("admin") or "").strip()
    if admin_q:
        session["customer_owner_admin"] = admin_q
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    branding, is_open, closed_msg = _portal_context(settings, station)
    if not is_open:
        return render_template("shop_closed.html", settings=settings, branding=branding, station=station, closed_message=closed_msg)
    return render_template("user_step1.html", settings=settings, branding=branding, station=station, step=1)


@app.route("/print/upload")
def print_step_upload() -> str:
    settings = get_settings()
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    branding, is_open, closed_msg = _portal_context(settings, station)
    if not is_open:
        return render_template("shop_closed.html", settings=settings, branding=branding, station=station, closed_message=closed_msg)
    return render_template("user_step2.html", settings=settings, branding=branding, station=station, step=2)


@app.route("/print/options")
def print_step_options() -> str:
    settings = get_settings()
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    branding, is_open, closed_msg = _portal_context(settings, station)
    if not is_open:
        return render_template("shop_closed.html", settings=settings, branding=branding, station=station, closed_message=closed_msg)
    return render_template("user_step3.html", settings=settings, branding=branding, station=station, step=3)


@app.route("/print/preview")
def print_step_preview() -> str:
    settings = get_settings()
    station = request.args.get("station", settings.get("default_station", "Counter 1")).strip() or "Counter 1"
    branding, is_open, closed_msg = _portal_context(settings, station)
    if not is_open:
        return render_template("shop_closed.html", settings=settings, branding=branding, station=station, closed_message=closed_msg)
    return render_template("user_step4.html", settings=settings, branding=branding, station=station, step=4)


@app.route("/status/<token>")
def status_page(token: str) -> str:
    settings = get_settings()
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        abort(404)
    qmeta = compute_queue_metadata(db, settings).get(row["token"])
    return render_template("status.html", settings=settings, job=serialize_job(row, qmeta))


@app.route("/receipt/<token>")
def receipt_page(token: str) -> str:
    settings = get_settings()
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        abort(404)
    return render_template("receipt.html", settings=settings, job=serialize_job(row))


@app.route("/api/jobs/<token>/upi-qr")
def api_job_upi_qr(token: str):
    """Generate a dynamic UPI payment QR code for a job's exact amount."""
    settings = get_settings()
    if str(settings.get("qr_payment_enabled", "0")) != "1":
        return jsonify({"error": "QR payment is disabled by Super Admin."}), 403
    upi_id = str(settings.get("upi_id") or "").strip()
    if not upi_id:
        return jsonify({"error": "UPI ID is not configured in Admin settings."}), 404
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        abort(404)
    from urllib.parse import quote
    payee = str(settings.get("upi_name") or settings.get("shop_name") or "PrintFlow").strip()
    amount = f"{float(row['estimated_cost'] or 0.0):.2f}"
    upi_uri = (
        f"upi://pay?pa={quote(upi_id, safe='@._-')}"
        f"&pn={quote(payee)}"
        f"&am={amount}"
        f"&cu=INR"
        f"&tn={quote('Print ' + row['token'])}"
    )
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=8,
        border=2,
    )
    qr.add_data(upi_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


@app.route("/api/notifications/status")
def api_notifications_status():
    from services.notification_service import get_notification_status
    return jsonify(get_notification_status())


@app.route("/api/jobs/<token>/notify-link")
@require_admin
def api_job_notify_link(token: str):
    """Return a ready-to-send WhatsApp click-to-chat link for a job."""
    from services.notification_service import build_whatsapp_link
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403
    settings = get_settings()
    msg = f"Hi {row['customer_name']}, your printout (Ticket {row['token']}) is READY for pickup at {settings.get('shop_name', 'PrintFlow Express')}!"
    return jsonify({
        "token": row["token"],
        "message": msg,
        "whatsapp_link": build_whatsapp_link(row["customer_phone"], msg),
    })


@app.route("/api/jobs/<token>/mark-paid", methods=["POST"])
@require_admin
def api_job_mark_paid(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE print_jobs SET payment_status = 'paid', updated_at = ? WHERE token = ?",
        (now, token.upper()),
    )
    log_print_event(db, token.upper(), "paid", "Payment confirmed by operator")
    db.commit()
    _queue_wake.set()
    updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    return jsonify({"job": serialize_job(updated)})


@app.route("/api/draft/merge", methods=["POST"])
def api_draft_merge():
    """Merge multiple uploaded draft PDFs/images into a single ordered PDF draft."""
    if PdfReader is None or PdfWriter is None:
        return jsonify({"error": "pypdf is required to merge PDFs."}), 500
    payload = request.get_json(silent=True) or {}
    draft_ids = [str(d).strip() for d in (payload.get("draft_ids") or []) if str(d).strip()]
    if len(draft_ids) < 2:
        return jsonify({"error": "Select at least 2 files to merge."}), 400
    if len(draft_ids) > 20:
        return jsonify({"error": "Maximum 20 files can be merged at once."}), 400

    db = get_db()
    rows = []
    for did in draft_ids:
        r = db.execute("SELECT * FROM drafts WHERE id = ?", (did,)).fetchone()
        if r is None:
            return jsonify({"error": f"Uploaded file '{did}' expired or was not found."}), 404
        rows.append(r)

    writer = PdfWriter()
    merged_pages = 0
    for r in rows:
        src = (UPLOAD_DIR / r["stored_filename"]).resolve()
        if not src.exists() or src.parent != UPLOAD_DIR.resolve():
            return jsonify({"error": f"Missing file '{r['original_filename']}'."}), 404
        reader = PdfReader(str(src))
        for page in reader.pages:
            writer.add_page(page)
            merged_pages += 1

    merged_stored = f"{uuid.uuid4().hex}.pdf"
    merged_path = UPLOAD_DIR / merged_stored
    with merged_path.open("wb") as fh:
        writer.write(fh)

    merged_id = uuid.uuid4().hex[:16]
    merged_name = f"merged_{len(rows)}_files.pdf"
    file_size = merged_path.stat().st_size
    now = datetime.now(timezone.utc).isoformat()
    station = rows[0]["station"] or "Counter 1"

    db.execute(
        """
        INSERT INTO drafts (id, station, original_filename, stored_filename, file_size, total_pages, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (merged_id, station, merged_name, merged_stored, file_size, merged_pages, now),
    )
    # Remove the old individual drafts and their files
    for r in rows:
        old_p = (UPLOAD_DIR / r["stored_filename"]).resolve()
        if old_p.exists() and old_p.parent == UPLOAD_DIR.resolve():
            old_p.unlink(missing_ok=True)
        db.execute("DELETE FROM drafts WHERE id = ?", (r["id"],))
    db.commit()

    return jsonify({
        "draft_id": merged_id,
        "original_filename": merged_name,
        "file_size": file_size,
        "total_pages": merged_pages,
        "preview_url": url_for("serve_draft_file", draft_id=merged_id),
    }), 201


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    settings = get_settings()
    configured = is_admin_pin_enabled(settings)
    # Strictly enforce role-based redirect when already logged in
    if configured and session.get("admin_authed") is True:
        role = session.get("admin_role")
        if role == "super_admin":
            return redirect(url_for("saas.superadmin_dashboard"))
        return redirect(url_for("admin_dashboard"))

    error = ""
    client_ip = request.remote_addr or "unknown"
    admin_user = str(settings.get("admin_username") or "admin").strip() or "admin"

    if request.method == "POST":
        if not configured:
            # First-time setup: require creating an admin username + password (no hardcoded creds)
            new_user = (request.form.get("username") or "admin").strip()[:40] or "admin"
            new_pin = (request.form.get("pin") or "").strip()
            confirm_pin = (request.form.get("confirm_pin") or "").strip()
            if len(new_pin) < 4:
                error = "Password / PIN must be at least 4 characters."
            elif confirm_pin and new_pin != confirm_pin:
                error = "Passwords do not match."
            else:
                db = get_db()
                hashed = generate_password_hash(new_pin)
                for k, v in (("admin_username", new_user), ("admin_pin_hash", hashed), ("super_admin_locked", "1")):
                    db.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, v),
                    )
                log_print_event(db, "SYSTEM", "admin_setup", f"Admin account '{new_user}' created")
                db.commit()
                session.permanent = True
                session["admin_authed"] = True
                session["admin_user"] = new_user
                session["admin_role"] = "super_admin"
                session["assigned_station"] = ""
                return redirect(url_for("saas.superadmin_dashboard"))
        else:
            lock_secs = _check_login_locked(client_ip)
            if lock_secs > 0:
                error = f"Too many failed attempts. Try again in {lock_secs}s."
            else:
                entered_user = (request.form.get("username") or admin_user).strip()
                pin = (request.form.get("pin") or "").strip()
                db = get_db()

                # 1. Check primary Super Admin account (from settings)
                user_ok = entered_user.lower() == admin_user.lower()
                if user_ok and check_password_hash(str(settings["admin_pin_hash"]), pin):
                    _clear_login_failures(client_ip)
                    session.clear()
                    session.permanent = True
                    session["admin_authed"] = True
                    session["admin_user"] = admin_user
                    session["admin_role"] = "super_admin"
                    session["assigned_station"] = ""
                    log_print_event(db, "SYSTEM", "admin_login", f"Super Admin '{admin_user}' signed in from {client_ip}")
                    db.commit()
                    return redirect(url_for("saas.superadmin_dashboard"))

                # 2. Check onboarded SaaS Admin / Sub-User accounts (from saas_users)
                saas_row = db.execute(
                    "SELECT * FROM saas_users WHERE lower(username) = lower(?)",
                    (entered_user,),
                ).fetchone()
                if saas_row is not None and check_password_hash(str(saas_row["password_hash"]), pin):
                    approval = str(saas_row["approval_status"] or "approved") if "approval_status" in saas_row.keys() else "approved"
                    if approval == "pending":
                        error = "Your sign-up is pending Super Admin approval."
                    elif approval == "rejected":
                        error = "Your sign-up request was rejected by Super Admin."
                    elif not saas_row["is_active"]:
                        error = "This account has been deactivated by Super Admin."
                    else:
                        parent_inactive = False
                        if saas_row["role"] == "sub_user" and saas_row["parent_admin"]:
                            parent = db.execute(
                                "SELECT is_active FROM saas_users WHERE lower(username) = lower(?)",
                                (saas_row["parent_admin"],),
                            ).fetchone()
                            if parent is not None and not parent["is_active"]:
                                parent_inactive = True
                        if parent_inactive:
                            error = "Your shop admin account is deactivated."
                        else:
                            _clear_login_failures(client_ip)
                            session.clear()
                            session.permanent = True
                            session["admin_authed"] = True
                            session["admin_user"] = saas_row["username"]
                            session["admin_role"] = saas_row["role"]
                            session["assigned_station"] = saas_row["assigned_station"] or ""
                            session["admin_parent"] = saas_row["parent_admin"] or ""
                            log_print_event(
                                db, "SYSTEM", "admin_login",
                                f"{saas_row['role']} '{saas_row['username']}' signed in from {client_ip}",
                            )
                            db.commit()
                            return redirect(url_for("admin_dashboard"))
                else:
                    _record_login_failure(client_ip)
                    error = "Invalid username or password."

    return render_template(
        "admin_login.html",
        settings=settings,
        error=error,
        setup_mode=not configured,
        default_username=admin_user,
        signed_out=request.args.get("signed_out") == "1",
    )


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    user = session.get("admin_user", "admin")
    try:
        db = get_db()
        log_print_event(db, "SYSTEM", "admin_logout", f"User '{user}' signed out")
        db.commit()
    except Exception:
        pass
    session.clear()
    return redirect(url_for("admin_login", signed_out=1))


@app.route("/admin")
@require_admin
def admin_dashboard() -> str:
    from routes.saas_routes import get_shop_branding, get_user_allowed_panels
    # Strict session separation: Super Admin must sign out and sign in as an Admin
    # (or use another browser) to open a shop's /admin workspace.
    if session.get("admin_role") == "super_admin":
        return redirect(url_for("saas.superadmin_dashboard"))
    settings = get_settings()
    lan_ip = get_lan_ip()
    default_base_url = str(settings.get("qr_base_url") or get_public_base_url()).rstrip("/")
    db = get_db()
    admin_user = str(session.get("admin_user") or "admin")
    admin_role = str(session.get("admin_role") or "super_admin")
    admin_parent = str(session.get("admin_parent") or "")
    allowed_panels = get_user_allowed_panels(db, admin_user, admin_role, admin_parent)
    branding = get_shop_branding(db, settings, admin_username=(admin_parent if admin_role == "sub_user" and admin_parent else admin_user))
    return render_template(
        "admin.html",
        settings=settings,
        default_base_url=default_base_url,
        lan_ip=lan_ip,
        pin_enabled=is_admin_pin_enabled(settings),
        allowed_panels=allowed_panels,
        branding=branding,
        admin_user=admin_user,
        admin_role=admin_role,
    )


# ---------------------------------------------------------------------------
# API Routes
# ---------------------------------------------------------------------------

@app.route("/api/network-info")
def api_network_info():
    lan_ip = get_lan_ip()
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    return jsonify(
        {
            "lan_ip": lan_ip,
            "port": port,
            "suggested_base_url": f"{request.scheme}://{lan_ip}:{port}",
        }
    )


@app.route("/api/printer/health")
def api_printer_health():
    settings = get_settings()
    printer_name = request.args.get("printer", str(settings.get("selected_printer", ""))).strip()
    return jsonify(get_printer_health(printer_name))


@app.route("/api/printers")
def api_printers():
    settings = get_settings()
    info = list_system_printers()
    info["selected_printer"] = settings.get("selected_printer", "")
    info["auto_print"] = str(settings.get("auto_print", "1")) == "1"
    info["open_output_after_print"] = str(settings.get("open_output_after_print", "1")) == "1"
    info["print_mode"] = str(settings.get("print_mode", "server"))
    info["agent_name"] = str(settings.get("agent_name", ""))
    info["agent_last_seen"] = str(settings.get("agent_last_seen", ""))
    info["agent_key"] = str(settings.get("agent_key", ""))
    info["queue_paused"] = str(settings.get("queue_paused", "0")) == "1"
    info["shop_open"] = _shop_is_open(settings)
    info["shop_closed_message"] = str(settings.get("shop_closed_message", ""))
    info["pin_enabled"] = is_admin_pin_enabled(settings)
    info["health"] = get_printer_health(str(settings.get("selected_printer", "")))
    return jsonify(info)


def _check_qr_download_auth(db, station: str, admin_param: str):
    """Strict ownership check for QR downloads: admins can download ONLY their own QR; super_admin can download any."""
    if not is_admin_authed():
        return jsonify({"error": "Login required to download QR code."}), 401
    role = str(session.get("admin_role") or "")
    if role == "super_admin":
        return None
    cur_user = str(session.get("admin_user") or "").strip().lower()
    parent_user = str(session.get("admin_parent") or "").strip().lower()
    owner_self = parent_user if (role == "sub_user" and parent_user) else cur_user
    if admin_param and admin_param.strip().lower() != owner_self:
        return jsonify({"error": "Forbidden: You can only download your own shop's QR code."}), 403
    if station:
        st_row = db.execute("SELECT owner_admin FROM stations WHERE lower(slug) = lower(?)", (station.strip(),)).fetchone()
        if st_row is not None and str(st_row["owner_admin"] or "").strip().lower() != owner_self:
            return jsonify({"error": "Forbidden: This station belongs to another admin."}), 403
    return None


def _ensure_admin_in_qr_url(target_url: str, admin_username: str) -> str:
    """Guarantee shop-owned QR codes always encode ?admin=<username> (never generic /print)."""
    owner = (admin_username or "").strip()
    if not owner or not target_url:
        return target_url
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
    parsed = urlparse(target_url)
    # Leave dedicated station fixed-QR URLs (/s/<slug>) untouched
    if parsed.path.startswith("/s/"):
        return target_url
    q = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if not q.get("admin"):
        q["admin"] = owner
        return urlunparse(parsed._replace(query=urlencode(q)))
    return target_url


@app.route("/api/qr/svg")
def api_qr_svg():
    """Download print-quality infinite-resolution vector SVG QR (strictly owner/super_admin)."""
    from routes.saas_routes import get_shop_branding
    from services.qr_branding_service import generate_branded_qr_svg

    settings = get_settings()
    db = get_db()
    station = request.args.get("station", "").strip()
    admin_param = request.args.get("admin", "").strip()

    auth_err = _check_qr_download_auth(db, station, admin_param)
    if auth_err is not None:
        return auth_err

    role = str(session.get("admin_role") or "")
    if role != "super_admin" and not admin_param:
        admin_param = str(session.get("admin_parent") or session.get("admin_user") or "")

    target_url = request.args.get("url", "").strip() or url_for("print_portal", _external=True)
    if admin_param:
        target_url = _ensure_admin_in_qr_url(target_url, admin_param)
    branding = get_shop_branding(db, settings, station_slug=station, admin_username=admin_param)
    shop_name = request.args.get("shop_name", "").strip() or branding.get("shop_name", "")
    brand_color = request.args.get("color", "").strip() or branding.get("brand_color", "#4f46e5")
    accent_color = request.args.get("accent", "").strip() or branding.get("brand_accent", "#0f172a")
    pattern = request.args.get("pattern", "").strip().lower() or branding.get("qr_pattern", "rounded")

    svg_bytes = generate_branded_qr_svg(
        target_url,
        shop_name=shop_name,
        station_label=station,
        brand_color=brand_color,
        accent_color=accent_color,
        pattern=pattern,
    )
    buf = io.BytesIO(svg_bytes)
    buf.seek(0)
    as_download = request.args.get("download", "1") == "1"
    safe_label = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (station or admin_param or "printflow"))[:40]
    return send_file(
        buf,
        mimetype="image/svg+xml",
        as_attachment=as_download,
        download_name=f"qr-{safe_label}.svg",
    )


@app.route("/api/qr")
def api_qr():
    from routes.saas_routes import BRANDING_UPLOAD_DIR, get_shop_branding
    from services.qr_branding_service import generate_branded_qr_png

    target_url = request.args.get("url", "").strip()
    if not target_url:
        target_url = url_for("print_portal", _external=True)

    try:
        box_size = max(4, min(20, int(request.args.get("size", 10))))
    except ValueError:
        box_size = 10

    settings = get_settings()
    db = get_db()
    station = request.args.get("station", "").strip()
    admin_param = request.args.get("admin", "").strip()
    as_download = request.args.get("download") == "1"

    if as_download:
        auth_err = _check_qr_download_auth(db, station, admin_param)
        if auth_err is not None:
            return auth_err

    role = str(session.get("admin_role") or "")
    if role in ("admin", "sub_user") and not admin_param:
        admin_param = str(session.get("admin_parent") or session.get("admin_user") or "")
    if admin_param:
        target_url = _ensure_admin_in_qr_url(target_url, admin_param)

    branding = get_shop_branding(db, settings, station_slug=station, admin_username=admin_param)

    shop_name = request.args.get("shop_name", "").strip() or branding.get("shop_name", "")
    brand_color = request.args.get("color", "").strip() or branding.get("brand_color", "#4f46e5")
    accent_color = request.args.get("accent", "").strip() or branding.get("brand_accent", "#0f172a")
    pattern = request.args.get("pattern", "").strip().lower() or branding.get("qr_pattern", "rounded")
    logo_name = branding.get("brand_logo", "")
    logo_path = (BRANDING_UPLOAD_DIR / logo_name) if logo_name else None

    png_bytes = generate_branded_qr_png(
        target_url,
        shop_name=shop_name,
        station_label=station,
        brand_color=brand_color,
        accent_color=accent_color,
        pattern=pattern,
        logo_path=logo_path,
        box_size=box_size,
    )
    buf = io.BytesIO(png_bytes)
    buf.seek(0)
    return send_file(
        buf,
        mimetype="image/png",
        as_attachment=as_download,
        download_name="printflow-qr.png",
    )


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    db = get_db()
    if request.method == "GET":
        return jsonify(get_settings())
        data = get_settings()
        data.pop("admin_pin_hash", None)
        data["pin_enabled"] = is_admin_pin_enabled()
        return jsonify(data)

    if not is_admin_authed():
        return jsonify({"error": "Admin login required."}), 401

    payload = request.get_json(silent=True) or {}
    allowed_keys = set(DEFAULT_SETTINGS.keys())
    allowed_keys = set(DEFAULT_SETTINGS.keys()) - {"admin_pin_hash"}
    numeric_keys = {
        "bw_single_rate",
        "bw_duplex_rate",
        "color_single_rate",
        "color_duplex_rate",
        "staple_fee",
        "spiral_binding_fee",
        "a3_multiplier",
        "retention_hours",
        "est_base_seconds",
        "est_seconds_per_sheet",
    }

    for k, v in payload.items():
        if k not in allowed_keys:
            continue
        if k in numeric_keys:
            try:
                num = float(v)
                if num < 0 or math.isnan(num) or math.isinf(num):
                    return jsonify({"error": f"Invalid value for {k}."}), 400
                v_str = str(round(num, 2))
            except (TypeError, ValueError):
                return jsonify({"error": f"Numeric value required for {k}."}), 400
        else:
            v_str = str(v).strip()[:80]
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v_str),
        )
    db.commit()
    updated_settings = get_settings()
    if str(updated_settings.get("auto_print", "1")) == "1" and str(updated_settings.get("queue_paused", "0")) != "1":
        _queue_wake.set()
    updated_settings.pop("admin_pin_hash", None)
    updated_settings["pin_enabled"] = is_admin_pin_enabled()
    return jsonify(updated_settings)


@app.route("/api/admin/pin", methods=["POST"])
@require_admin
def api_admin_pin():
    db = get_db()
    payload = request.get_json(silent=True) or {}
    new_pin = str(payload.get("pin") or "").strip()
    if not new_pin:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('admin_pin_hash', '') "
            "ON CONFLICT(key) DO UPDATE SET value = ''"
        )
        db.commit()
        session.pop("admin_authed", None)
        return jsonify({"ok": True, "pin_enabled": False, "message": "Admin PIN disabled."})
    if len(new_pin) < 4:
        return jsonify({"error": "PIN must be at least 4 characters."}), 400
    hashed = generate_password_hash(new_pin)
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('admin_pin_hash', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (hashed,),
    )
    db.commit()
    session["admin_authed"] = True
    return jsonify({"ok": True, "pin_enabled": True, "message": "Admin PIN enabled."})


@app.route("/api/queue/pause", methods=["POST"])
@require_admin
def api_queue_pause():
    db = get_db()
    payload = request.get_json(silent=True) or {}
    paused = bool(payload.get("paused", False))
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('queue_paused', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if paused else "0",),
    )
    log_print_event(db, "SYSTEM", "paused" if paused else "resumed", "Queue paused by operator" if paused else "Queue resumed by operator")
    db.commit()
    if not paused:
        _queue_wake.set()
    return jsonify({"ok": True, "queue_paused": paused})


@app.route("/api/history")
@require_admin
def api_history():
    db = get_db()
    q = request.args.get("q", "").strip()
    t_clauses, t_params = tenant_sql_clause()
    if t_clauses:
        # Strict isolation: non-super-admins only see logs belonging to their own jobs
        allowed_tokens = [
            r[0] for r in db.execute(f"SELECT token FROM print_jobs WHERE {' AND '.join(t_clauses)}", t_params).fetchall()
        ]
        if not allowed_tokens:
            return jsonify({"logs": []})
        placeholders = ",".join("?" for _ in allowed_tokens)
        base_where = f"token IN ({placeholders})"
        base_params: list[Any] = list(allowed_tokens)
    else:
        base_where = "1 = 1"
        base_params = []

    if q:
        like = f"%{q}%"
        rows = db.execute(
            f"SELECT * FROM print_logs WHERE {base_where} AND (token LIKE ? OR event LIKE ? OR detail LIKE ? OR printer LIKE ?) ORDER BY id DESC LIMIT 200",
            (*base_params, like, like, like, like),
        ).fetchall()
    else:
        rows = db.execute(
            f"SELECT * FROM print_logs WHERE {base_where} ORDER BY id DESC LIMIT 200",
            base_params,
        ).fetchall()
    return jsonify(
        {
            "logs": [
                {
                    "id": r["id"],
                    "token": r["token"],
                    "event": r["event"],
                    "detail": r["detail"],
                    "printer": r["printer"],
                    "method": r["method"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        }
    )


def _verify_agent_key() -> bool:
    settings = get_settings()
    expected = str(settings.get("agent_key") or "").strip()
    if not expected:
        return True
    provided = (request.headers.get("X-Agent-Key") or request.args.get("key") or "").strip()
    return secrets.compare_digest(provided, expected)


@app.route("/api/agent/next", methods=["POST"])
def api_agent_next():
    """Called by a designated Print Station PC to claim the next queued job."""
    if not _verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401

    payload = request.get_json(silent=True) or {}
    agent_name = str(payload.get("agent_name") or "Print Station").strip()[:80]
    now = datetime.now(timezone.utc).isoformat()
    db = get_db()
    for k, v in (("agent_name", agent_name), ("agent_last_seen", now)):
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v),
        )
    db.commit()

    settings = get_settings()
    if str(settings.get("print_mode", "server")) != "agent":
        return jsonify({"job": None, "reason": "server_mode"})
    if str(settings.get("auto_print", "1")) != "1":
        return jsonify({"job": None, "reason": "auto_print_off"})
    if str(settings.get("queue_paused", "0")) == "1":
        return jsonify({"job": None, "reason": "queue_paused"})

    with _queue_lock:
        # Auto-release any job stuck in 'printing' > 3 minutes (e.g. crashed agent / 404 / dropped Wi-Fi)
        stale_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        stale_rows = db.execute(
            "SELECT token FROM print_jobs WHERE status = 'printing' AND updated_at < ?",
            (stale_cutoff,),
        ).fetchall()
        for sr in stale_rows:
            db.execute(
                "UPDATE print_jobs SET status = 'queued', print_error = '', updated_at = ? WHERE token = ?",
                (now, sr["token"]),
            )
            log_print_event(db, sr["token"], "requeued", "Auto-released stale printing job back to queue (>3m)")
        if stale_rows:
            db.commit()

        active = db.execute("SELECT token FROM print_jobs WHERE status = 'printing' LIMIT 1").fetchone()
        if active is not None:
            return jsonify({"job": None, "reason": "busy", "busy_with": active["token"]})

        pay_clause = "AND payment_status = 'paid' " if str(settings.get("require_payment_before_print", "0")) == "1" else ""
        next_job = db.execute(
            f"SELECT * FROM print_jobs WHERE status = 'queued' AND print_error = '' {pay_clause}"
            "ORDER BY priority DESC, id ASC LIMIT 1"
        ).fetchone()
        if next_job is None:
            return jsonify({"job": None, "reason": "empty"})

        token = next_job["token"]
        # Atomic conditional claim prevents duplicate printing if two agents poll simultaneously
        cur = db.execute(
            "UPDATE print_jobs SET status = 'printing', printed_to = ?, print_error = '', updated_at = ? "
            "WHERE id = ? AND status = 'queued'",
            (agent_name, now, next_job["id"]),
        )
        if cur.rowcount != 1:
            db.rollback()
            return jsonify({"job": None, "reason": "claimed_by_other"})
        log_print_event(db, token, "printing", f"Claimed by Print Station '{agent_name}'", agent_name, "Remote Agent")
        db.commit()
        claimed = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
        return jsonify({
            "job": {
                **serialize_job(claimed),
                "download_url": url_for("api_agent_job_file", token=token),
            }
        })


@app.route("/api/agent/jobs/<token>/file")
def api_agent_job_file(token: str):
    if not _verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401
    from services.db_adapter import load_file_from_db
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        abort(404)
    pdf_bytes: bytes | None = None
    file_path = (UPLOAD_DIR / row["stored_filename"]).resolve()
    if file_path.exists() and file_path.parent == UPLOAD_DIR.resolve():
        pdf_bytes = file_path.read_bytes()
    else:
        pdf_bytes = load_file_from_db(db, row["stored_filename"])
    if not pdf_bytes:
        abort(404)
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=row["original_filename"],
    )


@app.route("/api/agent/jobs/<token>/complete", methods=["POST"])
def api_agent_job_complete(token: str):
    if not _verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401
    payload = request.get_json(silent=True) or {}
    printer = str(payload.get("printer") or "Remote Printer").strip()[:120]
    method = str(payload.get("method") or "Remote Agent").strip()[:80]
    detail = str(payload.get("message") or f"Confirmed printed on {printer}").strip()[:300]
    now = datetime.now(timezone.utc).isoformat()
    db = get_db()
    db.execute(
        "UPDATE print_jobs SET status = 'ready', printed_to = ?, print_method = ?, print_error = '', updated_at = ? WHERE token = ?",
        (printer, method, now, token.upper()),
    )
    log_print_event(db, token.upper(), "completed", detail, printer, method)
    db.commit()
    return jsonify({"ok": True, "token": token.upper(), "status": "ready"})


@app.route("/api/agent/jobs/<token>/fail", methods=["POST"])
def api_agent_job_fail(token: str):
    if not _verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401
    payload = request.get_json(silent=True) or {}
    err_msg = str(payload.get("error") or "Remote print agent failed.").strip()[:300]
    printer = str(payload.get("printer") or "Remote Printer").strip()[:120]
    now = datetime.now(timezone.utc).isoformat()
    db = get_db()
    db.execute(
        "UPDATE print_jobs SET status = 'queued', print_error = ?, updated_at = ? WHERE token = ?",
        (err_msg, now, token.upper()),
    )
    log_print_event(db, token.upper(), "failed", err_msg, printer, "Remote Agent")
    db.commit()
    return jsonify({"ok": True, "token": token.upper(), "status": "queued"})


@app.route("/api/storage")
@require_admin
def api_storage():
    db = get_db()
    settings = get_settings()
    return jsonify(get_storage_stats(db, settings))


@app.route("/api/storage/cleanup", methods=["POST"])
@require_admin
def api_storage_cleanup():
    payload = request.get_json(silent=True) or {}
    clear_finished = bool(payload.get("clear_finished", False))
    result = cleanup_old_files(clear_finished=clear_finished)
    db = get_db()
    stats = get_storage_stats(db, get_settings())
    return jsonify({"cleanup": result, "storage": stats})


@app.route("/api/inspect-pdf", methods=["POST"])
def api_inspect_pdf():
    """Quickly inspect an uploaded PDF to return exact server-side page count."""
    """Quickly inspect an uploaded PDF or image to return exact page count."""
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "No PDF file provided."}), 400
        return jsonify({"error": "No file provided."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Only PDF files (.pdf) are allowed."}), 400
        return jsonify({"error": "Only PDF and image files (JPG, PNG, WEBP) are allowed."}), 400

    header = file.read(5)
    file.seek(0)
    if header != b"%PDF-":
        return jsonify({"error": "The uploaded file is not a valid PDF document."}), 400

    tmp_path = UPLOAD_DIR / f"_tmp_{uuid.uuid4().hex}.pdf"
    try:
        filename, size, pages = save_uploaded_as_pdf(file, tmp_path)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return jsonify(
        {
            "filename": filename,
            "total_pages": pages,
            "file_size": size,
        }
    )


@app.route("/api/draft/upload", methods=["POST"])
def api_draft_upload():
    """Upload a PDF or image (auto-converted to PDF) as a draft for the mobile wizard."""
    settings = get_settings()
    if not _shop_is_open(settings):
        return jsonify({
            "error": str(settings.get("shop_closed_message") or "We are currently closed."),
            "shop_closed": True,
        }), 403
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "Please select a PDF or image file."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Only PDF and image files (.pdf, .jpg, .png, .webp) are allowed."}), 400

    station = (request.form.get("station") or "Counter 1").strip()[:60]
    stored_filename = f"{uuid.uuid4().hex}.pdf"
    save_path = UPLOAD_DIR / stored_filename
    crop_corners = None
    raw_corners = (request.form.get("crop_corners") or "").strip()
    if raw_corners:
        try:
            import json as _json
            parsed_corners = _json.loads(raw_corners)
            if isinstance(parsed_corners, list) and len(parsed_corners) == 4:
                crop_corners = parsed_corners
        except Exception:
            crop_corners = None
    try:
        from services.pdf_service import save_uploaded_as_pdf as _save_pdf_with_crop
        original_filename, file_size, total_pages = _save_pdf_with_crop(file, save_path, crop_corners=crop_corners)
    except ValueError as exc:
        save_path.unlink(missing_ok=True)
        return jsonify({"error": str(exc)}), 400

    draft_id = uuid.uuid4().hex[:16]
    now = datetime.now(timezone.utc).isoformat()
    from services.db_adapter import store_file_in_db
    db = get_db()
    try:
        store_file_in_db(db, stored_filename, save_path.read_bytes())
    except Exception:
        pass
    db.execute(
        """
        INSERT INTO drafts (id, station, original_filename, stored_filename, file_size, total_pages, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (draft_id, station, original_filename, stored_filename, file_size, total_pages, now),
    )
    db.commit()

    return jsonify(
        {
            "draft_id": draft_id,
            "original_filename": original_filename,
            "file_size": file_size,
            "total_pages": total_pages,
            "preview_url": url_for("serve_draft_file", draft_id=draft_id),
        }
    ), 201


@app.route("/api/draft/<draft_id>", methods=["GET", "DELETE"])
def api_draft_detail(draft_id: str):
    db = get_db()
    row = db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Draft not found or expired."}), 404
    if request.method == "GET":
        return jsonify(
            {
                "draft_id": row["id"],
                "station": row["station"],
                "original_filename": row["original_filename"],
                "file_size": row["file_size"],
                "total_pages": row["total_pages"],
                "preview_url": url_for("serve_draft_file", draft_id=row["id"]),
            }
        )
    file_path = (UPLOAD_DIR / row["stored_filename"]).resolve()
    if file_path.exists() and file_path.parent == UPLOAD_DIR.resolve():
        file_path.unlink(missing_ok=True)
    db.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))
    db.commit()
    return jsonify({"deleted": draft_id})


@app.route("/api/draft/<draft_id>/file")
def serve_draft_file(draft_id: str):
    db = get_db()
    row = db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        abort(404)
    file_path = (UPLOAD_DIR / row["stored_filename"]).resolve()
    if not file_path.exists() or file_path.parent != UPLOAD_DIR.resolve():
        abort(404)
    return send_file(
        io.BytesIO(file_path.read_bytes()),
        mimetype="application/pdf",
        as_attachment=False,
        download_name=row["original_filename"],
    )


CUSTOMER_SESSION_MINUTES = 15


def _extract_customer_token() -> str:
    return (
        request.headers.get("X-Customer-Token")
        or request.cookies.get("pf_cust_token")
        or request.args.get("customer_token")
        or ""
    ).strip()


def resolve_station_owner(db: sqlite3.Connection, station: str) -> str:
    """Resolve the owning SaaS admin for a given station slug or name."""
    s = (station or "").strip()
    if s:
        try:
            row = db.execute(
                "SELECT owner_admin FROM stations WHERE lower(slug) = lower(?) OR lower(name) = lower(?) LIMIT 1",
                (s, s),
            ).fetchone()
            if row and row[0]:
                return str(row[0]).strip()
        except Exception:
            pass
    return str(get_settings().get("admin_username") or "admin").strip() or "admin"


def current_tenant_scope() -> dict[str, str | None]:
    """Return strict tenant scope for the currently logged-in session."""
    role = str(session.get("admin_role") or "super_admin")
    user = str(session.get("admin_user") or "admin")
    station = str(session.get("assigned_station") or "").strip() or None
    if role == "super_admin":
        return {"role": "super_admin", "owner_admin": None, "station": None}
    if role == "sub_user":
        parent = str(session.get("admin_parent") or "").strip() or None
        return {"role": "sub_user", "owner_admin": parent, "station": station}
    return {"role": "admin", "owner_admin": user, "station": None}


def job_in_scope(row: sqlite3.Row) -> bool:
    """Check whether the logged-in user is authorized to access this print job."""
    scope = current_tenant_scope()
    if scope["role"] == "super_admin":
        return True
    job_owner = str(row["owner_admin"] if "owner_admin" in row.keys() else "admin").strip().lower()
    job_station = str(row["station"] or "").strip().lower()
    if scope["role"] == "admin":
        return job_owner == str(scope["owner_admin"] or "").strip().lower()
    # sub_user: locked to assigned station if set, otherwise parent admin
    if scope["station"]:
        return job_station == scope["station"].strip().lower()
    if scope["owner_admin"]:
        return job_owner == scope["owner_admin"].strip().lower()
    return False


def tenant_sql_clause() -> tuple[list[str], list[Any]]:
    """Return (clauses, params) to scope SQL queries on print_jobs to the current tenant."""
    scope = current_tenant_scope()
    if scope["role"] == "super_admin":
        return [], []
    if scope["role"] == "admin":
        return ["lower(owner_admin) = lower(?)"], [scope["owner_admin"] or ""]
    if scope["station"]:
        return ["lower(station) = lower(?)"], [scope["station"]]
    if scope["owner_admin"]:
        return ["lower(owner_admin) = lower(?)"], [scope["owner_admin"]]
    return ["1 = 0"], []


def _serialize_customer_session(row: sqlite3.Row) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    try:
        exp = datetime.fromisoformat(row["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
    except Exception:
        exp = now
    remaining = max(0, int((exp - now).total_seconds()))
    return {
        "active": remaining > 0,
        "token": row["token"],
        "customer_name": row["customer_name"],
        "customer_phone": row["customer_phone"],
        "station": row["station"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "remaining_seconds": remaining,
    }


def get_valid_customer_session(db: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    tok = (token or "").strip()
    if not tok:
        return None
    row = db.execute("SELECT * FROM customer_sessions WHERE token = ?", (tok,)).fetchone()
    if row is None:
        return None
    data = _serialize_customer_session(row)
    if not data["active"]:
        db.execute("DELETE FROM customer_sessions WHERE token = ?", (tok,))
        db.commit()
        return None
    return data


@app.route("/api/customer/session", methods=["GET", "POST"])
def api_customer_session():
    """Manage 15-minute single-user customer login tokens for multi-PDF printing."""
    db = get_db()
    now = datetime.now(timezone.utc)
    # Opportunistic cleanup of expired customer tokens
    db.execute("DELETE FROM customer_sessions WHERE expires_at <= ?", (now.isoformat(),))
    db.commit()

    if request.method == "GET":
        tok = _extract_customer_token()
        sess = get_valid_customer_session(db, tok)
        if sess is None:
            return jsonify({"active": False, "expired": bool(tok)}), 401
        return jsonify(sess)

    settings = get_settings()
    if not _shop_is_open(settings):
        return jsonify({
            "error": str(settings.get("shop_closed_message") or "We are currently closed."),
            "shop_closed": True,
        }), 403

    payload = request.get_json(silent=True) or {}
    name = str(payload.get("customer_name") or "").strip()[:80]
    phone = str(payload.get("customer_phone") or "").strip()[:32]
    station = str(payload.get("station") or settings.get("default_station", "Counter 1")).strip()[:60] or "Counter 1"

    if not name:
        return jsonify({"error": "Please enter your name."}), 400
    if not phone or len(re.sub(r"\D", "", phone)) < 6:
        return jsonify({"error": "Please enter a valid mobile number."}), 400

    tok = f"CS-{secrets.token_urlsafe(12)}"
    expires = now + timedelta(minutes=CUSTOMER_SESSION_MINUTES)
    db.execute(
        """
        INSERT INTO customer_sessions (token, customer_name, customer_phone, station, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (tok, name, phone, station, now.isoformat(), expires.isoformat()),
    )
    db.commit()
    row = db.execute("SELECT * FROM customer_sessions WHERE token = ?", (tok,)).fetchone()
    data = _serialize_customer_session(row)
    resp = jsonify(data)
    resp.set_cookie(
        "pf_cust_token",
        tok,
        max_age=CUSTOMER_SESSION_MINUTES * 60,
        httponly=True,
        samesite="Lax",
    )
    return resp, 201


@app.route("/api/customer/session/logout", methods=["POST"])
def api_customer_session_logout():
    db = get_db()
    tok = _extract_customer_token()
    if tok:
        db.execute("DELETE FROM customer_sessions WHERE token = ?", (tok,))
        db.commit()
    resp = jsonify({"ok": True})
    resp.delete_cookie("pf_cust_token")
    return resp


@app.route("/api/draft/<draft_id>/submit", methods=["POST"])
def api_draft_submit(draft_id: str):
    settings_check = get_settings()
    if not _shop_is_open(settings_check):
        return jsonify({
            "error": str(settings_check.get("shop_closed_message") or "We are currently closed."),
            "shop_closed": True,
        }), 403
    db = get_db()
    draft = db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    if draft is None:
        return jsonify({"error": "Your uploaded file expired. Please upload it again."}), 404

    payload = request.get_json(silent=True) or {}
    # If a 15-minute customer token is present (cookie/header/body), enforce it strictly
    cust_token = (
        str(payload.get("customer_token") or "").strip()
        or request.headers.get("X-Customer-Token", "").strip()
        or request.cookies.get("pf_cust_token", "").strip()
    )
    if cust_token:
        cust_sess = get_valid_customer_session(db, cust_token)
        if cust_sess is None:
            return jsonify({
                "error": "Your 15-minute session has expired. Please enter your name and number again.",
                "session_expired": True,
            }), 401
        customer_name = cust_sess["customer_name"]
        customer_phone = cust_sess["customer_phone"]
    else:
        customer_name = str(payload.get("customer_name") or "").strip()
        customer_phone = str(payload.get("customer_phone") or "").strip()[:32]
    from services.security_service import validate_person_name, validate_phone_number
    ok_name, clean_name, err_name = validate_person_name(customer_name, "Customer name", required=False)
    if not ok_name:
        return jsonify({"error": err_name}), 400
    customer_name = clean_name
    ok_phone, clean_phone, err_phone = validate_phone_number(customer_phone, "Phone number", required=False)
    if not ok_phone:
        return jsonify({"error": err_phone}), 400
    customer_phone = clean_phone
    customer_email = str(payload.get("customer_email") or "").strip()[:120]
    station = str(payload.get("station") or draft["station"] or "Counter 1").strip()[:60]
    notes = str(payload.get("notes") or "").strip()[:500]
    color_mode = str(payload.get("color_mode") or "bw").strip().lower()
    sides = str(payload.get("sides") or "single").strip().lower()
    paper_size = str(payload.get("paper_size") or "A4").strip()
    orientation = str(payload.get("orientation") or "portrait").strip().lower()
    finishing = str(payload.get("finishing") or "none").strip().lower()
    page_range_input = str(payload.get("page_range") or "all").strip()

    if not customer_name:
        return jsonify({"error": "Please enter your name."}), 400
    if color_mode not in VALID_COLOR_MODES:
        return jsonify({"error": "Invalid color mode."}), 400
    if sides not in VALID_SIDES:
        return jsonify({"error": "Invalid sides option."}), 400
    if paper_size not in VALID_PAPER_SIZES:
        return jsonify({"error": "Invalid paper size."}), 400
    if orientation not in VALID_ORIENTATIONS:
        return jsonify({"error": "Invalid orientation."}), 400
    if finishing not in VALID_FINISHING:
        return jsonify({"error": "Invalid finishing option."}), 400

    try:
        copies = int(payload.get("copies", 1))
        if copies < 1 or copies > 200:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"error": "Copies must be between 1 and 200."}), 400

    total_pages = int(draft["total_pages"])
    try:
        page_range_norm, selected_pages = parse_page_range(page_range_input, total_pages)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    settings = get_settings()
    cost_info = calculate_cost(
        selected_pages=selected_pages,
        copies=copies,
        color_mode=color_mode,
        sides=sides,
        paper_size=paper_size,
        finishing=finishing,
        settings=settings,
    )
    # Apply optional promo/coupon code server-side
    coupon_code = str(payload.get("coupon_code") or "").strip().upper()
    if coupon_code:
        c_row = db.execute("SELECT * FROM coupons WHERE code = ? AND active = 1", (coupon_code,)).fetchone()
        if c_row:
            from services.pricing_service import calculate_cost as _calc_dec
            cost_info = _calc_dec(
                selected_pages=selected_pages,
                copies=copies,
                color_mode=color_mode,
                sides=sides,
                paper_size=paper_size,
                finishing=finishing,
                settings=settings,
                discount_percent=float(c_row["discount_percent"] or 0.0),
                discount_fixed=float(c_row["discount_fixed"] or 0.0),
            )
            db.execute("UPDATE coupons SET usage_count = usage_count + 1 WHERE code = ?", (coupon_code,))

    token = generate_token(db)
    now = datetime.now(timezone.utc).isoformat()
    explicit_owner = str(payload.get("admin") or request.args.get("admin") or session.get("customer_owner_admin") or "").strip()
    owner_admin = explicit_owner if explicit_owner else resolve_station_owner(db, station)
    db.execute(
        """
        INSERT INTO print_jobs (
            token, customer_name, customer_phone, customer_email, station, notes,
            original_filename, stored_filename, file_size, total_pages, selected_pages,
            page_range, copies, color_mode, sides, paper_size, orientation, finishing,
            estimated_cost, status, owner_admin, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)
        """,
        (
            token,
            customer_name,
            customer_phone,
            customer_email,
            station,
            notes,
            draft["original_filename"],
            draft["stored_filename"],
            draft["file_size"],
            total_pages,
            selected_pages,
            page_range_norm,
            copies,
            color_mode,
            sides,
            paper_size,
            orientation,
            finishing,
            cost_info["total"],
            owner_admin,
            now,
            now,
        ),
    )
    db.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))
    db.commit()

    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
    row, qmeta_map, print_result = _auto_dispatch_job(db, row, settings)

    return jsonify(
        {
            "job": serialize_job(row, qmeta_map.get(token)),
            "cost_breakdown": cost_info,
            "print_dispatch": print_result,
        }
    ), 201


@app.route("/api/jobs", methods=["GET", "POST"])
def api_jobs():
    db = get_db()
    if request.method == "GET":
        if not is_admin_authed():
            return jsonify({"error": "Admin login required."}), 401
        status_filter = request.args.get("status", "").strip().lower()
        search = request.args.get("q", "").strip()
        clauses, params = tenant_sql_clause()
        t_clauses, t_params = list(clauses), list(params)

        if status_filter and status_filter != "all":
            if status_filter not in VALID_STATUSES:
                return jsonify({"error": "Invalid status filter."}), 400
            clauses.append("status = ?")
            params.append(status_filter)

        if search:
            clauses.append("(token LIKE ? OR customer_name LIKE ? OR original_filename LIKE ? OR customer_phone LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = db.execute(
            f"SELECT * FROM print_jobs {where} ORDER BY priority DESC, id DESC LIMIT 200",
            params,
        ).fetchall()

        t_where = f"WHERE {' AND '.join(t_clauses)}" if t_clauses else ""
        counts_rows = db.execute(
            f"SELECT status, COUNT(*) as cnt FROM print_jobs {t_where} GROUP BY status",
            t_params,
        ).fetchall()
        counts = {s: 0 for s in VALID_STATUSES}
        for r in counts_rows:
            counts[r["status"]] = r["cnt"]

        rev_where = (
            f"WHERE {' AND '.join(t_clauses)} AND status != 'cancelled'"
            if t_clauses
            else "WHERE status != 'cancelled'"
        )
        rev_row = db.execute(
            f"SELECT COALESCE(SUM(estimated_cost), 0) AS rev FROM print_jobs {rev_where}",
            t_params,
        ).fetchone()
        total_revenue = round(float(rev_row["rev"] or 0.0), 2)
        settings = get_settings()
        qmeta_map = compute_queue_metadata(db, settings)
        active_where = (
            f"WHERE {' AND '.join(t_clauses)} AND status = 'printing'"
            if t_clauses
            else "WHERE status = 'printing'"
        )
        active_row = db.execute(
            f"SELECT token, customer_name FROM print_jobs {active_where} ORDER BY id ASC LIMIT 1",
            t_params,
        ).fetchone()
        active_job = None
        if active_row:
            am = qmeta_map.get(active_row["token"], {})
            active_job = {
                "token": active_row["token"],
                "customer_name": active_row["customer_name"],
                "eta_seconds": am.get("eta_seconds", 0),
                "eta_label": am.get("eta_label", ""),
            }

        return jsonify(
            {
                "jobs": [serialize_job(r, qmeta_map.get(r["token"])) for r in rows],
                "counts": counts,
                "total": sum(counts.values()),
                "revenue": total_revenue,
                "active_job": active_job,
                "queue_paused": str(settings.get("queue_paused", "0")) == "1",
                "shop_open": _shop_is_open(settings),
                "printer_health": get_printer_health(str(settings.get("selected_printer", ""))),
            }
        )

    # POST: Create a new print job (supports PDF or JPG/PNG/WEBP image auto-converted to PDF)
    settings_check = get_settings()
    if not _shop_is_open(settings_check):
        return jsonify({
            "error": str(settings_check.get("shop_closed_message") or "We are currently closed."),
            "shop_closed": True,
        }), 403
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "Please upload a PDF or image file."}), 400
    if not allowed_file(file.filename):
        return jsonify({"error": "Only PDF and image files (.pdf, .jpg, .png, .webp) are supported."}), 400

    header = file.read(5)
    file.seek(0)
    if header != b"%PDF-":
        return jsonify({"error": "Invalid PDF file. Please upload a valid .pdf document."}), 400

    from services.security_service import validate_person_name, validate_phone_number
    customer_name = (request.form.get("customer_name") or "").strip()
    ok_name, clean_name, err_name = validate_person_name(customer_name, "Customer name", required=True)
    if not ok_name:
        return jsonify({"error": err_name}), 400
    customer_name = clean_name
    customer_phone = (request.form.get("customer_phone") or "").strip()[:32]
    ok_phone, clean_phone, err_phone = validate_phone_number(customer_phone, "Phone number", required=False)
    if not ok_phone:
        return jsonify({"error": err_phone}), 400
    customer_phone = clean_phone
    customer_email = (request.form.get("customer_email") or "").strip()[:120]
    station = (request.form.get("station") or "Counter 1").strip()[:60]
    notes = (request.form.get("notes") or "").strip()[:500]
    color_mode = (request.form.get("color_mode") or "bw").strip().lower()
    sides = (request.form.get("sides") or "single").strip().lower()
    paper_size = (request.form.get("paper_size") or "A4").strip()
    orientation = (request.form.get("orientation") or "portrait").strip().lower()
    finishing = (request.form.get("finishing") or "none").strip().lower()
    page_range_input = (request.form.get("page_range") or "all").strip()

    if color_mode not in VALID_COLOR_MODES:
        return jsonify({"error": "Invalid color mode."}), 400
    if sides not in VALID_SIDES:
        return jsonify({"error": "Invalid sides option."}), 400
    if paper_size not in VALID_PAPER_SIZES:
        return jsonify({"error": "Invalid paper size."}), 400
    if orientation not in VALID_ORIENTATIONS:
        return jsonify({"error": "Invalid orientation."}), 400
    if finishing not in VALID_FINISHING:
        return jsonify({"error": "Invalid finishing option."}), 400

    try:
        copies = int(request.form.get("copies", 1))
        if copies < 1 or copies > 200:
            raise ValueError()
    except ValueError:
        return jsonify({"error": "Copies must be a number between 1 and 200."}), 400

    original_filename = secure_filename(file.filename) or "document.pdf"
    original_filename_raw = file.filename
    stored_filename = f"{uuid.uuid4().hex}.pdf"
    save_path = UPLOAD_DIR / stored_filename
    file.save(save_path)
    file_size = save_path.stat().st_size
    total_pages = detect_pdf_pages(save_path)
    try:
        original_filename, file_size, total_pages = save_uploaded_as_pdf(file, save_path)
    except ValueError as exc:
        save_path.unlink(missing_ok=True)
        return jsonify({"error": str(exc)}), 400

    try:
        page_range_norm, selected_pages = parse_page_range(page_range_input, total_pages)
    except ValueError as exc:
        save_path.unlink(missing_ok=True)
        return jsonify({"error": str(exc)}), 400

    settings = get_settings()
    cost_info = calculate_cost(
        selected_pages=selected_pages,
        copies=copies,
        color_mode=color_mode,
        sides=sides,
        paper_size=paper_size,
        finishing=finishing,
        settings=settings,
    )
    # Apply optional promo/coupon code server-side
    coupon_code = str(request.form.get("coupon_code") or "").strip().upper()
    if coupon_code:
        c_row = db.execute("SELECT * FROM coupons WHERE code = ? AND active = 1", (coupon_code,)).fetchone()
        if c_row:
            from services.pricing_service import calculate_cost as _calc_dec
            cost_info = _calc_dec(
                selected_pages=selected_pages,
                copies=copies,
                color_mode=color_mode,
                sides=sides,
                paper_size=paper_size,
                finishing=finishing,
                settings=settings,
                discount_percent=float(c_row["discount_percent"] or 0.0),
                discount_fixed=float(c_row["discount_fixed"] or 0.0),
            )
            db.execute("UPDATE coupons SET usage_count = usage_count + 1 WHERE code = ?", (coupon_code,))

    token = generate_token(db)
    now = datetime.now(timezone.utc).isoformat()
    explicit_owner = str(payload.get("admin") or request.args.get("admin") or session.get("customer_owner_admin") or "").strip()
    owner_admin = explicit_owner if explicit_owner else resolve_station_owner(db, station)
    db.execute(
        """
        INSERT INTO print_jobs (
            token, customer_name, customer_phone, customer_email, station, notes,
            original_filename, stored_filename, file_size, total_pages, selected_pages,
            page_range, copies, color_mode, sides, paper_size, orientation, finishing,
            estimated_cost, status, owner_admin, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)
        """,
        (
            token,
            customer_name,
            customer_phone,
            customer_email,
            station,
            notes,
            original_filename,
            stored_filename,
            file_size,
            total_pages,
            selected_pages,
            page_range_norm,
            copies,
            color_mode,
            sides,
            paper_size,
            orientation,
            finishing,
            cost_info["total"],
            owner_admin,
            now,
            now,
        ),
    )
    db.commit()

    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
    row, qmeta_map, print_result = _auto_dispatch_job(db, row, settings)

    return jsonify(
        {
            "job": serialize_job(row, qmeta_map.get(token)),
            "cost_breakdown": cost_info,
            "print_dispatch": print_result,
        }
    ), 201


@app.route("/api/jobs/<token>/print", methods=["POST"])
@require_admin
def api_job_print(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403

    payload = request.get_json(silent=True) or {}
    settings = get_settings()
    printer_name = str(payload.get("printer") or settings.get("selected_printer") or "").strip()

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE print_jobs SET status = 'printing', print_error = '', updated_at = ? WHERE token = ?",
        (now, token.upper()),
    )
    db.commit()

    result = dispatch_print_job(row, printer_name)
    done_at = datetime.now(timezone.utc).isoformat()
    if not result.get("ok"):
        db.execute(
            "UPDATE print_jobs SET status = 'queued', print_error = ?, updated_at = ? WHERE token = ?",
            (str(result.get("error", "Print trigger failed.")), done_at, token.upper()),
        )
        db.commit()
        return jsonify(result), 500

    db.execute(
        "UPDATE print_jobs SET status = 'ready', print_method = ?, printed_to = ?, output_file = ?, print_error = '', updated_at = ? WHERE token = ?",
        (
            str(result.get("method", "")),
            str(result.get("printer", "")),
            str(result.get("output_file", "")),
            done_at,
            token.upper(),
        ),
    )
    db.commit()
    out_saved = str(result.get("output_file") or "")
    if (
        out_saved
        and sys.platform == "win32"
        and str(settings.get("open_output_after_print", "1")) == "1"
        and Path(out_saved).exists()
    ):
        try:
            os.startfile(out_saved)
        except Exception as open_exc:
            logger.warning("Could not auto-open output PDF %s: %s", out_saved, open_exc)
    _queue_wake.set()
    updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    return jsonify({"job": serialize_job(updated), "print_dispatch": result})


@app.route("/api/jobs/<token>/cancel", methods=["POST"])
def api_job_customer_cancel(token: str):
    """Customer self-service cancel — only allowed while the job is still queued."""
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if row["status"] != "queued":
        return jsonify({
            "error": f"Cannot cancel because this job is already '{row['status']}'.",
        }), 409
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE print_jobs SET status = 'cancelled', updated_at = ? WHERE token = ?",
        (now, token.upper()),
    )
    log_print_event(db, token.upper(), "cancelled", "Cancelled by customer while queued")
    db.commit()
    updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    return jsonify({"job": serialize_job(updated)})


@app.route("/api/jobs/<token>/reprint", methods=["POST"])
@require_admin
def api_job_reprint(token: str):
    """Admin one-click reprint: clones an existing job into a fresh queued job."""
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Original print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403

    src_path = (UPLOAD_DIR / row["stored_filename"]).resolve()
    if not src_path.exists() or src_path.parent != UPLOAD_DIR.resolve():
        return jsonify({"error": "Original PDF file is no longer on disk."}), 404

    new_stored = f"{uuid.uuid4().hex}.pdf"
    shutil.copy2(src_path, UPLOAD_DIR / new_stored)
    new_token = generate_token(db)
    now = datetime.now(timezone.utc).isoformat()

    db.execute(
        """
        INSERT INTO print_jobs (
            token, customer_name, customer_phone, customer_email, station, notes,
            original_filename, stored_filename, file_size, total_pages, selected_pages,
            page_range, copies, color_mode, sides, paper_size, orientation, finishing,
            estimated_cost, status, priority, owner_admin, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)
        """,
        (
            new_token,
            row["customer_name"],
            row["customer_phone"],
            row["customer_email"],
            row["station"],
            f"Reprint of {row['token']}" + (f" · {row['notes']}" if row["notes"] else ""),
            row["original_filename"],
            new_stored,
            row["file_size"],
            row["total_pages"],
            row["selected_pages"],
            row["page_range"],
            row["copies"],
            row["color_mode"],
            row["sides"],
            row["paper_size"],
            row["orientation"],
            row["finishing"],
            row["estimated_cost"],
            row["owner_admin"] if "owner_admin" in row.keys() else "admin",
            now,
            now,
        ),
    )
    log_print_event(db, new_token, "reprint", f"Reprint requested from {row['token']}")
    db.commit()
    _queue_wake.set()
    new_row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (new_token,)).fetchone()
    qmeta = compute_queue_metadata(db, get_settings()).get(new_token)
    return jsonify({"job": serialize_job(new_row, qmeta)}), 201


@app.route("/api/jobs/<token>/retry", methods=["POST"])
@require_admin
def api_job_retry(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE print_jobs SET status = 'queued', print_error = '', updated_at = ? WHERE token = ?",
        (now, token.upper()),
    )
    log_print_event(db, token.upper(), "retry", "Operator retried print job")
    db.commit()
    _queue_wake.set()
    updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    qmeta = compute_queue_metadata(db, get_settings()).get(updated["token"])
    return jsonify({"job": serialize_job(updated, qmeta)})


@app.route("/api/jobs/<token>/priority", methods=["POST"])
@require_admin
def api_job_priority(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403
    payload = request.get_json(silent=True) or {}
    if payload.get("reset"):
        new_priority = 0
        detail = "Priority reset to normal"
    else:
        max_row = db.execute("SELECT COALESCE(MAX(priority), 0) FROM print_jobs WHERE status = 'queued'").fetchone()
        new_priority = int(max_row[0] or 0) + 1
        detail = f"Bumped to front of queue (priority {new_priority})"
    db.execute(
        "UPDATE print_jobs SET priority = ?, updated_at = ? WHERE token = ?",
        (new_priority, datetime.now(timezone.utc).isoformat(), token.upper()),
    )
    log_print_event(db, token.upper(), "priority_bump", detail)
    db.commit()
    updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    qmeta = compute_queue_metadata(db, get_settings()).get(updated["token"])
    return jsonify({"job": serialize_job(updated, qmeta)})


@app.route("/api/jobs/<token>/output")
@require_admin
def serve_job_output(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None or not row["output_file"]:
        abort(404)
    if not job_in_scope(row):
        abort(403)
    out_path = Path(row["output_file"]).resolve()
    if not out_path.exists() or out_path.parent != PRINTED_DIR.resolve():
        abort(404)
    as_attachment = request.args.get("download") == "1"
    return send_file(
        io.BytesIO(out_path.read_bytes()),
        mimetype="application/pdf",
        as_attachment=as_attachment,
        download_name=out_path.name,
    )


@app.route("/api/jobs/<token>", methods=["GET", "PATCH", "DELETE"])
def api_job_detail(token: str):
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404

    if request.method == "GET":
        settings = get_settings()
        qmeta = compute_queue_metadata(db, settings).get(row["token"])
        return jsonify({"job": serialize_job(row, qmeta)})

    if not is_admin_authed():
        return jsonify({"error": "Admin login required."}), 401
    if not job_in_scope(row):
        return jsonify({"error": "Access denied for this shop's job."}), 403

    if request.method == "PATCH":
        payload = request.get_json(silent=True) or {}
        new_status = str(payload.get("status", "")).strip().lower()
        if new_status not in VALID_STATUSES:
            return jsonify({"error": f"Status must be one of: {', '.join(VALID_STATUSES)}"}), 400
        now = datetime.now(timezone.utc).isoformat()
        if new_status == "queued":
            db.execute(
                "UPDATE print_jobs SET status = ?, print_error = '', updated_at = ? WHERE token = ?",
                (new_status, now, token.upper()),
            )
            _queue_wake.set()
        else:
            db.execute(
                "UPDATE print_jobs SET status = ?, updated_at = ? WHERE token = ?",
                (new_status, now, token.upper()),
            )
        db.commit()
        updated = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
        if new_status in ("ready", "completed", "cancelled"):
            _queue_wake.set()
        settings = get_settings()
        qmeta = compute_queue_metadata(db, settings).get(updated["token"])
        return jsonify({"job": serialize_job(updated, qmeta)})

    # DELETE
    file_path = UPLOAD_DIR / row["stored_filename"]
    if file_path.exists() and file_path.resolve().parent == UPLOAD_DIR.resolve():
        file_path.unlink(missing_ok=True)
    if "output_file" in row.keys() and row["output_file"]:
        out_p = Path(row["output_file"]).resolve()
        if out_p.exists() and out_p.parent == PRINTED_DIR.resolve():
            out_p.unlink(missing_ok=True)
    db.execute("DELETE FROM print_jobs WHERE token = ?", (token.upper(),))
    db.commit()
    return jsonify({"deleted": token.upper()})


@app.route("/api/jobs/<token>/file")
def serve_job_file(token: str):
    from services.db_adapter import load_file_from_db
    db = get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token.upper(),)).fetchone()
    if row is None:
        abort(404)
    pdf_bytes: bytes | None = None
    file_path = (UPLOAD_DIR / row["stored_filename"]).resolve()
    if file_path.exists() and file_path.parent == UPLOAD_DIR.resolve():
        pdf_bytes = file_path.read_bytes()
    else:
        pdf_bytes = load_file_from_db(db, row["stored_filename"])
    if not pdf_bytes:
        abort(404)
    as_attachment = request.args.get("download") == "1"
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=as_attachment,
        download_name=row["original_filename"],
    )


@app.errorhandler(413)
def handle_file_too_large(_err):
    return jsonify({"error": "File is too large. Maximum allowed PDF size is 50 MB."}), 413


import config as _pf_config
from routes.extended_routes import ext_bp, init_extended_tables
from routes.ops_routes import init_ops_tables, ops_bp
from routes.payment_routes import payment_bp
from routes.reliability_routes import init_reliability_tables, reliability_bp
from routes.resilience_routes import init_resilience_tables, resilience_bp
from routes.saas_routes import saas_bp, init_saas_tables
from services.db_adapter import init_job_files_table

_pf_config.configure_logging()
app.register_blueprint(ext_bp)
app.register_blueprint(ops_bp)
app.register_blueprint(payment_bp)
app.register_blueprint(reliability_bp)
app.register_blueprint(resilience_bp)
app.register_blueprint(saas_bp)

init_db()
init_job_files_table(DB_PATH)
init_extended_tables(DB_PATH)
init_saas_tables(DB_PATH)
init_resilience_tables(DB_PATH)
init_reliability_tables(DB_PATH)
init_ops_tables(DB_PATH)
ensure_queue_worker()

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--qt-print":
        # Standalone silent print helper mode (used when packaged as a single .exe bundle)
        sys.argv.pop(1)
        import qt_print
        raise SystemExit(qt_print.main())
    port = int(os.environ.get("PORT", _pf_config.PORT))
    print(f"\n  PrintFlow Express running on:")
    print(f"  - Local:   http://127.0.0.1:{port}")
    print(f"  - Network: http://{get_lan_ip()}:{port}")
    print(f"  - QR Print Portal: http://{get_lan_ip()}:{port}/print")
    print(f"  - Operator Admin:  http://127.0.0.1:{port}/admin\n")
    app.run(host=_pf_config.HOST, port=port, debug=(False if getattr(sys, "frozen", False) else _pf_config.DEBUG))
