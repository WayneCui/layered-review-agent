"""L4 deep path: build Human Attention Packet."""

from __future__ import annotations

from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.git_source.hunks import (
    backfill_hunk_ids,
    coerce_hunk_id,
    format_hunks_for_prompt,
    parse_hunks,
)
from layered_review_agent.llm.client import LlmClient
from layered_review_agent.pipeline.intent import IntentResult
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.risk import RiskResult

SYSTEM = (
    "You produce a Human Attention Packet for code review. "
    "Reply JSON with keys: critical_path (string array), "
    "critical_path_anchors (array of {text, hunk_id}), "
    "human_must_judge (string array), attention_summary (str), "
    "author_quiz (string array). "
    "critical_path_anchors is parallel to critical_path (same order). "
    "hunk_id MUST be one of the HUNKS ids (H1, H2, …) when HUNKS is "
    "non-empty. Do not invent hunk ids. "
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
    hunks = parse_hunks(diff.patch or "")
    allowed_hunks = {h.hunk_id for h in hunks}
    user = (
        f"Title: {diff.title}\n"
        f"Risk: {risk.tier} route={risk.route} reasons={risk.reasons}\n"
        f"Intent: {(intent.to_dict() if intent else {})}\n"
        f"Mech findings: {mech.to_dict()}\n"
        f"Files: {diff.files[:40]}\n"
        f"HUNKS (use only these hunk_id values):\n"
        f"{format_hunks_for_prompt(hunks)}\n\n"
        f"Diff excerpt:\n{(diff.patch or '')[:6000]}"
    )
    raw = llm.complete_json(SYSTEM, user)
    gate = _merge_gate(risk)
    steps = [str(s) for s in (raw.get("critical_path") or [])]
    packet = {
        "intent_alignment": intent.to_dict() if intent else None,
        "risk_tier": risk.tier,
        "risk_reasons": risk.reasons,
        "mech_findings": mech.to_dict(),
        "critical_path": steps,
        "critical_path_anchors": backfill_hunk_ids(
            _path_anchors(
                steps, raw.get("critical_path_anchors"), allowed_hunks
            ),
            hunks,
        ),
        "human_must_judge": list(raw.get("human_must_judge") or []),
        "attention_summary": str(raw.get("attention_summary") or ""),
        "author_quiz": list(raw.get("author_quiz") or []),
        "merge_gate": gate,
        "merge_gate_zh": MERGE_GATE_ZH.get(gate, gate),
    }
    return packet


def _path_anchors(
    steps: list[str],
    raw_anchors: Any,
    allowed: set[str],
) -> list[dict[str, Any]]:
    """Zip critical_path text with validated hunk_id. Invalid ids dropped."""
    rows = raw_anchors if isinstance(raw_anchors, list) else []
    out: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        hunk_id = None
        if i < len(rows) and isinstance(rows[i], dict):
            hunk_id = coerce_hunk_id(rows[i].get("hunk_id"), allowed)
        item: dict[str, Any] = {"text": str(step)}
        if hunk_id:
            item["hunk_id"] = hunk_id
        out.append(item)
    return out
