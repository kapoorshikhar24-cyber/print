"""Operational Resilience & Production Safety Systems for PrintFlow Express.

Covers:
1. Anti-spam rate limiting, max pages/order, and queue capacity limits
2. Privacy auto-shredding of uploaded files after confirmed print
3. Partial reprint & refund tracking (job_adjustments table)
4. Payment reconciliation & stale-pending detector
5. Printer driver capability advisory
6. Document preflight (HEIC/encrypted/oversized page-count)
7. Smart fast-track queue threshold (anti head-of-line blocking)
8. Remote print agent version check endpoint
9. Plain-language Windows printer error translator
"""
from __future__ import annotations

import math
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, render_template, request, session

resilience_bp = Blueprint("resilience", __name__)

AGENT_LATEST_VERSION = "2.1.0"
AGENT_MIN_VERSION = "2.0.0"

# In-memory sliding window for order submission rate limiting per IP
_order_hits: dict[str, list[float]] = defaultdict(list)

DEFAULT_RESILIENCE_SETTINGS: tuple[tuple[str, str], ...] = (
    ("max_orders_per_ip_per_10min", "15"),
    ("max_pages_per_order", "100"),
    ("max_queue_capacity", "50"),
    ("fast_track_enabled", "0"),
    ("fast_track_threshold_pages", "5"),
    ("auto_delete_after_print", "0"),
    ("geofence_enabled", "0"),
    ("geofence_lat", ""),
    ("geofence_lng", ""),
    ("geofence_address", ""),
    ("geofence_radius_m", "50"),
    ("nightly_cleanup_enabled", "1"),
    ("last_nightly_cleanup_at", ""),
    ("last_cleanup_summary", ""),
)


def haversine_distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return great-circle distance in meters between two GPS coordinates."""
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def init_resilience_tables(db_path: Path) -> None:
    """Create job_adjustments table and seed default resilience settings (idempotent)."""
    from services.db_adapter import connect_db
    conn = connect_db(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_adjustments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT NOT NULL,
            kind TEXT NOT NULL,
            pages_spec TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'recorded',
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL
        )
        """
    )
    for k, v in DEFAULT_RESILIENCE_SETTINGS:
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def _pf():
    import app as pf
    return pf


def _require_admin():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    return None


def translate_printer_error(raw_error: str) -> str:
    """Convert cryptic Windows/network/spooler errors into plain-language shop advice."""
    text = (raw_error or "").strip()
    low = text.lower()
    if not text:
        return ""
    if "shellexecute" in low or "error 31" in low or "no pdf print handler" in low:
        return "No silent PDF print app found on this PC. Install SumatraPDF (32-bit or 64-bit) or place SumatraPDF.exe inside the tools/ folder."
    if "offline" in low or "status=128" in low:
        return "Printer appears Offline. Check that the printer is powered ON, USB cable is firmly plugged in, and 'Use Printer Offline' is unchecked in Windows."
    if "paper" in low and ("out" in low or "empty" in low):
        return "Printer is out of paper. Refill the paper tray and press Resume on the printer."
    if "jam" in low:
        return "Paper jam detected. Open the printer cover, gently remove the stuck sheet, and close it to resume."
    if "timeout" in low or "timed out" in low:
        return "The printer did not confirm completion in time. Check the Windows Print Queue for stuck jobs before reprinting to avoid duplicate sheets."
    if "10061" in low or "actively refused" in low:
        return "Print Agent cannot reach the server. Confirm the PrintFlow server URL is correct and running."
    if "password" in low or "encrypted" in low:
        return "This PDF is password-protected. Ask the customer to upload an unlocked copy."
    if "heic" in low or "heif" in low:
        return "iPhone HEIC photo format is not supported directly. Ask the customer to share as JPG/PNG or PDF."
    return text


