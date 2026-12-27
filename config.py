"""Central configuration for PrintFlow Express."""
from __future__ import annotations

import logging
import os
import secrets
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

UPLOAD_DIR = Path(os.environ.get("PRINTFLOW_UPLOAD_DIR", BASE_DIR / "uploads"))
PRINTED_DIR = Path(os.environ.get("PRINTFLOW_PRINTED_DIR", BASE_DIR / "printed_output"))
TEMP_DIR = Path(os.environ.get("PRINTFLOW_TEMP_DIR", BASE_DIR / "temp"))
LOG_DIR = Path(os.environ.get("PRINTFLOW_LOG_DIR", BASE_DIR / "logs"))
BACKUP_DIR = Path(os.environ.get("PRINTFLOW_BACKUP_DIR", BASE_DIR / "backups"))
DB_PATH = Path(os.environ.get("PRINTFLOW_DB_PATH", BASE_DIR / "printflow.db"))

for _folder in (UPLOAD_DIR, PRINTED_DIR, TEMP_DIR, LOG_DIR, BACKUP_DIR):
    _folder.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("PRINTFLOW_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5000"))
DEBUG = os.environ.get("PRINTFLOW_DEBUG", "1").lower() in ("1", "true", "yes")
SECRET_KEY = os.environ.get("PRINTFLOW_SECRET", "") or secrets.token_hex(32)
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
