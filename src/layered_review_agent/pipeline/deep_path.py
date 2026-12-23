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
from layered_review_agent.llm.client import LlmClient, is_transient_llm_error
from layered_review_agent.pipeline.intent import IntentResult, select_intent_patch
from layered_review_agent.pipeline.jev.client import JevClient
from layered_review_agent.pipeline.jev.judge_filter import filter_items
from layered_review_agent.pipeline.jev.rereview_eval import refine_reconcile
from layered_review_agent.pipeline.jev.state import build_state
from layered_review_agent.pipeline.judge import (
    judge_stance,
    mechanical_from_sources,
    merge_judges,
    normalize_items,
    stance_zh,
)
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.repo_rules import RepoRules
from layered_review_agent.pipeline.rereview import reconcile
from layered_review_agent.pipeline.risk import RiskResult
from layered_review_agent.pipeline.user_blast import (
    build_mechanical_user_blast,
    merge_user_blast,
)
from layered_review_agent.soft_fail import attempt

_LOG = logging.getLogger(__name__)
_PACKET_PATCH_CAP = 80_000

SYSTEM = (
    "You produce a Human Attention Packet for code review. "
    "Reply JSON with keys: critical_path (string array), "
    "critical_path_anchors (array of {text, hunk_id}), "
    "human_must_judge (array of {text, severity} where severity is "
    "suggestion|warning|critical), attention_summary (str), "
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
    "What NOT to Flag in human_must_judge: theoretical risks that need "
    "unlikely preconditions; issues in unchanged code this diff does not "
    "touch; defense-in-depth suggestions when primary defenses look "
    "adequate; style/naming nitpicks; 'consider library X' advice. "
    "Only flag judgments that are exploitable, concretely dangerous, or "
    "need a human product/architecture call. "
    "All human-readable string values (critical_path, human_must_judge "
    "text fields, attention_summary, author_quiz, failure_story) MUST be "
    "written in Simplified Chinese."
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
    previous_judges: list[Any] | None = None,
    jev: JevClient | None = None,
    jev_judge_filter: bool = False,
    jev_rereview: bool = False,
    jev_cfg: Any = None,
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
    if criteria:
        user += (
            "\n\n本卡规格（acceptance_criteria，不是仓规；只核对本卡目标）：\n"
            f"{criteria}"
        )
    if omitted:
        user += "\n\n未放入 Diff 的文件：" + "、".join(omitted) + "。不要写成「变更中不存在」。"
    rules = RepoRules.from_dict(repo_rules)
    block = rules.prompt_block()
    if block:
        user += "\n\n" + block
    prev_norm = normalize_items(previous_judges or [])
    if prev_norm:
        lines = ["上次须人工判断（重审时对照；已修的不要重复抬高严重级）："]
        for j in prev_norm:
            if j.get("resolution") == "likely_fixed":
                continue
            sev = j.get("severity") or "warning"
            lines.append(f"- [{sev}] {j['text']}")
        user += "\n\n" + "\n".join(lines)
    raw, packet_error = attempt(lambda: _complete_packet_json(llm, user))
    if packet_error is not None or raw is None:
        _LOG.warning("attention packet LLM failed: %s", packet_error or "empty packet")
        return fallback_attention_packet(
            diff,
            intent=intent,
            risk=risk,
            mech=mech,
            omitted=omitted,
            gate_warnings=gate_warnings,
            error=str(packet_error or "empty packet"),
            hunks=hunks,
            repo_rules=repo_rules,
            previous_judges=previous_judges,
            acceptance_criteria=criteria,
            jev=jev,
            jev_judge_filter=jev_judge_filter,
            jev_rereview=jev_rereview,
            jev_cfg=jev_cfg,
        )
    gate = _merge_gate(risk)
    mech_blast = build_mechanical_user_blast(diff, risk, mech)
    steps = [str(s) for s in (raw.get("critical_path") or [])]
    judges, jev_meta = _finalize_judges(
        list(raw.get("human_must_judge") or []),
        intent=intent,
        gate_warnings=gate_warnings,
        rules=rules,
        previous_judges=prev_norm,
        diff=diff,
        jev=jev,
        jev_judge_filter=jev_judge_filter,
        jev_rereview=jev_rereview,
        jev_cfg=jev_cfg,
    )
    stance = judge_stance(judges)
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
        "judge_stance": stance,
        "judge_stance_zh": stance_zh(stance),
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
    if risk.jev is not None:
        packet["jev_risk"] = risk.jev
    if jev_meta:
        packet["jev_judge"] = jev_meta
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
    previous_judges: list[Any] | None = None,
    acceptance_criteria: str = "",
    jev: JevClient | None = None,
    jev_judge_filter: bool = False,
    jev_rereview: bool = False,
    jev_cfg: Any = None,
) -> dict[str, Any]:
    """Mechanical packet so L4 can still advance when the LLM call dies."""
    del acceptance_criteria  # reserved for prompt parity; unused in fallback body
    gate = _merge_gate(risk)
    parsed = hunks if hunks is not None else parse_hunks(diff.patch or "")
    mech_blast = build_mechanical_user_blast(diff, risk, mech)
    files = list(diff.files or [])[:8]
    steps = [f"阅读 {path}" for path in files] or ["阅读本次净 diff"]
    anchors = backfill_hunk_ids([{"text": step} for step in steps], parsed)
    rules = RepoRules.from_dict(repo_rules)
    judges, jev_meta = _finalize_judges(
        [],
        intent=intent,
        gate_warnings=gate_warnings,
        rules=rules,
        previous_judges=previous_judges,
        diff=diff,
        jev=jev,
        jev_judge_filter=jev_judge_filter,
        jev_rereview=jev_rereview,
        jev_cfg=jev_cfg,
    )
    stance = judge_stance(judges)
    packet = {
        "intent_alignment": intent.to_dict() if intent else None,
        "risk_tier": risk.tier,
        "risk_reasons": risk.reasons,
        "mech_findings": mech.to_dict(),
        "repo_rules": rules.to_dict(),
        "critical_path": steps,
        "critical_path_anchors": anchors,
        "human_must_judge": judges,
        "judge_stance": stance,
        "judge_stance_zh": stance_zh(stance),
        "attention_summary": "注意力包生成失败，已用机械扫描结果继续。请直接读 diff。",
        "failure_story": "",
        "user_facing_blast": mech_blast.to_dict(),
        "author_quiz": [],
        "merge_gate": gate,
        "merge_gate_zh": MERGE_GATE_ZH.get(gate, gate),
        "omitted_files": list(omitted),
        "llm_error": error[:500],
    }
    if risk.jev is not None:
        packet["jev_risk"] = risk.jev
    if jev_meta:
        packet["jev_judge"] = jev_meta
    return packet