def check_order_abuse_limits(db: sqlite3.Connection, settings: dict[str, Any], client_ip: str, total_pages: int) -> tuple[bool, str, int]:
    """Enforce per-IP rate limit, max pages per order, and max active queue capacity.

    Returns (allowed, error_message, http_status).
    """
    max_pages = max(1, int(float(settings.get("max_pages_per_order", 100) or 100)))
    if total_pages > max_pages:
        return False, f"This order has {total_pages} pages, which exceeds the shop limit of {max_pages} pages per order.", 400

    max_queue = max(1, int(float(settings.get("max_queue_capacity", 50) or 50)))
    active_count = db.execute("SELECT COUNT(*) FROM print_jobs WHERE status IN ('queued', 'printing')").fetchone()[0]
    if active_count >= max_queue:
        return False, f"Print queue is temporarily full ({active_count}/{max_queue} active jobs). Please wait a few minutes and try again.", 429

    max_per_10 = max(1, int(float(settings.get("max_orders_per_ip_per_10min", 15) or 15)))
    now = time.monotonic()
    window = 600.0
    hits = [t for t in _order_hits[client_ip] if now - t < window]
    _order_hits[client_ip] = hits
    if len(hits) >= max_per_10:
        return False, f"Too many print requests from this device ({max_per_10} per 10 min). Please wait a moment.", 429
    hits.append(now)
    return True, "", 200


def shred_job_file_if_enabled(db: sqlite3.Connection, settings: dict[str, Any], token: str) -> bool:
    """Delete a job's uploaded source PDF after confirmed print when privacy auto-delete is ON."""
    if str(settings.get("auto_delete_after_print", "0")) != "1":
        return False
    pf = _pf()
    row = db.execute("SELECT stored_filename FROM print_jobs WHERE token = ?", (token,)).fetchone()
    if row is None or not row["stored_filename"]:
        return False
    fp = (pf.UPLOAD_DIR / Path(row["stored_filename"]).name).resolve()
    if fp.exists() and fp.parent == pf.UPLOAD_DIR.resolve():
        try:
            fp.unlink(missing_ok=True)
            pf.log_print_event(db, token, "privacy_shredded", "Uploaded PDF auto-deleted after confirmed print")
            return True
        except OSError:
            return False
    return False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@resilience_bp.route("/health")
@resilience_bp.route("/api/health")
def api_health():
    """Uptime & readiness endpoint for UptimeRobot / BetterStack / cloud monitors."""
    pf = _pf()
    import config
    from services.cleanup_service import disk_free_info
    from services.security_service import get_shop_now
    try:
        db = pf.get_db()
        queued = db.execute("SELECT COUNT(*) FROM print_jobs WHERE status = 'queued'").fetchone()[0]
        printing = db.execute("SELECT COUNT(*) FROM print_jobs WHERE status = 'printing'").fetchone()[0]
        db_ok = True
    except Exception:
        queued, printing, db_ok = 0, 0, False
    disk = disk_free_info(config.DATA_DIR)
    tz = str(config.SHOP_TIMEZONE)
    from services.db_adapter import is_postgres
    return jsonify({
        "ok": db_ok,
        "db_ok": db_ok,
        "db_backend": "neon_postgres" if is_postgres() else "sqlite",
        "queued": queued,
        "printing": printing,
        "timezone": tz,
        "local_time": get_shop_now(tz).isoformat(),
        "disk_free_mb": round(disk.get("free_bytes", 0) / (1024 * 1024), 1),
        "agent_latest_version": AGENT_LATEST_VERSION,
        "vercel": bool(config.IS_VERCEL),
    }), (200 if db_ok else 503)


@resilience_bp.route("/privacy")
def privacy_page():
    pf = _pf()
    return render_template(
        "legal.html",
        settings=pf.get_settings(),
        title="Privacy Policy",
        sections=[
            ("Data We Collect", "We collect only the customer name, mobile number, print options, and uploaded document needed to fulfill your print order."),
            ("Document Security & Auto-Deletion", "All documents are transmitted over HTTPS and used solely for printing. Shops may enable automatic file shredding immediately after confirmed printing."),
            ("Data Sharing", "We never sell or share customer documents or phone numbers with third parties for marketing."),
        ],
    )


