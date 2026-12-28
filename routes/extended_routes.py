"""Extended modular routes: Analytics/Reports, CSV Export, Coupons, SSE, Backup, Emergency Stop."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context

import config
from services.cleanup_service import backup_sqlite_db, disk_free_info
from services.pdf_service import parse_page_range
from services.pricing_service import calculate_cost

ext_bp = Blueprint("extended", __name__)


def init_extended_tables(db_path: Path) -> None:
    """Create extended tables (coupons) safely without altering existing rows."""
    from services.db_adapter import connect_db
    conn = connect_db(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coupons (
            code TEXT PRIMARY KEY,
            discount_percent REAL NOT NULL DEFAULT 0.0,
            discount_fixed REAL NOT NULL DEFAULT 0.0,
            active INTEGER NOT NULL DEFAULT 1,
            usage_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def _get_app_helpers():
    import app as pf
    return pf


@ext_bp.route("/api/print/estimate", methods=["POST"])
def api_print_estimate():
    """Server-side Decimal pricing estimator (supports N-up, odd/even, lamination, coupons, tax)."""
    pf = _get_app_helpers()
    payload = request.get_json(silent=True) or {}
    total_pages = max(1, int(payload.get("total_pages", 1) or 1))
    page_range = str(payload.get("page_range") or "all").strip()
    parity = str(payload.get("parity") or "all").strip().lower()
    if parity not in ("all", "odd", "even"):
        parity = "all"

    try:
        range_norm, selected_pages = parse_page_range(page_range, total_pages, parity=parity)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    copies = max(1, min(200, int(payload.get("copies", 1) or 1)))
    nup = int(payload.get("nup", 1) or 1)
    color_mode = str(payload.get("color_mode") or "bw").strip().lower()
    sides = str(payload.get("sides") or "single").strip().lower()
    paper_size = str(payload.get("paper_size") or "A4").strip()
    finishing = str(payload.get("finishing") or "none").strip().lower()
    coupon_code = str(payload.get("coupon_code") or "").strip().upper()

    discount_pct = 0.0
    discount_fixed = 0.0
    coupon_applied = ""
    if coupon_code:
        db = pf.get_db()
        c_row = db.execute("SELECT * FROM coupons WHERE code = ? AND active = 1", (coupon_code,)).fetchone()
        if c_row:
            discount_pct = float(c_row["discount_percent"] or 0.0)
            discount_fixed = float(c_row["discount_fixed"] or 0.0)
            coupon_applied = coupon_code

    settings = pf.get_settings()
    cost = calculate_cost(
        selected_pages=selected_pages,
        copies=copies,
        color_mode=color_mode,
        sides=sides,
        paper_size=paper_size,
        finishing=finishing,
        settings=settings,
        nup=nup,
        discount_percent=discount_pct,
        discount_fixed=discount_fixed,
    )
    cost["page_range"] = range_norm
    cost["selected_pages"] = selected_pages
    cost["coupon_code"] = coupon_applied
    return jsonify(cost)


@ext_bp.route("/api/coupons", methods=["GET", "POST"])
def api_coupons():
    from routes.saas_routes import require_panel_access
    err = require_panel_access("coupons")
    if err:
        return err
    pf = _get_app_helpers()
    db = pf.get_db()
    if request.method == "GET":
        rows = db.execute("SELECT * FROM coupons ORDER BY created_at DESC").fetchall()
        return jsonify({
            "coupons": [
                {
                    "code": r["code"],
                    "discount_percent": float(r["discount_percent"]),
                    "discount_fixed": float(r["discount_fixed"]),
                    "active": bool(r["active"]),
                    "usage_count": int(r["usage_count"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        })

    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code") or "").strip().upper()[:32]
    if not code or not code.replace("-", "").replace("_", "").isalnum():
        return jsonify({"error": "Coupon code must be alphanumeric (e.g. STUDENT10)."}), 400
    pct = max(0.0, min(100.0, float(payload.get("discount_percent", 0) or 0)))
    fixed = max(0.0, float(payload.get("discount_fixed", 0) or 0))
    if pct == 0 and fixed == 0:
        return jsonify({"error": "Set either a percentage or fixed discount."}), 400
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO coupons (code, discount_percent, discount_fixed, active, usage_count, created_at)
        VALUES (?, ?, ?, 1, 0, ?)
        ON CONFLICT(code) DO UPDATE SET
            discount_percent = excluded.discount_percent,
            discount_fixed = excluded.discount_fixed,
            active = 1
        """,
        (code, pct, fixed, now),
    )
    db.commit()
    return jsonify({"ok": True, "code": code, "discount_percent": pct, "discount_fixed": fixed}), 201


