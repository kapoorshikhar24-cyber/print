"""Operations & SaaS Enhancement Blueprint.

Implements:
1. SaaS Plan Tiers & Monthly Quota Tracking (Free / Pro / Enterprise)
2. Printer Paper Tray & Toner Remaining Counters with Low Alerts + One-Click Refill
3. Live Customer Support / Issue Reporting (Paper Jam / Wrong Print?)
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, request, session

ops_bp = Blueprint("ops", __name__)


def init_ops_tables(db_path: Path) -> None:
    """Create printer_counters and support_tickets tables + SaaS plan columns (idempotent)."""
    from services.db_adapter import connect_db
    conn = connect_db(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS printer_counters (
            owner_admin TEXT PRIMARY KEY,
            paper_capacity INTEGER NOT NULL DEFAULT 500,
            paper_remaining INTEGER NOT NULL DEFAULT 500,
            toner_capacity INTEGER NOT NULL DEFAULT 1500,
            toner_remaining INTEGER NOT NULL DEFAULT 1500,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT NOT NULL DEFAULT '',
            owner_admin TEXT NOT NULL DEFAULT '',
            issue_type TEXT NOT NULL DEFAULT 'other',
            message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        )
        """
    )
    # Safe column migrations on saas_users for subscription plans
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(saas_users)").fetchall()}
        if "saas_plan" not in cols:
            conn.execute("ALTER TABLE saas_users ADD COLUMN saas_plan TEXT NOT NULL DEFAULT 'free'")
        if "monthly_job_limit" not in cols:
            conn.execute("ALTER TABLE saas_users ADD COLUMN monthly_job_limit INTEGER NOT NULL DEFAULT 100")
    except Exception:
        pass
    conn.commit()
    conn.close()


def _pf():
    import app as pf
    return pf


def _current_owner() -> str:
    role = str(session.get("admin_role") or "super_admin")
    if role == "sub_user" and session.get("admin_parent"):
        return str(session.get("admin_parent")).strip()
    return str(session.get("admin_user") or "admin").strip()


# ---------------------------------------------------------------------------
# 1. SaaS Plan Tiers & Quota Tracking
# ---------------------------------------------------------------------------

@ops_bp.route("/api/saas/plans/<username>", methods=["GET", "POST"])
def api_saas_plan(username: str):
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    role = str(session.get("admin_role") or "")
    db = pf.get_db()
    clean = username.strip()

    if request.method == "GET":
        if role != "super_admin" and clean.lower() != _current_owner().lower():
            return jsonify({"error": "Forbidden."}), 403
        row = db.execute("SELECT username, saas_plan, monthly_job_limit FROM saas_users WHERE lower(username) = lower(?)", (clean,)).fetchone()
        if row is None:
            return jsonify({"username": clean, "saas_plan": "enterprise", "monthly_job_limit": 0, "used_this_month": 0})
        month_prefix = datetime.now(timezone.utc).strftime("%Y-%m")
        used = db.execute(
            "SELECT COUNT(*) FROM print_jobs WHERE lower(owner_admin) = lower(?) AND created_at LIKE ?",
            (row["username"], f"{month_prefix}%"),
        ).fetchone()[0]
        limit_val = int(row["monthly_job_limit"] or 0)
        return jsonify({
            "username": row["username"],
            "saas_plan": row["saas_plan"] or "free",
            "monthly_job_limit": limit_val,
            "used_this_month": int(used),
            "quota_exceeded": limit_val > 0 and used >= limit_val,
        })

    if role != "super_admin":
        return jsonify({"error": "Super Admin access required."}), 403
    row = db.execute("SELECT id, username FROM saas_users WHERE lower(username) = lower(?)", (clean,)).fetchone()
    if row is None:
        return jsonify({"error": "Admin not found."}), 404
    payload = request.get_json(silent=True) or {}
    plan = str(payload.get("saas_plan") or "free").strip().lower()
    if plan not in ("free", "pro", "enterprise"):
        plan = "free"
    default_limits = {"free": 100, "pro": 1000, "enterprise": 0}
    try:
        limit_val = int(payload.get("monthly_job_limit", default_limits[plan]))
    except (TypeError, ValueError):
        limit_val = default_limits[plan]
    limit_val = max(0, limit_val)
    db.execute(
        "UPDATE saas_users SET saas_plan = ?, monthly_job_limit = ? WHERE id = ?",
        (plan, limit_val, row["id"]),
    )
    pf.log_print_event(db, "SYSTEM", "plan_updated", f"Set '{row['username']}' plan to {plan.upper()} (limit={limit_val or 'unlimited'})")
    db.commit()
    return jsonify({"ok": True, "username": row["username"], "saas_plan": plan, "monthly_job_limit": limit_val})


# ---------------------------------------------------------------------------
# 2. Printer Paper & Toner Counter
# ---------------------------------------------------------------------------

