"""Tests for PrintFlow operational resilience & production safety systems."""
from __future__ import annotations

import app as pf
from routes.resilience_routes import (
    _order_hits,
    check_order_abuse_limits,
    haversine_distance_m,
    init_resilience_tables,
    shred_job_file_if_enabled,
    translate_printer_error,
)
from routes.saas_routes import init_saas_tables


def _setup_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(pf, "DB_PATH", db_path)
    monkeypatch.setattr(pf, "UPLOAD_DIR", tmp_path / "uploads")
    (tmp_path / "uploads").mkdir(parents=True, exist_ok=True)
    pf.init_db()
    init_saas_tables(db_path)
    init_resilience_tables(db_path)
    _order_hits.clear()
    client = pf.app.test_client()
    client.post("/admin/login", data={"username": "super", "pin": "superpass", "confirm_pin": "superpass"})
    return client, db_path


def test_resilience_settings_and_version(tmp_path, monkeypatch):
    client, _ = _setup_env(tmp_path, monkeypatch)
    r_ver = client.get("/api/agent/version")
    assert r_ver.status_code == 200
    assert "latest_version" in r_ver.get_json()

    r_save = client.post(
        "/api/resilience/settings",
        json={
            "max_orders_per_ip_per_10min": 10,
            "max_pages_per_order": 50,
            "max_queue_capacity": 20,
            "fast_track_enabled": True,
            "fast_track_threshold_pages": 4,
            "auto_delete_after_print": True,
        },
    )
    assert r_save.status_code == 200
    cfg = client.get("/api/resilience/settings").get_json()
    assert cfg["max_pages_per_order"] == 50
    assert cfg["fast_track_enabled"] is True
    assert cfg["auto_delete_after_print"] is True


def test_abuse_limits_preflight_and_error_translator(tmp_path, monkeypatch):
    client, _ = _setup_env(tmp_path, monkeypatch)
    with pf.app.app_context():
        db = pf.get_db()
        s = {"max_pages_per_order": 20, "max_queue_capacity": 10, "max_orders_per_ip_per_10min": 2}
        assert check_order_abuse_limits(db, s, "1.2.3.4", 5)[0] is True
        assert check_order_abuse_limits(db, s, "1.2.3.4", 5)[0] is True
        # Third hit within 10m blocked
        ok, msg, code = check_order_abuse_limits(db, s, "1.2.3.4", 5)
        assert ok is False and code == 429 and "Too many" in msg
        # Oversized order blocked
        ok2, msg2, code2 = check_order_abuse_limits(db, s, "9.9.9.9", 50)
        assert ok2 is False and code2 == 400 and "exceeds" in msg2

    # Preflight HEIC detection
    r_pf = client.post("/api/preflight/check", json={"filename": "IMG_1234.HEIC", "pages": 1}).get_json()
    assert r_pf["ok"] is False
    assert any("HEIC" in w for w in r_pf["warnings"])

    # Plain-language error translator
    assert "SumatraPDF" in translate_printer_error("ShellExecute Error 31")
    assert "Offline" in translate_printer_error("Printer status=128 offline")
    assert "password-protected" in translate_printer_error("PDF is encrypted")


def test_partial_reprint_refund_reconciliation_and_shred(tmp_path, monkeypatch):
    client, _ = _setup_env(tmp_path, monkeypatch)
    pdf_file = tmp_path / "uploads" / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 dummy")

    with pf.app.app_context():
        db = pf.get_db()
        db.execute(
            """
            INSERT INTO print_jobs (
                token, customer_name, customer_phone, station, original_filename,
                stored_filename, file_size, total_pages, page_range, selected_pages, copies,
                color_mode, sides, paper_size, orientation, finishing,
                estimated_cost, status, payment_status, created_at, updated_at
            ) VALUES (
                'PQ-9901', 'Test User', '9876543210', 'Counter 1', 'notes.pdf',
                'sample.pdf', 1024, 10, 'all', 10, 1, 'bw', 'single', 'A4', 'portrait',
                'none', 25.0, 'ready', 'paid', '2026-12-27T10:00:00+00:00', '2026-12-27T10:00:00+00:00'
            )
            """
        )
        db.commit()

    # Partial reprint recorded
    r_pr = client.post("/api/jobs/PQ-9901/partial-reprint", json={"pages": "6-10", "reason": "Jam at sheet 6"})
    assert r_pr.status_code == 201

    # Partial refund recorded & updates reconciliation
    r_ref = client.post("/api/jobs/PQ-9901/refund", json={"amount": 10.0, "reason": "Half job jammed"})
    assert r_ref.status_code == 201
    rec = client.get("/api/admin/reconciliation").get_json()
    assert rec["refunded_total"] == 10.0

    # Privacy auto-shred deletes source file when enabled
    with pf.app.app_context():
        db = pf.get_db()
        shredded = shred_job_file_if_enabled(db, {"auto_delete_after_print": "1"}, "PQ-9901")
        assert shredded is True
        assert not pdf_file.exists()


def test_geofencing_distance_lock(tmp_path, monkeypatch):
    client, _ = _setup_env(tmp_path, monkeypatch)

    # Same coordinates => ~0 m
    assert haversine_distance_m(28.6139, 77.2090, 28.6139, 77.2090) < 0.1

    # Configure 50 m geofence around shop
    r_set = client.post(
        "/api/geofence/settings",
        json={"geofence_enabled": True, "geofence_lat": "28.6139", "geofence_lng": "77.2090", "geofence_radius_m": 50},
    )
    assert r_set.status_code == 200
    assert client.get("/api/geofence/status").get_json()["enabled"] is True

    # Customer standing ~15 m away => allowed
    r_near = client.post("/api/geofence/check", json={"lat": 28.6140, "lng": 77.2090})
    assert r_near.status_code == 200
    assert r_near.get_json()["allowed"] is True

    # Customer ~20 km away at home => blocked (403)
    r_far = client.post("/api/geofence/check", json={"lat": 28.7939, "lng": 77.2090})
    assert r_far.status_code == 403
    d_far = r_far.get_json()
    assert d_far["allowed"] is False
    assert "km away" in d_far["message"]