@resilience_bp.route("/terms")
def terms_page():
    pf = _pf()
    return render_template(
        "legal.html",
        settings=pf.get_settings(),
        title="Terms of Service",
        sections=[
            ("Acceptable Content", "Customers are solely responsible for the legality and copyright ownership of all uploaded documents."),
            ("Order Acceptance", "Orders are processed sequentially subject to shop operating hours, printer availability, and payment confirmation when enabled."),
            ("Service Availability", "Automated printing relies on local printer hardware and network connectivity; estimated wait times are approximate."),
        ],
    )


@resilience_bp.route("/refund-policy")
def refund_policy_page():
    pf = _pf()
    return render_template(
        "legal.html",
        settings=pf.get_settings(),
        title="Refund & Cancellation Policy",
        sections=[
            ("Before Printing Starts", "Customers may cancel queued orders from the live tracking page before printing begins."),
            ("Failed or Partial Prints", "If a paper jam, out-of-toner issue, or hardware fault prevents full printing, the shop operator will either reprint the remaining pages or issue a full/partial refund."),
            ("Processing Time", "Approved online refunds are initiated promptly and typically reflect within 5–7 business days depending on your bank/UPI provider."),
        ],
    )


@resilience_bp.route("/api/saas/cleanup/status")
def api_cleanup_status():
    """Show current Neon job_files storage usage and nightly 11 PM IST cleanup status."""
    err = _require_admin()
    if err:
        return err
    if session.get("admin_role") != "super_admin":
        return jsonify({"error": "Super Admin access required."}), 403
    pf = _pf()
    db = pf.get_db()
    s = pf.get_settings()
    try:
        row = db.execute("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM job_files").fetchone()
        count = int(row[0] or 0)
        total_bytes = int(row[1] or 0)
    except Exception:
        count, total_bytes = 0, 0
    return jsonify({
        "enabled": str(s.get("nightly_cleanup_enabled", "1")) == "1",
        "schedule_ist": "Daily at 11:00 PM IST (17:30 UTC)",
        "stored_files_count": count,
        "stored_mb": round(total_bytes / (1024 * 1024), 2),
        "limit_mb": 500,
        "last_cleanup_at": str(s.get("last_nightly_cleanup_at") or ""),
        "last_cleanup_summary": str(s.get("last_cleanup_summary") or ""),
    })


@resilience_bp.route("/api/cron/nightly-cleanup", methods=["GET", "POST"])
def api_cron_nightly_cleanup():
    """Delete uploaded PDFs from Neon `job_files` (daily at 11:00 PM IST or manual Super Admin trigger).

    Keeps order history, revenue, and admin accounts untouched — only frees uploaded file bytes.
    """
    import hmac, os
    pf = _pf()
    cron_secret = (os.environ.get("CRON_SECRET") or "").strip()
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    if cron_secret:
        is_vercel_cron = hmac.compare_digest(auth_hdr, f"Bearer {cron_secret}")
    else:
        is_vercel_cron = bool(request.headers.get("X-Vercel-Cron"))
    is_super = pf.is_admin_authed() and session.get("admin_role") == "super_admin"
    is_manual = request.method == "POST"

    if not is_super and not is_vercel_cron:
        return jsonify({"error": "Super Admin login or valid Vercel Cron authorization required."}), 401

    db = pf.get_db()
    s = pf.get_settings()
    if not is_manual and str(s.get("nightly_cleanup_enabled", "1")) != "1":
        return jsonify({"ok": True, "skipped": True, "reason": "Nightly cleanup is disabled by Super Admin."})

    try:
        stats = db.execute("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM job_files").fetchone()
        deleted_count = int(stats[0] or 0)
        freed_bytes = int(stats[1] or 0)
        db.execute("DELETE FROM job_files")
    except Exception:
        deleted_count, freed_bytes = 0, 0

    # Also clean any local disk PDFs inside UPLOAD_DIR (skip branding logos folder)
    disk_deleted = 0
    try:
        if pf.UPLOAD_DIR.exists():
            for p in pf.UPLOAD_DIR.glob("*.pdf"):
                try:
                    p.unlink(missing_ok=True)
                    disk_deleted += 1
                except OSError:
                    pass
    except Exception:
        pass

    freed_mb = round(freed_bytes / (1024 * 1024), 2)
    now = datetime.now(timezone.utc).isoformat()
    summary = f"Deleted {deleted_count} DB file(s) ({freed_mb} MB freed) + {disk_deleted} temp PDF(s)"
    for k, v in (
        ("last_nightly_cleanup_at", now),
        ("last_cleanup_summary", summary),
    ):
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v),
        )
    pf.log_print_event(db, "SYSTEM", "nightly_cleanup", summary)
    db.commit()
    return jsonify({
        "ok": True,
        "deleted_db_files": deleted_count,
        "freed_mb": freed_mb,
        "deleted_disk_pdfs": disk_deleted,
        "summary": summary,
        "ran_at": now,
    })