def _get_or_init_counter(db, owner: str) -> dict:
    row = db.execute("SELECT * FROM printer_counters WHERE lower(owner_admin) = lower(?)", (owner,)).fetchone()
    if row is None:
        now = datetime.now(timezone.utc).isoformat()
        db.execute(
            """
            INSERT INTO printer_counters (owner_admin, paper_capacity, paper_remaining, toner_capacity, toner_remaining, updated_at)
            VALUES (?, 500, 500, 1500, 1500, ?)
            ON CONFLICT(owner_admin) DO NOTHING
            """,
            (owner, now),
        )
        db.commit()
        row = db.execute("SELECT * FROM printer_counters WHERE lower(owner_admin) = lower(?)", (owner,)).fetchone()
    p_cap = max(1, int(row["paper_capacity"] or 500))
    p_rem = max(0, int(row["paper_remaining"] or 0))
    t_cap = max(1, int(row["toner_capacity"] or 1500))
    t_rem = max(0, int(row["toner_remaining"] or 0))
    return {
        "owner_admin": row["owner_admin"],
        "paper_capacity": p_cap,
        "paper_remaining": p_rem,
        "paper_pct": round((p_rem / p_cap) * 100),
        "low_paper": (p_rem / p_cap) <= 0.20,
        "toner_capacity": t_cap,
        "toner_remaining": t_rem,
        "toner_pct": round((t_rem / t_cap) * 100),
        "low_toner": (t_rem / t_cap) <= 0.15,
        "updated_at": row["updated_at"],
    }


@ops_bp.route("/api/ops/counters")
def api_ops_counters_get():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    return jsonify(_get_or_init_counter(pf.get_db(), _current_owner()))


@ops_bp.route("/api/ops/counters/refill", methods=["POST"])
def api_ops_counters_refill():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    db = pf.get_db()
    owner = _current_owner()
    cur = _get_or_init_counter(db, owner)
    payload = request.get_json(silent=True) or {}
    target = str(payload.get("target") or "both").strip().lower()
    p_cap = max(10, int(payload.get("paper_capacity") or cur["paper_capacity"]))
    t_cap = max(50, int(payload.get("toner_capacity") or cur["toner_capacity"]))
    p_rem = p_cap if target in ("paper", "both") else cur["paper_remaining"]
    t_rem = t_cap if target in ("toner", "both") else cur["toner_remaining"]
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        UPDATE printer_counters
        SET paper_capacity = ?, paper_remaining = ?, toner_capacity = ?, toner_remaining = ?, updated_at = ?
        WHERE lower(owner_admin) = lower(?)
        """,
        (p_cap, p_rem, t_cap, t_rem, now, owner),
    )
    pf.log_print_event(db, "SYSTEM", "counter_refill", f"Refilled {target} counter for '{owner}'")
    db.commit()
    return jsonify(_get_or_init_counter(db, owner))


@ops_bp.route("/api/ops/counters/consume", methods=["POST"])
def api_ops_counters_consume():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    db = pf.get_db()
    owner = _current_owner()
    cur = _get_or_init_counter(db, owner)
    payload = request.get_json(silent=True) or {}
    sheets = max(0, int(payload.get("sheets") or 1))
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        UPDATE printer_counters
        SET paper_remaining = ?, toner_remaining = ?, updated_at = ?
        WHERE lower(owner_admin) = lower(?)
        """,
        (max(0, cur["paper_remaining"] - sheets), max(0, cur["toner_remaining"] - sheets), now, owner),
    )
    db.commit()
    return jsonify(_get_or_init_counter(db, owner))


# ---------------------------------------------------------------------------
# 3. Live Customer Support / Issue Reporting
# ---------------------------------------------------------------------------

@ops_bp.route("/api/ops/support", methods=["GET", "POST"])
def api_ops_support():
    pf = _pf()
    db = pf.get_db()
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        token = str(payload.get("token") or "").strip().upper()[:24]
        issue_type = str(payload.get("issue_type") or "other").strip().lower()[:32]
        message = str(payload.get("message") or "").strip()[:300]
        if not message:
            return jsonify({"error": "Please briefly describe the issue."}), 400
        owner = ""
        if token:
            jrow = db.execute("SELECT owner_admin FROM print_jobs WHERE token = ?", (token,)).fetchone()
            if jrow and "owner_admin" in jrow.keys():
                owner = str(jrow["owner_admin"] or "")
        now = datetime.now(timezone.utc).isoformat()
        db.execute(
            """
            INSERT INTO support_tickets (token, owner_admin, issue_type, message, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (token, owner, issue_type, message, now),
        )
        pf.log_print_event(db, token or "SUPPORT", "support_reported", f"[{issue_type}] {message}")
        db.commit()
        return jsonify({"ok": True, "message": "Issue sent to the shop operator. They will assist you shortly!"}), 201

    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    role = str(session.get("admin_role") or "")
    if role == "super_admin":
        rows = db.execute("SELECT * FROM support_tickets ORDER BY id DESC LIMIT 100").fetchall()
    else:
        owner = _current_owner()
        rows = db.execute(
            "SELECT * FROM support_tickets WHERE owner_admin = '' OR lower(owner_admin) = lower(?) ORDER BY id DESC LIMIT 100",
            (owner,),
        ).fetchall()
    return jsonify({
        "tickets": [
            {
                "id": r["id"],
                "token": r["token"],
                "issue_type": r["issue_type"],
                "message": r["message"],
                "status": r["status"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    })


@ops_bp.route("/api/ops/support/<int:ticket_id>/resolve", methods=["POST"])
def api_ops_support_resolve(ticket_id: int):
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    db = pf.get_db()
    db.execute("UPDATE support_tickets SET status = 'resolved' WHERE id = ?", (ticket_id,))
    db.commit()
    return jsonify({"ok": True, "id": ticket_id, "status": "resolved"})
