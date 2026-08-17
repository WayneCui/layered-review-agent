"""Human-filled release context (motivation + rollback), not LLM-generated."""

from __future__ import annotations


def validate_for_knowledge_ok(card: dict) -> None:
    """Raise ValueError when L5 confirm is missing required human context."""
    tier = str(card.get("risk_tier") or "R1")
    motivation = (card.get("change_motivation") or "").strip()
    rollback = (card.get("rollback_plan") or "").strip()
    if tier in ("R2", "R3") and not motivation:
        raise ValueError("R2/R3 须填写变更动机（为什么改、影响范围）")
    if tier in ("R1", "R2", "R3") and not rollback:
        raise ValueError("须填写安全回滚方案后才能确认")
