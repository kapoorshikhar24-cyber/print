"""PrintFlow Express — Designated Print Station Agent.

Run this script on the specific computer connected to your printer when
PrintFlow Admin -> Printer & Security -> Print Execution Mode is set to
"Remote Designated Print Station" (or when connecting to an online Vercel/cloud server).

Includes automatic internet check, admin account active-status verification,
and safe self-deletion if the Super Admin deactivates/deletes the admin ID.

Example:
    python print_agent.py --server https://your-app.vercel.app --admin north_admin --name "Counter-1-PC"
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "agent_config.json"
QT_PRINT_SCRIPT = BASE_DIR / "qt_print.py"


def _log(msg: str) -> None:
    """Log safely in both console and hidden background (pythonw) modes."""
    try:
        log_file = BASE_DIR / "agent.log"
        from datetime import datetime
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
        with open(log_file, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
    except Exception:
        pass


def load_agent_config(config_path: Path = CONFIG_FILE) -> dict:
    """Load local user configuration from agent_config.json (if present)."""
    defaults = {
        "server": os.environ.get("PRINTFLOW_SERVER", ""),
        "admin_id": os.environ.get("PRINTFLOW_ADMIN_ID", ""),
        "printer": os.environ.get("PRINTFLOW_PRINTER", ""),
        "name": os.environ.get("PRINTFLOW_AGENT_NAME", socket.gethostname()),
        "key": os.environ.get("PRINTFLOW_AGENT_KEY", ""),
        "interval": float(os.environ.get("PRINTFLOW_POLL_INTERVAL", "2.0")),
        "check_interval": float(os.environ.get("PRINTFLOW_CHECK_INTERVAL", "60.0")),
        "self_delete": True,
    }
    if config_path.is_file():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except Exception as exc:
            print(f"[print-agent] Warning: could not parse {config_path.name}: {exc}")
    return defaults


def has_internet(server_url: str = "", timeout: float = 4.0) -> bool:
    """Return True if the machine has internet connectivity (or can reach the server)."""
    # 1. Try TCP connect to a well-known public DNS endpoint (no payload sent)
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            pass
    # 2. Fallback: check direct reachability to the configured PrintFlow server (LAN/intranet)
    if server_url:
        try:
            parsed = urllib.parse.urlparse(server_url)
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host:
                with socket.create_connection((host, port), timeout=timeout):
                    return True
        except OSError:
            pass
    return False


def _get_json(url: str, key: str = "", timeout: float = 15.0) -> dict:
    headers = {"X-Agent-Key": key} if key else {}
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_json(url: str, payload: dict, key: str = "") -> dict:
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Agent-Key"] = key
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_pdf(url: str, dest: Path, key: str = "") -> None:
    headers = {"X-Agent-Key": key} if key else {}
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=60) as resp:
        dest.write_bytes(resp.read())


def check_admin_active(server_url: str, admin_id: str, key: str = "") -> dict:
    """Query the server to confirm whether `admin_id` is still active.

    Returns a dict with `should_uninstall` (bool) and `reason` (str).
    Never signals uninstall on network failures, timeouts, or 5xx errors.
    """
    if not admin_id:
        return {"checked": False, "should_uninstall": False, "reason": "No admin_id configured."}

    qs = urllib.parse.urlencode({"username": admin_id})
    url = f"{server_url.rstrip('/')}/api/agent/admin-status?{qs}"
    try:
        data = _get_json(url, key=key, timeout=12.0)
        return {
            "checked": True,
            "is_active": bool(data.get("is_active", True)),
            "approval_status": data.get("approval_status", "approved"),
            "should_uninstall": bool(data.get("should_uninstall", False)),
            "reason": str(data.get("reason") or ""),
        }
    except urllib.error.HTTPError as exc:
        # 403/5xx should not falsely trigger self-deletion unless explicitly flagged
        return {"checked": False, "should_uninstall": False, "reason": f"HTTP {exc.code}: {exc.reason}"}
    except Exception as exc:
        return {"checked": False, "should_uninstall": False, "reason": str(exc)}


def self_delete_agent(config_path: Path = CONFIG_FILE) -> None:
    """Remove local agent configuration/temp files and delete this agent script/executable."""
    target = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()

    # Clean up local config and temporary cache folders
    for path in (config_path, BASE_DIR / "agent_temp"):
        try:
            if path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass

    if os.name == "nt":
        # Windows locks a running script/EXE, so spawn a detached cleanup script that waits 2s then deletes it.
        bat_path = Path(tempfile.gettempdir()) / f"pf_cleanup_{os.getpid()}.bat"
        bat_content = (
            "@echo off\r\n"
            "timeout /t 2 /nobreak >nul\r\n"
            f'del /f /q "{target}" >nul 2>&1\r\n'
            f'del /f /q "{bat_path}" >nul 2>&1\r\n'
        )
        bat_path.write_text(bat_content, encoding="utf-8")
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            creationflags=creationflags,
            close_fds=True,
        )
    else:
        try:
            target.unlink(missing_ok=True)
        except Exception:
            pass


def _find_sumatra_exe() -> Path | None:
    """Locate SumatraPDF.exe on any Windows 7/8/10/11 PC (32-bit or 64-bit)."""
    candidates = [
        BASE_DIR / "tools" / "SumatraPDF.exe",
        BASE_DIR / "SumatraPDF.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "SumatraPDF" / "SumatraPDF.exe",
        Path(os.environ.get("ProgramFiles", "")) / "SumatraPDF" / "SumatraPDF.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "SumatraPDF" / "SumatraPDF.exe",
    ]
    found_on_path = shutil.which("SumatraPDF.exe") or shutil.which("SumatraPDF")
    if found_on_path:
        candidates.insert(0, Path(found_on_path))
    for p in candidates:
        try:
            if p and p.is_file():
                return p
        except OSError:
            pass
    return None


def _print_local(pdf_path: Path, job: dict, printer: str, output_dir: Path) -> dict:
    """Print silently on any Windows PC: SumatraPDF -> QtPdf (if installed) -> Windows print verb."""
    target_printer = printer or "System Default"
    copies = max(1, int(job.get("copies", 1)))
    color_mode = str(job.get("color_mode") or "bw").lower()
    sides = str(job.get("sides") or "single").lower()
    orientation = str(job.get("orientation") or "portrait").lower()

    # 1. Preferred universal engine: SumatraPDF (works on Win 7/8/10/11, 32-bit & 64-bit, zero Python deps)
    sumatra = _find_sumatra_exe()
    if sumatra is not None:
        settings_parts = [f"{copies}x", "monochrome" if color_mode == "bw" else "color"]
        if sides == "duplex-long":
            settings_parts.append("duplexlong")
        elif sides == "duplex-short":
            settings_parts.append("duplexshort")
        else:
            settings_parts.append("simplex")
        if orientation in ("portrait", "landscape"):
            settings_parts.append(orientation)
        cmd = [str(sumatra), "-silent", "-exit-when-done"]
        if printer:
            cmd.extend(["-print-to", printer])
        else:
            cmd.append("-print-to-default")
        cmd.extend(["-print-settings", ",".join(settings_parts), str(pdf_path)])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode == 0:
                return {
                    "ok": True,
                    "printer": target_printer,
                    "method": "SumatraPDF (Agent)",
                    "message": f"Printed {copies} copy(s) via SumatraPDF on {target_printer}",
                }
        except Exception:
            pass

    # 2. Built-in QtPdf Direct Print (only if PySide6 is installed)
    if QT_PRINT_SCRIPT.is_file():
        try:
            out_pdf = output_dir / f"{job['token']}_{job['original_filename']}"
            cmd = [
                sys.executable,
                str(QT_PRINT_SCRIPT),
                "--file", str(pdf_path),
                "--printer", printer,
                "--output", str(out_pdf),
                "--copies", str(copies),
                "--color", color_mode,
                "--sides", sides,
                "--paper", job.get("paper_size", "A4"),
                "--orientation", orientation,
                "--wait-spooler",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            last_line = (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else ""
            parsed = json.loads(last_line) if last_line.startswith("{") else {}
            if proc.returncode == 0 and parsed.get("ok"):
                return {
                    "ok": True,
                    "printer": parsed.get("printer") or target_printer,
                    "method": "QtPdf Direct Print (Agent)",
                    "message": f"Confirmed printed on {parsed.get('printer') or target_printer}",
                }
            # Fall through to Windows print verb if PySide6 isn't installed
            err_text = (parsed.get("error") or proc.stderr or "").strip()
            if "No module named 'PySide6'" not in err_text and err_text:
                return {"ok": False, "printer": target_printer, "error": err_text[:250]}
        except Exception:
            pass

    # 3. Universal Windows fallback: ShellExecute 'print' verb
    if os.name == "nt" and hasattr(os, "startfile"):
        try:
            os.startfile(str(pdf_path), "print")  # type: ignore[attr-defined]
            return {
                "ok": True,
                "printer": target_printer,
                "method": "Windows Print Verb (Agent)",
                "message": f"Sent to default Windows printer ({target_printer})",
            }
        except OSError as exc:
            return {
                "ok": False,
                "printer": target_printer,
                "error": f"No silent PDF print handler on this PC ({exc}). Install SumatraPDF (free, 32/64-bit).",
            }

    return {"ok": False, "printer": target_printer, "error": "Install SumatraPDF or PySide6 on this Windows PC."}


def _verify_or_uninstall(server_url: str, admin_id: str, key: str, allow_self_delete: bool) -> bool:
    """Check internet + admin status. Returns False if agent should terminate/self-delete."""
    if not admin_id:
        return True
    if not has_internet(server_url):
        print("[print-agent] Offline / no internet — skipping admin status check.")
        return True

    verdict = check_admin_active(server_url, admin_id, key=key)
    if verdict.get("should_uninstall"):
        print(f"[print-agent] ADMIN INACTIVE: {verdict.get('reason')}")
        if allow_self_delete:
            print("[print-agent] Self-deleting print agent and local config...")
            self_delete_agent()
        else:
            print("[print-agent] --no-self-delete enabled; exiting without deleting file.")
        return False
    return True


def main() -> int:
    cfg = load_agent_config()

    parser = argparse.ArgumentParser(description="PrintFlow Remote Print Station Agent")
    parser.add_argument("--server", default=cfg["server"], help="PrintFlow server URL, e.g. https://your-app.vercel.app")
    parser.add_argument("--admin", default=cfg["admin_id"], help="Admin username linked to this print station")
    parser.add_argument("--printer", default=cfg["printer"], help="Local printer name on this PC (blank = default)")
    parser.add_argument("--name", default=cfg["name"], help="Display name for this print station")
    parser.add_argument("--key", default=cfg["key"], help="Optional shared agent key")
    parser.add_argument("--interval", type=float, default=float(cfg["interval"]), help="Polling interval in seconds")
    parser.add_argument("--check-interval", type=float, default=float(cfg["check_interval"]), help="Admin status check interval (s)")
    parser.add_argument("--output-dir", default=str(BASE_DIR / "printed_output"), help="Folder for virtual PDF printers")
    parser.add_argument("--no-self-delete", action="store_true", help="Exit without deleting the agent file if admin is inactive")
    args = parser.parse_args()

    if not args.server:
        print("[print-agent] Error: --server URL is required (or set 'server' in agent_config.json).")
        return 2

    base = args.server.rstrip("/")
    admin_id = (args.admin or "").strip()
    allow_self_delete = bool(cfg.get("self_delete", True)) and not args.no_self_delete
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print = _log  # noqa: A001  — safe in hidden background mode (pythonw)
    print(f"[print-agent] Started '{args.name}' -> polling {base} every {args.interval}s")
    print(f"[print-agent] Linked admin ID: {admin_id or '(not configured)'}")
    print(f"[print-agent] Target printer: {args.printer or 'System Default'}")

    # 1. Initial check on startup whenever internet is connected
    if not _verify_or_uninstall(base, admin_id, args.key, allow_self_delete):
        return 1

    last_admin_check = time.monotonic()

    while True:
        try:
            # 2. Periodic admin status verification while running
            if admin_id and (time.monotonic() - last_admin_check) >= max(10.0, args.check_interval):
                last_admin_check = time.monotonic()
                if not _verify_or_uninstall(base, admin_id, args.key, allow_self_delete):
                    return 1

            resp = _post_json(f"{base}/api/agent/next", {"agent_name": args.name}, args.key)
            job = resp.get("job")
            if not job:
                time.sleep(max(1.0, args.interval))
                continue

            token = job["token"]
            print(f"[print-agent] Claimed {token} ({job.get('original_filename')}) — printing...")
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    local_pdf = Path(tmp) / f"{token}.pdf"
                    _download_pdf(f"{base}{job['download_url']}", local_pdf, args.key)
                    result = _print_local(local_pdf, job, args.printer, output_dir)
            except Exception as dl_exc:
                result = {
                    "ok": False,
                    "printer": args.printer or "System Default",
                    "error": f"Could not download PDF from server: {dl_exc}",
                }

            if result.get("ok"):
                _post_json(f"{base}/api/agent/jobs/{token}/complete", result, args.key)
                print(f"[print-agent] CONFIRMED completed {token} on {result.get('printer')}")
            else:
                _post_json(f"{base}/api/agent/jobs/{token}/fail", result, args.key)
                print(f"[print-agent] FAILED {token}: {result.get('error')}")
        except urllib.error.HTTPError as exc:
            print(f"[print-agent] Server returned HTTP {exc.code}: {exc.reason}")
            time.sleep(max(2.0, args.interval))
        except Exception as exc:
            print(f"[print-agent] Error: {exc}")
            time.sleep(max(2.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