@ext_bp.route("/api/coupons/<code>", methods=["DELETE"])
def api_coupon_delete(code: str):
    from routes.saas_routes import require_panel_access
    err = require_panel_access("coupons")
    if err:
        return err
    pf = _get_app_helpers()
    db = pf.get_db()
    db.execute("DELETE FROM coupons WHERE code = ?", (code.strip().upper(),))
    db.commit()
    return jsonify({"deleted": code.strip().upper()})


@ext_bp.route("/api/coupons/validate", methods=["POST"])
def api_coupon_validate():
    pf = _get_app_helpers()
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code") or "").strip().upper()
    if not code:
        return jsonify({"valid": False, "error": "Enter a coupon code."}), 400
    db = pf.get_db()
    row = db.execute("SELECT * FROM coupons WHERE code = ? AND active = 1", (code,)).fetchone()
    if row is None:
        return jsonify({"valid": False, "error": "Invalid or expired coupon code."}), 404
    return jsonify({
        "valid": True,
        "code": row["code"],
        "discount_percent": float(row["discount_percent"]),
        "discount_fixed": float(row["discount_fixed"]),
    })


@ext_bp.route("/api/admin/reports")
def api_admin_reports():
    """Business & operational analytics report (supports ?days=7|30|0)."""
    from routes.saas_routes import require_panel_access
    err = require_panel_access("analytics")
    if err:
        return err
    pf = _get_app_helpers()
    db = pf.get_db()
    t_clauses, t_params = pf.tenant_sql_clause()
    t_where = f"WHERE {' AND '.join(t_clauses)}" if t_clauses else ""
    rows = db.execute(f"SELECT * FROM print_jobs {t_where} ORDER BY id DESC", t_params).fetchall()

    total_orders = len(rows)
    non_cancelled = [r for r in rows if r["status"] != "cancelled"]
    total_revenue = round(sum(float(r["estimated_cost"] or 0.0) for r in non_cancelled), 2)
    bw_revenue = round(sum(float(r["estimated_cost"] or 0.0) for r in non_cancelled if r["color_mode"] == "bw"), 2)
    color_revenue = round(sum(float(r["estimated_cost"] or 0.0) for r in non_cancelled if r["color_mode"] == "color"), 2)
    total_pages = sum(int(r["selected_pages"] or 0) * int(r["copies"] or 1) for r in non_cancelled)

    by_status: dict[str, int] = {}
    by_paper: dict[str, int] = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        ps = r["paper_size"] or "A4"
        by_paper[ps] = by_paper.get(ps, 0) + 1

    avg_order = round(total_revenue / len(non_cancelled), 2) if non_cancelled else 0.0
    disk = disk_free_info(config.BASE_DIR)

    return jsonify({
        "total_orders": total_orders,
        "active_orders": sum(1 for r in rows if r["status"] in ("queued", "printing")),
        "completed_orders": sum(1 for r in rows if r["status"] in ("ready", "completed")),
        "cancelled_orders": by_status.get("cancelled", 0),
        "total_revenue": total_revenue,
        "bw_revenue": bw_revenue,
        "color_revenue": color_revenue,
        "total_pages_printed": total_pages,
        "average_order_value": avg_order,
        "by_status": by_status,
        "by_paper_size": by_paper,
        "disk": disk,
    })


@ext_bp.route("/api/admin/reports/export.csv")
def api_admin_reports_csv():
    from routes.saas_routes import require_panel_access
    err = require_panel_access("analytics")
    if err:
        return err
    pf = _get_app_helpers()
    db = pf.get_db()
    t_clauses, t_params = pf.tenant_sql_clause()
    t_where = f"WHERE {' AND '.join(t_clauses)}" if t_clauses else ""
    rows = db.execute(f"SELECT * FROM print_jobs {t_where} ORDER BY id DESC", t_params).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Token", "Customer", "Phone", "Station", "File", "Pages", "Page Range",
        "Copies", "Color", "Sides", "Paper Size", "Orientation", "Finishing",
        "Cost", "Status", "Printer", "Print Method", "Created At",
    ])
    for r in rows:
        writer.writerow([
            r["token"], r["customer_name"], r["customer_phone"], r["station"],
            r["original_filename"], r["selected_pages"], r["page_range"],
            r["copies"], r["color_mode"], r["sides"], r["paper_size"],
            r["orientation"], r["finishing"], f"{float(r['estimated_cost']):.2f}",
            r["status"], r["printed_to"] if "printed_to" in r.keys() else "",
            r["print_method"] if "print_method" in r.keys() else "",
            r["created_at"],
        ])

    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=printflow-report.csv"},
    )


