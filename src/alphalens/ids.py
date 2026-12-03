"""Identifiers for runs and snapshots."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime


def new_run_id(prefix: str, now: datetime | None = None) -> str:
    """Return a sortable, collision-resistant ID such as ``ing_20261202T153000_3f9a1c``."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{prefix}_{ts:%Y%m%dT%H%M%S}_{secrets.token_hex(3)}"
