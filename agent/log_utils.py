"""Unified logging and MXU UI focus notice helpers for MaaSP agent modules."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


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


def resolve_backend_log_dir() -> Path:
    """Locate the MXU backend log directory (`debug/` if present, else `log/`)."""
    cwd = Path.cwd()
    if (cwd / "debug").is_dir():
        return cwd / "debug"
    agent_parent = Path(__file__).resolve().parents[1]
    if (agent_parent / "debug").is_dir():
        return agent_parent / "debug"
    if (cwd / "log").is_dir():
        return cwd / "log"
    return cwd / "debug"


def get_backend_file_logger(
    component: str,
    filename: str = "maasp-combat.log",
    *,
    log_dir: Path | None = None,
) -> logging.Logger:
    """Return a file-only rotating logger that never emits to stdout or MXU frontend UI."""
    logger_name = f"MaaSP.Backend.{component}"
    logger = logging.getLogger(logger_name)
    if not logger.handlers:
        target_dir = log_dir if log_dir is not None else resolve_backend_log_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            target_dir / filename,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def emit_ui_notice(context: Any, message: str) -> None:
    """Push a notice string to MXU's bottom-right run log via MaaFramework focus protocol."""
    if context is None or not message:
        return
    try:
        context.run_action(
            "_SP_UI_Notice",
            [0, 0, 0, 0],
            "",
            {
                "_SP_UI_Notice": {
                    "action": "DoNothing",
                    "pre_delay": 0,
                    "post_delay": 0,
                    "focus": {
                        "Node.Action.Starting": message,
                    },
                }
            },
        )
    except Exception:
        pass