@resilience_bp.route("/api/saas/cleanup/toggle", methods=["POST"])
def api_cleanup_toggle():
    pf = _pf()
    if not pf.is_admin_authed() or session.get("admin_role") != "super_admin":
        return jsonify({"error": "Super Admin access required."}), 403
    payload = request.get_json(silent=True) or {}
    enabled = "1" if payload.get("enabled", True) else "0"
    db = pf.get_db()
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('nightly_cleanup_enabled', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (enabled,),
    )
    pf.log_print_event(db, "SYSTEM", "cleanup_schedule", f"Nightly 11 PM IST cleanup {'ENABLED' if enabled == '1' else 'DISABLED'}")
    db.commit()
    return jsonify({"ok": True, "enabled": enabled == "1"})


@resilience_bp.route("/api/geofence/status")
def api_geofence_status():
    """Public check so the customer portal knows whether GPS distance lock is enabled."""
    s = _pf().get_settings()
    enabled = str(s.get("geofence_enabled", "0")) == "1"
    configured = bool(str(s.get("geofence_lat", "")).strip() and str(s.get("geofence_lng", "")).strip())
    return jsonify({
        "enabled": enabled and configured,
        "radius_m": int(float(s.get("geofence_radius_m", 50) or 50)),
    })


@resilience_bp.route("/api/geofence/settings", methods=["GET", "POST"])
def api_geofence_settings():
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    if request.method == "GET":
        s = pf.get_settings()
        return jsonify({
            "geofence_enabled": str(s.get("geofence_enabled", "0")) == "1",
            "geofence_lat": str(s.get("geofence_lat", "")),
            "geofence_lng": str(s.get("geofence_lng", "")),
            "geofence_address": str(s.get("geofence_address", "")),
            "geofence_radius_m": int(float(s.get("geofence_radius_m", 50) or 50)),
        })

    payload = request.get_json(silent=True) or {}
    enabled = bool(payload.get("geofence_enabled", False))
    lat_s = str(payload.get("geofence_lat") or "").strip()
    lng_s = str(payload.get("geofence_lng") or "").strip()
    addr_s = str(payload.get("geofence_address") or "").strip()[:300]
    try:
        radius = max(5, min(50000, int(float(payload.get("geofence_radius_m", 50) or 50))))
    except (TypeError, ValueError):
        radius = 50

    if enabled:
        try:
            lat_f, lng_f = float(lat_s), float(lng_s)
            if not (-90 <= lat_f <= 90 and -180 <= lng_f <= 180):
                return jsonify({"error": "Latitude must be -90..90 and longitude -180..180."}), 400
        except ValueError:
            return jsonify({"error": "Click 'Detect My Location' or pick a location before enabling geofencing."}), 400

    for k, v in (
        ("geofence_enabled", "1" if enabled else "0"),
        ("geofence_lat", lat_s),
        ("geofence_lng", lng_s),
        ("geofence_address", addr_s),
        ("geofence_radius_m", str(radius)),
    ):
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v),
        )
    pf.log_print_event(db, "SYSTEM", "geofence_updated", f"Geofence {'ON' if enabled else 'OFF'} (radius={radius}m, {addr_s[:60]})")
    db.commit()
    return jsonify({
        "ok": True,
        "geofence_enabled": enabled,
        "geofence_lat": lat_s,
        "geofence_lng": lng_s,
        "geofence_address": addr_s,
        "geofence_radius_m": radius,
    })


