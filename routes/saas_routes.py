"""Multi-tenant SaaS hierarchy: Super Admin, Sign-Up/Approval, Panel Permissions, Branding, Schedule & Fixed Station QRs."""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import generate_password_hash

import config
from services.qr_branding_service import VALID_PATTERNS

saas_bp = Blueprint("saas", __name__)

HEARTBEAT_TIMEOUT_SECONDS = 120
BRANDING_UPLOAD_DIR = (config.UPLOAD_DIR / "branding").resolve()
ALLOWED_LOGO_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

ALL_ADMIN_PANELS: tuple[str, ...] = (
    "queue",
    "qr",
    "pricing",
    "printer",
    "history",
    "coupons",
    "analytics",
    "branding",
    "schedule",
)

PANEL_LABELS: dict[str, str] = {
    "queue": "Live Queue",
    "qr": "QR & Poster",
    "pricing": "Pricing & Shop",
    "printer": "Printer & Security",
    "history": "History & Storage",
    "coupons": "Coupons & Promos",
    "analytics": "Analytics & Reports",
    "branding": "Shop Branding",
    "schedule": "Online/Offline Schedule",
}


def init_saas_tables(db_path: Path) -> None:
    """Create and migrate saas_users and stations tables safely (idempotent)."""
    BRANDING_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    from services.db_adapter import connect_db
    conn = connect_db(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS saas_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        """
    )
    # Safe idempotent column migrations for existing databases
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(saas_users)").fetchall()}
    migrations = (
        ("email", "TEXT NOT NULL DEFAULT ''"),
        ("phone", "TEXT NOT NULL DEFAULT ''"),
        ("address", "TEXT NOT NULL DEFAULT ''"),
        ("approval_status", "TEXT NOT NULL DEFAULT 'approved'"),
        ("allowed_panels", "TEXT NOT NULL DEFAULT ''"),
        ("brand_shop_name", "TEXT NOT NULL DEFAULT ''"),
        ("brand_tagline", "TEXT NOT NULL DEFAULT ''"),
        ("brand_color", "TEXT NOT NULL DEFAULT '#4f46e5'"),
        ("brand_accent", "TEXT NOT NULL DEFAULT '#0f172a'"),
        ("brand_logo", "TEXT NOT NULL DEFAULT ''"),
        ("qr_pattern", "TEXT NOT NULL DEFAULT 'rounded'"),
        ("brand_template", "TEXT NOT NULL DEFAULT 'classic'"),
        ("schedule_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("online_time", "TEXT NOT NULL DEFAULT '09:00'"),
        ("offline_time", "TEXT NOT NULL DEFAULT '21:00'"),
        ("open_days", "TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6'"),
        ("offline_message", "TEXT NOT NULL DEFAULT ''"),
        ("agent_downloaded_at", "TEXT NOT NULL DEFAULT ''"),
        ("account_uid", "TEXT NOT NULL DEFAULT ''"),
        ("recreated_gen", "INTEGER NOT NULL DEFAULT 1"),
    )
    for col, spec in migrations:
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE saas_users ADD COLUMN {col} {spec}")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS deleted_admins_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            snapshot_json TEXT NOT NULL,
            deleted_by TEXT NOT NULL DEFAULT 'super_admin',
            deleted_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_admin TEXT NOT NULL,
            agent_name TEXT NOT NULL DEFAULT '',
            level TEXT NOT NULL DEFAULT 'info',
            event TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            os_info TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    for k, v in (
        ("qr_base_url", ""),
        ("qr_payment_enabled", "0"),
        ("auto_approve_signups", "0"),
        ("global_schedule_enabled", "0"),
        ("global_online_time", "00:00"),
        ("global_offline_time", "23:59"),
        ("global_open_days", "0,1,2,3,4,5,6"),
        ("global_offline_message", "The portal is currently offline outside scheduled hours. Please check back later."),
    ):
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return s[:48] or "counter-1"


def _clean_username(raw: str) -> str:
    """Normalize a login username while preserving letters, digits, '.', '_', '-'."""
    s = re.sub(r"[^a-zA-Z0-9._-]+", "", (raw or "").strip())
    return s[:48]


def _pf():
    import app as pf
    return pf


def parse_allowed_panels(raw: str) -> list[str]:
    """Parse JSON list of panel IDs. Empty string means all panels allowed (legacy default)."""
    text = (raw or "").strip()
    if not text:
        return list(ALL_ADMIN_PANELS)
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [p for p in data if p in ALL_ADMIN_PANELS]
    except Exception:
        pass
    return list(ALL_ADMIN_PANELS)


def get_user_allowed_panels(db: sqlite3.Connection, username: str, role: str, parent_admin: str = "") -> list[str]:
    """Return allowed panels list for the current authenticated user."""
    if role == "super_admin":
        return list(ALL_ADMIN_PANELS)
    target = parent_admin if (role == "sub_user" and parent_admin) else username
    row = db.execute(
        "SELECT allowed_panels FROM saas_users WHERE lower(username) = lower(?)",
        (target,),
    ).fetchone()
    if row is None:
        return list(ALL_ADMIN_PANELS)
    return parse_allowed_panels(row["allowed_panels"] or "")


def panel_allowed_for_session(db: sqlite3.Connection, panel_id: str) -> bool:
    """True if the currently logged-in user can access `panel_id`."""
    role = str(session.get("admin_role") or "super_admin")
    if role == "super_admin":
        return True
    user = str(session.get("admin_user") or "")
    parent = str(session.get("admin_parent") or "")
    return panel_id in get_user_allowed_panels(db, user, role, parent)


def require_panel_access(panel_id: str):
    """Return a Flask 401/403 JSON response if current session lacks access to `panel_id`."""
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    if not panel_allowed_for_session(pf.get_db(), panel_id):
        label = PANEL_LABELS.get(panel_id, panel_id)
        return jsonify({"error": f"Access to '{label}' is disabled by Super Admin."}), 403
    return None


def _valid_hhmm(raw: str, fallback: str) -> str:
    s = (raw or "").strip()
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s):
        return s
    return fallback


def is_schedule_open(
    enabled: bool,
    online_time: str,
    offline_time: str,
    open_days: str,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Evaluate whether a scheduled online/offline window is currently open.

    Handles standard daytime windows (e.g. 09:00-21:00) and overnight windows (e.g. 22:00-06:00).
    `open_days` is a comma-separated list of weekday ints (0=Mon .. 6=Sun).
    """
    if not enabled:
        return True, ""
    if now is None:
        from services.security_service import get_shop_now
        now_dt = get_shop_now(str(config.SHOP_TIMEZONE))
    else:
        now_dt = now
    days_set: set[int] = set()
    for part in (open_days or "").split(","):
        p = part.strip()
        if p.isdigit() and 0 <= int(p) <= 6:
            days_set.add(int(p))
    if not days_set:
        days_set = {0, 1, 2, 3, 4, 5, 6}

    start_s = _valid_hhmm(online_time, "09:00")
    end_s = _valid_hhmm(offline_time, "21:00")
    sh, sm = map(int, start_s.split(":"))
    eh, em = map(int, end_s.split(":"))
    cur_min = now_dt.hour * 60 + now_dt.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    today = now_dt.weekday()

    if start_min <= end_min:
        is_open = (today in days_set) and (start_min <= cur_min < end_min)
    else:
        # Overnight window (e.g., 22:00 -> 06:00)
        if cur_min >= start_min:
            is_open = today in days_set
        elif cur_min < end_min:
            prev_day = (today - 1) % 7
            is_open = prev_day in days_set
        else:
            is_open = False

    if is_open:
        return True, ""
    return False, f"Online hours: {start_s} – {end_s}."


def check_global_schedule_open(settings: dict[str, Any], now: datetime | None = None) -> tuple[bool, str]:
    enabled = str(settings.get("global_schedule_enabled", "0")) == "1"
    if not enabled:
        return True, ""
    ok, hint = is_schedule_open(
        True,
        str(settings.get("global_online_time", "00:00")),
        str(settings.get("global_offline_time", "23:59")),
        str(settings.get("global_open_days", "0,1,2,3,4,5,6")),
        now=now,
    )
    if ok:
        return True, ""
    msg = str(settings.get("global_offline_message") or "").strip()
    return False, f"{msg} ({hint})".strip() if msg else f"Portal is offline right now. {hint}"


def get_shop_branding(
    db: sqlite3.Connection,
    settings: dict[str, Any],
    *,
    station_slug: str = "",
    admin_username: str = "",
) -> dict[str, Any]:
    """Return effective branding dict for a shop/station, falling back to global settings."""
    owner_user = (admin_username or "").strip()
    if not owner_user and station_slug:
        st = db.execute("SELECT owner_admin FROM stations WHERE lower(slug) = lower(?)", (_slugify(station_slug),)).fetchone()
        if st:
            owner_user = st["owner_admin"]
        else:
            # Also allow linking a customer portal directly via ?station=<admin_username>
            direct = db.execute("SELECT username FROM saas_users WHERE lower(username) = lower(?)", (station_slug.strip(),)).fetchone()
            if direct:
                owner_user = direct["username"]

    row = None
    if owner_user:
        row = db.execute(
            "SELECT * FROM saas_users WHERE lower(username) = lower(?)",
            (owner_user,),
        ).fetchone()

    shop_name = str(settings.get("shop_name") or "PrintFlow Express")
    tagline = str(settings.get("tagline") or "")
    color = "#4f46e5"
    accent = "#0f172a"
    logo = ""
    pattern = "rounded"
    template = "classic"

    if row is not None:
        if (row["brand_shop_name"] or "").strip():
            shop_name = row["brand_shop_name"].strip()
        elif (row["display_name"] or "").strip():
            shop_name = row["display_name"].strip()
        if (row["brand_tagline"] or "").strip():
            tagline = row["brand_tagline"].strip()
        if (row["brand_color"] or "").strip():
            color = row["brand_color"].strip()
        if (row["brand_accent"] or "").strip():
            accent = row["brand_accent"].strip()
        if (row["brand_logo"] or "").strip():
            logo = row["brand_logo"].strip()
        if (row["qr_pattern"] or "").strip() in VALID_PATTERNS:
            pattern = row["qr_pattern"].strip()
        if "brand_template" in row.keys() and (row["brand_template"] or "").strip() in ("classic", "gradient", "minimal", "bold"):
            template = row["brand_template"].strip()

    logo_url = f"/api/saas/branding/logo/{logo}" if logo else ""
    return {
        "owner_admin": owner_user,
        "shop_name": shop_name,
        "tagline": tagline,
        "brand_color": color,
        "brand_accent": accent,
        "brand_logo": logo,
        "brand_logo_url": logo_url,
        "qr_pattern": pattern,
        "brand_template": template,
        "portal_url": f"/print?station={owner_user}" if owner_user else "/print",
    }


def _station_is_alive(row: sqlite3.Row) -> tuple[bool, str]:
    """Return (alive, reason). Checks active flag and optional sub-server heartbeat."""
    if not row["is_active"]:
        return False, "This counter has been deactivated by the administrator."
    req_hb = bool(row["require_heartbeat"]) if "require_heartbeat" in row.keys() else False
    last_hb = (row["last_heartbeat"] or "").strip() if "last_heartbeat" in row.keys() else ""
    if req_hb:
        if not last_hb:
            return False, "The counter is inactive because the print server is not running on this station."
        try:
            dt = datetime.fromisoformat(last_hb)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - dt).total_seconds()
            if age > HEARTBEAT_TIMEOUT_SECONDS:
                return False, f"The counter is inactive — print server has not responded for {int(age)}s."
        except Exception:
            return False, "The counter is inactive because the print server is not running on this station."
    return True, ""


