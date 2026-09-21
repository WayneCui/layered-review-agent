"""Refine mechanical RiskResult with Jev Choice/Noul answers."""

from __future__ import annotations

import logging
from typing import Any

from layered_review_agent.pipeline.jev.client import JevClient, JevError
from layered_review_agent.pipeline.jev.questions import RISK_QUESTIONS
from layered_review_agent.pipeline.risk import RiskResult

_LOG = logging.getLogger(__name__)

_TIER_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}
_TIERS = ("R0", "R1", "R2", "R3")


def _route_for(tier: str) -> str:
    if tier == "R0":
        return "done"
    if tier == "R1":
        return "skim"
    return "deep"


def _max_tier(a: str, b: str) -> str:
    ia = _TIER_ORDER.get(a, 1)
    ib = _TIER_ORDER.get(b, 1)
    return a if ia >= ib else b


def _mech_r3_path(mech: RiskResult) -> bool:
    return any(str(r).startswith("r3_path:") for r in (mech.reasons or []))


def merge_risk(
    mech: RiskResult,
    *,
    jev_tier: str | None,
    confidence: float | None,
    low_confidence: float = 0.5,
    answers: dict[str, Any] | None = None,
    used: bool = False,
    skip_reason: str = "",
    error: str = "",
) -> RiskResult:
    """Apply synthesis invariants. Pure; no network."""
    reasons = list(mech.reasons or [])
    jev_block: dict[str, Any] = {
        "used": used,
        "answers": answers or {},
        "confidence": confidence,
        "jev_tier": jev_tier,
    }
    if skip_reason:
        jev_block["skip_reason"] = skip_reason
        reasons.append(skip_reason)
    if error:
        jev_block["error"] = error[:300]
        reasons.append("jev_failed")

    if not used or not jev_tier or jev_tier not in _TIERS:
        return RiskResult(
            tier=mech.tier,
            reasons=reasons,
            route=_route_for(mech.tier),
            jev=jev_block,
        )

    final = _max_tier(mech.tier, jev_tier)
    if _mech_r3_path(mech):
        final = _max_tier(final, "R3")
    # Low-confidence R0 from Jev must not auto-done
    if jev_tier == "R0" and (confidence is None or confidence < low_confidence):
        final = _max_tier(final, "R1")
        reasons.append("jev_r0_low_confidence")
    if jev_tier != mech.tier:
        reasons.append(f"jev_tier:{jev_tier}")
    conf = confidence
    if conf is not None:
        jev_block["confidence"] = conf
    return RiskResult(
        tier=final,
        reasons=reasons,
        route=_route_for(final),
        jev=jev_block,
    )


def refine_risk(
    mech: RiskResult,
    state: dict[str, Any],
    client: JevClient | None,
    *,
    enabled: bool = False,
    low_confidence: float = 0.5,
) -> RiskResult:
    """Call Jev for risk questions and merge. Never raises to orchestrator."""
    if not enabled or client is None:
        return merge_risk(
            mech, jev_tier=None, confidence=None, used=False, skip_reason="jev_skipped"
        )
    try:
        result = client.evaluate(state, RISK_QUESTIONS)
    except JevError as exc:
        _LOG.warning("Jev risk eval failed: %s", exc)
        return merge_risk(
            mech,
            jev_tier=None,
            confidence=None,
            used=False,
            skip_reason="jev_failed",
            error=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 — never block L3
        _LOG.warning("Jev risk eval unexpected: %s", exc)
        return merge_risk(
            mech,
            jev_tier=None,
            confidence=None,
            used=False,
            skip_reason="jev_failed",
            error=str(exc),
        )

    raw_tier = result.choice("tier")
    jev_tier = raw_tier if raw_tier in _TIERS else None
    conf = result.confidence("tier")
    # Soft signals: auth / user-facing bump floor toward R2/R3 when strong
    touches_auth = result.noul("touches_auth")
    answers = {
        "tier": result.answers.get("tier"),
        "touches_auth": result.answers.get("touches_auth"),
        "user_facing": result.answers.get("user_facing"),
        "format_only": result.answers.get("format_only"),
    }
    merged = merge_risk(
        mech,
        jev_tier=jev_tier,
        confidence=conf,
        low_confidence=low_confidence,
        answers=answers,
        used=True,
    )
    if touches_auth is not None and touches_auth >= 0.7 and merged.tier != "R3":
        # Do not override mech R3 floor; raise toward R3 when Jev sees auth
        bumped = _max_tier(merged.tier, "R3" if touches_auth >= 0.85 else "R2")
        if bumped != merged.tier:
            reasons = list(merged.reasons) + [f"jev_touches_auth:{touches_auth:.2f}"]
            return RiskResult(
                tier=bumped,
                reasons=reasons,
                route=_route_for(bumped),
                jev=merged.jev,
            )
    return merged
