"""Tests for Admin sign-up/sign-out, per-admin panel permissions, online/offline schedule, branding & branded QR."""
from __future__ import annotations

import io
from datetime import datetime

from PIL import Image

import app as pf
from routes.saas_routes import init_saas_tables, is_schedule_open
from services.qr_branding_service import generate_branded_qr_png


def _init_test_db(db_path):
    pf.init_db()
    init_saas_tables(db_path)


def _setup_super_admin(client):
    res = client.post(
        "/admin/login",
        data={"username": "super", "pin": "superpass", "confirm_pin": "superpass"},
        follow_redirects=False,
    )
    assert res.status_code in (302, 303)


def test_signup_pending_approve_login_and_signout(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "DB_PATH", tmp_path / "test.db")
    _init_test_db(tmp_path / "test.db")
    client = pf.app.test_client()
    _setup_super_admin(client)
    client.post("/admin/logout", follow_redirects=False)

    # New shop signs up (default auto_approve_signups=0 => pending)
    r = client.post(
        "/admin/signup",
        data={
            "shop_name": "Star Print Hub",
            "username": "star-print",
            "email": "owner@starprint.test",
            "phone": "9876543210",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert b"pending" in r.data.lower() or b"approve" in r.data.lower()

    # Pending user cannot log in yet
    r_login = client.post(
        "/admin/login",
        data={"username": "star-print", "pin": "password123"},
        follow_redirects=True,
    )
    assert b"pending" in r_login.data.lower()

    # Super Admin approves signup
    client.post("/admin/login", data={"username": "super", "pin": "superpass"})
    r_app = client.post("/api/saas/admins/star-print/approve", json={"action": "approve"})
    assert r_app.status_code == 200
    assert r_app.get_json()["approval_status"] == "approved"
    assert r_app.get_json()["is_active"] is True

    # Sign out redirects to ?signed_out=1
    r_out = client.post("/admin/logout", follow_redirects=False)
    assert r_out.status_code == 302
    assert "signed_out=1" in r_out.headers["Location"]

    # Approved user can now sign in and reach /admin
    r_ok = client.post(
        "/admin/login",
        data={"username": "star-print", "pin": "password123"},
        follow_redirects=False,
    )
    assert r_ok.status_code == 302
    assert r_ok.headers["Location"].endswith("/admin")


def test_per_admin_panel_permissions_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "DB_PATH", tmp_path / "test.db")
    _init_test_db(tmp_path / "test.db")
    client = pf.app.test_client()
    _setup_super_admin(client)

    # Onboard admin and disable coupons + schedule panels
    r_add = client.post(
        "/api/saas/admins",
        json={"username": "shop-limited", "display_name": "Limited Shop", "password": "password1"},
    )
    assert r_add.status_code == 201
    r_perm = client.post(
        "/api/saas/admins/shop-limited/permissions",
        json={"allowed_panels": ["queue", "qr", "branding"]},
    )
    assert r_perm.status_code == 200
    assert r_perm.get_json()["allowed_panels"] == ["queue", "qr", "branding"]

    # Log in as shop-limited
    client.post("/admin/logout")
    client.post("/admin/login", data={"username": "shop-limited", "pin": "password1"})

    # Coupons & Schedule APIs must return 403
    assert client.get("/api/coupons").status_code == 403
    assert client.post("/api/coupons", json={"code": "TEST10", "discount_percent": 10}).status_code == 403
    assert client.get("/api/saas/schedule").status_code == 403
    assert client.get("/api/admin/reports").status_code == 403

    # Allowed panel API works
    assert client.get("/api/saas/branding").status_code == 200

    # UI hides disallowed panels
    html = client.get("/admin").data.decode("utf-8")
    assert 'data-panel="branding"' in html
    assert 'data-panel="coupons"' not in html
    assert 'data-panel="schedule"' not in html


def test_schedule_online_offline_windows():
    # Disabled schedule => always open
    ok, _ = is_schedule_open(False, "09:00", "17:00", "0,1", now=datetime(2026, 12, 27, 23, 0))
    assert ok is True

    # Daytime window (Mon=0 .. Fri=4, 09:00 - 17:00)
    monday_noon = datetime(2026, 12, 28, 12, 0)  # Monday
    monday_late = datetime(2026, 12, 28, 18, 0)
    sunday_noon = datetime(2026, 12, 27, 12, 0)  # Sunday
    assert is_schedule_open(True, "09:00", "17:00", "0,1,2,3,4", now=monday_noon)[0] is True
    assert is_schedule_open(True, "09:00", "17:00", "0,1,2,3,4", now=monday_late)[0] is False
    assert is_schedule_open(True, "09:00", "17:00", "0,1,2,3,4", now=sunday_noon)[0] is False

    # Overnight window (22:00 - 06:00)
    assert is_schedule_open(True, "22:00", "06:00", "0,1,2,3,4,5,6", now=datetime(2026, 12, 28, 23, 30))[0] is True
    assert is_schedule_open(True, "22:00", "06:00", "0,1,2,3,4,5,6", now=datetime(2026, 12, 28, 12, 0))[0] is False


def test_branded_qr_with_color_pattern_logo_and_name(tmp_path):
    logo_path = tmp_path / "logo.png"
    logo_img = Image.new("RGBA", (120, 120), (16, 185, 129, 255))
    logo_img.save(logo_path)

    png_bytes = generate_branded_qr_png(
        "http://example.com/s/counter-1",
        shop_name="Star Print Hub",
        station_label="Counter 1",
        brand_color="#0f766e",
        accent_color="#111827",
        pattern="dots",
        logo_path=logo_path,
        box_size=8,
    )
    img = Image.open(io.BytesIO(png_bytes))
    assert img.format == "PNG"
    assert img.width > 200
    assert img.height > img.width  # Header & footer banner add vertical space for shop name


def test_shop_branding_api_and_qr_route(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "DB_PATH", tmp_path / "test.db")
    _init_test_db(tmp_path / "test.db")
    client = pf.app.test_client()
    _setup_super_admin(client)

    client.post("/api/saas/admins", json={"username": "color-shop", "display_name": "Color Shop", "password": "password1"})
    client.post("/admin/logout")
    client.post("/admin/login", data={"username": "color-shop", "pin": "password1"})

    logo_buf = io.BytesIO()
    Image.new("PNG" if False else "RGBA", (80, 80), (220, 38, 38, 255)).save(logo_buf, format="PNG")
    logo_buf.seek(0)

    r_br = client.post(
        "/api/saas/branding",
        data={
            "brand_shop_name": "Ruby Print Studio",
            "brand_tagline": "Same-day color prints",
            "brand_color": "#dc2626",
            "brand_accent": "#111827",
            "qr_pattern": "dots",
            "logo": (logo_buf, "ruby.png"),
        },
        content_type="multipart/form-data",
    )
    assert r_br.status_code == 200
    br = r_br.get_json()
    assert br["shop_name"] == "Ruby Print Studio"
    assert br["brand_color"] == "#dc2626"
    assert br["qr_pattern"] == "dots"
    assert br["brand_logo_url"].startswith("/api/saas/branding/logo/")

    # Branded QR route serves valid PNG
    r_qr = client.get("/api/qr?url=http://127.0.0.1:5000/print&admin=color-shop&station=Counter+1")
    assert r_qr.status_code == 200
    assert r_qr.mimetype == "image/png"
    assert len(r_qr.data) > 1000


def test_superadmin_create_admin_with_address_and_exact_login(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "DB_PATH", tmp_path / "test.db")
    _init_test_db(tmp_path / "test.db")
    client = pf.app.test_client()
    _setup_super_admin(client)

    r_create = client.post(
        "/api/saas/admins",
        json={
            "display_name": "North Branch Print",
            "username": "north_admin",
            "password": "MySecretPassword1",
            "phone": "9988776655",
            "email": "north@printflow.test",
            "address": "42 Main Road, Sector 5",
        },
    )
    assert r_create.status_code == 201
    created = r_create.get_json()
    assert created["username"] == "north_admin"
    assert created["address"] == "42 Main Road, Sector 5"

    # Verify stored in GET /api/saas/admins
    admins = client.get("/api/saas/admins").get_json()["admins"]
    assert any(a["username"] == "north_admin" and a["address"] == "42 Main Road, Sector 5" for a in admins)

    # Admin logs in with exact same username & password and lands in /admin
    client.post("/admin/logout")
    r_login = client.post(
        "/admin/login",
        data={"username": "north_admin", "pin": "MySecretPassword1"},
        follow_redirects=False,
    )
    assert r_login.status_code == 302
    assert r_login.headers["Location"].endswith("/admin")
    assert client.get("/admin").status_code == 200


def test_superadmin_delete_admin_and_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "DB_PATH", tmp_path / "test.db")
    _init_test_db(tmp_path / "test.db")
    client = pf.app.test_client()
    _setup_super_admin(client)

    client.post("/api/saas/admins", json={"username": "temp_shop", "display_name": "Temp Shop", "password": "password1"})
    r_del = client.delete("/api/saas/admins/temp_shop")
    assert r_del.status_code == 200
    assert r_del.get_json()["deleted"] == "temp_shop"

    # Admin is gone from listing
    admins = client.get("/api/saas/admins").get_json()["admins"]
    assert all(a["username"] != "temp_shop" for a in admins)

    # Logs endpoint records both creation and deletion
    r_logs = client.get("/api/saas/logs?q=temp_shop")
    assert r_logs.status_code == 200
    events = [l["event"] for l in r_logs.get_json()["logs"]]
    assert "admin_onboard" in events
    assert "admin_deleted" in events