def _complete_packet_json(llm: LlmClient, user: str) -> dict[str, Any]:
    """One extra attempt on timeout / 429, then raise."""
    try:
        return llm.complete_json(SYSTEM, user)
    except Exception as exc:
        if not is_transient_llm_error(exc):
            raise
        _LOG.warning("attention packet LLM transient failure, retrying once: %s", exc)
        return llm.complete_json(SYSTEM, user)


def _finalize_judges(
    llm_items: list[Any],
    *,
    intent: IntentResult | None,
    gate_warnings: list[str] | None,
    rules: RepoRules,
    previous_judges: list[Any] | None,
    diff: DiffSummary | None = None,
    jev: JevClient | None = None,
    jev_judge_filter: bool = False,
    jev_rereview: bool = False,
    jev_cfg: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    mech = mechanical_from_sources(
        intent_gaps=(
            list(intent.gaps) if intent and not intent.aligned else []
        ),
        gate_warnings=list(gate_warnings or []),
        repo_rule_items=rules.judge_items(),
    )
    merged = merge_judges(llm_items, mechanical=mech)
    meta: dict[str, Any] = {}
    state = build_state(diff) if diff is not None else {}
    nit_min = float(getattr(jev_cfg, "nit_noul_min", 0.6) if jev_cfg else 0.6)
    theory_min = float(
        getattr(jev_cfg, "theory_noul_min", 0.6) if jev_cfg else 0.6
    )
    filtered, filter_meta = filter_items(
        merged,
        state,
        jev,
        enabled=jev_judge_filter,
        nit_noul_min=nit_min,
        theory_noul_min=theory_min,
    )
    if filter_meta.get("used") or filter_meta.get("dropped") or filter_meta.get(
        "skip_reason"
    ):
        meta["filter"] = filter_meta
    if previous_judges:
        text_reconciled = reconcile(previous_judges, filtered)
        low = float(
            getattr(jev_cfg, "still_present_low", 0.4) if jev_cfg else 0.4
        )
        high = float(
            getattr(jev_cfg, "still_present_high", 0.6) if jev_cfg else 0.6
        )
        final, rr_meta = refine_reconcile(
            text_reconciled,
            previous_judges,
            state,
            jev,
            enabled=jev_rereview,
            still_present_low=low,
            still_present_high=high,
        )
        if rr_meta.get("used") or rr_meta.get("skip_reason"):
            meta["rereview"] = rr_meta
        return final, meta
    return filtered, meta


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
