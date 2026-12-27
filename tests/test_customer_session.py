"""Tests for the 15-minute single-user customer session token system."""
import io
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables


def test_customer_15min_session_lifecycle(tmp_path):
    tmp_db = tmp_path / "sess.db"
    tmp_uploads = tmp_path / "uploads"
    tmp_printed = tmp_path / "printed_output"
    tmp_uploads.mkdir()
    tmp_printed.mkdir()

    with mock.patch.object(printflow, "DB_PATH", tmp_db), \
         mock.patch.object(printflow, "UPLOAD_DIR", tmp_uploads), \
         mock.patch.object(printflow, "PRINTED_DIR", tmp_printed):
        printflow.init_db()
        init_extended_tables(tmp_db)
        c = printflow.app.test_client()

        # Pause worker so jobs stay queued cleanly
        conn = sqlite3.connect(tmp_db)
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('queue_paused', '1')")
        conn.commit()
        conn.close()

        # 1. Start 15-minute session
        s = c.post("/api/customer/session", json={
            "customer_name": "Rohan",
            "customer_phone": "9876543210",
            "station": "Counter 1",
        })
        assert s.status_code == 201
        data = s.get_json()
        tok = data["token"]
        assert data["active"] is True
        assert 850 <= data["remaining_seconds"] <= 900

        # 2. Check active session via header
        chk = c.get("/api/customer/session", headers={"X-Customer-Token": tok})
        assert chk.status_code == 200 and chk.get_json()["customer_name"] == "Rohan"

        # 3. Print two PDFs during the same 15-minute session
        for fname in ("first.pdf", "second.pdf"):
            up = c.post(
                "/api/draft/upload",
                data={"file": (io.BytesIO(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"), fname)},
                content_type="multipart/form-data",
            )
            draft_id = up.get_json()["draft_id"]
            sub = c.post(f"/api/draft/{draft_id}/submit", json={"customer_token": tok})
            assert sub.status_code == 201
            assert sub.get_json()["job"]["customer_name"] == "Rohan"

        # 4. Simulate 15 minutes passing -> token must expire server-side
        past = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        conn = sqlite3.connect(tmp_db)
        conn.execute("UPDATE customer_sessions SET expires_at = ? WHERE token = ?", (past, tok))
        conn.commit()
        conn.close()

        exp_chk = c.get("/api/customer/session", headers={"X-Customer-Token": tok})
        assert exp_chk.status_code == 401 and exp_chk.get_json()["expired"] is True

        up3 = c.post(
            "/api/draft/upload",
            data={"file": (io.BytesIO(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"), "third.pdf")},
            content_type="multipart/form-data",
        )
        draft_id3 = up3.get_json()["draft_id"]
        sub3 = c.post(f"/api/draft/{draft_id3}/submit", json={"customer_token": tok})
        assert sub3.status_code == 401 and sub3.get_json()["session_expired"] is True

        # 5. New login + explicit logout
        s2 = c.post("/api/customer/session", json={"customer_name": "Meera", "customer_phone": "9123456789"})
        tok2 = s2.get_json()["token"]
        assert c.post("/api/customer/session/logout", headers={"X-Customer-Token": tok2}).status_code == 200
        assert c.get("/api/customer/session", headers={"X-Customer-Token": tok2}).status_code == 401
