"""Reconcile previous L4 judge items with a fresh packet (incremental re-review)."""

from __future__ import annotations

from typing import Any

from layered_review_agent.pipeline.judge import (
    _MAX_JUDGE,
    normalize_items,
    normalize_text,
)


def reconcile(
    previous: list[Any] | None,
    current: list[Any] | None,
    *,
    max_open: int = _MAX_JUDGE,
) -> list[dict[str, Any]]:
    """Match by normalized text.

    - still in both → still_open (keep current severity/source)
    - only previous → likely_fixed
    - only current → new
    Open slots (still_open + new) capped at max_open; likely_fixed appended after.
    """
    prev = normalize_items(previous or [])
    curr = normalize_items(current or [])
    prev_by = {normalize_text(i["text"]): i for i in prev}
    curr_by = {normalize_text(i["text"]): i for i in curr}

    open_out: list[dict[str, Any]] = []
    fixed_out: list[dict[str, Any]] = []

    for key, item in curr_by.items():
        row = dict(item)
        if key in prev_by:
            row["resolution"] = "still_open"
            # keep previous id for checklist stability when text matches
            row["id"] = prev_by[key].get("id") or row["id"]
        else:
            row["resolution"] = "new"
        open_out.append(row)

    for key, item in prev_by.items():
        if key in curr_by:
            continue
        row = dict(item)
        row["resolution"] = "likely_fixed"
        fixed_out.append(row)

    return open_out[:max_open] + fixed_out
