"""Structured logging.

Usage::

    log = get_logger("data_ingestion")
    log.info("ticker ingested", extra={"run_id": run_id, "ticker": "AAPL",
                                        "records_processed": 2520})

In JSON mode every record is one JSON object per line, with any ``extra`` fields
merged in, so logs can be filtered by ``run_id`` or ``ticker``.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys() | {"message", "asctime"}
)
_ROOT_NAME = "alphalens"


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "component": record.name.removeprefix(f"{_ROOT_NAME}."),
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    """Configure the ``alphalens`` logger hierarchy. Safe to call repeatedly."""
    root = logging.getLogger(_ROOT_NAME)
    root.setLevel(level)
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stderr)
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.propagate = False


def get_logger(component: str) -> logging.Logger:
    """Return a logger for a named component, e.g. ``get_logger("backtesting")``."""
    return logging.getLogger(f"{_ROOT_NAME}.{component}")