def _serialize_station(row: sqlite3.Row, base_url: str = "") -> dict[str, Any]:
    alive, reason = _station_is_alive(row)
    fixed = (row["fixed_qr_url"] or "").strip()
    if not fixed and base_url:
        fixed = f"{base_url.rstrip('/')}/s/{row['slug']}"
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "owner_admin": row["owner_admin"],
        "assigned_sub_user": row["assigned_sub_user"],
        "printer_name": row["printer_name"],
        "fixed_qr_url": fixed,
        "is_active": bool(row["is_active"]),
        "require_heartbeat": bool(row["require_heartbeat"]),
        "last_heartbeat": row["last_heartbeat"],
        "alive": alive,
        "inactive_reason": reason,
        "created_at": row["created_at"],
    }


def _require_saas_admin():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    return None


def _require_super_admin():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    if session.get("admin_role", "super_admin") != "super_admin":
        return jsonify({"error": "Super Admin access required."}), 403
    return None


# ---------------------------------------------------------------------------
# Self-service Admin Sign-Up
# ---------------------------------------------------------------------------

@saas_bp.route("/admin/signup", methods=["GET", "POST"])
def admin_signup():
    pf = _pf()
    settings = pf.get_settings()
    error = ""
    success = ""
    auto_approve = str(settings.get("auto_approve_signups", "0")) == "1"

    if request.method == "POST":
        shop_name = (request.form.get("shop_name") or "").strip()[:80]
        username = _slugify(request.form.get("username") or "")
        email = (request.form.get("email") or "").strip()[:120]
        phone = (request.form.get("phone") or "").strip()[:24]
        password = (request.form.get("password") or "").strip()
        confirm = (request.form.get("confirm_password") or "").strip()

        if not shop_name:
            error = "Please enter your shop name."
        elif len(username) < 3:
            error = "Username must be at least 3 characters."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif password != confirm:
            error = "Passwords do not match."
        else:
            db = pf.get_db()
            admin_user_root = str(settings.get("admin_username") or "admin").strip().lower()
            exists = db.execute("SELECT 1 FROM saas_users WHERE lower(username) = lower(?)", (username,)).fetchone()
            if exists or username == admin_user_root:
                error = f"Username '{username}' is already taken."
            else:
                now = datetime.now(timezone.utc).isoformat()
                approval = "approved" if auto_approve else "pending"
                active = 1 if auto_approve else 0
                db.execute(
                    """
                    INSERT INTO saas_users (
                        username, display_name, password_hash, role, parent_admin,
                        is_active, qr_payment_enabled, created_at,
                        email, phone, approval_status, brand_shop_name
                    ) VALUES (?, ?, ?, 'admin', 'super_admin', ?, 0, ?, ?, ?, ?, ?)
                    """,
                    (username, shop_name, generate_password_hash(password), active, now, email, phone, approval, shop_name),
                )
                pf.log_print_event(
                    db, "SYSTEM", "admin_signup",
                    f"New shop signup '{username}' ({shop_name}) — status: {approval}",
                )
                db.commit()
                if auto_approve:
                    success = f"Account '{username}' created! You can sign in now."
                else:
                    success = f"Sign-up submitted for '{shop_name}'! Super Admin must approve your account before you can sign in."

    return render_template(
        "admin_signup.html",
        settings=settings,
        error=error,
        success=success,
        auto_approve=auto_approve,
    )


# ---------------------------------------------------------------------------
# Fixed Station QR & Heartbeat
# ---------------------------------------------------------------------------

@saas_bp.route("/s/<slug>")
def fixed_station_qr(slug: str):
    """Permanent fixed QR route for a station.

    Checks global schedule, owning admin status & schedule, active flag & heartbeat.
    """
    pf = _pf()
    settings = pf.get_settings()
    db = pf.get_db()
    clean_slug = _slugify(slug)
    row = db.execute("SELECT * FROM stations WHERE slug = ?", (clean_slug,)).fetchone()
    if row is None:
        return render_template(
            "counter_inactive.html",
            settings=settings,
            station_name=clean_slug,
            reason="This QR station does not exist or has been removed.",
        ), 404

    branding = get_shop_branding(db, settings, station_slug=clean_slug)

    g_open, g_reason = check_global_schedule_open(settings)
    if not g_open:
        return render_template(
            "shop_closed.html",
            settings=settings,
            branding=branding,
            station=row["name"],
            closed_message=g_reason,
        ), 503

    owner = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?)", (row["owner_admin"],)).fetchone()
    if owner is not None:
        if not owner["is_active"]:
            return render_template(
                "counter_inactive.html",
                settings=settings,
                station_name=row["name"],
                reason="This counter is inactive because the shop admin account is deactivated.",
            ), 503
        s_open, s_hint = is_schedule_open(
            bool(owner["schedule_enabled"]),
            owner["online_time"],
            owner["offline_time"],
            owner["open_days"],
        )
        if not s_open:
            msg = (owner["offline_message"] or "").strip() or "This shop is currently offline."
            return render_template(
                "shop_closed.html",
                settings=settings,
                branding=branding,
                station=row["name"],
                closed_message=f"{msg} ({s_hint})".strip(),
            ), 503

    alive, reason = _station_is_alive(row)
    if not alive:
        return render_template(
            "counter_inactive.html",
            settings=settings,
            station_name=row["name"],
            reason=reason,
        ), 503

    return redirect(url_for("print_portal", station=row["slug"]))


@saas_bp.route("/api/stations/<slug>/heartbeat", methods=["POST"])
def api_station_heartbeat(slug: str):
    pf = _pf()
    db = pf.get_db()
    clean_slug = _slugify(slug)
    now = datetime.now(timezone.utc).isoformat()
    row = db.execute("SELECT id, is_active FROM stations WHERE slug = ?", (clean_slug,)).fetchone()
    if row is None:
        return jsonify({"error": "Station not found."}), 404
    db.execute("UPDATE stations SET last_heartbeat = ? WHERE slug = ?", (now, clean_slug))
    db.commit()
    return jsonify({"ok": True, "slug": clean_slug, "last_heartbeat": now, "is_active": bool(row["is_active"])})


# ---------------------------------------------------------------------------
# Super Admin Dashboard & APIs
# ---------------------------------------------------------------------------

@saas_bp.route("/superadmin")
def superadmin_dashboard():
    pf = _pf()
    if not pf.is_admin_authed():
        return redirect(url_for("admin_login"))
    if session.get("admin_role", "super_admin") != "super_admin":
        return redirect(url_for("admin_dashboard"))
    settings = pf.get_settings()
    default_base = str(settings.get("qr_base_url") or pf.get_public_base_url()).rstrip("/")
    return render_template(
        "superadmin.html",
        settings=settings,
        default_base_url=default_base,
        all_panels=ALL_ADMIN_PANELS,
        panel_labels=PANEL_LABELS,
    )


@saas_bp.route("/api/saas/admins", methods=["GET", "POST"])
def api_saas_admins():
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    if request.method == "GET":
        rows = db.execute("SELECT * FROM saas_users WHERE role = 'admin' ORDER BY id DESC").fetchall()
        return jsonify({
            "all_panels": list(ALL_ADMIN_PANELS),
            "panel_labels": PANEL_LABELS,
            "admins": [
                {
                    "username": r["username"],
                    "display_name": r["display_name"],
                    "email": r["email"] or "",
                    "phone": r["phone"] or "",
                    "address": r["address"] if "address" in r.keys() else "",
                    "account_uid": (r["account_uid"] if "account_uid" in r.keys() else "") or "",
                    "recreated_gen": int(r["recreated_gen"] or 1) if "recreated_gen" in r.keys() else 1,
                    "is_active": bool(r["is_active"]),
                    "approval_status": r["approval_status"] or "approved",
                    "allowed_panels": parse_allowed_panels(r["allowed_panels"] or ""),
                    "qr_payment_enabled": bool(r["qr_payment_enabled"]),
                    "brand_shop_name": r["brand_shop_name"] or r["display_name"],
                    "brand_color": r["brand_color"] or "#4f46e5",
                    "qr_pattern": r["qr_pattern"] or "rounded",
                    "schedule_enabled": bool(r["schedule_enabled"]),
                    "online_time": r["online_time"] or "09:00",
                    "offline_time": r["offline_time"] or "21:00",
                    "offline_message": r["offline_message"] or "",
                    "created_at": r["created_at"],
                }
                for r in rows
            ],
        })

    payload = request.get_json(silent=True) or {}
    username = _clean_username(str(payload.get("username") or ""))
    display_name = str(payload.get("display_name") or username).strip()[:80]
    email = str(payload.get("email") or "").strip()[:120]
    phone = str(payload.get("phone") or "").strip()[:24]
    address = str(payload.get("address") or "").strip()[:240]
    password = str(payload.get("password") or "").strip()
    if len(username) < 3:
        return jsonify({"error": "Username must be at least 3 characters (letters, numbers, ., _, -)."}), 400
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400
    exists = db.execute("SELECT 1 FROM saas_users WHERE lower(username) = lower(?)", (username,)).fetchone()
    if exists:
        return jsonify({"error": f"Admin '{username}' already exists."}), 409

    # Enforce strict single-Super-Admin policy: always create role='admin' here.
    if str(payload.get("role") or "").strip().lower() == "super_admin":
        return jsonify({"error": "Only one Super Admin account is allowed."}), 403
    root_admin = str(pf.get_settings().get("admin_username") or "admin").strip().lower()
    if username.lower() == root_admin:
        return jsonify({"error": "That username is reserved for Super Admin."}), 409

    now = datetime.now(timezone.utc).isoformat()
    # Assign a unique account_uid and generation counter so recreating the same
    # username/name is always clearly distinguishable from previously deleted records.
    prev_deleted = db.execute(
        "SELECT COUNT(*) FROM deleted_admins_archive WHERE lower(username) = lower(?)",
        (username,),
    ).fetchone()[0]
    recreated_gen = int(prev_deleted or 0) + 1
    account_uid = f"ADM-{secrets.token_hex(3).upper()}"
    db.execute(
        """
        INSERT INTO saas_users (
            username, display_name, password_hash, role, parent_admin,
            is_active, qr_payment_enabled, approval_status, brand_shop_name,
            email, phone, address, account_uid, recreated_gen, created_at
        ) VALUES (?, ?, ?, 'admin', 'super_admin', 1, 0, 'approved', ?, ?, ?, ?, ?, ?, ?)
        """,
        (username, display_name, generate_password_hash(password), display_name, email, phone, address, account_uid, recreated_gen, now),
    )
    pf.log_print_event(db, "SYSTEM", "admin_onboard", f"Super Admin created admin '{username}' ({account_uid}, gen #{recreated_gen})")
    db.commit()
    return jsonify({
        "ok": True,
        "username": username,
        "display_name": display_name,
        "email": email,
        "phone": phone,
        "address": address,
        "account_uid": account_uid,
        "recreated_gen": recreated_gen,
        "is_active": True,
        "login_url": "/admin/login",
    }), 201


