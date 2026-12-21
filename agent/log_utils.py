"""Unified logging and MXU UI focus notice helpers for MaaSP agent modules."""

from __future__ import annotations

import logging
import sys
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
