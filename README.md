# PrintFlow Express — Automated QR Printout System

A modular Flask web application with **separate Customer and Admin panels** designed to fully automate printouts from a QR code scan on **Windows 10 / Windows 11** (plus macOS/Linux via CUPS).

---

## Core Print Automation

- **Auto-Print Enabled by Default:** Submitting a print request (**Apply for Print**) immediately wakes the sequential background print worker.
- **No "Save As" Dialog:** For virtual PDF/XPS printers (such as *Microsoft Print to PDF*), output PDFs are written directly to `printed_output/` without any Save As prompt.
- **Auto-Open Output for Testing (Optional):** Toggle **Auto-open saved PDF after virtual print** in Admin to confirm virtual PDF prints immediately on screen.
- **Wait-Until-Completed Queue:** Only **one job prints at a time**. The worker waits until the print process finishes **and** the Windows print spooler confirms completion (`confirmed: true`) before marking the job `ready` and selecting the next job. Timed-out/unconfirmed jobs stay `queued` with a clear error message.
- **Silent Printing Engine Priority:**
  1. **SumatraPDF** (Windows CLI silent printing, when installed)
  2. **QtPdf Direct Print** (built-in via `PySide6` in `qt_print.py` — no Adobe/SumatraPDF required)
  3. **Windows `ShellExecute`** fallback
  4. **CUPS `lp`** fallback (macOS / Linux)
- **Designated Print Station Mode (Optional):** Run `print_agent.py` on a separate PC connected to your printer to pull and execute queued jobs over the LAN.

---

## Customer Flow (Mobile-First, 4 Steps)

1. **`/print` — Details:** Enter Name and Mobile Number (shows a custom closed message if the shop is toggled **Closed**).
2. **`/print/upload` — Upload File:** Upload a **PDF** or image (**JPG, PNG, WEBP** — auto-converted to PDF with EXIF rotation and transparent background handling). Password-protected PDFs are rejected clearly. Long filenames wrap cleanly without distorting the UI.
3. **`/print/options` — Print Options:**
   - **All Pages** or **Select Pages** with interactive tap-to-toggle page chips (`1`, `2`, `3`, …) and text range input (`1-3, 5, 9`), synced live with the price estimate.
   - B&W/Color, Single/Double-sided, Copies, plus optional *More options* (paper size, orientation, finishing, notes).
4. **`/print/preview` — Preview & Print:** Embedded PDF preview, pricing summary, and **Apply for Print**.
5. **`/status/<token>` — Live Ticket:** Auto-refreshing status tracker (`Queued → Printing → Ready → Done`), live queue position/ETA countdown, active printer name, and **Cancel Request** button (available while `queued`).

---

## Admin Console (`/admin`)

- **Mandatory Admin Login (Fail-Closed):** `/admin` and all admin APIs require authentication. On first visit, `/admin` redirects to **`/admin/login`** to create your Admin Username + Password/PIN (no hardcoded credentials). Includes 5-attempt IP rate limiting / 60s lockout, 8-hour `HttpOnly` sessions, **Lock** button, and login/logout audit logging.
- **Live Print Queue:**
  - Filter, search, preview, download original PDF, or download saved **Output** PDF (`printed_output/`).
  - **Pause / Resume Queue** and **Emergency Stop** (`POST /api/queue/emergency-stop`).
  - **↑ First** priority bump, **Retry** on failed jobs, and **Reprint** on finished/cancelled jobs (clones to a new token).
  - Live **Printer Health** badge (`Online · Ready`, `Printing`, `Paused`, `Offline`, `Paper Out`, `Paper Jam`, `Toner Low`, `Unknown`, etc.).
  - **Sound Alerts** toggle (Web Audio chime for new jobs, warning tone for failures).
- **QR & Poster:** Auto-detects LAN IP, custom counter labels, PNG download, copy link, and printable *"Scan to Print"* poster.
- **Pricing, Coupons & Reports:**
  - Exact `Decimal` server-side pricing engine (`services/pricing_service.py`) supporting B&W/Color, simplex/duplex, A4/A3/A5 multipliers, N-up (`1, 2, 4, 6, 9, 16`), stapling, spiral binding, lamination, tax %, and minimum order amount.
  - Promo/discount codes (`/api/coupons`, `/api/coupons/validate`).
  - Revenue & usage reports (`/api/admin/reports`) and one-click CSV export (`/api/admin/reports/export.csv`).