@saas_bp.route("/api/saas/admins/<username>/toggle", methods=["POST"])
def api_saas_admin_toggle(username: str):
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    new_active = 1 if payload.get("is_active", not bool(row["is_active"])) else 0
    db.execute("UPDATE saas_users SET is_active = ? WHERE id = ?", (new_active, row["id"]))
    pf.log_print_event(db, "SYSTEM", "admin_status", f"Admin '{row['username']}' {'activated' if new_active else 'deactivated'}")
    db.commit()
    return jsonify({"ok": True, "username": row["username"], "is_active": bool(new_active)})


@saas_bp.route("/api/agent/log", methods=["POST"])
def api_agent_log_ingest():
    """Receive live startup diagnostics, warnings, and errors directly from a shop's .bat agent."""
    pf = _pf()
    if not pf._verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401
    payload = request.get_json(silent=True) or {}
    owner_admin = str(payload.get("admin_id") or payload.get("owner_admin") or "").strip()[:60]
    if not owner_admin:
        return jsonify({"error": "admin_id is required."}), 400
    agent_name = str(payload.get("agent_name") or "").strip()[:80]
    level = str(payload.get("level") or "info").strip().lower()
    if level not in ("info", "warn", "error"):
        level = "info"
    event = str(payload.get("event") or "status").strip()[:60]
    message = str(payload.get("message") or "").strip()[:400]
    os_info = str(payload.get("os_info") or "").strip()[:160]
    now = datetime.now(timezone.utc).isoformat()
    db = pf.get_db()
    db.execute(
        """
        INSERT INTO agent_logs (owner_admin, agent_name, level, event, message, os_info, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (owner_admin, agent_name, level, event, message, os_info, now),
    )
    if level in ("warn", "error"):
        pf.log_print_event(db, f"AGENT:{owner_admin}", f"agent_{event}", f"[{level.upper()}] {message}", agent_name, "Batch Agent")
    db.commit()
    return jsonify({"ok": True})


@saas_bp.route("/api/admin/agent-logs")
def api_admin_agent_logs():
    """Return agent diagnostics & errors strictly scoped to the logged-in admin (Super Admin sees all)."""
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    role = str(session.get("admin_role") or "")
    cur_user = str(session.get("admin_user") or "").strip()
    parent = str(session.get("admin_parent") or "").strip()
    owner = parent if (role == "sub_user" and parent) else cur_user

    if role == "super_admin":
        filter_admin = (request.args.get("admin") or "").strip()
        if filter_admin:
            rows = db.execute(
                "SELECT * FROM agent_logs WHERE lower(owner_admin) = lower(?) ORDER BY id DESC LIMIT 100",
                (filter_admin,),
            ).fetchall()
        else:
            rows = db.execute("SELECT * FROM agent_logs ORDER BY id DESC LIMIT 100").fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM agent_logs WHERE lower(owner_admin) = lower(?) ORDER BY id DESC LIMIT 100",
            (owner,),
        ).fetchall()

    return jsonify({
        "logs": [
            {
                "id": r["id"],
                "owner_admin": r["owner_admin"],
                "agent_name": r["agent_name"],
                "level": r["level"],
                "event": r["event"],
                "message": r["message"],
                "os_info": r["os_info"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    })


@saas_bp.route("/api/agent/setup-status")
def api_agent_setup_status():
    """Return whether the logged-in admin has downloaded the agent bundle and whether it is live."""
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    username = str(session.get("admin_user") or "").strip()
    row = db.execute("SELECT agent_downloaded_at FROM saas_users WHERE lower(username) = lower(?)", (username,)).fetchone()
    downloaded_at = ""
    if row is not None and "agent_downloaded_at" in row.keys():
        downloaded_at = str(row["agent_downloaded_at"] or "").strip()
    elif not row:
        downloaded_at = str(pf.get_settings().get("agent_downloaded_at") or "").strip()

    s = pf.get_settings()
    last_seen = str(s.get("agent_last_seen") or "").strip()
    connected = False
    age_s: float | None = None
    if last_seen:
        try:
            dt = datetime.fromisoformat(last_seen)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_s = (datetime.now(timezone.utc) - dt).total_seconds()
            connected = age_s <= 60
        except Exception:
            pass

    import os
    exe_url = (os.environ.get("AGENT_EXE_DOWNLOAD_URL") or "").strip()
    return jsonify({
        "admin_user": username,
        "downloaded": bool(downloaded_at),
        "downloaded_at": downloaded_at,
        "connected": connected,
        "agent_name": str(s.get("agent_name") or ""),
        "heartbeat_age_s": round(age_s, 1) if age_s is not None else None,
        "print_mode": str(s.get("print_mode", "server")),
        "exe_download_url": exe_url,
    })


@saas_bp.route("/api/agent/download/bat")
@saas_bp.route("/api/agent/download/bundle")
def api_agent_download_bundle():
    """Generate and serve ONE self-contained PrintFlow_Agent_<username>.bat file.

    Embeds agent_config.json, print_agent.py, and qt_print.py inside the single
    batch file (decoded at runtime into %TEMP%), so the user only downloads and
    double-clicks one single file — no ZIP extraction required.
    """
    err = _require_saas_admin()
    if err:
        return err
    import base64
    import io
    from flask import send_file

    pf = _pf()
    db = pf.get_db()
    username = str(session.get("admin_user") or "admin").strip()
    now = datetime.now(timezone.utc).isoformat()
    row = db.execute("SELECT id FROM saas_users WHERE lower(username) = lower(?)", (username,)).fetchone()
    if row is not None:
        db.execute("UPDATE saas_users SET agent_downloaded_at = ? WHERE id = ?", (now, row["id"]))
    else:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('agent_downloaded_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (now,),
        )
    if config.IS_VERCEL:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('print_mode', 'agent') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
    pf.log_print_event(db, "SYSTEM", "agent_downloaded", f"Admin '{username}' downloaded single .bat Print Agent")
    db.commit()

    server_url = request.host_url.rstrip("/")
    agent_key = str(pf.get_settings().get("agent_key") or "")
    safe_user = _clean_username(username) or "admin"

    cfg_bytes = json.dumps({
        "server": server_url,
        "admin_id": username,
        "printer": "",
        "name": f"{username}-pc",
        "key": agent_key,
        "interval": 2.0,
        "check_interval": 60.0,
        "self_delete": True,
    }, indent=2).encode("utf-8")

    def _b64_lines(prefix: str, data_bytes: bytes) -> list[str]:
        """Split Base64 into short <=72-char comment lines to stay far under cmd.exe's 8191-char limit."""
        if not data_bytes:
            return []
        b64 = base64.b64encode(data_bytes).decode("ascii")
        return [f"::{prefix}:{b64[i:i+72]}" for i in range(0, len(b64), 72)]

    pa_path = config.BASE_DIR / "print_agent.py"
    qt_path = config.BASE_DIR / "qt_print.py"
    pfe_path = config.BASE_DIR / "native_print_engine" / "PrintFlowPrint.exe"
    if not pfe_path.is_file():
        pfe_path = config.BASE_DIR / "Share_Agent" / "PrintFlowPrint.exe"
    pa_bytes = pa_path.read_bytes() if pa_path.is_file() else b""
    qt_bytes = qt_path.read_bytes() if qt_path.is_file() else b""
    pfe_bytes = pfe_path.read_bytes() if pfe_path.is_file() else b""

    # Pure ZERO-PYTHON PowerShell Print Agent with live diagnostics & error reporting to Admin website
    ps_agent_src = f"""$ErrorActionPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$WorkDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$CfgPath = Join-Path $WorkDir 'agent_config.json'
$LogPath = Join-Path $WorkDir 'agent.log'
$OsCaption = ''
$OsArch = if ([Environment]::Is64BitOperatingSystem) {{ '64-bit' }} else {{ '32-bit' }}
try {{
  $osObj = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
  $OsCaption = "$($osObj.Caption) ($($osObj.Version)) [$OsArch]"
}} catch {{
  $OsCaption = "Windows $([Environment]::OSVersion.Version.ToString()) [$OsArch]"
}}

function Write-Log($m, $lvl = 'info') {{
  $line = "[$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))] [$($lvl.ToUpper())] $m"
  Write-Host $line
  try {{ Add-Content -Path $LogPath -Value $line }} catch {{}}
}}

if (-not (Test-Path $CfgPath)) {{
  Write-Log 'Missing agent_config.json! Re-download the .bat file from your Admin Home Page.' 'error'
  Read-Host 'Press Enter to exit'
  exit 1
}}
try {{
  $cfg = Get-Content $CfgPath -Raw | ConvertFrom-Json
}} catch {{
  Write-Log "Corrupted agent_config.json: $($_.Exception.Message)" 'error'
  Read-Host 'Press Enter to exit'
  exit 1
}}

$Base = ($cfg.server).TrimEnd('/')
$AdminId = $cfg.admin_id
$AgentName = if ($cfg.name) {{ $cfg.name }} else {{ $env:COMPUTERNAME }}
$Key = if ($cfg.key) {{ $cfg.key }} else {{ '' }}
$Interval = if ($cfg.interval) {{ [int]$cfg.interval }} else {{ 5 }}
$Headers = @{{}}
if ($Key) {{ $Headers['X-Agent-Key'] = $Key }}

# Single-instance mutex so Startup + double-click never run duplicate print loops
$mutexName = "Global\\PrintFlowAgent_{safe_user}"
$createdNew = $false
try {{
  $script:pfMutex = New-Object System.Threading.Mutex($true, $mutexName, [ref]$createdNew)
  if (-not $createdNew) {{
    exit 0
  }}
}} catch {{}}

# Initialize native Windows System Tray icon (right-click -> Open Log / Open Admin / Exit)
$script:exitRequested = $false
$script:trayIcon = $null
try {{
  Add-Type -AssemblyName System.Windows.Forms | Out-Null
  Add-Type -AssemblyName System.Drawing | Out-Null
  $script:trayIcon = New-Object System.Windows.Forms.NotifyIcon
  $script:trayIcon.Icon = [System.Drawing.SystemIcons]::Application
  $script:trayIcon.Text = "PrintFlow Agent ($AdminId)"
  $ctxMenu = New-Object System.Windows.Forms.ContextMenuStrip
  $titleItem = $ctxMenu.Items.Add("PrintFlow Agent ($AdminId)")
  $titleItem.Enabled = $false
  $ctxMenu.Items.Add('-') | Out-Null
  $logItem = $ctxMenu.Items.Add('Open Agent Log')
  $logItem.Add_Click({{ try {{ if (Test-Path $LogPath) {{ Start-Process notepad.exe -ArgumentList $LogPath }} }} catch {{}} }})
  $admItem = $ctxMenu.Items.Add('Open Admin Panel')
  $admItem.Add_Click({{ try {{ Start-Process "$Base/admin" }} catch {{}} }})
  $ctxMenu.Items.Add('-') | Out-Null
  $exitItem = $ctxMenu.Items.Add('Exit PrintFlow Agent')
  $exitItem.Add_Click({{
    $script:exitRequested = $true
    if ($script:trayIcon) {{
      $script:trayIcon.Visible = $false
      $script:trayIcon.Dispose()
    }}
  }})
  $script:trayIcon.ContextMenuStrip = $ctxMenu
  $script:trayIcon.Visible = $true
}} catch {{}}

function Wait-TrayAware([int]$Seconds) {{
  $ticks = [Math]::Max(1, $Seconds * 10)
  for ($t = 0; $t -lt $ticks; $t++) {{
    if ($script:exitRequested) {{ return $true }}
    try {{ [System.Windows.Forms.Application]::DoEvents() }} catch {{}}
    Start-Sleep -Milliseconds 100
  }}
  return $false
}}

function Show-TrayTip($title, $msg, $icon = 'Info') {{
  try {{
    if ($script:trayIcon) {{
      $script:trayIcon.ShowBalloonTip(4000, $title, $msg, [System.Windows.Forms.ToolTipIcon]::$icon)
    }}
  }} catch {{}}
}}

$QueuePath = Join-Path $WorkDir '.pf_logq.dat'
$MaxQueueLines = 120

function Protect-QueueFile {{
  try {{
    if (Test-Path -LiteralPath $QueuePath) {{
      cmd /c "attrib +h +s `"$QueuePath`"" >$null 2>&1
    }}
  }} catch {{}}
}}

function Enqueue-OfflineLog($jsonLine) {{
  try {{
    if (Test-Path -LiteralPath $QueuePath) {{
      cmd /c "attrib -h -s -r `"$QueuePath`"" >$null 2>&1
    }}
    $lines = @()
    if (Test-Path -LiteralPath $QueuePath) {{
      $lines = @(Get-Content -LiteralPath $QueuePath -ErrorAction SilentlyContinue)
    }}
    $lines += $jsonLine
    if ($lines.Count -gt $MaxQueueLines) {{
      $lines = $lines[($lines.Count - $MaxQueueLines)..($lines.Count - 1)]
    }}
    [IO.File]::WriteAllLines($QueuePath, $lines, [Text.Encoding]::UTF8)
    Protect-QueueFile
  }} catch {{}}
}}

function Flush-LogQueue {{
  try {{
    if (-not (Test-Path -LiteralPath $QueuePath)) {{ return }}
    $lines = @(Get-Content -LiteralPath $QueuePath -ErrorAction SilentlyContinue | Where-Object {{ $_ -and $_.Trim().Length -gt 2 }})
    if ($lines.Count -eq 0) {{ return }}
    $remaining = @()
    $pushed = 0
    for ($i = 0; $i -lt $lines.Count; $i++) {{
      try {{
        Invoke-RestMethod -Method Post -Uri "$Base/api/agent/log" -Headers $Headers -ContentType 'application/json' -Body $lines[$i] -TimeoutSec 10 | Out-Null
        $pushed += 1
      }} catch {{
        $remaining = $lines[$i..($lines.Count - 1)]
        break
      }}
    }}
    cmd /c "attrib -h -s -r `"$QueuePath`"" >$null 2>&1
    if ($remaining.Count -eq 0) {{
      Remove-Item -LiteralPath $QueuePath -Force -ErrorAction SilentlyContinue
      if ($pushed -gt 0) {{ Write-Log "Synced $pushed offline log(s) to Admin server." }}
    }} else {{
      [IO.File]::WriteAllLines($QueuePath, $remaining, [Text.Encoding]::UTF8)
      Protect-QueueFile
    }}
  }} catch {{}}
}}

function Send-RemoteLog($lvl, $evt, $msg) {{
  $payload = @{{
    admin_id = $AdminId
    agent_name = $AgentName
    level = $lvl
    event = $evt
    message = $msg
    os_info = $OsCaption
  }} | ConvertTo-Json -Compress
  try {{
    Invoke-RestMethod -Method Post -Uri "$Base/api/agent/log" -Headers $Headers -ContentType 'application/json' -Body $payload -TimeoutSec 10 | Out-Null
  }} catch {{
    Enqueue-OfflineLog $payload
  }}
}}

function Find-PrintFlowPrint {{
  $paths = @(
    (Join-Path $WorkDir 'PrintFlowPrint.exe'),
    (Join-Path $WorkDir 'tools\\PrintFlowPrint.exe')
  )
  foreach ($p in $paths) {{ if ($p -and (Test-Path $p)) {{ return $p }} }}
  return $null
}}

function Find-Sumatra {{
  $paths = @(
    (Join-Path $WorkDir 'tools\\SumatraPDF.exe'),
    (Join-Path $WorkDir 'SumatraPDF.exe'),
    "$env:LOCALAPPDATA\\SumatraPDF\\SumatraPDF.exe",
    "$env:ProgramFiles\\SumatraPDF\\SumatraPDF.exe",
    "${{env:ProgramFiles(x86)}}\\SumatraPDF\\SumatraPDF.exe"
  )
  foreach ($p in $paths) {{ if ($p -and (Test-Path $p)) {{ return $p }} }}
  $cmd = Get-Command 'SumatraPDF.exe' -ErrorAction SilentlyContinue
  if ($cmd) {{ return $cmd.Source }}
  return $null
}}

# =========================================================================
# PRE-FLIGHT COMPATIBILITY CHECK (shown on UI + saved offline + sent)
# =========================================================================
$winMajor = [Environment]::OSVersion.Version.Major
$psVer = $PSVersionTable.PSVersion.ToString()
$dotnetRelease = 0
$dotnetLabel = 'Unknown'
try {{
  $ndp = Get-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full' -Name Release -ErrorAction SilentlyContinue
  if ($ndp) {{
    $dotnetRelease = [int]$ndp.Release
    $dotnetLabel = if ($dotnetRelease -ge 528040) {{ '4.8+' }} elseif ($dotnetRelease -ge 461808) {{ '4.7.2+' }} elseif ($dotnetRelease -ge 394802) {{ '4.6.2+' }} else {{ "Release $dotnetRelease" }}
  }}
}} catch {{}}

$freeMb = 0
try {{
  $driveLetter = (Split-Path -Qualifier $WorkDir).TrimEnd(':')
  $drv = Get-PSDrive -Name $driveLetter -ErrorAction SilentlyContinue
  if ($drv -and $drv.Free) {{ $freeMb = [Math]::Round($drv.Free / 1MB, 0) }}
}} catch {{}}

$DefaultPrinter = $null
try {{
  $prn = Get-CimInstance Win32_Printer -ErrorAction SilentlyContinue | Where-Object {{ $_.Default -eq $true }} | Select-Object -First 1
  if ($prn) {{ $DefaultPrinter = $prn.Name }}
}} catch {{}}

$pfeInit = Find-PrintFlowPrint
$sumatraInit = Find-Sumatra
$netOk = $false
try {{
  $hr = Invoke-RestMethod -Uri "$Base/health" -TimeoutSec 10
  if ($hr.ok -eq $true) {{ $netOk = $true }}
}} catch {{}}

$osOk = $winMajor -ge 10
$netFwOk = $dotnetRelease -ge 461808
$diskOk = ($freeMb -eq 0) -or ($freeMb -ge 200)
$printerOk = [bool]$DefaultPrinter
$activeEngineName = if ($pfeInit -and $osOk -and $netFwOk) {{ 'PrintFlowPrint (Native)' }} elseif ($sumatraInit) {{ 'SumatraPDF' }} else {{ 'WindowsPrint' }}
$verdict = if ($osOk -and $netFwOk -and $printerOk -and $netOk) {{ 'READY' }} elseif (-not $printerOk) {{ 'NEEDS_DEFAULT_PRINTER' }} elseif (-not $netOk) {{ 'OFFLINE_QUEUED' }} else {{ 'COMPAT_WARNING' }}

Write-Host ''
Write-Host '  --- PrintFlow Pre-Flight Compatibility Check ---'
Write-Host "  [$(if($osOk){{'PASS'}}else{{'WARN'}})] OS: $OsCaption"
Write-Host "  [PASS] PowerShell: v$psVer"
Write-Host "  [$(if($netFwOk){{'PASS'}}else{{'WARN'}})] .NET Framework: $dotnetLabel"
Write-Host "  [$(if($diskOk){{'PASS'}}else{{'WARN'}})] Free Disk Space: $freeMb MB"
Write-Host "  [$(if($printerOk){{'PASS'}}else{{'FAIL'}})] Default Printer: $(if($DefaultPrinter){{$DefaultPrinter}}else{{'NONE SET!'}})"
Write-Host "  [PASS] Print Engine: $activeEngineName"
Write-Host "  [$(if($netOk){{'PASS'}}else{{'WARN'}})] Internet / Server: $(if($netOk){{'Connected'}}else{{'Offline (logs saved hidden & auto-pushed later)'}})"
Write-Host "  >>> VERDICT: $verdict <<<"
Write-Host '  ------------------------------------------------'
Write-Host ''

$compatSummary = "Verdict=$verdict | OS=$OsCaption | PS=$psVer | .NET=$dotnetLabel | Disk=${{freeMb}}MB | Printer=$(if($DefaultPrinter){{$DefaultPrinter}}else{{'NONE'}}) | Engine=$activeEngineName | Net=$(if($netOk){{'OK'}}else{{'OFFLINE'}})"
Write-Log $compatSummary ($(if($verdict -eq 'READY'){{'info'}}elseif($verdict -eq 'NEEDS_DEFAULT_PRINTER'){{'error'}}else{{'warn'}}))
Send-RemoteLog ($(if($verdict -eq 'READY'){{'info'}}elseif($verdict -eq 'NEEDS_DEFAULT_PRINTER'){{'error'}}else{{'warn'}})) 'compat_report' $compatSummary
if ($script:trayIcon) {{
  $script:trayIcon.Text = ("PrintFlow ($AdminId): $verdict").Substring(0, [Math]::Min(63, ("PrintFlow ($AdminId): $verdict").Length))
  Show-TrayTip "PrintFlow Agent ($AdminId)" "Status: $verdict | Printer: $(if($DefaultPrinter){{$DefaultPrinter}}else{{'NONE'}})" ($(if($verdict -eq 'READY'){{'Info'}}elseif($verdict -eq 'NEEDS_DEFAULT_PRINTER'){{'Error'}}else{{'Warning'}}))
}}

if (-not $osOk) {{
  Send-RemoteLog 'warn' 'legacy_windows' "Legacy Windows ($OsCaption) - PrintFlowPrint needs Win 10/11; fallback engine: $activeEngineName"
}}
if (-not $printerOk) {{
  Send-RemoteLog 'error' 'printer_missing' 'No Default Printer set in Windows Settings -> Printers & scanners.'
}}

# Push any previously buffered offline logs now that startup completed
Flush-LogQueue

$LastCheck = (Get-Date).AddMinutes(-5)
$LastFlush = Get-Date
$netFailStreak = 0
while (-not $script:exitRequested) {{
  try {{
    try {{ [System.Windows.Forms.Application]::DoEvents() }} catch {{}}
    if (((Get-Date) - $LastFlush).TotalSeconds -ge 30) {{
      $LastFlush = Get-Date
      Flush-LogQueue
    }}
    if (((Get-Date) - $LastCheck).TotalSeconds -ge 60) {{
      $LastCheck = Get-Date
      try {{
        $st = Invoke-RestMethod -Uri "$Base/api/agent/admin-status?username=$AdminId" -Headers $Headers -TimeoutSec 10
        if ($st.should_uninstall -eq $true) {{
          Write-Log "ADMIN INACTIVE: $($st.reason) - removing local agent config." 'error'
          Send-RemoteLog 'warn' 'admin_inactive' $st.reason
          Remove-Item "$CfgPath" -Force -ErrorAction SilentlyContinue
          if ($script:trayIcon) {{ $script:trayIcon.Visible = $false; $script:trayIcon.Dispose() }}
          exit 0
        }}
      }} catch {{}}
    }}

    $body = @{{ agent_name = $AgentName }} | ConvertTo-Json -Compress
    $resp = Invoke-RestMethod -Method Post -Uri "$Base/api/agent/next" -Headers $Headers -ContentType 'application/json' -Body $body -TimeoutSec 45
    if ($netFailStreak -gt 0) {{
      Write-Log "Reconnected to server after $netFailStreak temporary error(s)."
      $netFailStreak = 0
    }}
    if (-not $resp.job) {{ if (Wait-TrayAware ([Math]::Max(2, $Interval))) {{ break }}; continue }}

    $job = $resp.job
    $tok = $job.token
    # Re-detect current Windows Default Printer live before every job (handles USB swaps!)
    try {{
      $prnNow = Get-CimInstance Win32_Printer -ErrorAction SilentlyContinue | Where-Object {{ $_.Default -eq $true }} | Select-Object -First 1
      if ($prnNow -and $prnNow.Name -and $prnNow.Name -ne $DefaultPrinter) {{
        Write-Log "Default printer changed live: $DefaultPrinter -> $($prnNow.Name)"
        $DefaultPrinter = $prnNow.Name
      }}
    }} catch {{}}
    Write-Log "Claimed $tok ($($job.original_filename)) - downloading PDF..."
    $tmpPdf = Join-Path $env:TEMP "$tok.pdf"
    try {{
      Invoke-WebRequest -Uri "$Base$($job.download_url)" -Headers $Headers -OutFile $tmpPdf -TimeoutSec 60 -UseBasicParsing
      if (-not (Test-Path $tmpPdf) -or (Get-Item $tmpPdf).Length -eq 0) {{
        throw 'Downloaded PDF file is empty or missing.'
      }}
      $pfe = Find-PrintFlowPrint
      $sumatra = Find-Sumatra
      if ($pfe -and $winMajor -ge 10) {{
        $copies = if ($job.copies) {{ [Math]::Max(1, [int]$job.copies) }} else {{ 1 }}
        $colorMode = if ($job.color_mode -eq 'color') {{ 'color' }} else {{ 'bw' }}
        $sidesMode = if ($job.sides -eq 'duplex-short') {{ 'duplex-short' }} elseif ($job.sides -eq 'duplex-long' -or $job.sides -eq 'duplex') {{ 'duplex-long' }} else {{ 'single' }}
        $paperMode = if ($job.paper_size) {{ [string]$job.paper_size }} else {{ 'A4' }}
        $pargs = @('--file', $tmpPdf, '--copies', "$copies", '--color', $colorMode, '--sides', $sidesMode, '--paper', $paperMode, '--stamp', "$tok")
        if ($DefaultPrinter) {{ $pargs += @('--printer', $DefaultPrinter) }}
        if ($DefaultPrinter -and ($DefaultPrinter -match 'Print to PDF|XPS Document Writer|Save as PDF')) {{
          $outDir = Join-Path $WorkDir 'printed_output'
          if (-not (Test-Path $outDir)) {{ New-Item -ItemType Directory -Path $outDir -Force | Out-Null }}
          $outPdf = Join-Path $outDir "$tok.pdf"
          $pargs += @('--output', $outPdf)
        }}
        $pfeOut = (& $pfe @pargs 2>&1 | Out-String).Trim()
        $pfeCode = $LASTEXITCODE
        if ($pfeCode -ne 0) {{
          throw "PrintFlowPrint failed (exit $pfeCode): $pfeOut"
        }}
        $method = 'PrintFlowPrint (Native Engine)'
      }} elseif ($sumatra) {{
        $copies = if ($job.copies) {{ [Math]::Max(1, [int]$job.copies) }} else {{ 1 }}
        $mode = if ($job.color_mode -eq 'bw') {{ 'monochrome' }} else {{ 'color' }}
        $sargs = @('-silent', '-exit-when-done', '-print-to-default', '-print-settings', "${{copies}}x,$mode", $tmpPdf)
        $p = Start-Process -FilePath $sumatra -ArgumentList $sargs -Wait -PassThru -WindowStyle Hidden
        if ($p.ExitCode -ne 0) {{ throw "SumatraPDF returned exit code $($p.ExitCode)" }}
        $method = 'SumatraPDF (Zero-Python)'
      }} else {{
        Start-Process -FilePath $tmpPdf -Verb Print -WindowStyle Hidden
        Start-Sleep -Seconds 4
        $method = 'Windows Print Verb (Zero-Python)'
      }}
      $okMsg = "Printed $tok via $method on $(if($DefaultPrinter){{$DefaultPrinter}}else{{'Default Printer'}})"
      $okBody = @{{ ok = $true; printer = $(if($DefaultPrinter){{$DefaultPrinter}}else{{'System Default'}}); method = $method; message = $okMsg }} | ConvertTo-Json -Compress
      Invoke-RestMethod -Method Post -Uri "$Base/api/agent/jobs/$tok/complete" -Headers $Headers -ContentType 'application/json' -Body $okBody -TimeoutSec 30 | Out-Null
      Write-Log "COMPLETED $tok ($method)"
      Send-RemoteLog 'info' 'print_completed' $okMsg
      Show-TrayTip 'Print Completed' "$tok printed via $method" 'Info'
    }} catch {{
      $errMsg = $_.Exception.Message
      Write-Log "FAILED $tok : $errMsg" 'error'
      Send-RemoteLog 'error' 'print_failed' "Job $tok failed: $errMsg"
      $failBody = @{{ ok = $false; printer = $(if($DefaultPrinter){{$DefaultPrinter}}else{{'System Default'}}); error = $errMsg }} | ConvertTo-Json -Compress
      try {{ Invoke-RestMethod -Method Post -Uri "$Base/api/agent/jobs/$tok/fail" -Headers $Headers -ContentType 'application/json' -Body $failBody -TimeoutSec 15 | Out-Null }} catch {{}}
    }} finally {{
      Remove-Item $tmpPdf -Force -ErrorAction SilentlyContinue
    }}
  }} catch {{
    $netFailStreak += 1
    $nErr = $_.Exception.Message
    if ($netFailStreak -eq 1 -or ($netFailStreak % 5) -eq 0) {{
      Write-Log "Network/server error (#$netFailStreak): $nErr" 'warn'
      Send-RemoteLog 'warn' 'network_error' "(#$netFailStreak) $nErr"
    }}
    $backoff = [Math]::Min(30, [Math]::Max(3, $Interval) * [Math]::Min(6, $netFailStreak))
    if (Wait-TrayAware $backoff) {{ break }}
  }}
}}
try {{
  if ($script:trayIcon) {{
    $script:trayIcon.Visible = $false
    $script:trayIcon.Dispose()
  }}
}} catch {{}}
Write-Log "PrintFlow Agent ($AdminId) exited cleanly via System Tray."
"""
    ps_bytes = ps_agent_src.encode("utf-8")

    bat_lines = [
        "@echo off",
        "setlocal",
        f"title PrintFlow Express Agent Setup - {safe_user}",
        'set "PF_SELF=%~f0"',
        f'if defined LOCALAPPDATA (set "PF_WORK=%LOCALAPPDATA%\\PrintFlowAgent_{safe_user}") else (set "PF_WORK=%USERPROFILE%\\PrintFlowAgent_{safe_user}")',
        'if not exist "%PF_WORK%" mkdir "%PF_WORK%" >nul 2>&1',
        "",
        "REM 1. Verify Admin ID is still active (TLS 1.2 enabled for Windows 7/8/10/11)",
        f'powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; try {{ $r = Invoke-RestMethod -Uri \'{server_url}/api/agent/admin-status?username={username}\' -TimeoutSec 10; if ($r.should_uninstall -eq $true) {{ exit 99 }} }} catch {{ }}"',
        "if errorlevel 99 (",
        '  rmdir /s /q "%PF_WORK%" >nul 2>&1',
        '  del /f /q "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\PrintFlowAgent_' + safe_user + '.lnk" >nul 2>&1',
        '  start "" /b cmd /c "timeout /t 2 /nobreak >nul & del /f /q ""%~f0"" >nul 2>&1"',
        "  exit /b 1",
        ")",
        "",
        "REM 2. Copy self to persistent local folder & register Windows Startup auto-boot",
        'copy /y "%PF_SELF%" "%PF_WORK%\\PrintFlow_Agent_Run.bat" >nul 2>&1',
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(\"$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\PrintFlowAgent_' + safe_user + '.lnk\"); $s.TargetPath = \"$env:PF_WORK\\PrintFlow_Agent_Run.bat\"; $s.WorkingDirectory = \"$env:PF_WORK\"; $s.WindowStyle = 7; $s.Save()" >nul 2>&1',
        "",
        "REM 3. Extract embedded config & agent files safely (no cmd.exe line-length limit!)",
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "$lines = Get-Content -LiteralPath $env:PF_SELF; function Save-B64($pfx, $out) { $b = ($lines | Where-Object { $_ -like (\'::\' + $pfx + \':*\') } | ForEach-Object { $_.Substring($pfx.Length + 3) }) -join \'\'; if ($b) { [IO.File]::WriteAllBytes($out, [Convert]::FromBase64String($b)) } }; Save-B64 \'CFG\' \"$env:PF_WORK\\agent_config.json\"; Save-B64 \'PA\' \"$env:PF_WORK\\print_agent.py\"; Save-B64 \'QT\' \"$env:PF_WORK\\qt_print.py\"; Save-B64 \'PS\' \"$env:PF_WORK\\print_agent.ps1\"; Save-B64 \'PFE\' \"$env:PF_WORK\\PrintFlowPrint.exe\""',
        "",
        "REM 4. Send immediate online heartbeat (TLS 1.2 enabled for all Windows versions)",
        f'powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; try {{ Invoke-RestMethod -Method Post -Uri \'{server_url}/api/agent/next\' -ContentType \'application/json\' -Body \'{{\\\"agent_name\\\":\\\"' + safe_user + '-pc\\\"}}\' -TimeoutSec 10 | Out-Null }} catch {{ }}" >nul 2>&1',
        "",
        "REM 5. Launch silently in Windows System Tray mode (no black cmd window!) & remove original .bat from Desktop/Downloads",
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "$psFile = Join-Path $env:PF_WORK \'print_agent.ps1\'; Start-Process -FilePath \'powershell.exe\' -WindowStyle Hidden -ArgumentList @(\'-NoProfile\',\'-STA\',\'-ExecutionPolicy\',\'Bypass\',\'-File\',(\'\"\' + $psFile + \'\"\'))"',
        'if /i not "%PF_SELF%"=="%PF_WORK%\\PrintFlow_Agent_Run.bat" (',
        '  start "" /b cmd /c "timeout /t 2 /nobreak >nul & del /f /q ""%~f0"" >nul 2>&1"',
        ")",
        "exit /b 0",
        "",
        "REM === Embedded Payload (auto-extracted by step 3) ===",
    ]
    bat_lines.extend(_b64_lines("CFG", cfg_bytes))
    bat_lines.extend(_b64_lines("PA", pa_bytes))
    bat_lines.extend(_b64_lines("QT", qt_bytes))
    bat_lines.extend(_b64_lines("PS", ps_bytes))
    bat_lines.extend(_b64_lines("PFE", pfe_bytes))
    bat_lines.append("")

    content = "\r\n".join(bat_lines).encode("utf-8")
    buf = io.BytesIO(content)
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=f"PrintFlow_Agent_{safe_user}.bat",
    )


@saas_bp.route("/api/agent/download/config")
def api_agent_download_config():
    """Return a pre-filled agent_config.json bound to the current server URL and logged-in admin."""
    err = _require_saas_admin()
    if err:
        return err
    import io
    from flask import send_file
    cfg = {
        "server": request.host_url.rstrip("/"),
        "admin_id": str(session.get("admin_user") or ""),
        "printer": "",
        "name": f"{session.get('admin_user') or 'counter'}-pc",
        "key": str(_pf().get_settings().get("agent_key") or ""),
        "interval": 2.0,
        "check_interval": 60.0,
        "self_delete": True,
    }
    buf = io.BytesIO(json.dumps(cfg, indent=2).encode("utf-8"))
    buf.seek(0)
    return send_file(buf, mimetype="application/json", as_attachment=True, download_name="agent_config.json")


@saas_bp.route("/api/agent/admin-status")
def api_agent_admin_status():
    """Verify whether an onboarded admin ID is still active.

    Remote print agents poll this endpoint whenever internet is connected.
    `should_uninstall` is True ONLY when the server definitively confirms the
    admin is deactivated, rejected, or deleted — never on transient errors.
    """
    pf = _pf()
    settings = pf.get_settings()
    expected_key = str(settings.get("agent_key") or "").strip()
    provided_key = (request.headers.get("X-Agent-Key") or request.args.get("key") or "").strip()
    if expected_key and provided_key != expected_key:
        return jsonify({"ok": False, "error": "Invalid agent key.", "should_uninstall": False}), 403

    username = (request.args.get("username") or "").strip()
    if not username:
        return jsonify({"ok": False, "error": "username query parameter is required.", "should_uninstall": False}), 400

    root_admin = str(settings.get("admin_username") or "admin").strip()
    if username.lower() == root_admin.lower():
        return jsonify({
            "ok": True,
            "username": root_admin,
            "exists": True,
            "is_active": True,
            "approval_status": "approved",
            "should_uninstall": False,
            "reason": "Root Super Admin is active.",
        })

    db = pf.get_db()
    row = db.execute(
        "SELECT username, role, is_active, approval_status FROM saas_users WHERE lower(username) = lower(?)",
        (username,),
    ).fetchone()
    if row is None:
        return jsonify({
            "ok": True,
            "username": username,
            "exists": False,
            "is_active": False,
            "approval_status": "deleted",
            "should_uninstall": True,
            "reason": "Admin account was deleted by Super Admin.",
        })

    approval = str(row["approval_status"] or "approved")
    active = bool(row["is_active"])
    if approval == "rejected":
        should_uninstall, reason = True, "Admin account was rejected by Super Admin."
    elif approval == "pending":
        should_uninstall, reason = False, "Admin account is pending Super Admin approval."
    elif not active:
        should_uninstall, reason = True, "Admin account has been deactivated by Super Admin."
    else:
        should_uninstall, reason = False, "Admin account is active."

    return jsonify({
        "ok": True,
        "username": row["username"],
        "exists": True,
        "is_active": active,
        "approval_status": approval,
        "should_uninstall": should_uninstall,
        "reason": reason,
    })


@saas_bp.route("/api/saas/admins/<username>/update", methods=["POST"])
def api_saas_admin_update(username: str):
    """Super Admin edits an admin's profile, branding, schedule, or status."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}

    display_name = str(payload.get("display_name", row["display_name"]) or "").strip()[:80]
    email = str(payload.get("email", row["email"]) or "").strip()[:120]
    phone = str(payload.get("phone", row["phone"]) or "").strip()[:24]
    address = str(payload.get("address", row["address"] if "address" in row.keys() else "") or "").strip()[:240]
    brand_color = str(payload.get("brand_color", row["brand_color"] or "#4f46e5")).strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", brand_color):
        brand_color = row["brand_color"] or "#4f46e5"
    qr_pattern = str(payload.get("qr_pattern", row["qr_pattern"] or "rounded")).strip().lower()
    if qr_pattern not in VALID_PATTERNS:
        qr_pattern = row["qr_pattern"] or "rounded"
    sched_enabled = 1 if payload.get("schedule_enabled", bool(row["schedule_enabled"])) else 0
    online_time = _valid_hhmm(str(payload.get("online_time", row["online_time"] or "09:00")), "09:00")
    offline_time = _valid_hhmm(str(payload.get("offline_time", row["offline_time"] or "21:00")), "21:00")
    offline_msg = str(payload.get("offline_message", row["offline_message"] or "") or "").strip()[:200]

    db.execute(
        """
        UPDATE saas_users
        SET display_name = ?, email = ?, phone = ?, address = ?,
            brand_color = ?, qr_pattern = ?,
            schedule_enabled = ?, online_time = ?, offline_time = ?, offline_message = ?
        WHERE id = ?
        """,
        (display_name, email, phone, address, brand_color, qr_pattern, sched_enabled, online_time, offline_time, offline_msg, row["id"]),
    )
    pf.log_print_event(db, "SYSTEM", "admin_updated", f"Super Admin updated profile/settings for '{row['username']}'")
    db.commit()
    return jsonify({"ok": True, "username": row["username"]})


@saas_bp.route("/api/saas/admins/<username>/reset-password", methods=["POST"])
def api_saas_admin_reset_password(username: str):
    """Super Admin sets or generates a new login password for an admin account.

    Existing passwords are stored as one-way hashes (never plaintext), so resetting
    and displaying the new password once is the secure way to recover access.
    """
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    new_password = str(payload.get("password") or "").strip()
    if not new_password:
        new_password = secrets.token_urlsafe(8)
    if len(new_password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400
    db.execute("UPDATE saas_users SET password_hash = ? WHERE id = ?", (generate_password_hash(new_password), row["id"]))
    pf.log_print_event(db, "SYSTEM", "admin_password_reset", f"Super Admin reset password for '{row['username']}'")
    db.commit()
    return jsonify({"ok": True, "username": row["username"], "new_password": new_password})


@saas_bp.route("/api/saas/admins/<username>/impersonate", methods=["POST"])
def api_saas_admin_impersonate(username: str):
    """Disabled for strict session isolation — sign out and sign in as the admin explicitly."""
    return jsonify({
        "error": "Session switching is disabled. Please sign out and sign in with that admin's credentials (or use another browser)."
    }), 403


@saas_bp.route("/api/saas/exit-impersonate", methods=["POST"])
def api_saas_exit_impersonate():
    return redirect(url_for("admin_login"))


@saas_bp.route("/api/saas/admins/<username>", methods=["DELETE"])
def api_saas_admin_delete(username: str):
    """Permanently delete an onboarded admin account and deactivate its sub-users/stations."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    exact_user = row["username"]
    snapshot = {k: row[k] for k in row.keys()}
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "INSERT INTO deleted_admins_archive (username, snapshot_json, deleted_by, deleted_at) VALUES (?, ?, ?, ?)",
        (exact_user, json.dumps(snapshot), str(session.get("admin_user") or "super_admin"), now),
    )
    db.execute("DELETE FROM saas_users WHERE id = ?", (row["id"],))
    db.execute("UPDATE saas_users SET is_active = 0 WHERE role = 'sub_user' AND lower(parent_admin) = lower(?)", (exact_user,))
    db.execute("UPDATE stations SET is_active = 0 WHERE lower(owner_admin) = lower(?)", (exact_user,))
    pf.log_print_event(db, "SYSTEM", "admin_deleted", f"Super Admin archived & deleted admin '{exact_user}'")
    db.commit()
    return jsonify({"ok": True, "deleted": exact_user, "recoverable": True})


