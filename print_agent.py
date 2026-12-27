"""PrintFlow Express — Designated Print Station Agent.

Run this script on the specific computer connected to your printer when
PrintFlow Admin -> Printer & Security -> Print Execution Mode is set to
"Remote Designated Print Station".

Example:
    python print_agent.py --server http://192.168.1.8:5000 --name "Counter-1-PC"
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
QT_PRINT_SCRIPT = BASE_DIR / "qt_print.py"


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


def _print_local(pdf_path: Path, job: dict, printer: str, output_dir: Path) -> dict:
    """Print silently on this PC using qt_print.py and wait for spooler confirmation."""
    if not QT_PRINT_SCRIPT.is_file():
        return {"ok": False, "error": "qt_print.py not found next to print_agent.py"}

    out_pdf = output_dir / f"{job['token']}_{job['original_filename']}"
    cmd = [
        sys.executable,
        str(QT_PRINT_SCRIPT),
        "--file", str(pdf_path),
        "--printer", printer,
        "--output", str(out_pdf),
        "--copies", str(max(1, int(job.get("copies", 1)))),
        "--color", job.get("color_mode", "bw"),
        "--sides", job.get("sides", "single"),
        "--paper", job.get("paper_size", "A4"),
        "--orientation", job.get("orientation", "portrait"),
        "--wait-spooler",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    last_line = (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else ""
    parsed = json.loads(last_line) if last_line.startswith("{") else {}
    if proc.returncode == 0 and parsed.get("ok"):
        return {
            "ok": True,
            "printer": parsed.get("printer") or printer or "System Default",
            "method": "QtPdf Direct Print (Agent)",
            "message": f"Confirmed printed on {parsed.get('printer') or printer or 'System Default'}",
        }
    return {
        "ok": False,
        "printer": printer or "System Default",
        "error": parsed.get("error") or (proc.stderr or "Print failed on agent.").strip()[:250],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="PrintFlow Remote Print Station Agent")
    parser.add_argument("--server", required=True, help="PrintFlow server URL, e.g. http://192.168.1.8:5000")
    parser.add_argument("--printer", default="", help="Local printer name on this PC (blank = default)")
    parser.add_argument("--name", default=socket.gethostname(), help="Display name for this print station")
    parser.add_argument("--key", default=os.environ.get("PRINTFLOW_AGENT_KEY", ""), help="Optional shared agent key")
    parser.add_argument("--interval", type=float, default=2.0, help="Polling interval in seconds")
    parser.add_argument("--output-dir", default=str(BASE_DIR / "printed_output"), help="Folder for virtual PDF printers")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"[print-agent] Started '{args.name}' -> polling {base} every {args.interval}s")
    print(f"[print-agent] Target printer: {args.printer or 'System Default'}")

    while True:
        try:
            resp = _post_json(f"{base}/api/agent/next", {"agent_name": args.name}, args.key)
            job = resp.get("job")
            if not job:
                time.sleep(max(1.0, args.interval))
                continue

            token = job["token"]
            print(f"[print-agent] Claimed {token} ({job.get('original_filename')}) — printing...")
            with tempfile.TemporaryDirectory() as tmp:
                local_pdf = Path(tmp) / f"{token}.pdf"
                _download_pdf(f"{base}{job['download_url']}", local_pdf, args.key)
                result = _print_local(local_pdf, job, args.printer, output_dir)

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