- **Printer & Security:**
  - Select target printer, toggle **Auto-Print**, toggle **Auto-open saved PDF after virtual print**, and choose **Print Execution Device** (*This Server PC* vs *Remote Designated Print Station*).
  - **Shop Open / Closed Toggle** with custom message shown on the customer QR portal.
- **History & Storage:**
  - Searchable **Print History & Audit Log** (`printing`, `completed`, `failed`, `retry`, `reprint`, `priority_bump`, `cancelled`, `paused`, `resumed`, `cleanup`, `backup`, `admin_login`, `admin_logout`).
  - Disk usage summary for `uploads/` and `printed_output/`, configurable **Auto-Cleanup retention**, manual cleanup, and online SQLite **Backup** (`backups/`).
- **Real-Time SSE:** `GET /api/events` provides a Server-Sent Events queue snapshot stream.

---

## Quick Start (Windows 10 / Windows 11)

### 1. Install Dependencies
```powershell
.\install.ps1
```
*(Requires Python 3.10+. Installs all requirements, optional `PySide6` & `pywin32`, creates `.env` from `.env.example`, and sets up storage folders.)*

### 2. Start the Server
```powershell
.\start_server.ps1
```
*(Automatically restarts if the server crashes; use `.\start_server.ps1 -NoRestart` to run once, or `.\stop_server.ps1` to stop port `5000`.)*

- **Customer QR portal:** `http://<LAN-IP>:5000/print`
- **Admin console:** `http://127.0.0.1:5000/admin` (redirects to `/admin/login`)

### 3. USB Printer Setup Tip (Windows 10 / 11)
1. Install your printer's **official manufacturer driver** (avoid the generic *Microsoft IPP Class Driver* if a USB printer shows Offline or stalls).
2. Print a Windows **Test Page** once to verify hardware connectivity.
3. Open **Admin → Printer & Security**, click **Rescan Printers**, select your printer under **Target Printer**, and click **Save Printer Settings**.

### 4. Optional: Remote Designated Print Station
In **Admin → Printer & Security**, switch **Print Execution Device** to **Remote Designated Print Station**, save, and run this on the PC connected to the printer:
```powershell
.\start_agent.ps1 -Server http://<SERVER-LAN-IP>:5000 -Name "Counter-1-PC"
```

### 5. Database Backup & Automated Tests
```powershell
.\backup_database.ps1
python -m pytest -v
```

---

## Project Layout

```text
app.py                  # Flask server, core routes, SQLite schema, sequential queue worker
config.py               # .env configuration, directories, rotating logger (logs/printflow.log)
qt_print.py             # Standalone silent PDF printer (QtPdf + QPrinter + spooler wait)
print_agent.py          # Remote Designated Print Station polling agent
services/
  pricing_service.py    # Decimal pricing (duplex, A3/A5, N-up, finishing, coupons, tax)
  pdf_service.py        # PDF integrity/encryption check, ranges, odd/even, image-to-PDF
  printer_service.py    # Printer enumeration, Windows spooler health & completion wait
  cleanup_service.py    # Online SQLite backups & disk usage helper
routes/
  extended_routes.py    # Estimate, coupons, reports/CSV, backup, emergency stop, SSE
tests/                  # Automated pytest suite (pricing, PDF, API, auth, queue)
templates/              # Mobile customer wizard, status ticket, shop closed, admin & login UI
static/                 # CSS & JS assets (wrapped filenames, page chips, live admin)
install.ps1             # Windows installer
start_server.ps1        # Server launcher (auto-restart)
start_agent.ps1         # Remote agent launcher
stop_server.ps1         # Stop server on port 5000
backup_database.ps1     # On-demand online SQLite backup
.env.example            # Sample environment configuration
uploads/                # Uploaded PDFs (images converted to PDF)
printed_output/         # Saved PDFs from virtual PDF/XPS printers (no Save As dialog)
temp/ logs/ backups/    # Runtime temp files, rotating logs, and DB backups
```
#   p r i n t  
 #   p r i n t  
 #   p r i n t  
 #   p r i n t  
 #   p r i n t  
 #   p r i n t  
 #   p r i n t  
 