@saas_bp.route("/api/saas/admins/archived")
def api_saas_admins_archived():
    """List deleted/archived admins kept permanently in the background."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    rows = db.execute("SELECT * FROM deleted_admins_archive ORDER BY id DESC LIMIT 100").fetchall()
    out = []
    for r in rows:
        try:
            snap = json.loads(r["snapshot_json"] or "{}")
        except Exception:
            snap = {}
        out.append({
            "archive_id": r["id"],
            "username": r["username"],
            "display_name": snap.get("display_name") or r["username"],
            "account_uid": snap.get("account_uid") or f"ARCH-{r['id']}",
            "recreated_gen": int(snap.get("recreated_gen") or 1),
            "deleted_by": r["deleted_by"],
            "deleted_at": r["deleted_at"],
        })
    return jsonify({"archived": out})


@saas_bp.route("/api/saas/admins/<username>/restore", methods=["POST"])
def api_saas_admin_restore(username: str):
    """Restore an accidentally deleted admin from deleted_admins_archive."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    arch = db.execute(
        "SELECT * FROM deleted_admins_archive WHERE lower(username) = lower(?) ORDER BY id DESC LIMIT 1",
        (clean,),
    ).fetchone()
    if arch is None:
        return jsonify({"error": "No archived backup found for this admin."}), 404
    snap = json.loads(arch["snapshot_json"])
    if db.execute("SELECT 1 FROM saas_users WHERE lower(username) = lower(?)", (snap["username"],)).fetchone():
        return jsonify({"error": f"Admin '{snap['username']}' already exists."}), 409
    cols = [k for k in snap.keys() if k != "id"]
    placeholders = ",".join("?" for _ in cols)
    db.execute(
        f"INSERT INTO saas_users ({','.join(cols)}) VALUES ({placeholders})",
        [snap[k] for k in cols],
    )
    pf.log_print_event(db, "SYSTEM", "admin_restored", f"Super Admin restored deleted admin '{snap['username']}'")
    db.commit()
    return jsonify({"ok": True, "restored": snap["username"]})