@resilience_bp.route("/api/geofence/check", methods=["POST"])
def api_geofence_check():
    """Verify whether a customer's GPS coordinates are within the shop's allowed radius."""
    s = _pf().get_settings()
    enabled = str(s.get("geofence_enabled", "0")) == "1"
    lat_s = str(s.get("geofence_lat", "")).strip()
    lng_s = str(s.get("geofence_lng", "")).strip()
    if not enabled or not lat_s or not lng_s:
        return jsonify({"allowed": True, "enabled": False, "distance_m": 0, "radius_m": 0})

    payload = request.get_json(silent=True) or {}
    try:
        u_lat = float(payload["lat"])
        u_lng = float(payload["lng"])
    except (KeyError, TypeError, ValueError):
        return jsonify({
            "allowed": False,
            "enabled": True,
            "error": "Location access is required to verify you are near the print shop.",
        }), 400

    shop_lat, shop_lng = float(lat_s), float(lng_s)
    radius_m = max(5, int(float(s.get("geofence_radius_m", 50) or 50)))
    dist_m = round(haversine_distance_m(u_lat, u_lng, shop_lat, shop_lng), 1)
    allowed = dist_m <= radius_m
    if allowed:
        msg = f"Location verified ({int(dist_m)} m from shop)."
    elif dist_m >= 1000:
        msg = f"You are {dist_m / 1000:.1f} km away. Orders are accepted only within {radius_m} m of the shop."
    else:
        msg = f"You are {int(dist_m)} m away. Orders are accepted only within {radius_m} m of the shop."
    return jsonify({
        "allowed": allowed,
        "enabled": True,
        "distance_m": dist_m,
        "radius_m": radius_m,
        "message": msg,
    }), (200 if allowed else 403)


@resilience_bp.route("/api/agent/version")
def api_agent_version():
    """Return latest/minimum supported PrintFlowAgent version for update checks."""
    return jsonify({
        "latest_version": AGENT_LATEST_VERSION,
        "min_version": AGENT_MIN_VERSION,
        "download_hint": "Admin -> Printer & Security -> Master Device Detector",
    })


@resilience_bp.route("/api/resilience/settings", methods=["GET", "POST"])
def api_resilience_settings():
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    if request.method == "GET":
        s = pf.get_settings()
        return jsonify({
            "max_orders_per_ip_per_10min": int(float(s.get("max_orders_per_ip_per_10min", 15) or 15)),
            "max_pages_per_order": int(float(s.get("max_pages_per_order", 100) or 100)),
            "max_queue_capacity": int(float(s.get("max_queue_capacity", 50) or 50)),
            "fast_track_enabled": str(s.get("fast_track_enabled", "0")) == "1",
            "fast_track_threshold_pages": int(float(s.get("fast_track_threshold_pages", 5) or 5)),
            "auto_delete_after_print": str(s.get("auto_delete_after_print", "0")) == "1",
        })

    payload = request.get_json(silent=True) or {}
    int_bounds = {
        "max_orders_per_ip_per_10min": (1, 500),
        "max_pages_per_order": (1, 2000),
        "max_queue_capacity": (1, 1000),
        "fast_track_threshold_pages": (1, 50),
    }
    for key, (lo, hi) in int_bounds.items():
        if key in payload:
            try:
                val = max(lo, min(hi, int(payload[key])))
                db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(val)),
                )
            except (TypeError, ValueError):
                pass
    for key in ("fast_track_enabled", "auto_delete_after_print"):
        if key in payload:
            val = "1" if payload[key] in (True, 1, "1", "true", "on") else "0"
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, val),
            )
    pf.log_print_event(db, "SYSTEM", "resilience_updated", "Updated protection, fast-track & privacy settings")
    db.commit()
    return jsonify({"ok": True})


