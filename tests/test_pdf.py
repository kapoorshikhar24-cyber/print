"""Unit tests for PDF validation, page ranges, parity, and image-to-PDF conversion."""
import io
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from services.pdf_service import parse_page_range, save_uploaded_as_pdf


def test_parse_page_range_all():
    assert parse_page_range("all", 10) == ("all", 10)
    assert parse_page_range("1-3, 5", 10) == ("1-3, 5", 4)


def test_parse_page_range_parity():
    label_odd, count_odd = parse_page_range("all", 5, parity="odd")
    assert count_odd == 3 and "odd" in label_odd
    label_even, count_even = parse_page_range("1-4", 5, parity="even")
    assert count_even == 2 and "even" in label_even


def test_parse_page_range_invalid():
    with pytest.raises(ValueError):
        parse_page_range("1-20", 10)
    with pytest.raises(ValueError):
        parse_page_range("abc", 10)


def test_image_to_pdf_rgba(tmp_path):
    buf = io.BytesIO()
    Image.new("RGBA", (200, 300), (0, 120, 255, 180)).save(buf, format="PNG")
    buf.seek(0)
    fs = FileStorage(stream=buf, filename="photo.png")
    dest = tmp_path / "out.pdf"
    name, size, pages = save_uploaded_as_pdf(fs, dest)
    assert name == "photo.pdf"
    assert size > 0
    assert pages == 1
    assert dest.read_bytes().startswith(b"%PDF-")


def test_reject_invalid_pdf(tmp_path):
    fs = FileStorage(stream=io.BytesIO(b"not a pdf"), filename="bad.pdf")
    with pytest.raises(ValueError):
        save_uploaded_as_pdf(fs, tmp_path / "bad.pdf")


def test_perspective_slanted_crop_to_pdf(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (400, 500), (240, 240, 240)).save(buf, format="JPEG")
    buf.seek(0)
    fs = FileStorage(stream=buf, filename="slanted.jpg")
    corners = [
        {"x": 0.15, "y": 0.08},  # TL
        {"x": 0.90, "y": 0.14},  # TR
        {"x": 0.82, "y": 0.92},  # BR
        {"x": 0.08, "y": 0.86},  # BL
    ]
    dest = tmp_path / "deskewed.pdf"
    name, size, pages = save_uploaded_as_pdf(fs, dest, crop_corners=corners)
    assert name == "slanted.pdf"
    assert size > 0
    assert pages == 1
    assert dest.read_bytes().startswith(b"%PDF-")
