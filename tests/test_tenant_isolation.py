"""Integration tests verifying strict Per-Admin Tenant Isolation across queues, actions, reports, CSV, history, and stations."""
import io
from unittest import mock

import app as printflow
from routes.extended_routes import init_extended_tables
from routes.saas_routes import init_saas_tables


def test_strict_per_admin_tenant_isolation(tmp_path):
    tmp_db = tmp_path / "iso.db"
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

        sa = printflow.app.test_client()
        assert sa.post("/admin/login", data={"username": "admin", "pin": "1234", "confirm_pin": "1234"}).status_code == 302
        sa.post("/api/queue/pause", json={"paused": True})

        # Create 2 separate onboarded shop admins & their stations
        assert sa.post("/api/saas/admins", json={"username": "shop-a", "password": "passA"}).status_code == 201
        assert sa.post("/api/saas/admins", json={"username": "shop-b", "password": "passB"}).status_code == 201
        assert sa.post("/api/saas/stations", json={"name": "Station A", "slug": "station-a", "owner_admin": "shop-a"}).status_code == 201
        assert sa.post("/api/saas/stations", json={"name": "Station B", "slug": "station-b", "owner_admin": "shop-b"}).status_code == 201

        # Submit 1 color job (₹10) to station-a and 1 B&W job (₹2) to station-b
        anon = printflow.app.test_client()
        up_a = anon.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "a.pdf"), "station": "station-a"}, content_type="multipart/form-data")
        sub_a = anon.post(f"/api/draft/{up_a.get_json()['draft_id']}/submit", json={"customer_name": "CustA", "station": "station-a", "color_mode": "color"})
        tok_a = sub_a.get_json()["job"]["token"]
        assert sub_a.get_json()["job"]["owner_admin"] == "shop-a"

        up_b = anon.post("/api/draft/upload", data={"file": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "b.pdf"), "station": "station-b"}, content_type="multipart/form-data")
        sub_b = anon.post(f"/api/draft/{up_b.get_json()['draft_id']}/submit", json={"customer_name": "CustB", "station": "station-b", "color_mode": "bw"})
        tok_b = sub_b.get_json()["job"]["token"]
        assert sub_b.get_json()["job"]["owner_admin"] == "shop-b"

        # Shop A logs in -> sees ONLY tok_a and ₹10.00 revenue
        ca = printflow.app.test_client()
        assert ca.post("/admin/login", data={"username": "shop-a", "pin": "passA"}, follow_redirects=False).status_code == 302
        qa = ca.get("/api/jobs").get_json()
        assert [j["token"] for j in qa["jobs"]] == [tok_a]
        assert qa["revenue"] == 10.0

        ra = ca.get("/api/admin/reports").get_json()
        assert ra["total_orders"] == 1 and ra["total_revenue"] == 10.0
        csv_a = ca.get("/api/admin/reports/export.csv").data
        assert tok_a.encode() in csv_a and tok_b.encode() not in csv_a

        st_a = ca.get("/api/saas/stations").get_json()["stations"]
        assert [s["slug"] for s in st_a] == ["station-a"]

        # Shop A is strictly BLOCKED (403) from mutating Shop B's job
        assert ca.post(f"/api/jobs/{tok_b}/mark-paid").status_code == 403
        assert ca.post(f"/api/jobs/{tok_b}/retry").status_code == 403
        assert ca.post(f"/api/jobs/{tok_b}/reprint").status_code == 403
        assert ca.post(f"/api/jobs/{tok_b}/priority", json={}).status_code == 403
        assert ca.patch(f"/api/jobs/{tok_b}", json={"status": "cancelled"}).status_code == 403
        assert ca.delete(f"/api/jobs/{tok_b}").status_code == 403

        # Shop B logs in -> sees ONLY tok_b and ₹2.00 revenue
        cb = printflow.app.test_client()
        assert cb.post("/admin/login", data={"username": "shop-b", "pin": "passB"}, follow_redirects=False).status_code == 302
        qb = cb.get("/api/jobs").get_json()
        assert [j["token"] for j in qb["jobs"]] == [tok_b]
        assert qb["revenue"] == 2.0
        assert cb.post(f"/api/jobs/{tok_a}/mark-paid").status_code == 403

        # Super Admin sees BOTH jobs and combined ₹12.00 revenue
        qsa = sa.get("/api/jobs").get_json()
        assert {j["token"] for j in qsa["jobs"]} == {tok_a, tok_b}
        assert qsa["revenue"] == 12.0
