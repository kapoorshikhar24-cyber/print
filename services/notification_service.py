"""Notification service: Browser Push helpers, Email (SMTP), and WhatsApp (API + wa.me link)."""
from __future__ import annotations

import json
import logging
import os
import re
import smtplib
import urllib.request
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote

logger = logging.getLogger("printflow")


def get_notification_status() -> dict[str, Any]:
    smtp_ok = bool(os.environ.get("SMTP_HOST", "").strip() and os.environ.get("SMTP_FROM", "").strip())
    wa_ok = bool(os.environ.get("WHATSAPP_API_URL", "").strip() and os.environ.get("WHATSAPP_API_TOKEN", "").strip())
    return {
        "browser_notifications": True,
        "email_configured": smtp_ok,
        "whatsapp_api_configured": wa_ok,
        "whatsapp_manual_link": True,
        "admin_alert_email": bool(os.environ.get("ALERT_ADMIN_EMAIL", "").strip()),
    }


def build_whatsapp_link(phone: str, message: str) -> str:
    """Build a free click-to-chat wa.me URL for instant manual WhatsApp alerts."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return ""
    if len(digits) == 10:
        digits = "91" + digits  # Default Indian country code for 10-digit mobile numbers
    return f"https://wa.me/{digits}?text={quote(message)}"


def send_email(to_addr: str, subject: str, body: str) -> dict[str, Any]:
    host = os.environ.get("SMTP_HOST", "").strip()
    sender = os.environ.get("SMTP_FROM", "").strip()
    if not (host and sender and to_addr):
        return {"ok": False, "skipped": True, "reason": "smtp_not_configured"}
    port = int(os.environ.get("SMTP_PORT", "587") or 587)
    user = os.environ.get("SMTP_USER", "").strip()
    pwd = os.environ.get("SMTP_PASS", "").strip()

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            if port in (587, 25):
                try:
                    server.starttls()
                except smtplib.SMTPException:
                    pass
            if user and pwd:
                server.login(user, pwd)
            server.send_message(msg)
        return {"ok": True, "channel": "email", "to": to_addr}
    except Exception as exc:
        logger.warning("Email notification failed to %s: %s", to_addr, exc)
        return {"ok": False, "channel": "email", "error": str(exc)}


def send_whatsapp_webhook(phone: str, message: str) -> dict[str, Any]:
    url = os.environ.get("WHATSAPP_API_URL", "").strip()
    token = os.environ.get("WHATSAPP_API_TOKEN", "").strip()
    if not (url and token and phone):
        return {"ok": False, "skipped": True, "reason": "whatsapp_not_configured"}
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        digits = "91" + digits
    payload = json.dumps({"to": digits, "message": message}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return {"ok": 200 <= resp.status < 300, "channel": "whatsapp", "status": resp.status}
    except Exception as exc:
        logger.warning("WhatsApp API notification failed to %s: %s", digits, exc)
        return {"ok": False, "channel": "whatsapp", "error": str(exc)}


def notify_job_ready(token: str, customer_name: str, phone: str, email: str, shop_name: str) -> dict[str, Any]:
    """Dispatch ready-for-pickup notifications across all configured channels."""
    text = f"Hi {customer_name}, your printout (Ticket {token}) is READY for pickup at {shop_name}!"
    results: dict[str, Any] = {
        "message": text,
        "whatsapp_link": build_whatsapp_link(phone, text),
    }
    if email:
        results["email"] = send_email(email, f"Printout Ready — {token} ({shop_name})", text)
    if phone:
        results["whatsapp"] = send_whatsapp_webhook(phone, text)
    return results


def notify_admin_printer_offline(printer_name: str, label: str, shop_name: str) -> dict[str, Any]:
    admin_email = os.environ.get("ALERT_ADMIN_EMAIL", "").strip()
    if not admin_email:
        return {"ok": False, "skipped": True, "reason": "no_admin_alert_email"}
    subject = f"[Alert] Printer Offline — {printer_name} ({shop_name})"
    body = f"Attention: Printer '{printer_name}' at {shop_name} reported status: {label}."
    return send_email(admin_email, subject, body)