@resilience_bp.route("/api/preflight/check", methods=["POST"])
def api_preflight_check():
    """Validate filename/format/page count before queueing and return plain-language advice."""
    pf = _pf()
    settings = pf.get_settings()
    payload = request.get_json(silent=True) or {}
    filename = str(payload.get("filename") or "").strip()
    pages = int(payload.get("pages", 1) or 1)
    ext = Path(filename).suffix.lower()

    warnings: list[str] = []
    ok = True
    if ext in (".heic", ".heif"):
        ok = False
        warnings.append(translate_printer_error("heic"))
    max_pages = max(1, int(float(settings.get("max_pages_per_order", 100) or 100)))
    if pages > max_pages:
        ok = False
        warnings.append(f"Order has {pages} pages (max allowed: {max_pages}). Split into smaller batches.")
    fast_on = str(settings.get("fast_track_enabled", "0")) == "1"
    ft_thresh = int(float(settings.get("fast_track_threshold_pages", 5) or 5))
    return jsonify({
        "ok": ok,
        "warnings": warnings,
        "max_pages_per_order": max_pages,
        "qualifies_fast_track": fast_on and pages <= ft_thresh,
    })


@resilience_bp.route("/api/jobs/<token>/partial-reprint", methods=["POST"])
def api_job_partial_reprint(token: str):
    """Record a partial reprint request after a paper jam / mid-job toner error."""
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean_tok = token.upper()
    t_clauses, t_params = pf.tenant_sql_clause()
    where_parts = ["token = ?", *t_clauses]
    row = db.execute(
        f"SELECT * FROM print_jobs WHERE {' AND '.join(where_parts)}",
        [clean_tok, *t_params],
    ).fetchone()
    if row is None:
        return jsonify({"error": "Job not found."}), 404
    payload = request.get_json(silent=True) or {}
    pages_spec = str(payload.get("pages") or "").strip()[:60]
    reason = str(payload.get("reason") or "Paper jam / partial print recovery").strip()[:200]
    actor = str(session.get("admin_user") or "admin")
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO job_adjustments (token, kind, pages_spec, amount, status, reason, actor, created_at)
        VALUES (?, 'partial_reprint', ?, 0.0, 'queued', ?, ?, ?)
        """,
        (clean_tok, pages_spec, reason, actor, now),
    )
    pf.log_print_event(db, clean_tok, "partial_reprint", f"Pages '{pages_spec or 'remaining'}' — {reason}")
    db.commit()
    return jsonify({"ok": True, "token": clean_tok, "pages": pages_spec, "reason": reason}), 201


@resilience_bp.route("/api/jobs/<token>/refund", methods=["POST"])
def api_job_refund(token: str):
    """Record a full or partial refund for a print job and update payment reconciliation."""
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean_tok = token.upper()
    t_clauses, t_params = pf.tenant_sql_clause()
    where_parts = ["token = ?", *t_clauses]
    row = db.execute(
        f"SELECT * FROM print_jobs WHERE {' AND '.join(where_parts)}",
        [clean_tok, *t_params],
    ).fetchone()
    if row is None:
        return jsonify({"error": "Job not found."}), 404
    payload = request.get_json(silent=True) or {}
    try:
        amount = round(max(0.0, float(payload.get("amount", row["estimated_cost"] or 0.0))), 2)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid refund amount."}), 400
    max_amt = round(float(row["estimated_cost"] or 0.0), 2)
    if max_amt > 0 and amount > max_amt:
        return jsonify({"error": f"Refund cannot exceed order total ({max_amt:.2f})."}), 400
    reason = str(payload.get("reason") or "Customer refund").strip()[:200]
    actor = str(session.get("admin_user") or "admin")
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO job_adjustments (token, kind, pages_spec, amount, status, reason, actor, created_at)
        VALUES (?, 'refund', '', ?, 'completed', ?, ?, ?)
        """,
        (clean_tok, amount, reason, actor, now),
    )
    db.execute("UPDATE print_jobs SET payment_status = 'refunded' WHERE token = ?", (clean_tok,))
    pf.log_print_event(db, clean_tok, "refunded", f"Refunded {amount:.2f} by {actor}: {reason}")
    db.commit()
    return jsonify({"ok": True, "token": clean_tok, "refund_amount": amount, "payment_status": "refunded"}), 201


