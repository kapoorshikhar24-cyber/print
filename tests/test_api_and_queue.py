"""Integration tests for PrintFlow Express APIs, queue controls, reports, backup, auth, and agent."""
import io
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables


def _setup_client(tmp_path):
    tmp_db = tmp_path / "test.db"
    tmp_uploads = tmp_path / "uploads"
    tmp_printed = tmp_path / "printed_output"
    tmp_backups = tmp_path / "backups"
    for d in (tmp_uploads, tmp_printed, tmp_backups):
        d.mkdir()
    return tmp_db, tmp_uploads, tmp_printed, tmp_backups


def test_full_platform_flow(tmp_path):
    tmp_db, tmp_uploads, tmp_printed, tmp_backups = _setup_client(tmp_path)
    with mock.patch.object(printflow, "DB_PATH", tmp_db), \
         mock.patch.object(printflow, "UPLOAD_DIR", tmp_uploads), \
         mock.patch.object(printflow, "PRINTED_DIR", tmp_printed), \
         mock.patch.object(printflow._pf_config, "BACKUP_DIR", tmp_backups):
        printflow.init_db()
        init_extended_tables(tmp_db)
        c = printflow.app.test_client()

        # Fail closed: unauthenticated users CANNOT access /admin or admin APIs even before setup
        assert c.get("/admin").status_code == 302
        assert c.get("/api/admin/reports").status_code == 401
        assert c.get("/api/jobs").status_code == 401

        # First-time setup creates the Admin account and signs in
        setup_resp = c.post(
            "/admin/login",
            data={"username": "admin", "pin": "1234", "confirm_pin": "1234"},
            follow_redirects=False,
        )
        assert setup_resp.status_code == 302 and "/superadmin" in setup_resp.headers["Location"]

        # Pause queue so jobs stay queued for deterministic assertions
        assert c.post("/api/queue/pause", json={"paused": True}).status_code == 200

        # Coupons + Decimal estimate
        assert c.post("/api/coupons", json={"code": "SAVE10", "discount_percent": 10}).status_code == 201
        val = c.post("/api/coupons/validate", json={"code": "SAVE10"}).get_json()
        assert val["valid"] is True and val["discount_percent"] == 10.0

        est = c.post("/api/print/estimate", json={
            "total_pages": 10, "copies": 1, "color_mode": "color",
            "sides": "single", "paper_size": "A4", "coupon_code": "SAVE10",
        }).get_json()
        assert est["discount"] == 10.0 and est["total"] == 90.0

        # Upload & submit
        up = c.post(
            "/api/draft/upload",
            data={"file": (io.BytesIO(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF"), "a.pdf"), "station": "Counter 1"},
            content_type="multipart/form-data",
        )
        assert up.status_code == 201
        draft_id = up.get_json()["draft_id"]
        sub = c.post(f"/api/draft/{draft_id}/submit", json={"customer_name": "Alice", "coupon_code": "SAVE10"})
        assert sub.status_code == 201
        tok = sub.get_json()["job"]["token"]
        assert sub.get_json()["cost_breakdown"]["discount"] > 0

        # Reports & CSV export
        rep = c.get("/api/admin/reports").get_json()
        assert rep["total_orders"] == 1
        csv_resp = c.get("/api/admin/reports/export.csv")
        assert csv_resp.status_code == 200 and tok.encode() in csv_resp.data

        # Online SQLite backup, list & restore
        bk = c.post("/api/storage/backup").get_json()
        assert bk["ok"] is True and (tmp_backups / bk["backup_file"]).exists()
        bk_list = c.get("/api/storage/backups").get_json()["backups"]
        assert any(b["filename"] == bk["backup_file"] for b in bk_list)
        rs = c.post("/api/storage/restore", json={"filename": bk["backup_file"]})
        assert rs.status_code == 200 and rs.get_json()["ok"] is True

        # SSE heartbeat (single snapshot with ?once=1)
        sse = c.get("/api/events?once=1")
        assert sse.status_code == 200 and b"data:" in sse.data

        # Customer cancel & Admin reprint
        assert c.post(f"/api/jobs/{tok}/cancel").status_code == 200
        assert c.post(f"/api/jobs/{tok}/cancel").status_code == 409
        rp = c.post(f"/api/jobs/{tok}/reprint")
        assert rp.status_code == 201

        # Emergency stop
        es = c.post("/api/queue/emergency-stop").get_json()
        assert es["queue_paused"] is True and es["auto_print"] is False

        # Shop Open/Closed
        c.post("/api/settings", json={"shop_open": "0", "shop_closed_message": "Lunch break"})
        assert b"Lunch break" in c.get("/print").data
        assert c.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "b.pdf")}, content_type="multipart/form-data").status_code == 403
        c.post("/api/settings", json={"shop_open": "1"})

        # Admin PIN protection
        assert c.post("/api/admin/pin", json={"pin": "1234"}).status_code == 200
        anon = printflow.app.test_client()
        assert anon.get("/api/admin/reports").status_code == 401
        assert anon.get("/admin").status_code == 302
        c.post("/api/admin/pin", json={"pin": ""})
