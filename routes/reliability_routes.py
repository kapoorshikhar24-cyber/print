"""Smarter Pre-Print Reliability Checks for PrintFlow Express.

Implements:
1. Pre-print printer health gate (blocks online payment if shop agent heartbeat > 60s old)
2. Server-side payment webhook + amount match + idempotency lock (payment_events table)
3. Job lease (2 min) & 3-stage ACK handshake: downloaded -> sent_to_spooler -> spooler_completed / spooler_stalled
4. Pre-print document sanity check (PDF readable/unlocked, exact page count match, paper size check)
"""
from __future__ import annotations

import hashlib
import hmac
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request
from pypdf import PdfReader

reliability_bp = Blueprint("reliability", __name__)

HEARTBEAT_MAX_AGE_SECONDS = 60
LEASE_DURATION_SECONDS = 120
VALID_ACK_STAGES = ("downloaded", "sent_to_spooler", "spooler_completed", "spooler_stalled")
DEFAULT_SUPPORTED_PAPERS = ("A4", "A3", "Letter", "Legal")


def init_reliability_tables(db_path: Path) -> None:
    """Create payment_events and job_leases tables (idempotent, SQLite & Neon PostgreSQL)."""
    from services.db_adapter import connect_db
    conn = connect_db(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payment_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            token TEXT NOT NULL,
            amount_paise INTEGER NOT NULL DEFAULT 0,
            signature_ok INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_leases (
            token TEXT PRIMARY KEY,
            agent_name TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'claimed',
            lease_expires_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def _pf():
    import app as pf
    return pf


def check_payment_health_gate(settings: dict[str, Any], db: Any = None, station_slug: str = "") -> dict[str, Any]:
    """Return whether the shop printer is healthy enough to accept online payment."""
    mode = str(settings.get("print_mode", "server")).strip().lower()
    if mode != "agent":
        return {"allowed": True, "mode": mode, "heartbeat_age_s": None, "reason": "Local server printing mode active."}

    last_seen = str(settings.get("agent_last_seen") or "").strip()
    if station_slug and db is not None:
        row = db.execute("SELECT last_heartbeat, is_active FROM stations WHERE slug = ?", (station_slug,)).fetchone()
        if row is not None:
            if not row["is_active"]:
                return {"allowed": False, "mode": mode, "heartbeat_age_s": None, "reason": "This print station is currently disabled."}
            if (row["last_heartbeat"] or "").strip():
                last_seen = row["last_heartbeat"].strip()

    if not last_seen:
        return {
            "allowed": False,
            "mode": mode,
            "heartbeat_age_s": None,
            "reason": "Shop print agent is offline (no heartbeat received). Online payment blocked to protect your money.",
        }
    try:
        dt = datetime.fromisoformat(last_seen)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
    except Exception:
        return {"allowed": False, "mode": mode, "heartbeat_age_s": None, "reason": "Invalid agent heartbeat timestamp."}

    if age > HEARTBEAT_MAX_AGE_SECONDS:
        return {
            "allowed": False,
            "mode": mode,
            "heartbeat_age_s": round(age, 1),
            "reason": f"Shop printer PC has not responded for {int(age)}s (limit {HEARTBEAT_MAX_AGE_SECONDS}s). Online payment paused.",
        }
    return {"allowed": True, "mode": mode, "heartbeat_age_s": round(age, 1), "reason": "Print agent is online and ready."}


# ---------------------------------------------------------------------------
# 1. Pre-Print Printer Health Gate (before online payment)
# ---------------------------------------------------------------------------

@reliability_bp.route("/api/reliability/payment-gate")
def api_payment_gate():
    pf = _pf()
    station = (request.args.get("station") or "").strip()
    res = check_payment_health_gate(pf.get_settings(), pf.get_db(), station_slug=station)
    return jsonify(res), (200 if res["allowed"] else 503)


# ---------------------------------------------------------------------------
# 2. Server-Side Payment Webhook + Amount Match + Idempotency Lock
# ---------------------------------------------------------------------------

@reliability_bp.route("/api/reliability/payment-webhook", methods=["POST"])
def api_verified_payment_webhook():
    """Verify HMAC-SHA256 signature, exact order amount, and idempotency before releasing print job."""
    pf = _pf()
    raw_body = request.get_data() or b""
    secret = (os.environ.get("RAZORPAY_WEBHOOK_SECRET") or os.environ.get("PRINTFLOW_WEBHOOK_SECRET") or "").strip()
    if not secret:
        return jsonify({"error": "Webhook secret not configured on server."}), 503

    sig = (request.headers.get("X-Razorpay-Signature") or request.headers.get("X-PrintFlow-Signature") or "").strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not sig or not hmac.compare_digest(sig, expected):
        return jsonify({"error": "Invalid webhook signature."}), 401

    payload = request.get_json(silent=True) or {}
    event_id = str(payload.get("event_id") or "").strip()
    token = str(payload.get("token") or "").strip().upper()
    try:
        amount_paise = int(payload.get("amount_paise", -1))
    except (TypeError, ValueError):
        amount_paise = -1

    if not event_id or not token or amount_paise < 0:
        return jsonify({"error": "event_id, token, and amount_paise are required."}), 400

    db = pf.get_db()
    # Idempotency lock: ignore already-processed webhook event IDs
    dup = db.execute("SELECT 1 FROM payment_events WHERE event_id = ?", (event_id,)).fetchone()
    if dup is not None:
        return jsonify({"ok": True, "duplicate": True, "token": token})

    job = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
    if job is None:
        return jsonify({"error": "Order not found."}), 404

    expected_paise = int(round(float(job["estimated_cost"] or 0.0) * 100))
    if amount_paise != expected_paise:
        return jsonify({
            "error": f"Amount mismatch (received {amount_paise}, expected {expected_paise}). Order NOT released.",
        }), 400

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "INSERT INTO payment_events (event_id, token, amount_paise, signature_ok, created_at) VALUES (?, ?, ?, 1, ?)",
        (event_id, token, amount_paise, now),
    )
    db.execute("UPDATE print_jobs SET payment_status = 'paid', updated_at = ? WHERE token = ?", (now, token))
    pf.log_print_event(db, token, "payment_verified", f"Webhook verified exact amount ({amount_paise} paise, event={event_id})")
    db.commit()
    return jsonify({"ok": True, "duplicate": False, "token": token, "payment_status": "paid"})


# ---------------------------------------------------------------------------
# 3. Job Lease & 3-Stage ACK Handshake
# ---------------------------------------------------------------------------

@reliability_bp.route("/api/agent/jobs/<token>/ack", methods=["POST"])
def api_agent_job_ack(token: str):
    """Explicit 3-stage ACK: downloaded -> sent_to_spooler -> spooler_completed (or spooler_stalled)."""
    pf = _pf()
    if not pf._verify_agent_key():
        return jsonify({"error": "Invalid agent key."}), 401

    payload = request.get_json(silent=True) or {}
    stage = str(payload.get("stage") or "").strip().lower()
    agent_name = str(payload.get("agent_name") or "Print Station").strip()[:80]
    detail = str(payload.get("detail") or "").strip()[:240]
    if stage not in VALID_ACK_STAGES:
        return jsonify({"error": f"Invalid stage. Must be one of: {', '.join(VALID_ACK_STAGES)}"}), 400

    clean_tok = token.upper()
    db = pf.get_db()
    job = db.execute("SELECT * FROM print_jobs WHERE token = ?", (clean_tok,)).fetchone()
    if job is None:
        return jsonify({"error": "Job not found."}), 404

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    lease_exp = (now_dt + timedelta(seconds=LEASE_DURATION_SECONDS)).isoformat()

    db.execute(
        """
        INSERT INTO job_leases (token, agent_name, stage, lease_expires_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(token) DO UPDATE SET
            agent_name = excluded.agent_name,
            stage = excluded.stage,
            lease_expires_at = excluded.lease_expires_at,
            updated_at = excluded.updated_at
        """,
        (clean_tok, agent_name, stage, lease_exp, now),
    )

    if stage == "spooler_completed":
        db.execute("UPDATE print_jobs SET status = 'ready', print_error = '', updated_at = ? WHERE token = ?", (now, clean_tok))
        pf.log_print_event(db, clean_tok, "ack_completed", detail or "Spooler confirmed completed", agent_name, "Agent ACK")
    elif stage == "spooler_stalled":
        # Never silently double-print: pause for operator confirmation!
        msg = detail or "Spooler stalled after sending job — verify physical printer before reprinting."
        db.execute("UPDATE print_jobs SET status = 'queued', print_error = ?, updated_at = ? WHERE token = ?", (msg, now, clean_tok))
        pf.log_print_event(db, clean_tok, "ack_stalled", msg, agent_name, "Agent ACK")
    else:
        pf.log_print_event(db, clean_tok, f"ack_{stage}", detail or f"Stage confirmed: {stage}", agent_name, "Agent ACK")

    db.commit()
    return jsonify({
        "ok": True,
        "token": clean_tok,
        "stage": stage,
        "lease_expires_at": lease_exp,
    })


@reliability_bp.route("/api/admin/leases/expired")
def api_expired_leases():
    pf = _pf()
    if not pf.is_admin_authed():
        return jsonify({"error": "Login required."}), 401
    db = pf.get_db()
    now = datetime.now(timezone.utc).isoformat()
    rows = db.execute(
        "SELECT * FROM job_leases WHERE stage IN ('claimed', 'downloaded', 'sent_to_spooler') AND lease_expires_at < ?",
        (now,),
    ).fetchall()
    return jsonify({
        "expired": [
            {
                "token": r["token"],
                "agent_name": r["agent_name"],
                "stage": r["stage"],
                "lease_expires_at": r["lease_expires_at"],
            }
            for r in rows
        ]
    })


# ---------------------------------------------------------------------------
# 4. Pre-Print Document Sanity Check
# ---------------------------------------------------------------------------

@reliability_bp.route("/api/reliability/sanity-check", methods=["POST"])
def api_document_sanity_check():
    """Confirm PDF opens cleanly, isn't locked, page count matches quote, and paper size is supported."""
    errors: list[str] = []
    paper_size = str(request.form.get("paper_size") or (request.get_json(silent=True) or {}).get("paper_size") or "A4").strip()
    quoted_pages_raw = request.form.get("quoted_pages") or (request.get_json(silent=True) or {}).get("quoted_pages")
    supported_raw = str(_pf().get_settings().get("supported_paper_sizes") or ",".join(DEFAULT_SUPPORTED_PAPERS))
    supported = {p.strip().upper() for p in supported_raw.split(",") if p.strip()}

    if paper_size.upper() not in supported:
        errors.append(f"Paper size '{paper_size}' is not supported by this printer (supported: {', '.join(sorted(supported))}).")

    actual_pages: int | None = None
    file = request.files.get("file")
    if file is not None:
        raw = file.read()
        try:
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                errors.append("PDF is password-protected / encrypted. Please upload an unlocked PDF.")
            else:
                actual_pages = len(reader.pages)
                if actual_pages <= 0:
                    errors.append("PDF contains 0 pages.")
        except Exception:
            errors.append("PDF is corrupted or cannot be opened safely.")

    if quoted_pages_raw is not None and actual_pages is not None:
        try:
            quoted = int(quoted_pages_raw)
            if quoted != actual_pages:
                errors.append(f"Page count mismatch: quoted {quoted} page(s), actual file has {actual_pages} page(s).")
        except ValueError:
            pass

    return jsonify({
        "ok": len(errors) == 0,
        "actual_pages": actual_pages,
        "paper_size": paper_size,
        "errors": errors,
    }), (200 if len(errors) == 0 else 400)