@saas_bp.route("/api/saas/logs")
def api_saas_logs():
    """Return system, login, admin, and print audit logs for Super Admin oversight."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    q = (request.args.get("q") or "").strip()
    try:
        limit = max(10, min(500, int(request.args.get("limit", 150))))
    except ValueError:
        limit = 150
    if q:
        like = f"%{q}%"
        rows = db.execute(
            """
            SELECT id, token, event, detail, printer, method, created_at
            FROM print_logs
            WHERE token LIKE ? OR event LIKE ? OR detail LIKE ? OR printer LIKE ?
            ORDER BY id DESC LIMIT ?
            """,
            (like, like, like, like, limit),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT id, token, event, detail, printer, method, created_at
            FROM print_logs
            ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return jsonify({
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
    })


@saas_bp.route("/api/saas/admins/<username>/approve", methods=["POST"])
def api_saas_admin_approve(username: str):
    """Approve or reject a pending self-service admin sign-up."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    action = str(payload.get("action") or "approve").strip().lower()
    if action == "reject":
        db.execute("UPDATE saas_users SET approval_status = 'rejected', is_active = 0 WHERE id = ?", (row["id"],))
        pf.log_print_event(db, "SYSTEM", "admin_rejected", f"Super Admin rejected signup '{row['username']}'")
        status, active = "rejected", False
    else:
        db.execute("UPDATE saas_users SET approval_status = 'approved', is_active = 1 WHERE id = ?", (row["id"],))
        pf.log_print_event(db, "SYSTEM", "admin_approved", f"Super Admin approved signup '{row['username']}'")
        status, active = "approved", True
    db.commit()
    return jsonify({"ok": True, "username": row["username"], "approval_status": status, "is_active": active})


