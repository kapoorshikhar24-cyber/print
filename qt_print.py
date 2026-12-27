"""Standalone silent PDF printer using PySide6 (QtPdf + QtPrintSupport).

Invoked as a subprocess from app.py so Qt's application instance stays cleanly
isolated from Flask's request threads.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def is_virtual_file_printer(name: str) -> bool:
    """Return True for printers that normally pop up a Windows Save As dialog."""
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


def wait_for_spooler(printer_name: str, timeout: float = 180.0) -> bool:
    """Wait until the Windows print spooler confirms there are no active/pending jobs."""
    if sys.platform != "win32" or not printer_name:
        return True
    try:
        import win32print
    except ImportError:
        return True

    deadline = time.monotonic() + max(5.0, timeout)
    saw_idle_streak = 0
    while time.monotonic() < deadline:
        handle = None
        try:
            handle = win32print.OpenPrinter(printer_name)
            jobs = win32print.EnumJobs(handle, 0, -1, 1)
            if not jobs:
                saw_idle_streak += 1
                if saw_idle_streak >= 2:
                    return True
            else:
                saw_idle_streak = 0
        except Exception:
            # If spooler query isn't permitted/supported, don't hang forever
            return True
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass
        time.sleep(0.5)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Print a PDF silently via QtPdf + QPrinter")
    parser.add_argument("--file", required=True, help="Path to PDF file")
    parser.add_argument("--printer", default="", help="Target Windows printer name")
    parser.add_argument("--output", default="", help="Output file path for virtual PDF/XPS printers (bypasses Save As dialog)")
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--color", choices=["bw", "color"], default="bw")
    parser.add_argument("--sides", choices=["single", "duplex-long", "duplex-short"], default="single")
    parser.add_argument("--paper", choices=["A4", "A3", "Letter", "Legal"], default="A4")
    parser.add_argument("--orientation", choices=["portrait", "landscape"], default="portrait")
    parser.add_argument("--wait-spooler", action="store_true", help="Wait for Windows print spooler queue to finish")
    parser.add_argument("--spooler-timeout", type=float, default=180.0, help="Max seconds to wait for spooler completion")
    parser.add_argument("--dry-run", action="store_true", help="Render pages without sending to spooler")
    args = parser.parse_args()

    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPageLayout, QPageSize, QPainter
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv[:1])

    doc = QPdfDocument()
    status = doc.load(args.file)
    if status != QPdfDocument.Error.None_:
        print(json.dumps({"ok": False, "error": f"Failed to load PDF: {status}"}))
        return 1

    page_count = doc.pageCount()
    if page_count <= 0:
        print(json.dumps({"ok": False, "error": "PDF has no printable pages."}))
        return 1

    if args.dry_run:
        # Validate rendering pipeline without hitting the physical spooler
        img = doc.render(0, QSize(800, 1131))
        ok = not img.isNull()
        doc.close()
        print(json.dumps({"ok": ok, "pages": page_count, "dry_run": True}))
        return 0 if ok else 1

    # Select target printer
    target_name = args.printer.strip()
    if target_name:
        info = QPrinterInfo.printerInfo(target_name)
        if info.isNull():
            doc.close()
            print(json.dumps({"ok": False, "error": f"Printer '{target_name}' not found."}))
            return 1
        printer = QPrinter(info, QPrinter.PrinterMode.HighResolution)
    else:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)

    effective_printer = printer.printerName() or target_name or "System Default"
    output_path_str = ""

    # Bypass Windows "Save Print Output As" dialog for virtual PDF/XPS printers
    if args.output.strip() and is_virtual_file_printer(effective_printer):
        out_path = Path(args.output.strip()).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        printer.setOutputFileName(str(out_path))
        printer.setResolution(200)
        output_path_str = str(out_path)

    # Configure print job settings
    printer.setCopyCount(max(1, args.copies))
    printer.setColorMode(
        QPrinter.ColorMode.Color if args.color == "color" else QPrinter.ColorMode.GrayScale
    )

    duplex_map = {
        "single": QPrinter.DuplexMode.DuplexNone,
        "duplex-long": QPrinter.DuplexMode.DuplexLongSide,
        "duplex-short": QPrinter.DuplexMode.DuplexShortSide,
    }
    printer.setDuplex(duplex_map.get(args.sides, QPrinter.DuplexMode.DuplexNone))

    size_map = {
        "A4": QPageSize.PageSizeId.A4,
        "A3": QPageSize.PageSizeId.A3,
        "Letter": QPageSize.PageSizeId.Letter,
        "Legal": QPageSize.PageSizeId.Legal,
    }
    printer.setPageSize(QPageSize(size_map.get(args.paper, QPageSize.PageSizeId.A4)))
    printer.setPageOrientation(
        QPageLayout.Orientation.Landscape
        if args.orientation == "landscape"
        else QPageLayout.Orientation.Portrait
    )

    painter = QPainter()
    if not painter.begin(printer):
        doc.close()
        print(json.dumps({"ok": False, "error": "Could not start printer device context."}))
        return 1

    page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
    target_w = max(1, int(page_rect.width()))
    target_h = max(1, int(page_rect.height()))

    for idx in range(page_count):
        if idx > 0:
            printer.newPage()
        image = doc.render(idx, QSize(target_w, target_h))
        if not image.isNull():
            painter.drawImage(page_rect, image)

    ended_ok = painter.end()
    doc.close()

    if not ended_ok:
        print(json.dumps({"ok": False, "error": "Printer failed to finalize the print job."}))
        return 1

    # Confirm completion before returning so the queue waits until printing truly finishes
    spooler_confirmed = True
    if output_path_str:
        out_p = Path(output_path_str)
        # Wait briefly for Windows PDF port monitor to flush the output file
        for _ in range(40):
            if out_p.exists() and out_p.stat().st_size > 0:
                break
            time.sleep(0.25)
        if not out_p.exists() or out_p.stat().st_size <= 0:
            print(json.dumps({"ok": False, "error": "Output PDF file was not written by the virtual printer."}))
            return 1
        if args.wait_spooler:
            spooler_confirmed = wait_for_spooler(effective_printer, timeout=min(args.spooler_timeout, 30.0))
    elif args.wait_spooler:
        spooler_confirmed = wait_for_spooler(effective_printer, timeout=args.spooler_timeout)

    print(
        json.dumps(
            {
                "ok": True,
                "confirmed": spooler_confirmed,
                "printer": effective_printer,
                "output_file": output_path_str,
                "pages": page_count,
                "copies": max(1, args.copies),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
