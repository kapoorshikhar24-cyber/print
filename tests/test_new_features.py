"""Tests for UPI QR payment, Mark Paid gate, multi-file PDF merge, receipt, and scanner filter UI."""
import io
import sqlite3
from unittest import mock

from pypdf import PdfWriter

import app as printflow
from routes.extended_routes import init_extended_tables


def _make_pdf_bytes(num_pages: int = 1) -> bytes:
    w = PdfWriter()
    for _ in range(num_pages):
        w.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_upi_merge_receipt_and_filters(tmp_path):
    tmp_db = tmp_path / "feat.db"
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

        # Admin setup & pause queue
        assert c.post("/admin/login", data={"username": "admin", "pin": "1234", "confirm_pin": "1234"}).status_code == 302
        c.post("/api/queue/pause", json={"paused": True})
        c.post("/api/settings", json={
            "upi_id": "shop@okaxis",
            "upi_name": "PrintFlow Shop",
            "qr_payment_enabled": "1",
            "require_payment_before_print": "1",
        })

        # Multi-file upload & merge (2 files -> 1 merged 2-page PDF)
        u1 = c.post("/api/draft/upload", data={"file": (io.BytesIO(_make_pdf_bytes(1)), "p1.pdf")}, content_type="multipart/form-data")
        u2 = c.post("/api/draft/upload", data={"file": (io.BytesIO(_make_pdf_bytes(1)), "p2.pdf")}, content_type="multipart/form-data")
        d1, d2 = u1.get_json()["draft_id"], u2.get_json()["draft_id"]

        merged = c.post("/api/draft/merge", json={"draft_ids": [d1, d2]})
        assert merged.status_code == 201, merged.get_data(as_text=True)
        md = merged.get_json()
        assert md["total_pages"] == 2
        assert c.get(f"/api/draft/{d1}").status_code == 404
        assert c.get(f"/api/draft/{d2}").status_code == 404

        # Submit merged job
        sub = c.post(f"/api/draft/{md['draft_id']}/submit", json={"customer_name": "Asha", "customer_phone": "9876543210"})
        assert sub.status_code == 201
        tok = sub.get_json()["job"]["token"]
        assert sub.get_json()["job"]["payment_status"] == "unpaid"

        # UPI QR endpoint returns PNG
        qr = c.get(f"/api/jobs/{tok}/upi-qr")
        assert qr.status_code == 200 and qr.mimetype == "image/png" and qr.data.startswith(b"\x89PNG")

        # Mark Paid updates status
        paid = c.post(f"/api/jobs/{tok}/mark-paid")
        assert paid.status_code == 200 and paid.get_json()["job"]["payment_status"] == "paid"

        # Receipt page renders
        rc = c.get(f"/receipt/{tok}")
        assert rc.status_code == 200 and tok.encode() in rc.data and b"Asha" in rc.data

        # Scanner filter & merge UI elements present on /print/upload
        up_page = c.get("/print/upload")
        assert up_page.status_code == 200
        for marker in (b"crop-filter-btn", b"mergePanel", b"addMoreFileBtn", b"mergeBtn"):
            assert marker in up_page.data, marker
