"""L4 deep path: build Human Attention Packet."""

from __future__ import annotations

from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.llm.client import LlmClient
from layered_review_agent.pipeline.intent import IntentResult
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.risk import RiskResult

SYSTEM = (
    "You produce a Human Attention Packet for code review. "
    "Reply JSON with keys: critical_path (string array), human_must_judge "
    "(string array), attention_summary (str), author_quiz (string array). "
    "Focus on one critical data path and judgments only a human can make. "
    "Do not claim the business logic is correct. "
    "All human-readable string values (critical_path, human_must_judge, "
    "attention_summary, author_quiz) MUST be written in Simplified Chinese."
)


def _merge_gate(risk: RiskResult) -> str:
    if risk.tier in ("R2", "R3"):
        return "needs_human_review"
    if risk.tier == "R1":
        return "skim_then_knowledge"
    return "auto_done"


MERGE_GATE_ZH = {
    "needs_human_review": "需人工精读",
    "skim_then_knowledge": "略读后知识确认",
    "auto_done": "自动完成",
}


def build_attention_packet(
    diff: DiffSummary,
    llm: LlmClient,
    *,
    intent: IntentResult | None,
    risk: RiskResult,
    mech: MechFindings,
) -> dict[str, Any]:
    user = (
        f"Title: {diff.title}\n"
        f"Risk: {risk.tier} route={risk.route} reasons={risk.reasons}\n"
        f"Intent: {(intent.to_dict() if intent else {})}\n"
        f"Mech findings: {mech.to_dict()}\n"
        f"Files: {diff.files[:40]}\n"
        f"Diff excerpt:\n{(diff.patch or '')[:6000]}"
    )
    raw = llm.complete_json(SYSTEM, user)
    gate = _merge_gate(risk)
    packet = {
        "intent_alignment": intent.to_dict() if intent else None,
        "risk_tier": risk.tier,
        "risk_reasons": risk.reasons,
        "mech_findings": mech.to_dict(),
        "critical_path": list(raw.get("critical_path") or []),
        "human_must_judge": list(raw.get("human_must_judge") or []),
        "attention_summary": str(raw.get("attention_summary") or ""),
        "author_quiz": list(raw.get("author_quiz") or []),
        "merge_gate": gate,
        "merge_gate_zh": MERGE_GATE_ZH.get(gate, gate),
    }
    return packet
