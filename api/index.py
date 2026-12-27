"""Vercel Python serverless WSGI entrypoint for PrintFlow Express."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import app as printflow_app  # noqa: E402
from routes.extended_routes import init_extended_tables  # noqa: E402
from routes.resilience_routes import init_resilience_tables  # noqa: E402
from routes.saas_routes import init_saas_tables  # noqa: E402

# Ensure schema exists on every serverless cold start (safe & idempotent)
printflow_app.init_db()
init_extended_tables(config.DB_PATH)
init_saas_tables(config.DB_PATH)
init_resilience_tables(config.DB_PATH)

app = printflow_app.app