@saas_bp.route("/api/saas/admins/<username>/permissions", methods=["POST"])
def api_saas_admin_permissions(username: str):
    """Super Admin sets which Admin panels are enabled for a specific admin account."""
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _clean_username(username)
    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?) AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    raw_panels = payload.get("allowed_panels", [])
    if not isinstance(raw_panels, list):
        return jsonify({"error": "allowed_panels must be a list."}), 400
    filtered = [p for p in raw_panels if p in ALL_ADMIN_PANELS]
    db.execute(
        "UPDATE saas_users SET allowed_panels = ? WHERE id = ?",
        (json.dumps(filtered), row["id"]),
    )
    pf.log_print_event(
        db, "SYSTEM", "admin_permissions",
        f"Updated panels for '{row['username']}': {', '.join(filtered) or 'none'}",
    )
    db.commit()
    return jsonify({"ok": True, "username": row["username"], "allowed_panels": filtered})


# ---------------------------------------------------------------------------
# Per-Shop Branding & Logo Upload
# ---------------------------------------------------------------------------

@saas_bp.route("/api/saas/branding", methods=["GET", "POST"])
def api_saas_branding():
    err = require_panel_access("branding")
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    role = str(session.get("admin_role") or "super_admin")
    target_user = str(request.values.get("username") or session.get("admin_user") or "").strip()
    if role != "super_admin":
        target_user = str(session.get("admin_parent") or session.get("admin_user") or "") if role == "sub_user" else str(session.get("admin_user") or "")

    if request.method == "GET":
        branding = get_shop_branding(db, pf.get_settings(), admin_username=target_user)
        branding["valid_patterns"] = list(VALID_PATTERNS)
        return jsonify(branding)

    # POST supports multipart/form-data (logo upload) or JSON
    data = request.form if request.form else (request.get_json(silent=True) or {})
    shop_name = str(data.get("brand_shop_name") or "").strip()[:60]
    tagline = str(data.get("brand_tagline") or "").strip()[:120]
    color = str(data.get("brand_color") or "#4f46e5").strip()
    accent = str(data.get("brand_accent") or "#0f172a").strip()
    pattern = str(data.get("qr_pattern") or "rounded").strip().lower()
    if pattern not in VALID_PATTERNS:
        pattern = "rounded"
    template = str(data.get("brand_template") or "classic").strip().lower()
    if template not in ("classic", "gradient", "minimal", "bold"):
        template = "classic"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#4f46e5"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = "#0f172a"

    logo_filename = ""
    row = db.execute("SELECT brand_logo FROM saas_users WHERE lower(username) = lower(?)", (target_user,)).fetchone()
    if row is not None:
        logo_filename = row["brand_logo"] or ""

    if data.get("remove_logo") in ("1", "true", True):
        logo_filename = ""

    file = request.files.get("logo")
    if file and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_LOGO_EXTS:
            return jsonify({"error": "Logo must be PNG, JPG, or WEBP."}), 400
        BRANDING_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = f"{_slugify(target_user)}_{secrets.token_hex(4)}{ext}"
        dest = (BRANDING_UPLOAD_DIR / safe_name).resolve()
        if dest.parent != BRANDING_UPLOAD_DIR:
            return jsonify({"error": "Invalid logo path."}), 400
        file.save(dest)
        logo_filename = safe_name

    if row is None:
        # Super Admin saving global default branding into settings table
        for k, v in (
            ("shop_name", shop_name or str(pf.get_settings().get("shop_name", "PrintFlow Express"))),
            ("tagline", tagline),
            ("brand_color", color),
            ("brand_accent", accent),
            ("qr_pattern", pattern),
            ("brand_logo", logo_filename),
        ):
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    else:
        db.execute(
            """
            UPDATE saas_users
            SET brand_shop_name = ?, brand_tagline = ?, brand_color = ?,
                brand_accent = ?, qr_pattern = ?, brand_logo = ?, brand_template = ?
            WHERE lower(username) = lower(?)
            """,
            (shop_name, tagline, color, accent, pattern, logo_filename, template, target_user),
        )
    pf.log_print_event(db, "SYSTEM", "branding_updated", f"Updated branding for '{target_user}' (pattern={pattern}, color={color})")
    db.commit()
    return jsonify(get_shop_branding(db, pf.get_settings(), admin_username=target_user))


