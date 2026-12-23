"""Record a failed optional step without stopping the review.

The only place review code may catch a bare Exception and continue.
Callers supply the fallback payload; this module logs the failure.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

_LOG = logging.getLogger(__name__)


def call_or_default[T](
    build: Callable[[], T], fallback: Callable[[BaseException], T]
) -> T:
    """Run ``build``. On any failure, log it and return ``fallback(exc)``."""
    try:
        return build()
    except Exception as exc:  # noqa: BLE001 — designated soft-fail boundary
        _LOG.warning("soft fail: %s", exc)
        return fallback(exc)


def attempt[T](build: Callable[[], T]) -> tuple[T | None, BaseException | None]:
    """Return ``(value, None)`` or ``(None, exc)`` after logging a soft failure."""
    failed: list[BaseException] = []

    def _fail(exc: BaseException) -> None:
        failed.append(exc)

    value = call_or_default(build, _fail)
    if failed:
        return None, failed[0]
    return value, None
