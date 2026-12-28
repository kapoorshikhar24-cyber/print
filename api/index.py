"""Vercel Python serverless WSGI entrypoint for PrintFlow Express."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import app as printflow_app  # noqa: E402

# app.py already initializes SQLite/Neon PostgreSQL schema on import.
app = printflow_app.app