@saas_bp.route("/api/saas/branding/logo/<filename>")
def api_saas_branding_logo(filename: str):
    clean = Path(filename).name
    if not clean or clean != filename or "/" in filename or "\\" in filename:
        return jsonify({"error": "Invalid filename."}), 400
    target = (BRANDING_UPLOAD_DIR / clean).resolve()
    if not target.exists() or target.parent != BRANDING_UPLOAD_DIR:
        return jsonify({"error": "Logo not found."}), 404
    return send_from_directory(BRANDING_UPLOAD_DIR, clean)


# ---------------------------------------------------------------------------
# Per-Shop Online / Offline Schedule
# ---------------------------------------------------------------------------

@saas_bp.route("/api/saas/schedule", methods=["GET", "POST"])
def api_saas_schedule():
    err = require_panel_access("schedule")
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    role = str(session.get("admin_role") or "super_admin")
    target_user = str(session.get("admin_user") or "")
    if role == "sub_user" and session.get("admin_parent"):
        target_user = str(session.get("admin_parent"))

    row = db.execute("SELECT * FROM saas_users WHERE lower(username) = lower(?)", (target_user,)).fetchone()
    if request.method == "GET":
        if row is None:
            s = pf.get_settings()
            return jsonify({
                "scope": "global",
                "schedule_enabled": str(s.get("global_schedule_enabled", "0")) == "1",
                "online_time": str(s.get("global_online_time", "00:00")),
                "offline_time": str(s.get("global_offline_time", "23:59")),
                "open_days": str(s.get("global_open_days", "0,1,2,3,4,5,6")),
                "offline_message": str(s.get("global_offline_message", "")),
            })
        return jsonify({
            "scope": "shop",
            "schedule_enabled": bool(row["schedule_enabled"]),
            "online_time": row["online_time"] or "09:00",
            "offline_time": row["offline_time"] or "21:00",
            "open_days": row["open_days"] or "0,1,2,3,4,5,6",
            "offline_message": row["offline_message"] or "",
        })

    payload = request.get_json(silent=True) or {}
    enabled = bool(payload.get("schedule_enabled", False))
    online_time = _valid_hhmm(str(payload.get("online_time") or "09:00"), "09:00")
    offline_time = _valid_hhmm(str(payload.get("offline_time") or "21:00"), "21:00")
    open_days_raw = payload.get("open_days", "0,1,2,3,4,5,6")
    if isinstance(open_days_raw, list):
        open_days = ",".join(str(int(d)) for d in open_days_raw if str(d).isdigit() and 0 <= int(d) <= 6)
    else:
        open_days = ",".join(p.strip() for p in str(open_days_raw).split(",") if p.strip().isdigit() and 0 <= int(p.strip()) <= 6)
    offline_msg = str(payload.get("offline_message") or "").strip()[:200]

    if row is None:
        for k, v in (
            ("global_schedule_enabled", "1" if enabled else "0"),
            ("global_online_time", online_time),
            ("global_offline_time", offline_time),
            ("global_open_days", open_days or "0,1,2,3,4,5,6"),
            ("global_offline_message", offline_msg),
        ):
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    else:
        db.execute(
            """
            UPDATE saas_users
            SET schedule_enabled = ?, online_time = ?, offline_time = ?,
                open_days = ?, offline_message = ?
            WHERE lower(username) = lower(?)
            """,
            (1 if enabled else 0, online_time, offline_time, open_days or "0,1,2,3,4,5,6", offline_msg, target_user),
        )
    pf.log_print_event(db, "SYSTEM", "schedule_updated", f"Updated schedule for '{target_user}' ({online_time}-{offline_time}, enabled={enabled})")
    db.commit()
    return jsonify({
        "ok": True,
        "schedule_enabled": enabled,
        "online_time": online_time,
        "offline_time": offline_time,
        "open_days": open_days or "0,1,2,3,4,5,6",
        "offline_message": offline_msg,
    })


