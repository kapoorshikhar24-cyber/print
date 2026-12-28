"""Tests for role-based Admin/Sub-User login, Razorpay HMAC webhook, Analytics tab, and Dark Mode."""
import hashlib
import hmac
import io
import json
import os
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables
from routes.saas_routes import init_saas_tables


def test_role_login_and_razorpay_webhook(tmp_path):
    tmp_db = tmp_path / "rz.db"
    tmp_uploads = tmp_path / "uploads"
    tmp_printed = tmp_path / "printed_output"
    tmp_uploads.mkdir()
    tmp_printed.mkdir()

    with mock.patch.object(printflow, "DB_PATH", tmp_db), \
         mock.patch.object(printflow, "UPLOAD_DIR", tmp_uploads), \
         mock.patch.object(printflow, "PRINTED_DIR", tmp_printed), \
         mock.patch.dict(os.environ, {"RAZORPAY_WEBHOOK_SECRET": "whsec_test_123"}):
        printflow.init_db()
        init_extended_tables(tmp_db)
        init_saas_tables(tmp_db)
        super_c = printflow.app.test_client()

        # Setup Super Admin -> routes directly to /superadmin (no link needed!)
        r_setup = super_c.post("/admin/login", data={"username": "admin", "pin": "1234", "confirm_pin": "1234"}, follow_redirects=False)
        assert r_setup.status_code == 302 and "/superadmin" in r_setup.headers["Location"]
        super_c.post("/api/queue/pause", json={"paused": True})

        # Strict session isolation: Super Admin visiting /admin is redirected to /superadmin
        r_admin_redir = super_c.get("/admin", follow_redirects=False)
        assert r_admin_redir.status_code == 302 and "/superadmin" in r_admin_redir.headers["Location"]

        # Onboard Admin & Sub-User
        assert super_c.post("/api/saas/admins", json={"username": "branch-a", "password": "secret1"}).status_code == 201
        assert super_c.post("/api/saas/subusers", json={"username": "desk-1", "password": "oppass1", "parent_admin": "branch-a"}).status_code == 201

        # Regular Admin logs in -> routed to /admin, blocked from /superadmin & /api/saas/admins
        adm_c = printflow.app.test_client()
        r_adm = adm_c.post("/admin/login", data={"username": "branch-a", "pin": "secret1"}, follow_redirects=False)
        assert r_adm.status_code == 302 and r_adm.headers["Location"].endswith("/admin")
        assert adm_c.get("/superadmin", follow_redirects=False).status_code == 302
        assert adm_c.get("/api/saas/admins").status_code == 403

        # Sub-User can log in -> routed to /admin, blocked from creating sub-users
        sub_c = printflow.app.test_client()
        r_ok = sub_c.post("/admin/login", data={"username": "desk-1", "pin": "oppass1"}, follow_redirects=False)
        assert r_ok.status_code == 302 and r_ok.headers["Location"].endswith("/admin")
        assert sub_c.get("/api/saas/subusers").status_code == 403

        # Deactivate branch-a -> both branch-a and desk-1 blocked on login
        super_c.post("/api/saas/admins/branch-a/toggle", json={"is_active": False})
        bad_admin = printflow.app.test_client().post("/admin/login", data={"username": "branch-a", "pin": "secret1"})
        assert b"deactivated" in bad_admin.data
        bad_sub = printflow.app.test_client().post("/admin/login", data={"username": "desk-1", "pin": "oppass1"})
        assert b"deactivated" in bad_sub.data

        # Create a job for Razorpay webhook verification
        up = super_c.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "rz.pdf")}, content_type="multipart/form-data")
        sub = super_c.post(f"/api/draft/{up.get_json()['draft_id']}/submit", json={"customer_name": "Neha"})
        tok = sub.get_json()["job"]["token"]

        payload = json.dumps({
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_test_999",
                        "notes": {"print_token": tok},
                    }
                }
            },
        }).encode("utf-8")

        # Invalid signature -> 400
        assert super_c.post(
            "/api/payments/razorpay/webhook",
            data=payload,
            headers={"X-Razorpay-Signature": "bad_sig", "Content-Type": "application/json"},
        ).status_code == 400

        # Valid HMAC-SHA256 signature -> marks job paid!
        good_sig = hmac.new(b"whsec_test_123", payload, hashlib.sha256).hexdigest()
        wh = super_c.post(
            "/api/payments/razorpay/webhook",
            data=payload,
            headers={"X-Razorpay-Signature": good_sig, "Content-Type": "application/json"},
        )
        assert wh.status_code == 200 and wh.get_json()["payment_status"] == "paid"
        job_after = super_c.get(f"/api/jobs/{tok}").get_json()["job"]
        assert job_after["payment_status"] == "paid"

        # UI markers: Dark mode toggle + Analytics tab (checked as a regular shop admin, no /superadmin link!)
        assert b"userThemeBtn" in super_c.get("/print").data
        super_c.post("/api/saas/admins/branch-a/toggle", json={"is_active": True})
        adm_ui_c = printflow.app.test_client()
        adm_ui_c.post("/admin/login", data={"username": "branch-a", "pin": "secret1"})
        adm = adm_ui_c.get("/admin").data
        assert b"/superadmin" not in adm
        for m in (b"adminThemeBtn", b"panel-analytics", b"anColorChart", b"anStatusChart", b"anPaperChart"):
            assert m in adm, m
