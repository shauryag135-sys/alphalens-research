"""Retries with exponential backoff."""

from __future__ import annotations

import time
from collections.abc import Callable

from alphalens.logging_utils import get_logger

log = get_logger("retry")


def call_with_retries[T](
    fn: Callable[[], T],
    *,
    retry_on: tuple[type[BaseException], ...],
    max_retries: int,
    backoff_initial: float,
    backoff_multiplier: float,
    sleep: Callable[[float], None] = time.sleep,
    context: dict | None = None,
) -> T:
    """Call ``fn``; on an exception in ``retry_on``, retry up to ``max_retries`` times.

    Waits ``backoff_initial * backoff_multiplier**k`` seconds before retry ``k``. Other
    exceptions propagate immediately. After the final attempt the last error is raised.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except retry_on as exc:
            if attempt >= max_retries:
                raise
            delay = backoff_initial * backoff_multiplier**attempt
            attempt += 1
            log.warning(
                "retrying after error",
                extra={
                    **(context or {}),
                    "attempt": attempt,
                    "max_retries": max_retries,
                    "delay_seconds": delay,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
            sleep(delay)