@ext_bp.route("/api/storage/backup", methods=["POST"])
def api_storage_backup():
    from routes.saas_routes import require_panel_access
    err = require_panel_access("history")
    if err:
        return err
    pf = _get_app_helpers()
    res = backup_sqlite_db(pf.DB_PATH, config.BACKUP_DIR, keep_last=14)
    db = pf.get_db()
    pf.log_print_event(db, "SYSTEM", "backup", f"Created DB backup {res['backup_file']} ({res['bytes']} bytes)")
    db.commit()
    return jsonify(res)


@ext_bp.route("/api/storage/backups")
def api_storage_backups_list():
    from routes.saas_routes import require_panel_access
    err = require_panel_access("history")
    if err:
        return err
    pf = _get_app_helpers()
    bdir = config.BACKUP_DIR
    items = []
    if bdir.exists():
        for p in sorted(bdir.glob("printflow_backup_*.db"), key=lambda x: x.stat().st_mtime, reverse=True):
            items.append({
                "filename": p.name,
                "bytes": p.stat().st_size,
                "created_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(),
            })
    return jsonify({"backups": items})


@ext_bp.route("/api/storage/restore", methods=["POST"])
def api_storage_restore():
    from routes.saas_routes import require_panel_access
    err = require_panel_access("history")
    if err:
        return err
    pf = _get_app_helpers()
    payload = request.get_json(silent=True) or {}
    fname = str(payload.get("filename") or "").strip()
    if not fname or "/" in fname or "\\" in fname or not fname.endswith(".db"):
        return jsonify({"error": "Invalid backup filename."}), 400
    src = (config.BACKUP_DIR / fname).resolve()
    if not src.exists() or src.parent != config.BACKUP_DIR.resolve():
        return jsonify({"error": "Backup file not found."}), 404

    # Snapshot current DB before restoring for safety
    backup_sqlite_db(pf.DB_PATH, config.BACKUP_DIR, keep_last=14)
    src_conn = sqlite3.connect(src)
    dst_conn = sqlite3.connect(pf.DB_PATH)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return jsonify({"ok": True, "restored": fname})


@ext_bp.route("/api/queue/emergency-stop", methods=["POST"])
def api_queue_emergency_stop():
    pf = _get_app_helpers()
    if not pf.is_admin_authed():
        return jsonify({"error": "Admin login required."}), 401
    db = pf.get_db()
    for k, v in (("queue_paused", "1"), ("auto_print", "0")):
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v),
        )
    pf.log_print_event(db, "SYSTEM", "paused", "EMERGENCY STOP triggered — auto-print OFF and queue PAUSED")
    db.commit()
    return jsonify({"ok": True, "queue_paused": True, "auto_print": False})


@ext_bp.route("/api/events")
def api_events_sse():
    """Real-time Server-Sent Events (SSE) queue status push."""
    pf = _get_app_helpers()
    db_path = pf.DB_PATH
    once = request.args.get("once") == "1"

    def _snapshot() -> dict[str, Any]:
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='printing' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='ready' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN payment_status='paid' THEN 1 ELSE 0 END),0) FROM print_jobs"
            ).fetchone()
            return {
                "total": row[0],
                "queued": row[1],
                "printing": row[2],
                "ready": row[3],
                "paid": row[4],
            }
        except Exception:
            return {"total": 0, "queued": 0, "printing": 0, "ready": 0, "paid": 0}
        finally:
            conn.close()

    def event_stream():
        snap = _snapshot()
        snap["ts"] = datetime.now(timezone.utc).isoformat()
        yield f"data: {json.dumps(snap)}\n\n"
        if once:
            return
        last_sig = (snap["total"], snap["queued"], snap["printing"], snap["ready"], snap["paid"])
        for _ in range(15):  # ~30s stream, browser EventSource auto-reconnects cleanly
            time.sleep(2.0)
            cur = _snapshot()
            sig = (cur["total"], cur["queued"], cur["printing"], cur["ready"], cur["paid"])
            if sig != last_sig:
                last_sig = sig
                cur["ts"] = datetime.now(timezone.utc).isoformat()
                yield f"data: {json.dumps(cur)}\n\n"

    return Response(stream_with_context(event_stream()), mimetype="text/event-stream")
