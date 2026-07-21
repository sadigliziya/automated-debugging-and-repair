"""Logging helpers for evaluation runs.

Each run gets its own :class:`logging.Logger` that writes timestamped records to
both the console and a per-run ``execution.log`` file, satisfying the "basic
logging and experiment output handling" requirement.
"""

from __future__ import annotations

import logging
import hashlib
from pathlib import Path

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


def build_run_logger(run_id: str, log_file: Path) -> logging.Logger:
    """Create an isolated logger that tees to console and ``log_file``.

    Args:
        run_id: Unique run identifier; used as the logger name so concurrent
            runs do not share handlers.
        log_file: Destination for the ``execution.log`` file.

    Returns:
        A configured :class:`logging.Logger`. Handlers are reset on each call so
        repeated runs never accumulate duplicate output.
    """
    # Nested evaluation runners commonly allocate ``run_001`` independently.
    # Include the resolved artifact path so a per-case logger cannot detach the
    # parent aggregate logger's handlers merely because their short ids match.
    path_id = hashlib.sha256(
        str(log_file.resolve()).encode("utf-8")
    ).hexdigest()[:16]
    logger = logging.getLogger(f"apr_framework.run.{run_id}.{path_id}")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Reset handlers so re-running within one process starts clean.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    return logger


def close_logger(logger: logging.Logger) -> None:
    """Flush and detach all handlers from ``logger``."""
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)
