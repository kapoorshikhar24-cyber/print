"""Multi-tenant SaaS hierarchy: Super Admin, Admin onboarding, Sub-users, Fixed Station QRs & Heartbeat."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

saas_bp = Blueprint("saas", __name__)

HEARTBEAT_TIMEOUT_SECONDS = 120


def init_saas_tables(db_path: Path) -> None:
    """Create saas_users and stations tables safely (idempotent)."""
    conn = sqlite3.connect(db_path)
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
    for k, v in (
        ("qr_base_url", ""),
        ("qr_payment_enabled", "0"),
    ):
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return s[:48] or "counter-1"


def _pf():
    import app as pf
    return pf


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
        return jsonify({"error": "Admin login required."}), 401
    return None


@saas_bp.route("/s/<slug>")
def fixed_station_qr(slug: str):
    """Permanent fixed QR route for a station.

    Shows 'Counter Inactive' if the station is disabled, its owning Admin is
    deactivated, or its sub-server heartbeat has stopped.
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

    # Check if owning Admin account has been deactivated by Super Admin
    owner = db.execute("SELECT is_active FROM saas_users WHERE username = ?", (row["owner_admin"],)).fetchone()
    if owner is not None and not owner["is_active"]:
        return render_template(
            "counter_inactive.html",
            settings=settings,
            station_name=row["name"],
            reason="This counter is inactive because the shop admin account is deactivated.",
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
    """Sub-server / Print Station Agent pings this endpoint to mark the counter active."""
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


@saas_bp.route("/superadmin")
def superadmin_dashboard():
    pf = _pf()
    if not pf.is_admin_authed():
        return redirect(url_for("admin_login"))
    settings = pf.get_settings()
    lan_ip = pf.get_lan_ip()
    port = request.host.split(":")[-1] if ":" in request.host else "5000"
    default_base = str(settings.get("qr_base_url") or f"{request.scheme}://{lan_ip}:{port}").rstrip("/")
    return render_template("superadmin.html", settings=settings, default_base_url=default_base)


@saas_bp.route("/api/saas/admins", methods=["GET", "POST"])
def api_saas_admins():
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    if request.method == "GET":
        rows = db.execute("SELECT * FROM saas_users WHERE role = 'admin' ORDER BY id DESC").fetchall()
        return jsonify({
            "admins": [
                {
                    "username": r["username"],
                    "display_name": r["display_name"],
                    "is_active": bool(r["is_active"]),
                    "qr_payment_enabled": bool(r["qr_payment_enabled"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        })

    payload = request.get_json(silent=True) or {}
    username = _slugify(str(payload.get("username") or ""))
    display_name = str(payload.get("display_name") or username).strip()[:80]
    password = str(payload.get("password") or "").strip()
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400
    exists = db.execute("SELECT 1 FROM saas_users WHERE username = ?", (username,)).fetchone()
    if exists:
        return jsonify({"error": f"Admin '{username}' already exists."}), 409

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO saas_users (username, display_name, password_hash, role, parent_admin, is_active, qr_payment_enabled, created_at)
        VALUES (?, ?, ?, 'admin', 'super_admin', 1, 0, ?)
        """,
        (username, display_name, generate_password_hash(password), now),
    )
    pf.log_print_event(db, "SYSTEM", "admin_onboard", f"Super Admin onboarded admin '{username}'")
    db.commit()
    return jsonify({"ok": True, "username": username, "display_name": display_name, "is_active": True}), 201


@saas_bp.route("/api/saas/admins/<username>/toggle", methods=["POST"])
def api_saas_admin_toggle(username: str):
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    clean = _slugify(username)
    row = db.execute("SELECT * FROM saas_users WHERE username = ? AND role = 'admin'", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    new_active = 1 if payload.get("is_active", not bool(row["is_active"])) else 0
    db.execute("UPDATE saas_users SET is_active = ? WHERE username = ?", (new_active, clean))
    pf.log_print_event(db, "SYSTEM", "admin_status", f"Admin '{clean}' {'activated' if new_active else 'deactivated'}")
    db.commit()
    return jsonify({"ok": True, "username": clean, "is_active": bool(new_active)})


@saas_bp.route("/api/saas/subusers", methods=["GET", "POST"])
def api_saas_subusers():
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    if request.method == "GET":
        rows = db.execute("SELECT * FROM saas_users WHERE role = 'sub_user' ORDER BY id DESC").fetchall()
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
    base_url = str(settings.get("qr_base_url") or f"{request.scheme}://{pf.get_lan_ip()}:5000").rstrip("/")

    if request.method == "GET":
        rows = db.execute("SELECT * FROM stations ORDER BY id DESC").fetchall()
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
    base_url = str(pf.get_settings().get("qr_base_url") or f"{request.scheme}://{pf.get_lan_ip()}:5000").rstrip("/")
    return jsonify({"station": _serialize_station(updated, base_url)})


@saas_bp.route("/api/saas/settings", methods=["POST"])
def api_saas_settings():
    err = _require_saas_admin()
    if err:
        return err
    pf = _pf()
    db = pf.get_db()
    payload = request.get_json(silent=True) or {}

    for key in ("qr_base_url", "qr_payment_enabled", "require_payment_before_print"):
        if key not in payload:
            continue
        if key == "qr_base_url":
            val = str(payload[key] or "").strip().rstrip("/")[:200]
        else:
            val = "1" if payload[key] in (True, 1, "1", "true", "on") else "0"
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, val),
        )
    db.commit()
    s = pf.get_settings()
    return jsonify({
        "ok": True,
        "qr_base_url": str(s.get("qr_base_url") or ""),
        "qr_payment_enabled": str(s.get("qr_payment_enabled", "0")) == "1",
        "require_payment_before_print": str(s.get("require_payment_before_print", "0")) == "1",
    })