# ---------------------------------------------------------------------------
# Sub-Users, Stations & Global Settings
# ---------------------------------------------------------------------------

@saas_bp.route("/api/saas/subusers", methods=["GET", "POST"])
def api_saas_subusers():
    err = _require_saas_admin()
    if err:
        return err
    role = session.get("admin_role", "super_admin")
    if role == "sub_user":
        return jsonify({"error": "Admins only."}), 403
    pf = _pf()
    db = pf.get_db()
    current_user = str(session.get("admin_user") or "admin").strip()
    if request.method == "GET":
        if role == "super_admin":
            rows = db.execute("SELECT * FROM saas_users WHERE role = 'sub_user' ORDER BY id DESC").fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM saas_users WHERE role = 'sub_user' AND lower(parent_admin) = lower(?) ORDER BY id DESC",
                (current_user,),
            ).fetchall()
        return jsonify({
            "sub_users": [
                {
                    "username": r["username"],
                    "display_name": r["display_name"],
                    "parent_admin": r["parent_admin"],
                    "assigned_station": r["assigned_station"],
                    "is_active": bool(r["is_active"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        })

    payload = request.get_json(silent=True) or {}
    username = _slugify(str(payload.get("username") or ""))
    display_name = str(payload.get("display_name") or username).strip()[:80]
    password = str(payload.get("password") or "").strip()
    parent_admin = _slugify(str(payload.get("parent_admin") or session.get("admin_user") or "admin"))
    assigned_station = _slugify(str(payload.get("assigned_station") or "")) if payload.get("assigned_station") else ""
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400
    exists = db.execute("SELECT 1 FROM saas_users WHERE username = ?", (username,)).fetchone()
    if exists:
        return jsonify({"error": f"Sub-user '{username}' already exists."}), 409

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO saas_users (username, display_name, password_hash, role, parent_admin, assigned_station, is_active, created_at)
        VALUES (?, ?, ?, 'sub_user', ?, ?, 1, ?)
        """,
        (username, display_name, generate_password_hash(password), parent_admin, assigned_station, now),
    )
    if assigned_station:
        db.execute("UPDATE stations SET assigned_sub_user = ? WHERE slug = ?", (username, assigned_station))
    pf.log_print_event(db, "SYSTEM", "subuser_created", f"Created sub-user '{username}' under '{parent_admin}'")
    db.commit()
    return jsonify({"ok": True, "username": username, "assigned_station": assigned_station}), 201


@saas_bp.route("/api/saas/stations", methods=["GET", "POST"])
def api_saas_stations():
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    settings = pf.get_settings()
    base_url = str(settings.get("qr_base_url") or pf.get_public_base_url()).rstrip("/")

    if request.method == "GET":
        role = session.get("admin_role", "super_admin")
        current_user = str(session.get("admin_user") or "admin").strip()
        if role == "super_admin":
            rows = db.execute("SELECT * FROM stations ORDER BY id DESC").fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM stations WHERE lower(owner_admin) = lower(?) ORDER BY id DESC",
                (current_user,),
            ).fetchall()
        return jsonify({
            "stations": [_serialize_station(r, base_url) for r in rows],
            "qr_base_url": base_url,
            "qr_payment_enabled": str(settings.get("qr_payment_enabled", "0")) == "1",
            "require_payment_before_print": str(settings.get("require_payment_before_print", "0")) == "1",
        })

    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()[:80]
    if not name:
        return jsonify({"error": "Station name is required."}), 400
    slug = _slugify(str(payload.get("slug") or name))
    owner_admin = _slugify(str(payload.get("owner_admin") or session.get("admin_user") or "admin"))
    assigned_sub_user = _slugify(str(payload.get("assigned_sub_user") or "")) if payload.get("assigned_sub_user") else ""
    printer_name = str(payload.get("printer_name") or "").strip()[:120]
    require_hb = 1 if payload.get("require_heartbeat") else 0
    fixed_qr_url = str(payload.get("fixed_qr_url") or "").strip()[:240] or f"{base_url}/s/{slug}"

    exists = db.execute("SELECT 1 FROM stations WHERE slug = ?", (slug,)).fetchone()
    if exists:
        return jsonify({"error": f"Station slug '{slug}' already exists."}), 409

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO stations (slug, name, owner_admin, assigned_sub_user, printer_name, fixed_qr_url, is_active, require_heartbeat, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (slug, name, owner_admin, assigned_sub_user, printer_name, fixed_qr_url, require_hb, now),
    )
    pf.log_print_event(db, "SYSTEM", "station_created", f"Created fixed QR station '{name}' (/s/{slug})")
    db.commit()
    row = db.execute("SELECT * FROM stations WHERE slug = ?", (slug,)).fetchone()
    return jsonify({"station": _serialize_station(row, base_url)}), 201


@saas_bp.route("/api/saas/stations/<slug>/update", methods=["POST"])
def api_saas_station_update(slug: str):
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean_slug = _slugify(slug)
    row = db.execute("SELECT * FROM stations WHERE slug = ?", (clean_slug,)).fetchone()
    if row is None:
        return jsonify({"error": "Station not found."}), 404
    payload = request.get_json(silent=True) or {}

    assigned_sub_user = row["assigned_sub_user"] if "assigned_sub_user" not in payload else (_slugify(str(payload["assigned_sub_user"])) if payload["assigned_sub_user"] else "")
    is_active = row["is_active"] if "is_active" not in payload else (1 if payload["is_active"] else 0)
    require_hb = row["require_heartbeat"] if "require_heartbeat" not in payload else (1 if payload["require_heartbeat"] else 0)
    fixed_qr_url = row["fixed_qr_url"] if "fixed_qr_url" not in payload else str(payload["fixed_qr_url"]).strip()[:240]

    db.execute(
        """
        UPDATE stations
        SET assigned_sub_user = ?, is_active = ?, require_heartbeat = ?, fixed_qr_url = ?
        WHERE slug = ?
        """,
        (assigned_sub_user, is_active, require_hb, fixed_qr_url, clean_slug),
    )
    if assigned_sub_user:
        db.execute("UPDATE saas_users SET assigned_station = ? WHERE username = ?", (clean_slug, assigned_sub_user))
    db.commit()
    updated = db.execute("SELECT * FROM stations WHERE slug = ?", (clean_slug,)).fetchone()
    base_url = str(pf.get_settings().get("qr_base_url") or pf.get_public_base_url()).rstrip("/")
    return jsonify({"station": _serialize_station(updated, base_url)})


@saas_bp.route("/api/saas/settings", methods=["POST"])
def api_saas_settings():
    err = _require_super_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    payload = request.get_json(silent=True) or {}

    toggle_keys = (
        "qr_payment_enabled",
        "require_payment_before_print",
        "auto_approve_signups",
        "global_schedule_enabled",
    )
    for key in toggle_keys:
        if key in payload:
            val = "1" if payload[key] in (True, 1, "1", "true", "on") else "0"
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, val),
            )

    if "qr_base_url" in payload:
        val = str(payload["qr_base_url"] or "").strip().rstrip("/")[:200]
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('qr_base_url', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (val,),
        )
    if "global_online_time" in payload:
        val = _valid_hhmm(str(payload["global_online_time"]), "00:00")
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('global_online_time', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (val,),
        )
    if "global_offline_time" in payload:
        val = _valid_hhmm(str(payload["global_offline_time"]), "23:59")
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('global_offline_time', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (val,),
        )
    if "global_open_days" in payload:
        raw_days = payload["global_open_days"]
        if isinstance(raw_days, list):
            val = ",".join(str(int(d)) for d in raw_days if str(d).isdigit() and 0 <= int(d) <= 6)
        else:
            val = ",".join(p.strip() for p in str(raw_days).split(",") if p.strip().isdigit() and 0 <= int(p.strip()) <= 6)
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('global_open_days', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (val or "0,1,2,3,4,5,6",),
        )
    if "global_offline_message" in payload:
        val = str(payload["global_offline_message"] or "").strip()[:200]
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('global_offline_message', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (val,),
        )

    db.commit()
    s = pf.get_settings()
    return jsonify({
        "ok": True,
        "qr_base_url": str(s.get("qr_base_url") or ""),
        "qr_payment_enabled": str(s.get("qr_payment_enabled", "0")) == "1",
        "require_payment_before_print": str(s.get("require_payment_before_print", "0")) == "1",
        "auto_approve_signups": str(s.get("auto_approve_signups", "0")) == "1",
        "global_schedule_enabled": str(s.get("global_schedule_enabled", "0")) == "1",
        "global_online_time": str(s.get("global_online_time", "00:00")),
        "global_offline_time": str(s.get("global_offline_time", "23:59")),
        "global_open_days": str(s.get("global_open_days", "0,1,2,3,4,5,6")),
        "global_offline_message": str(s.get("global_offline_message", "")),
    })
