"""PDF validation, page selection, and image-to-PDF conversion helpers."""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from werkzeug.utils import secure_filename

try:
    from pypdf import PdfReader, PdfWriter
except ImportError:  # pragma: no cover
    PdfReader = None
    PdfWriter = None

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None
    ImageOps = None

ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp"}
IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def is_image_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in IMAGE_EXTENSIONS


def inspect_pdf(file_path: Path) -> dict[str, Any]:
    """Return page count, encryption status, and basic integrity info."""
    if PdfReader is None:
        return {"ok": True, "pages": 1, "encrypted": False, "error": ""}
    try:
        reader = PdfReader(str(file_path))
        if reader.is_encrypted:
            return {"ok": False, "pages": 1, "encrypted": True, "error": "PDF is password-protected."}
        pages = len(reader.pages)
        if pages <= 0:
            return {"ok": False, "pages": 0, "encrypted": False, "error": "PDF has no printable pages."}
        return {"ok": True, "pages": pages, "encrypted": False, "error": ""}
    except Exception as exc:
        return {"ok": False, "pages": 1, "encrypted": False, "error": f"Invalid PDF: {exc}"}


def detect_pdf_pages(file_path: Path) -> int:
    info = inspect_pdf(file_path)
    return max(1, int(info.get("pages", 1)))


def parse_page_range(
    range_str: str,
    total_pages: int,
    parity: str = "all",
) -> tuple[str, int]:
    """Parse a page range like '1-3, 5' (plus optional 'odd'/'even' filter)."""
    cleaned = (range_str or "").strip().lower()
    if not cleaned or cleaned == "all":
        pages: set[int] = set(range(1, total_pages + 1))
    else:
        pages = set()
        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        if not parts:
            raise ValueError("Invalid page range format.")
        for part in parts:
            m_single = re.fullmatch(r"(\d+)", part)
            m_range = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
            if m_single:
                p = int(m_single.group(1))
                if p < 1 or p > total_pages:
                    raise ValueError(f"Page {p} is out of range (1–{total_pages}).")
                pages.add(p)
            elif m_range:
                start, end = int(m_range.group(1)), int(m_range.group(2))
                if start < 1 or end < 1 or start > end or end > total_pages:
                    raise ValueError(f"Range '{part}' is out of bounds (1–{total_pages}).")
                pages.update(range(start, end + 1))
            else:
                raise ValueError(f"Invalid page token '{part}'. Use formats like '1-3, 5'.")

    if parity == "odd":
        pages = {p for p in pages if p % 2 == 1}
    elif parity == "even":
        pages = {p for p in pages if p % 2 == 0}

    if not pages:
        raise ValueError("No valid pages selected.")
    label = cleaned if cleaned else "all"
    if parity in ("odd", "even"):
        label = f"{label} ({parity})"
    return label, len(pages)


def _solve_perspective_coeffs(dst_pts: list[tuple[float, float]], src_pts: list[tuple[float, float]]) -> list[float]:
    """Solve 8-parameter perspective transform coefficients (pure Python Gaussian elimination).

    Maps destination rectangle points dst_pts -> source quad points src_pts
    for Pillow's Image.Transform.PERSPECTIVE.
    """
    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (dx, dy), (sx, sy) in zip(dst_pts, src_pts):
        matrix.append([dx, dy, 1.0, 0.0, 0.0, 0.0, -sx * dx, -sx * dy])
        rhs.append(sx)
        matrix.append([0.0, 0.0, 0.0, dx, dy, 1.0, -sy * dx, -sy * dy])
        rhs.append(sy)

    n = 8
    aug = [matrix[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot] = aug[pivot], aug[col]
        div = aug[col][col]
        if abs(div) < 1e-12:
            raise ValueError("Selected corners cannot form a valid document shape.")
        aug[col] = [v / div for v in aug[col]]
        for row in range(n):
            if row != col:
                factor = aug[row][col]
                aug[row] = [aug[row][c] - factor * aug[col][c] for c in range(n + 1)]
    return [aug[i][n] for i in range(n)]


def warp_perspective_image(img: Any, corners_norm: list[dict[str, float]]) -> Any:
    """Warp a slanted 4-corner quad (TL, TR, BR, BL in 0..1 coords) into a flat straight image."""
    import math
    w, h = img.size
    if len(corners_norm) != 4:
        return img
    src_pts = [(float(p["x"]) * w, float(p["y"]) * h) for p in corners_norm]
    tl, tr, br, bl = src_pts
    top_w = math.hypot(tr[0] - tl[0], tr[1] - tl[1])
    bot_w = math.hypot(br[0] - bl[0], br[1] - bl[1])
    left_h = math.hypot(bl[0] - tl[0], bl[1] - tl[1])
    right_h = math.hypot(br[0] - tr[0], br[1] - tr[1])
    dst_w = max(50, int(round(max(top_w, bot_w))))
    dst_h = max(50, int(round(max(left_h, right_h))))
    dst_pts = [(0.0, 0.0), (float(dst_w), 0.0), (float(dst_w), float(dst_h)), (0.0, float(dst_h))]
    coeffs = _solve_perspective_coeffs(dst_pts, src_pts)
    return img.transform(
        (dst_w, dst_h),
        Image.Transform.PERSPECTIVE,
        coeffs,
        Image.Resampling.BICUBIC,
        fillcolor=(255, 255, 255),
    )


def convert_image_to_pdf(
    image_stream: io.BytesIO | Any,
    dest_pdf: Path,
    crop_corners: list[dict[str, float]] | None = None,
) -> None:
    if Image is None:
        raise ValueError("Image support requires Pillow to be installed.")
    img = Image.open(image_stream)
    if ImageOps is not None:
        img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        rgb = bg
    else:
        rgb = img.convert("RGB")
    if crop_corners and len(crop_corners) == 4:
        rgb = warp_perspective_image(rgb, crop_corners)
    rgb.save(dest_pdf, "PDF", resolution=150.0)


def save_uploaded_as_pdf(
    file_storage: Any,
    dest_pdf: Path,
    crop_corners: list[dict[str, float]] | None = None,
) -> tuple[str, int, int]:
    raw_name = file_storage.filename or "document.pdf"
    safe_name = secure_filename(raw_name) or "document.pdf"
    if is_image_file(raw_name):
        try:
            convert_image_to_pdf(file_storage.stream, dest_pdf, crop_corners=crop_corners)
        except Exception as exc:
            dest_pdf.unlink(missing_ok=True)
            raise ValueError(f"Could not convert image to PDF: {exc}")
        stem = safe_name.rsplit(".", 1)[0] if "." in safe_name else safe_name
        return f"{stem}.pdf", dest_pdf.stat().st_size, 1

    header = file_storage.read(5)
    file_storage.seek(0)
    if header != b"%PDF-":
        raise ValueError("Invalid PDF file. Please upload a valid PDF or image (JPG/PNG/WEBP).")
    file_storage.save(dest_pdf)
    info = inspect_pdf(dest_pdf)
    if info["encrypted"]:
        dest_pdf.unlink(missing_ok=True)
        raise ValueError("Password-protected PDFs cannot be auto-printed. Please unlock it first.")
    return safe_name, dest_pdf.stat().st_size, max(1, int(info["pages"]))
