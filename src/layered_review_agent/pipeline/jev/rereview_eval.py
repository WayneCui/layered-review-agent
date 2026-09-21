"""Refine text reconcile with Noul still_present checks."""

from __future__ import annotations

import logging
from typing import Any

from layered_review_agent.pipeline.jev.client import JevClient, JevError
from layered_review_agent.pipeline.jev.questions import still_present_question
from layered_review_agent.pipeline.judge import (
    _MAX_JUDGE,
    normalize_items,
    normalize_text,
)

_LOG = logging.getLogger(__name__)


def refine_reconcile(
    text_reconciled: list[dict[str, Any]],
    previous: list[Any] | None,
    state: dict[str, Any],
    client: JevClient | None,
    *,
    enabled: bool = False,
    still_present_low: float = 0.4,
    still_present_high: float = 0.6,
    max_open: int = _MAX_JUDGE,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Adjust likely_fixed / still_open using Noul. Failure → text result only."""
    meta: dict[str, Any] = {"used": False, "rescued": [], "confirmed_fixed": []}
    prev = normalize_items(previous or [])
    if not enabled or client is None or not prev:
        meta["skip_reason"] = "jev_skipped" if enabled else "disabled"
        return text_reconciled, meta

    # Candidates: previous items that text marked likely_fixed, or unmatched prev
    fixed_keys = {
        normalize_text(i["text"])
        for i in text_reconciled
        if i.get("resolution") == "likely_fixed"
    }
    # Also check previous items that disappeared entirely (should be in fixed)
    candidates = [i for i in prev if normalize_text(i["text"]) in fixed_keys]
    if not candidates:
        # Nothing text thinks is gone — still allow rescue of near-misses?
        meta["skip_reason"] = "no_fixed_candidates"
        return text_reconciled, meta

    questions: dict[str, Any] = {}
    for item in candidates:
        questions.update(still_present_question(item["id"], item["text"]))

    try:
        result = client.evaluate(state, questions)
    except JevError as exc:
        _LOG.warning("Jev rereview failed: %s", exc)
        meta["skip_reason"] = "jev_failed"
        meta["error"] = str(exc)[:300]
        return text_reconciled, meta
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("Jev rereview unexpected: %s", exc)
        meta["skip_reason"] = "jev_failed"
        meta["error"] = str(exc)[:300]
        return text_reconciled, meta

    meta["used"] = True
    by_key = {normalize_text(i["text"]): dict(i) for i in text_reconciled}
    open_items = [
        i for i in text_reconciled if i.get("resolution") != "likely_fixed"
    ]
    fixed_items = [
        i for i in text_reconciled if i.get("resolution") == "likely_fixed"
    ]

    rescued: list[dict[str, Any]] = []
    still_fixed: list[dict[str, Any]] = []
    for item in candidates:
        key = normalize_text(item["text"])
        noul = result.noul(f"still_{item['id']}")
        row = by_key.get(key) or dict(item)
        if noul is None:
            still_fixed.append(row)
            continue
        if noul > still_present_high:
            # Rescue: text thought fixed, Jev says still present
            row = dict(row)
            row["resolution"] = "still_open"
            row["severity"] = item.get("severity") or row.get("severity") or "warning"
            row["id"] = item.get("id") or row.get("id")
            rescued.append(row)
            meta["rescued"].append({"id": item["id"], "noul": noul})
        elif noul < still_present_low:
            row = dict(row)
            row["resolution"] = "likely_fixed"
            still_fixed.append(row)
            meta["confirmed_fixed"].append({"id": item["id"], "noul": noul})
        else:
            # Middle band: keep text result
            still_fixed.append(row)

    # Rebuild: open (including rescued) capped, then fixed
    open_by = {normalize_text(i["text"]): i for i in open_items}
    for r in rescued:
        open_by[normalize_text(r["text"])] = r
    # Drop from fixed anything we rescued
    rescued_keys = {normalize_text(r["text"]) for r in rescued}
    fixed_out = [
        i
        for i in still_fixed
        if normalize_text(i["text"]) not in rescued_keys
    ]
    # Prefer confirmed_fixed rows over older fixed_items duplicates
    fixed_by = {normalize_text(i["text"]): i for i in fixed_items}
    for i in fixed_out:
        fixed_by[normalize_text(i["text"])] = i
    for k in rescued_keys:
        fixed_by.pop(k, None)

    open_out = list(open_by.values())[:max_open]
    return open_out + list(fixed_by.values()), meta
