"""Tests for WhatsApp / Email / Browser notification service and endpoints."""
import io
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables
from routes.saas_routes import init_saas_tables
from services.notification_service import build_whatsapp_link, get_notification_status


def test_whatsapp_link_formatting():
    url = build_whatsapp_link("9876543210", "Ticket PQ-1001 ready!")
    assert url.startswith("https://wa.me/919876543210?text=")
    assert "PQ-1001" in url
    assert build_whatsapp_link("", "hi") == ""


def test_notification_endpoints_and_ui(tmp_path):
    tmp_db = tmp_path / "notif.db"
    tmp_uploads = tmp_path / "uploads"
    tmp_printed = tmp_path / "printed_output"
    tmp_uploads.mkdir()
    tmp_printed.mkdir()

    with mock.patch.object(printflow, "DB_PATH", tmp_db), \
         mock.patch.object(printflow, "UPLOAD_DIR", tmp_uploads), \
         mock.patch.object(printflow, "PRINTED_DIR", tmp_printed):
        printflow.init_db()
        init_extended_tables(tmp_db)
        init_saas_tables(tmp_db)
        c = printflow.app.test_client()

        st = c.get("/api/notifications/status").get_json()
        assert st["browser_notifications"] is True
        assert st["whatsapp_manual_link"] is True

        assert c.post("/admin/login", data={"username": "admin", "pin": "1234", "confirm_pin": "1234"}).status_code == 302
        c.post("/api/queue/pause", json={"paused": True})

        up = c.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "n.pdf")}, content_type="multipart/form-data")
        sub = c.post(f"/api/draft/{up.get_json()['draft_id']}/submit", json={"customer_name": "Dev", "customer_phone": "9876543210"})
        tok = sub.get_json()["job"]["token"]

        nl = c.get(f"/api/jobs/{tok}/notify-link").get_json()
        assert nl["whatsapp_link"].startswith("https://wa.me/919876543210")

        page = c.get(f"/status/{tok}")
        assert page.status_code == 200 and b"enablePushBtn" in page.data
