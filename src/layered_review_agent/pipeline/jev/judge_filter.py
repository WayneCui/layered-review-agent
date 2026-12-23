"""Filter LLM judge items: drop nits / unchanged-theory; recalibrate severity."""

from __future__ import annotations

import logging
from typing import Any

from layered_review_agent.pipeline.jev.client import JevClient
from layered_review_agent.pipeline.jev.questions import judge_item_questions
from layered_review_agent.pipeline.judge import normalize_items
from layered_review_agent.soft_fail import attempt

_LOG = logging.getLogger(__name__)

_SEV = ("suggestion", "warning", "critical")


def _score_to_severity(score: float | None) -> str | None:
    if score is None:
        return None
    # levels 0..2 → suggestion/warning/critical
    idx = round(score)
    idx = max(0, min(2, idx))
    return _SEV[idx]


def filter_items(
    items: list[Any],
    state: dict[str, Any],
    client: JevClient | None,
    *,
    enabled: bool = False,
    nit_noul_min: float = 0.6,
    theory_noul_min: float = 0.6,
    severity_confidence_min: float = 0.55,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return (kept items, jev_judge meta). On failure, return items unchanged."""
    normalized = normalize_items(items)
    meta: dict[str, Any] = {"used": False, "dropped": [], "adjusted": []}
    if not enabled or client is None or not normalized:
        meta["skip_reason"] = "jev_skipped" if enabled else "disabled"
        return normalized, meta

    questions: dict[str, Any] = {}
    for item in normalized:
        questions.update(judge_item_questions(item["id"], item["text"]))

    result, jev_error = attempt(lambda: client.evaluate(state, questions))
    if jev_error is not None:
        _LOG.warning("Jev judge filter failed: %s", jev_error)
        meta["skip_reason"] = "jev_failed"
        meta["error"] = str(jev_error)[:300]
        return normalized, meta
    assert result is not None

    meta["used"] = True
    kept: list[dict[str, Any]] = []
    for item in normalized:
        iid = item["id"]
        nit = result.noul(f"nit_{iid}")
        theory = result.noul(f"theory_{iid}")
        if nit is not None and nit >= nit_noul_min:
            meta["dropped"].append({"id": iid, "reason": "nit", "noul": nit})
            continue
        if theory is not None and theory >= theory_noul_min:
            meta["dropped"].append(
                {"id": iid, "reason": "unchanged_theory", "noul": theory}
            )
            continue
        row = dict(item)
        sev_conf = result.confidence(f"sev_{iid}")
        new_sev = _score_to_severity(result.score(f"sev_{iid}"))
        if (
            new_sev
            and sev_conf is not None
            and sev_conf >= severity_confidence_min
            and new_sev != row.get("severity")
        ):
            meta["adjusted"].append(
                {
                    "id": iid,
                    "from": row.get("severity"),
                    "to": new_sev,
                    "confidence": sev_conf,
                }
            )
            row["severity"] = new_sev
        kept.append(row)
    return kept, meta