@resilience_bp.route("/api/admin/reconciliation")
def api_admin_reconciliation():
    """Payment reconciliation summary including stale-pending (>15m) UPI warning flags."""
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    t_clauses, t_params = pf.tenant_sql_clause()
    t_where = f"WHERE {' AND '.join(t_clauses)}" if t_clauses else ""
    rows = db.execute(f"SELECT * FROM print_jobs {t_where}", t_params).fetchall()

    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    paid_total = 0.0
    pending_total = 0.0
    stale_pending: list[str] = []
    for r in rows:
        amt = float(r["estimated_cost"] or 0.0)
        pstat = (r["payment_status"] if "payment_status" in r.keys() else "pending") or "pending"
        if pstat == "paid":
            paid_total += amt
        elif pstat == "pending" and r["status"] != "cancelled":
            pending_total += amt
            try:
                dt = datetime.fromisoformat(str(r["created_at"]))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt < cutoff:
                    stale_pending.append(r["token"])
            except Exception:
                pass

    if t_clauses:
        t_tokens = [r["token"] for r in rows]
        if t_tokens:
            ph = ",".join("?" for _ in t_tokens)
            refund_total = float(
                db.execute(
                    f"SELECT COALESCE(SUM(amount), 0) FROM job_adjustments WHERE kind = 'refund' AND token IN ({ph})",
                    t_tokens,
                ).fetchone()[0] or 0.0
            )
        else:
            refund_total = 0.0
    else:
        refund_total = float(
            db.execute("SELECT COALESCE(SUM(amount), 0) FROM job_adjustments WHERE kind = 'refund'").fetchone()[0] or 0.0
        )
    return jsonify({
        "paid_total": round(paid_total, 2),
        "pending_total": round(pending_total, 2),
        "refunded_total": round(refund_total, 2),
        "net_collected": round(max(0.0, paid_total - refund_total), 2),
        "stale_pending_tokens": stale_pending,
        "stale_pending_count": len(stale_pending),
    })


@resilience_bp.route("/api/printer/capabilities")
def api_printer_capabilities():
    """Honest Windows driver capability advisory & error translator preview."""
    err = _require_admin()
    if err:
        return err
    pf = _pf()
    s = pf.get_settings()
    selected = str(s.get("selected_printer") or "")
    raw_err = str(request.args.get("error") or "")
    return jsonify({
        "selected_printer": selected or "System Default",
        "advisories": [
            "Budget USB printers may ignore software duplex/color flags and fall back to Windows driver defaults.",
            "Always run one test B&W duplex job after installing a new printer driver to confirm behavior.",
            "Install SumatraPDF for the most reliable silent PDF printing on Windows 7/10/11.",
        ],
        "translated_error": translate_printer_error(raw_err) if raw_err else "",
    })
