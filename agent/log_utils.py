"""Unified logging configuration for MaaSP agent modules."""

from __future__ import annotations

import logging
import sys


def get_logger(component: str) -> logging.Logger:
    """Return a stdout-flushing logger formatted as `[MaaSP.<component> HH:MM:SS] msg`."""
    logger_name = f"MaaSP.{component}"
    logger = logging.getLogger(logger_name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter(
                fmt=f"[{logger_name} %(asctime)s] %(message)s",
                datefmt="%H:%M:%S",
            )
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger
