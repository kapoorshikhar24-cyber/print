"""Central configuration for PrintFlow Express."""
from __future__ import annotations

import logging
import os
import secrets
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

# Vercel serverless filesystem (/var/task) is read-only; only /tmp is writable.
DATA_DIR = Path(os.environ.get("PRINTFLOW_DATA_DIR", "/tmp/printflow_data" if IS_VERCEL else BASE_DIR))

UPLOAD_DIR = Path(os.environ.get("PRINTFLOW_UPLOAD_DIR", DATA_DIR / "uploads"))
PRINTED_DIR = Path(os.environ.get("PRINTFLOW_PRINTED_DIR", DATA_DIR / "printed_output"))
TEMP_DIR = Path(os.environ.get("PRINTFLOW_TEMP_DIR", DATA_DIR / "temp"))
LOG_DIR = Path(os.environ.get("PRINTFLOW_LOG_DIR", DATA_DIR / "logs"))
BACKUP_DIR = Path(os.environ.get("PRINTFLOW_BACKUP_DIR", DATA_DIR / "backups"))
DB_PATH = Path(os.environ.get("PRINTFLOW_DB_PATH", DATA_DIR / "printflow.db"))

for _folder in (DATA_DIR, UPLOAD_DIR, PRINTED_DIR, TEMP_DIR, LOG_DIR, BACKUP_DIR):
    try:
        _folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

HOST = os.environ.get("PRINTFLOW_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5000"))
DEBUG = os.environ.get("PRINTFLOW_DEBUG", "1").lower() in ("1", "true", "yes")
def _resolve_secret_key() -> str:
    env_key = os.environ.get("PRINTFLOW_SECRET", "").strip() or os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    # On Vercel, every serverless instance has an isolated /tmp filesystem.
    # Derive a consistent key across instances from stable Vercel project env vars
    # so logins don't immediately return "Login required." when hitting a second instance.
    # (Always set PRINTFLOW_SECRET in Vercel Project Settings for production security.)
    if IS_VERCEL:
        import hashlib
        seed = (
            os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
            or os.environ.get("VERCEL_PROJECT_ID")
            or os.environ.get("VERCEL_URL")
            or "printflow-vercel-default-seed"
        )
        return hashlib.sha256(f"printflow-session::{seed}".encode("utf-8")).hexdigest()
    # Persist a local secret file so desktop restarts don't log out admins.
    secret_file = DATA_DIR / ".secret_key"
    try:
        if secret_file.is_file():
            existing = secret_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        generated = secrets.token_hex(32)
        secret_file.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return secrets.token_hex(32)


SECRET_KEY = _resolve_secret_key()
SHOP_TIMEZONE = os.environ.get("PRINTFLOW_TIMEZONE", "Asia/Kolkata")
MAX_CONTENT_LENGTH_MB = int(os.environ.get("PRINTFLOW_MAX_UPLOAD_MB", "50"))
MAX_CONTENT_LENGTH = MAX_CONTENT_LENGTH_MB * 1024 * 1024


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("printflow")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] [printflow] %(levelname)s: %(message)s", "%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)

    try:
        file_handler = RotatingFileHandler(
            LOG_DIR / "printflow.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError:
        pass

    return logger
