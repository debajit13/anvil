from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from anvil.core import paths

LEVEL_ENV = "ANVIL_LOG_LEVEL"
MAX_BYTES = 2_000_000
BACKUPS = 3
FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(f"anvil.{name}")
    if logger.handlers:
        return logger
    directory = paths.logs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / f"{name}.log", maxBytes=MAX_BYTES,
                                  backupCount=BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter(FORMAT))
    logger.addHandler(handler)
    logger.setLevel(os.environ.get(LEVEL_ENV, "INFO").upper())
    logger.propagate = False
    return logger
