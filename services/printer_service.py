"""Printer enumeration, virtual PDF detection, and Windows spooler health checks."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from typing import Any

try:
    import win32print
except ImportError:  # pragma: no cover
    win32print = None


def is_virtual_file_printer(name: str) -> bool:
    """Return True for printers that normally open a Windows Save As dialog."""
    low = (name or "").strip().lower()
    if not low:
        return False
    markers = (
        "print to pdf",
        "xps document writer",
        "save as pdf",
        "pdfcreator",
        "foxit pdf",
        "cutepdf",
        "dopdf",
        "pdf writer",
    )
    return any(m in low for m in markers)


def wait_for_spooler_completion(printer_name: str, timeout: float = 180.0) -> bool:
    """Wait until the Windows print spooler confirms there are no active/pending jobs."""
    if sys.platform != "win32" or win32print is None or not printer_name:
        return True
    deadline = time.monotonic() + max(5.0, timeout)
    idle_streak = 0
    while time.monotonic() < deadline:
        handle = None
        try:
            handle = win32print.OpenPrinter(printer_name)
            jobs = win32print.EnumJobs(handle, 0, -1, 1)
            if not jobs:
                idle_streak += 1
                if idle_streak >= 2:
                    return True
            else:
                idle_streak = 0
        except Exception:
            return True
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass
        time.sleep(0.5)
    return False


def get_printer_health(printer_name: str = "") -> dict[str, Any]:
    """Query live Windows print spooler status for the selected/default printer."""
    target = (printer_name or "").strip()
    if win32print is not None:
        try:
            if not target:
                target = win32print.GetDefaultPrinter()
        except Exception:
            target = ""
        if not target:
            return {"ok": False, "state": "offline", "label": "No printer found", "printer": "", "jobs_in_spooler": 0}
        handle = None
        try:
            handle = win32print.OpenPrinter(target)
            info = win32print.GetPrinter(handle, 2)
            status_bits = int(info.get("Status", 0) or 0)
            attrs = int(info.get("Attributes", 0) or 0)
            jobs_count = int(info.get("cJobs", 0) or 0)
            is_work_offline = bool(attrs & getattr(win32print, "PRINTER_ATTRIBUTE_WORK_OFFLINE", 0x00000400))

            if status_bits & getattr(win32print, "PRINTER_STATUS_PAPER_OUT", 0x00000010):
                state, label = "error", "Paper Out"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PAPER_JAM", 0x00000008):
                state, label = "error", "Paper Jam"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_DOOR_OPEN", 0x00400000):
                state, label = "error", "Door Open"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_ERROR", 0x00000002):
                state, label = "error", "Printer Error"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_NO_TONER", 0x00040000):
                state, label = "error", "No Toner / Ink"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_OFFLINE", 0x00000080) or is_work_offline:
                state, label = "offline", "Offline"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PAUSED", 0x00000001):
                state, label = "warning", "Paused"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_PRINTING", 0x00000400) or jobs_count > 0:
                state, label = "busy", f"Printing ({jobs_count} in spooler)"
            elif status_bits & getattr(win32print, "PRINTER_STATUS_TONER_LOW", 0x00020000):
                state, label = "warning", "Toner Low"
            else:
                state, label = "online", "Online · Ready"
            return {
                "ok": state in ("online", "busy", "warning"),
                "state": state,
                "label": label,
                "printer": target,
                "jobs_in_spooler": jobs_count,
                "status_code": status_bits,
            }
        except Exception as exc:
            return {"ok": False, "state": "unknown", "label": f"Unknown ({exc})"[:60], "printer": target, "jobs_in_spooler": 0}
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass
    return {"ok": True, "state": "unknown", "label": "Unknown (non-Windows)", "printer": target or "Default", "jobs_in_spooler": 0}


def list_os_printers() -> tuple[str, list[str]]:
    default_printer = ""
    printers: list[str] = []
    if win32print is not None:
        try:
            default_printer = win32print.GetDefaultPrinter()
        except Exception:
            default_printer = ""
        try:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            printers = sorted({p[2] for p in win32print.EnumPrinters(flags) if p and len(p) > 2})
        except Exception:
            printers = []
    elif shutil.which("lpstat"):
        try:
            out = subprocess.check_output(["lpstat", "-a"], text=True, timeout=3)
            printers = [line.split()[0] for line in out.splitlines() if line.strip()]
            d_out = subprocess.check_output(["lpstat", "-d"], text=True, timeout=3)
            if ":" in d_out:
                default_printer = d_out.split(":", 1)[1].strip()
        except Exception:
            pass
    return default_printer, printers
