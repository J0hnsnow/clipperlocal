"""Logging helpers. Logs are written to <workspace>/logs/app.log."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from . import config

_configured = False


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("clipstudio")
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

    file_handler = RotatingFileHandler(
        config.LOGS_DIR / "app.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(logging.INFO)
    root.addHandler(console)

    root.propagate = False
    _configured = True


def get_logger(name: str = "clipstudio") -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
