"""Razorpay payment gateway integration (Test Mode & Live ready, HMAC-SHA256 verified webhooks)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

payment_bp = Blueprint("payments", __name__)


def _pf():
    import app as pf
    return pf


def razorpay_config() -> dict[str, str]:
    return {
        "key_id": os.environ.get("RAZORPAY_KEY_ID", "").strip(),
        "key_secret": os.environ.get("RAZORPAY_KEY_SECRET", "").strip(),
        "webhook_secret": os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip(),
    }


def verify_razorpay_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Verify Razorpay X-Razorpay-Signature using constant-time HMAC-SHA256."""
    if not raw_body or not signature or not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


@payment_bp.route("/api/payments/razorpay/status")
def api_razorpay_status():
    cfg = razorpay_config()
    configured = bool(cfg["key_id"] and cfg["key_secret"])
    mode = "test" if cfg["key_id"].startswith("rzp_test_") else ("live" if cfg["key_id"].startswith("rzp_live_") else "unconfigured")
    return jsonify({
        "configured": configured,
        "webhook_configured": bool(cfg["webhook_secret"]),
        "mode": mode,
    })


@payment_bp.route("/api/payments/razorpay/create-order", methods=["POST"])
def api_razorpay_create_order():
    """Create a Razorpay order for a print job (uses standard library urllib, no extra SDK)."""
    cfg = razorpay_config()
    if not (cfg["key_id"] and cfg["key_secret"]):
        return jsonify({
            "error": "Razorpay API keys are not configured. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to .env.",
            "configured": False,
        }), 503

    payload = request.get_json(silent=True) or {}
    token = str(payload.get("token") or "").strip().upper()
    if not token:
        return jsonify({"error": "Job token is required."}), 400

    pf = _pf()
    db = pf.get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
    if row is None:
        return jsonify({"error": "Print job not found."}), 404

    amount_paise = max(100, int(round(float(row["estimated_cost"] or 0.0) * 100)))
    body = json.dumps({
        "amount": amount_paise,
        "currency": "INR",
        "receipt": token,
        "notes": {"print_token": token, "customer_name": row["customer_name"]},
    }).encode("utf-8")

    auth = base64.b64encode(f"{cfg['key_id']}:{cfg['key_secret']}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        "https://api.razorpay.com/v1/orders",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Basic {auth}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            order = json.loads(resp.read().decode("utf-8"))
        return jsonify({
            "ok": True,
            "key_id": cfg["key_id"],
            "order_id": order.get("id"),
            "amount": order.get("amount"),
            "currency": order.get("currency", "INR"),
            "token": token,
        })
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:250]
        return jsonify({"error": f"Razorpay API error ({exc.code}): {detail}"}), 502
    except Exception as exc:
        return jsonify({"error": f"Could not reach Razorpay: {exc}"}), 502


@payment_bp.route("/api/payments/razorpay/webhook", methods=["POST"])
def api_razorpay_webhook():
    """Verify Razorpay webhook signature and automatically trigger printing on payment."""
    cfg = razorpay_config()
    if not cfg["webhook_secret"]:
        return jsonify({"error": "RAZORPAY_WEBHOOK_SECRET is not configured."}), 503

    raw_body = request.get_data() or b""
    sig = request.headers.get("X-Razorpay-Signature", "")
    if not verify_razorpay_signature(raw_body, sig, cfg["webhook_secret"]):
        return jsonify({"error": "Invalid webhook signature."}), 400

    try:
        event_data = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return jsonify({"error": "Invalid JSON payload."}), 400

    event_name = str(event_data.get("event") or "")
    if event_name not in ("payment.captured", "order.paid"):
        return jsonify({"ok": True, "ignored": event_name})

    entity = (
        event_data.get("payload", {}).get("payment", {}).get("entity", {})
        or event_data.get("payload", {}).get("order", {}).get("entity", {})
    )
    token = str(
        entity.get("notes", {}).get("print_token")
        or entity.get("receipt")
        or ""
    ).strip().upper()
    payment_id = str(entity.get("id") or "")

    if not token:
        return jsonify({"ok": True, "ignored": "no_print_token"})

    pf = _pf()
    db = pf.get_db()
    row = db.execute("SELECT * FROM print_jobs WHERE token = ?", (token,)).fetchone()
    if row is None:
        return jsonify({"ok": True, "ignored": "job_not_found"})

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE print_jobs SET payment_status = 'paid', updated_at = ? WHERE token = ?",
        (now, token),
    )
    pf.log_print_event(db, token, "paid", f"Razorpay {event_name} ({payment_id})", "Razorpay", "Webhook")
    db.commit()
    pf._queue_wake.set()
    return jsonify({"ok": True, "token": token, "payment_status": "paid", "payment_id": payment_id})
