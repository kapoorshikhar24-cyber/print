"""Branded QR code generator with unique shop color, pattern, embedded logo, and shop name."""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Optional

import qrcode
from PIL import Image, ImageDraw, ImageFont

VALID_PATTERNS = ("square", "rounded", "dots", "gapped", "vertical", "horizontal")


def _parse_hex_color(raw: str, fallback: tuple[int, int, int] = (79, 70, 229)) -> tuple[int, int, int]:
    s = (raw or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    if re.fullmatch(r"[0-9a-fA-F]{3}", s):
        return (int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16))
    return fallback


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        p = Path(path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                pass
    return ImageFont.load_default()


def _is_finder_module(r: int, c: int, n: int) -> bool:
    """True if (r, c) belongs to one of the three 7x7 QR corner finder patterns."""
    return (r < 7 and c < 7) or (r < 7 and c >= n - 7) or (r >= n - 7 and c < 7)


def _draw_qr_matrix(
    matrix: list[list[bool]],
    box_size: int,
    border: int,
    fg: tuple[int, int, int],
    accent: tuple[int, int, int],
    bg: tuple[int, int, int],
    pattern: str,
) -> Image.Image:
    n = len(matrix)
    side = (n + border * 2) * box_size
    img = Image.new("RGB", (side, side), bg)
    draw = ImageDraw.Draw(img)

    pat = pattern if pattern in VALID_PATTERNS else "rounded"
    pad = max(1, box_size // 7)

    for r in range(n):
        for c in range(n):
            if not matrix[r][c]:
                continue
            x0 = (c + border) * box_size
            y0 = (r + border) * box_size
            x1 = x0 + box_size
            y1 = y0 + box_size
            color = accent if _is_finder_module(r, c, n) else fg

            if pat == "dots" and not _is_finder_module(r, c, n):
                draw.ellipse([x0 + pad, y0 + pad, x1 - pad, y1 - pad], fill=color)
            elif pat == "rounded":
                rad = max(2, box_size // 3)
                draw.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=rad, fill=color)
            elif pat == "gapped":
                draw.rectangle([x0 + pad, y0 + pad, x1 - pad, y1 - pad], fill=color)
            elif pat == "vertical" and not _is_finder_module(r, c, n):
                draw.rounded_rectangle([x0 + pad, y0, x1 - pad, y1], radius=max(1, box_size // 4), fill=color)
            elif pat == "horizontal" and not _is_finder_module(r, c, n):
                draw.rounded_rectangle([x0, y0 + pad, x1, y1 - pad], radius=max(1, box_size // 4), fill=color)
            else:
                draw.rectangle([x0, y0, x1, y1], fill=color)

    return img


def _paste_center_logo(qr_img: Image.Image, logo_path: Path, bg: tuple[int, int, int], accent: tuple[int, int, int]) -> None:
    if not logo_path.exists():
        return
    try:
        logo = Image.open(logo_path).convert("RGBA")
    except Exception:
        return

    qr_w, qr_h = qr_img.size
    box_dim = max(36, int(min(qr_w, qr_h) * 0.22))
    inner_dim = int(box_dim * 0.80)

    logo.thumbnail((inner_dim, inner_dim), Image.Resampling.LANCZOS)
    cx = (qr_w - box_dim) // 2
    cy = (qr_h - box_dim) // 2

    draw = ImageDraw.Draw(qr_img)
    rad = max(8, box_dim // 5)
    draw.rounded_rectangle(
        [cx, cy, cx + box_dim, cy + box_dim],
        radius=rad,
        fill=bg,
        outline=accent,
        width=max(2, box_dim // 24),
    )

    lx = (qr_w - logo.width) // 2
    ly = (qr_h - logo.height) // 2
    qr_img.paste(logo, (lx, ly), logo)


def generate_branded_qr_png(
    data: str,
    *,
    shop_name: str = "",
    station_label: str = "",
    brand_color: str = "#4f46e5",
    accent_color: str = "#0f172a",
    pattern: str = "rounded",
    logo_path: Optional[Path] = None,
    box_size: int = 10,
) -> bytes:
    """Return PNG bytes for a branded QR card with unique color, pattern, logo & shop name."""
    fg = _parse_hex_color(brand_color, (79, 70, 229))
    accent = _parse_hex_color(accent_color, (15, 23, 42))
    bg = (255, 255, 255)

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=max(4, min(20, int(box_size))),
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()

    qr_img = _draw_qr_matrix(matrix, max(4, min(20, int(box_size))), 2, fg, accent, bg, pattern)
    if logo_path is not None:
        _paste_center_logo(qr_img, logo_path, bg, accent)

    clean_name = (shop_name or "").strip()[:36]
    clean_station = (station_label or "").strip()[:36]

    if not clean_name and not clean_station:
        buf = io.BytesIO()
        qr_img.save(buf, format="PNG")
        return buf.getvalue()

    qr_w, qr_h = qr_img.size
    pad_x = max(16, qr_w // 18)
    header_h = max(42, qr_w // 8)
    footer_h = max(36, qr_w // 10) if clean_station else max(18, qr_w // 22)

    card_w = qr_w + pad_x * 2
    card_h = header_h + qr_h + footer_h
    card = Image.new("RGB", (card_w, card_h), bg)
    draw = ImageDraw.Draw(card)

    # Outer accent border
    border_w = max(3, card_w // 110)
    draw.rounded_rectangle(
        [border_w // 2, border_w // 2, card_w - border_w // 2 - 1, card_h - border_w // 2 - 1],
        radius=max(12, card_w // 22),
        fill=bg,
        outline=fg,
        width=border_w,
    )

    # Top branded header banner containing shop name
    banner_margin = max(6, border_w + 2)
    draw.rounded_rectangle(
        [banner_margin, banner_margin, card_w - banner_margin, header_h - 4],
        radius=max(8, card_w // 30),
        fill=fg,
    )
    title_font = _load_font(max(14, qr_w // 17), bold=True)
    title_text = clean_name or "SCAN TO PRINT"
    tb = draw.textbbox((0, 0), title_text, font=title_font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    draw.text(((card_w - tw) // 2, banner_margin + (header_h - 4 - banner_margin - th) // 2 - 1), title_text, fill=(255, 255, 255), font=title_font)

    # Paste QR matrix in center
    card.paste(qr_img, (pad_x, header_h))

    # Footer station / CTA text
    if clean_station:
        sub_font = _load_font(max(11, qr_w // 24), bold=True)
        sub_text = f"SCAN TO PRINT · {clean_station}"
        sb = draw.textbbox((0, 0), sub_text, font=sub_font)
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]
        draw.text(((card_w - sw) // 2, header_h + qr_h + (footer_h - sh) // 2 - 2), sub_text, fill=accent, font=sub_font)

    buf = io.BytesIO()
    card.save(buf, format="PNG")
    return buf.getvalue()


def _xml_esc(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def generate_branded_qr_svg(
    data: str,
    *,
    shop_name: str = "",
    station_label: str = "",
    brand_color: str = "#4f46e5",
    accent_color: str = "#0f172a",
    pattern: str = "rounded",
) -> bytes:
    """Return crisp infinite-resolution vector SVG bytes for print-quality branded QR posters."""
    fg = "#%02x%02x%02x" % _parse_hex_color(brand_color, (79, 70, 229))
    accent = "#%02x%02x%02x" % _parse_hex_color(accent_color, (15, 23, 42))
    pat = pattern if pattern in VALID_PATTERNS else "rounded"

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    border = 2
    cell = 10
    qr_side = (n + border * 2) * cell

    clean_name = (shop_name or "").strip()[:36]
    clean_station = (station_label or "").strip()[:36]
    has_card = bool(clean_name or clean_station)

    pad_x = 24 if has_card else 0
    header_h = 54 if clean_name else (18 if has_card else 0)
    footer_h = 44 if clean_station else (20 if has_card else 0)
    card_w = qr_side + pad_x * 2
    card_h = header_h + qr_side + footer_h

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {card_w} {card_h}" width="{card_w}" height="{card_h}" shape-rendering="geometricPrecision">',
        f'<rect x="0" y="0" width="{card_w}" height="{card_h}" rx="18" fill="#ffffff"/>',
    ]

    if has_card:
        parts.append(f'<rect x="3" y="3" width="{card_w - 6}" height="{card_h - 6}" rx="16" fill="none" stroke="{fg}" stroke-width="4"/>')
        if clean_name:
            parts.append(f'<rect x="10" y="10" width="{card_w - 20}" height="{header_h - 14}" rx="10" fill="{fg}"/>')
            parts.append(
                f'<text x="{card_w / 2:.1f}" y="{10 + (header_h - 14) / 2 + 6:.1f}" '
                f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="20" font-weight="800" '
                f'fill="#ffffff" text-anchor="middle">{_xml_esc(clean_name)}</text>'
            )

    ox = pad_x
    oy = header_h
    pad = 1.4
    for r in range(n):
        for c in range(n):
            if not matrix[r][c]:
                continue
            x = ox + (c + border) * cell
            y = oy + (r + border) * cell
            is_finder = _is_finder_module(r, c, n)
            col = accent if is_finder else fg
            if pat == "dots" and not is_finder:
                parts.append(f'<circle cx="{x + cell / 2:.1f}" cy="{y + cell / 2:.1f}" r="{(cell / 2) - pad:.2f}" fill="{col}"/>')
            elif pat == "rounded":
                parts.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="3" fill="{col}"/>')
            elif pat == "gapped":
                parts.append(f'<rect x="{x + pad:.1f}" y="{y + pad:.1f}" width="{cell - pad * 2:.1f}" height="{cell - pad * 2:.1f}" fill="{col}"/>')
            elif pat == "vertical" and not is_finder:
                parts.append(f'<rect x="{x + pad:.1f}" y="{y}" width="{cell - pad * 2:.1f}" height="{cell}" rx="2" fill="{col}"/>')
            elif pat == "horizontal" and not is_finder:
                parts.append(f'<rect x="{x}" y="{y + pad:.1f}" width="{cell}" height="{cell - pad * 2:.1f}" rx="2" fill="{col}"/>')
            else:
                parts.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" fill="{col}"/>')

    if clean_station:
        parts.append(
            f'<text x="{card_w / 2:.1f}" y="{header_h + qr_side + footer_h / 2 + 5:.1f}" '
            f'font-family="Inter,Segoe UI,Arial,sans-serif" font-size="15" font-weight="700" '
            f'fill="{accent}" text-anchor="middle">SCAN TO PRINT · {_xml_esc(clean_station)}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts).encode("utf-8")
