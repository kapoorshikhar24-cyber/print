"""Security, timezone, printer resolution, and upload magic-byte validation helpers."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore[assignment]

# Safe fixed-offset fallbacks if Windows lacks the IANA tzdata package
_TZ_OFFSETS: dict[str, int] = {
    "Asia/Kolkata": 330,
    "IST": 330,
    "UTC": 0,
    "Asia/Dubai": 240,
    "Asia/Singapore": 480,
    "Europe/London": 0,
    "America/New_York": -300,
}

# Magic byte signatures for allowed document/image formats
_MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
}

# High-risk PDF tokens that should never be silently executed on a shop PC
_DANGEROUS_PDF_TOKENS: tuple[bytes, ...] = (
    b"/Launch",
    b"/EmbeddedFile",
)


def get_shop_now(tz_name: str = "Asia/Kolkata") -> datetime:
    """Return current datetime in the shop's configured timezone (defaults to IST)."""
    name = (tz_name or "Asia/Kolkata").strip() or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(name))
        except Exception:
            pass
    offset_min = _TZ_OFFSETS.get(name, 330)
    return datetime.now(timezone(timedelta(minutes=offset_min)))


def validate_safe_upload_bytes(data: bytes, ext: str) -> tuple[bool, str]:
    """Verify actual file magic bytes match extension and reject dangerous PDF actions."""
    clean_ext = (ext or "").strip().lower()
    if clean_ext and not clean_ext.startswith("."):
        clean_ext = f".{clean_ext}"

    sigs = _MAGIC_SIGNATURES.get(clean_ext)
    if not sigs:
        return False, f"Unsupported file format '{clean_ext}'."
    if not data or not any(data.startswith(sig) for sig in sigs):
        return False, f"File content does not match a valid {clean_ext.upper().lstrip('.')} document (possible renamed or corrupted file)."
    if clean_ext == ".webp" and len(data) >= 12 and data[8:12] != b"WEBP":
        return False, "File content is not a valid WEBP image."

    if clean_ext == ".pdf":
        # Check for dangerous embedded executables / launch actions
        sample = data[:2_000_000]
        for tok in _DANGEROUS_PDF_TOKENS:
            if tok in sample:
                return False, f"PDF rejected for security reasons (contains unsafe {tok.decode('ascii')} action)."

    return True, ""


def _strip_copy_suffix(name: str) -> str:
    return re.sub(r"\s*\(Copy\s*\d+\)\s*$", "", (name or "").strip(), flags=re.IGNORECASE).strip()


def resolve_printer_name(configured: str, available: Iterable[str]) -> str:
    """Resolve a saved printer name even if Windows renamed it to '<Name> (Copy 1)' after USB re-plug."""
    avail_list = [str(p).strip() for p in available if str(p).strip()]
    want = (configured or "").strip()
    if not want or not avail_list:
        return want
    if want in avail_list:
        return want
    lower_map = {p.lower(): p for p in avail_list}
    if want.lower() in lower_map:
        return lower_map[want.lower()]
    base_want = _strip_copy_suffix(want).lower()
    for p in avail_list:
        if _strip_copy_suffix(p).lower() == base_want:
            return p
    return want


def check_pdf_file_safe(file_path: Path) -> tuple[bool, str]:
    """Validate an existing file on disk by magic bytes & PDF safety."""
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        return False, str(exc)
    return validate_safe_upload_bytes(data, file_path.suffix)


# ---------------------------------------------------------------------------
# Field-Level Input Validation & Security Helpers
# ---------------------------------------------------------------------------
_PERSON_NAME_RE = re.compile(r"^[A-Za-z\u00C0-\u024F\u0900-\u097F .'\-]+$")
_PHONE_DIGITS_RE = re.compile(r"^\d+$")


def validate_person_name(
    value: str,
    field_label: str = "Name",
    required: bool = False,
    min_len: int = 2,
    max_len: int = 80,
) -> tuple[bool, str, str]:
    """Allow letters (English/Unicode/Devanagari), spaces, '.', \"'\", '-' ONLY — reject digits & HTML/script chars.

    Returns (ok, cleaned_value, error_message).
    """
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
    if not cleaned:
        if required:
            return False, "", f"{field_label} is required."
        return True, "", ""
    if len(cleaned) > max_len:
        return False, "", f"{field_label} must be {max_len} characters or fewer."
    if any(ch.isdigit() for ch in cleaned):
        return False, "", f"{field_label} cannot contain numbers. Please use letters only."
    if any(ch in cleaned for ch in ("<", ">", "{", "}", ";", "`", "$")):
        return False, "", f"{field_label} contains disallowed characters."
    if not _PERSON_NAME_RE.match(cleaned):
        return False, "", f"{field_label} may only contain letters, spaces, dots, hyphens, or apostrophes."
    if len(cleaned) < min_len:
        return False, "", f"{field_label} must be at least {min_len} characters."
    return True, cleaned, ""


def validate_phone_number(
    value: str,
    field_label: str = "Phone number",
    required: bool = False,
    min_digits: int = 7,
    max_digits: int = 15,
) -> tuple[bool, str, str]:
    """Allow numeric digits only (stripping benign spaces/hyphens/leading +). Reject letters & invalid symbols.

    Returns (ok, cleaned_digits, error_message).
    """
    raw = str(value or "").strip()
    if not raw:
        if required:
            return False, "", f"{field_label} is required."
        return True, "", ""
    # Reject any alphabetic or suspicious characters immediately
    if any(ch.isalpha() for ch in raw):
        return False, "", f"{field_label} must contain numbers only — letters are not allowed."
    compact = raw.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if compact.startswith("+"):
        compact = compact[1:]
    if not _PHONE_DIGITS_RE.match(compact):
        return False, "", f"{field_label} must contain digits only (0-9)."
    if len(compact) < min_digits or len(compact) > max_digits:
        return False, "", f"{field_label} must be between {min_digits} and {max_digits} digits."
    return True, compact, ""
