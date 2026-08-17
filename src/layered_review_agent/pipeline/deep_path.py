"""L4 deep path: build Human Attention Packet."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.git_source.hunks import (
    backfill_hunk_ids,
    coerce_hunk_id,
    format_hunks_for_prompt,
    parse_hunks,
)
from layered_review_agent.llm.client import LlmClient
from layered_review_agent.pipeline.intent import IntentResult, select_intent_patch
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.repo_rules import RepoRules
from layered_review_agent.pipeline.risk import RiskResult
from layered_review_agent.pipeline.user_blast import (
    build_mechanical_user_blast,
    merge_user_blast,
)

_LOG = logging.getLogger(__name__)
_PACKET_PATCH_CAP = 80_000

SYSTEM = (
    "You produce a Human Attention Packet for code review. "
    "Reply JSON with keys: critical_path (string array), "
    "critical_path_anchors (array of {text, hunk_id}), "
    "human_must_judge (string array), attention_summary (str), "
    "author_quiz (string array), failure_story (str), "
    "user_facing_blast (object with summary str, change_class one of "
    "behavior|performance|presentation|internal, confidence "
    "low|medium|high, surfaces array of {name, severity, reason}). "
    "user_facing_blast answers: if this change is wrong, which "
    "user-facing capabilities break? Not a line-by-line code review. "
    "critical_path_anchors is parallel to critical_path (same order). "
    "hunk_id MUST be one of the HUNKS ids (H1, H2, …) when HUNKS is "
    "non-empty. Do not invent hunk ids. "
    "failure_story is ONE Simplified Chinese sentence: if this change is "
    "wrong, how it blows up in production. It MUST name a file from Files "
    "or a hunk_id from HUNKS. Omit (empty string) if you cannot. "
    "Focus on one critical data path and judgments only a human can make. "
    "Do not claim the business logic is correct. "
    "All human-readable string values (critical_path, human_must_judge, "
    "attention_summary, author_quiz, failure_story) MUST be written in "
    "Simplified Chinese."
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
    acceptance_criteria: str = "",
    gate_warnings: list[str] | None = None,
    repo_rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hunks = parse_hunks(diff.patch or "")
    allowed_hunks = {h.hunk_id for h in hunks}
    criteria = (acceptance_criteria or "").strip()
    if intent and (intent.raw or {}).get("criteria_used"):
        criteria = str(intent.raw.get("criteria_used") or criteria)
    patch_text, omitted = select_intent_patch(
        diff.patch or "", criteria, cap=_PACKET_PATCH_CAP
    )
    label = "完整 Diff" if not omitted else "Diff（过长，已按规格点名文件优先截断）"
    user = (
        f"Title: {diff.title}\n"
        f"Risk: {risk.tier} route={risk.route} reasons={risk.reasons}\n"
        f"Intent: {(intent.to_dict() if intent else {})}\n"
        f"Mech findings: {mech.to_dict()}\n"
        f"Files: {diff.files[:40]}\n"
        f"HUNKS (use only these hunk_id values):\n"
        f"{format_hunks_for_prompt(hunks)}\n\n"
        f"{label}:\n{patch_text}"
    )
    if omitted:
        user += "\n\n未放入 Diff 的文件：" + "、".join(omitted) + "。不要写成「变更中不存在」。"
    rules = RepoRules.from_dict(repo_rules)
    block = rules.prompt_block()
    if block:
        user += "\n\n" + block
    try:
        raw = llm.complete_json(SYSTEM, user)
    except Exception as exc:  # noqa: BLE001 — packet LLM must not stick the card in L4
        _LOG.warning("attention packet LLM failed: %s", exc)
        return fallback_attention_packet(
            diff,
            intent=intent,
            risk=risk,
            mech=mech,
            omitted=omitted,
            gate_warnings=gate_warnings,
            error=str(exc),
            hunks=hunks,
            repo_rules=repo_rules,
        )
    gate = _merge_gate(risk)
    mech_blast = build_mechanical_user_blast(diff, risk, mech)
    steps = [str(s) for s in (raw.get("critical_path") or [])]
    judges = _merge_judges(
        list(raw.get("human_must_judge") or []),
        (list(intent.gaps) if intent and not intent.aligned else [])
        + list(gate_warnings or [])
        + rules.judge_items(),
    )
    packet = {
        "intent_alignment": intent.to_dict() if intent else None,
        "risk_tier": risk.tier,
        "risk_reasons": risk.reasons,
        "mech_findings": mech.to_dict(),
        "repo_rules": rules.to_dict(),
        "critical_path": steps,
        "critical_path_anchors": backfill_hunk_ids(
            _path_anchors(
                steps, raw.get("critical_path_anchors"), allowed_hunks
            ),
            hunks,
        ),
        "human_must_judge": judges,
        "attention_summary": str(raw.get("attention_summary") or ""),
        "failure_story": sanitize_failure_story(
            raw.get("failure_story"), diff, hunks
        ),
        "user_facing_blast": merge_user_blast(
            raw.get("user_facing_blast"), mech_blast
        ),
        "author_quiz": list(raw.get("author_quiz") or []),
        "merge_gate": gate,
        "merge_gate_zh": MERGE_GATE_ZH.get(gate, gate),
        "omitted_files": list(omitted),
    }
    return packet


def fallback_attention_packet(
    diff: DiffSummary,
    *,
    intent: IntentResult | None,
    risk: RiskResult,
    mech: MechFindings,
    omitted: list[str],
    gate_warnings: list[str] | None,
    error: str,
    hunks: list[Any] | None = None,
    repo_rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Mechanical packet so L4 can still advance when the LLM call dies."""
    gate = _merge_gate(risk)
    parsed = hunks if hunks is not None else parse_hunks(diff.patch or "")
    mech_blast = build_mechanical_user_blast(diff, risk, mech)
    files = list(diff.files or [])[:8]
    steps = [f"阅读 {path}" for path in files] or ["阅读本次净 diff"]
    anchors = backfill_hunk_ids([{"text": step} for step in steps], parsed)
    rules = RepoRules.from_dict(repo_rules)
    judges = _merge_judges(
        ["注意力包 LLM 失败，请按读序直接精读 diff。"],
        (list(intent.gaps) if intent and not intent.aligned else [])
        + list(gate_warnings or [])
        + rules.judge_items(),
    )
    return {
        "intent_alignment": intent.to_dict() if intent else None,
        "risk_tier": risk.tier,
        "risk_reasons": risk.reasons,
        "mech_findings": mech.to_dict(),
        "repo_rules": rules.to_dict(),
        "critical_path": steps,
        "critical_path_anchors": anchors,
        "human_must_judge": judges,
        "attention_summary": "注意力包生成失败，已用机械扫描结果继续。请直接读 diff。",
        "failure_story": "",
        "user_facing_blast": mech_blast.to_dict(),
        "author_quiz": [],
        "merge_gate": gate,
        "merge_gate_zh": MERGE_GATE_ZH.get(gate, gate),
        "omitted_files": list(omitted),
        "llm_error": error[:500],
    }


_MAX_JUDGE = 5


def _merge_judges(llm_items: list[Any], intent_gaps: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in list(intent_gaps) + list(llm_items):
        s = str(raw or "").strip()
        if not s or s in seen:
            continue
        # Skip mechanical truncation notes from becoming the only judge items
        if s.startswith("patch 过长已截断"):
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= _MAX_JUDGE:
            break
    return out


def sanitize_failure_story(
    raw: Any,
    diff: DiffSummary,
    hunks: list[Any],
) -> str:
    """Keep a one-line story only if it names a diff file, stem, hunk, or symbol."""
    story = " ".join(str(raw or "").split())[:200]
    if not story:
        return ""
    blob = story.lower()
    for h in hunks:
        hid = str(getattr(h, "hunk_id", "") or "").lower()
        if hid and hid in blob:
            return story
    for path in diff.files or []:
        name = Path(path).name.lower()
        stem = Path(path).stem.lower()
        if path.lower() in blob or name in blob:
            return story
        if stem and len(stem) >= 3 and stem in blob:
            return story
    for sym in extract_added_symbols(diff.patch or ""):
        if len(sym) >= 4 and sym.lower() in blob:
            return story
    return ""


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
