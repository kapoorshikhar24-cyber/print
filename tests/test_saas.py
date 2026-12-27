"""Tests for SaaS Super Admin onboarding, Admin deactivation, sub-users, fixed station QRs, heartbeat, and QR payment default OFF."""
import io
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables
from routes.saas_routes import init_saas_tables


def test_saas_hierarchy_and_fixed_qr(tmp_path):
    tmp_db = tmp_path / "saas.db"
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

        # First-time Super Admin / Admin setup
        assert c.post("/admin/login", data={"username": "admin", "pin": "1234", "confirm_pin": "1234"}).status_code == 302
        assert c.get("/superadmin").status_code == 200

        # 1. QR Payment must be OFF by default
        st_info = c.get("/api/saas/stations").get_json()
        assert st_info["qr_payment_enabled"] is False
        c.post("/api/settings", json={"upi_id": "test@upi"})
        up = c.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "a.pdf")}, content_type="multipart/form-data")
        sub = c.post(f"/api/draft/{up.get_json()['draft_id']}/submit", json={"customer_name": "Kiran"})
        tok = sub.get_json()["job"]["token"]
        assert c.get(f"/api/jobs/{tok}/upi-qr").status_code == 403

        # Turn QR Payment ON via Super Admin -> now returns PNG QR
        assert c.post("/api/saas/settings", json={
            "qr_base_url": "https://print.example.com",
            "qr_payment_enabled": True,
        }).status_code == 200
        assert c.get(f"/api/jobs/{tok}/upi-qr").status_code == 200

        # 2. Onboard a new Admin
        ad = c.post("/api/saas/admins", json={
            "username": "north-shop",
            "display_name": "North Shop",
            "password": "pass1234",
        })
        assert ad.status_code == 201

        # 3. Create fixed sub-station with live heartbeat required
        st = c.post("/api/saas/stations", json={
            "name": "Counter 1",
            "slug": "counter-1",
            "owner_admin": "north-shop",
            "require_heartbeat": True,
        })
        assert st.status_code == 201
        st_data = st.get_json()["station"]
        assert st_data["fixed_qr_url"] == "https://print.example.com/s/counter-1"

        # 4. Create sub-user assigned to that sub-station
        su = c.post("/api/saas/subusers", json={
            "username": "op-1",
            "password": "oppass123",
            "parent_admin": "north-shop",
            "assigned_station": "counter-1",
        })
        assert su.status_code == 201

        # 5. Scan fixed QR before sub-server heartbeat -> Counter Inactive (503)
        scan_down = c.get("/s/counter-1")
        assert scan_down.status_code == 503 and b"Counter Inactive" in scan_down.data

        # 6. Send sub-server heartbeat -> scanning /s/counter-1 now redirects to /print?station=counter-1
        hb = c.post("/api/stations/counter-1/heartbeat")
        assert hb.status_code == 200 and hb.get_json()["ok"] is True
        scan_up = c.get("/s/counter-1", follow_redirects=False)
        assert scan_up.status_code == 302 and "station=counter-1" in scan_up.headers["Location"]

        # 7. Super Admin deactivates 'north-shop' -> /s/counter-1 immediately shows Counter Inactive
        assert c.post("/api/saas/admins/north-shop/toggle", json={"is_active": False}).status_code == 200
        scan_deact = c.get("/s/counter-1")
        assert scan_deact.status_code == 503 and b"deactivated" in scan_deact.data

        # 8. Reactivate 'north-shop' -> /s/counter-1 works again
        assert c.post("/api/saas/admins/north-shop/toggle", json={"is_active": True}).status_code == 200
        assert c.get("/s/counter-1", follow_redirects=False).status_code == 302
