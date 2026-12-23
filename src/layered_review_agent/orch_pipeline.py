"""L1–L4 pipeline steps and artifact storage for a card.

The Orchestrator owns card lifetime; this module owns one pass through a layer.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.git_source.hunks import hunk_locations
from layered_review_agent.git_source.scope import collect_change_scope
from layered_review_agent.pipeline.change_map import build_change_map
from layered_review_agent.pipeline.code_view import build_code_view
from layered_review_agent.pipeline.contracts import build_contracts
from layered_review_agent.pipeline.deep_path import build_attention_packet
from layered_review_agent.pipeline.gate import run_gate, warning_texts
from layered_review_agent.pipeline.intent import IntentResult, run_intent
from layered_review_agent.pipeline.jev import build_state, refine_risk
from layered_review_agent.pipeline.knowledge import build_author_quiz
from layered_review_agent.pipeline.mech_scan import MechFindings, run_mech_scan
from layered_review_agent.pipeline.path_coverage import attach_path_coverage
from layered_review_agent.pipeline.read_guide import build_read_guide
from layered_review_agent.pipeline.repo_rules import RepoRules, load_repo_rules
from layered_review_agent.pipeline.risk import RiskResult, classify_risk
from layered_review_agent.pipeline.test_gap import build_test_gaps
from layered_review_agent.pipeline.volume_hint import build_volume_hint
from layered_review_agent.state import machine as st


def step_gate(orch, card: dict[str, Any]) -> None:
    diff = orch._load_diff(card)
    result = run_gate(diff, max_loc=orch.config.max_loc)
    orch.repo.add_artifact(card["id"], "diff_summary", {
        **diff.to_stats(),
        "gate": result.to_dict(),
        "patch_preview": (diff.patch or "")[:2000],
        "hunks": hunk_locations(diff.patch or ""),
        "scope": change_scope(orch, card),
    })
    if not result.ok:
        orch.repo.transition(
            card["id"],
            st.BLOCKED,
            message="gate failed",
            block_reason="; ".join(result.reasons),
        )
        return
    orch.repo.transition(card["id"], st.L2_INTENT, message="gate passed")

def step_intent(orch, card: dict[str, Any]) -> None:
    assert orch.llm is not None
    diff = orch._load_diff(card)
    rules = repo_rules(orch, diff)
    intent = run_intent(
        diff,
        orch.llm,
        acceptance_criteria=card.get("acceptance_criteria") or "",
        repo_rules_block=rules.prompt_block(),
    )
    payload = intent.to_dict()
    payload["repo_rules"] = rules.to_dict()
    orch.repo.add_artifact(card["id"], "intent_report", payload)
    # unmet → human_must_judge later; do not Block on LLM alignment alone
    note = "intent ok"
    if not intent.aligned:
        note = "intent gaps deferred to human judge"
    if intent.needs_spec:
        note += " (needs_spec)"
    orch.repo.transition(card["id"], st.L3_RISK, message=note)

def step_risk(orch, card: dict[str, Any]) -> None:
    diff = orch._load_diff(card)
    mech_risk = classify_risk(diff)
    jev_cfg = orch.config.jev
    risk = refine_risk(
        mech_risk,
        build_state(diff),
        orch.jev,
        enabled=bool(jev_cfg.enabled and jev_cfg.risk),
        low_confidence=float(jev_cfg.low_confidence),
    )
    orch.repo.add_artifact(card["id"], "risk_report", risk.to_dict())
    if risk.route == "done":
        # Still attach a minimal packet then Done
        from layered_review_agent.pipeline.judge import (
            judge_stance,
            mechanical_from_sources,
            stance_zh,
        )

        mech = store_mech(orch, card, diff)
        judges = mechanical_from_sources(
            gate_warnings=gate_warning_texts(orch, card)
        )
        stance = judge_stance(judges)
        packet = {
            "intent_alignment": None,
            "risk_tier": risk.tier,
            "risk_reasons": risk.reasons,
            "mech_findings": mech.to_dict(),
            "critical_path": ["R0 自动放行：确认 CI 已通过即可"],
            "human_must_judge": judges,
            "judge_stance": stance,
            "judge_stance_zh": stance_zh(stance),
            "attention_summary": "R0——锁文件 / 格式化 / 生成资源类变更；闸门通过后自动完成。",
            "author_quiz": [],
            "merge_gate": "auto_done",
            "merge_gate_zh": "自动完成",
        }
        if risk.jev is not None:
            packet["jev_risk"] = risk.jev
        packet = attach_path_coverage(packet, diff)
        orch.repo.add_artifact(card["id"], "attention_packet", packet)
        orch.repo.transition(
            card["id"],
            st.DONE,
            message="R0 auto done",
            risk_tier=risk.tier,
        )
        return
    orch.repo.transition(
        card["id"],
        st.L4_REVIEW,
        message=f"risk {risk.tier} -> {risk.route}",
        risk_tier=risk.tier,
    )

def step_l4(orch, card: dict[str, Any]) -> None:
    assert orch.llm is not None
    diff = orch._load_diff(card)
    risk_art = orch.repo.latest_artifact(card["id"], "risk_report")
    intent_art = orch.repo.latest_artifact(card["id"], "intent_report")

    if risk_art:
        rd = risk_art["payload"]
        risk = RiskResult(
            tier=rd.get("tier", card.get("risk_tier") or "R1"),
            reasons=list(rd.get("reasons") or []),
            route=rd.get("route", "skim"),
            jev=rd.get("jev"),
        )
    else:
        risk = classify_risk(diff)

    intent: IntentResult | None = None
    if intent_art:
        p = intent_art["payload"]
        intent = IntentResult(
            aligned=bool(p.get("aligned", True)),
            needs_spec=bool(p.get("needs_spec", False)),
            summary=str(p.get("summary") or ""),
            gaps=list(p.get("gaps") or []),
            alignment_table=list(p.get("alignment_table") or []),
            raw=p,
            omitted_files=list(p.get("omitted_files") or []),
        )

    mech = store_mech(orch, card, diff)
    rules_payload = (orch.repo.latest_artifact(card["id"], "mech_findings") or {}).get(
        "payload", {}
    ).get("repo_rules")
    prev_packet = orch.repo.latest_artifact(card["id"], "attention_packet")
    previous_judges = None
    if prev_packet:
        previous_judges = list(
            (prev_packet.get("payload") or {}).get("human_must_judge") or []
        )
    jev_cfg = orch.config.jev
    packet = build_attention_packet(
        diff,
        orch.llm,
        intent=intent,
        risk=risk,
        mech=mech,
        acceptance_criteria=card.get("acceptance_criteria") or "",
        gate_warnings=gate_warning_texts(orch, card),
        repo_rules=rules_payload,
        previous_judges=previous_judges or None,
        jev=orch.jev,
        jev_judge_filter=bool(jev_cfg.enabled and jev_cfg.judge_filter),
        jev_rereview=bool(jev_cfg.enabled and jev_cfg.rereview),
        jev_cfg=jev_cfg,
    )
    # Union omitted paths for briefing "请人工扫"
    omitted = list(packet.get("omitted_files") or [])
    if intent and intent.omitted_files:
        for f in intent.omitted_files:
            if f not in omitted:
                omitted.append(f)
    packet["omitted_files"] = omitted
    packet = attach_path_coverage(packet, diff)
    orch.repo.add_artifact(card["id"], "attention_packet", packet)
    store_code_view(
        orch,
        card,
        diff,
        risk_tier=risk.tier,
        critical_path=list(packet.get("critical_path") or []),
    )
    quiz = build_author_quiz(packet)
    orch.repo.add_artifact(card["id"], "author_quiz", quiz)

    if risk.route == "deep" or risk.tier in ("R2", "R3"):
        orch.repo.transition(
            card["id"],
            st.WAITING_HUMAN,
            message="await human deep review",
            risk_tier=risk.tier,
        )
    else:
        # R1 skim -> knowledge
        orch.repo.transition(
            card["id"],
            st.L5_KNOWLEDGE,
            message="skim complete -> knowledge",
            risk_tier=risk.tier,
        )

def gate_warning_texts(orch, card: dict[str, Any]) -> list[str]:
    art = orch.repo.latest_artifact(card["id"], "diff_summary")
    gate = ((art or {}).get("payload") or {}).get("gate") or {}
    return warning_texts(list(gate.get("warnings") or []))

def store_code_view(
    orch,
    card: dict[str, Any],
    diff: DiffSummary,
    *,
    risk_tier: str,
    critical_path: list[str],
) -> dict[str, Any]:
    assert orch.llm is not None
    try:
        view = build_code_view(
            diff,
            orch.llm,
            risk_tier=risk_tier,
            critical_path=critical_path,
            enabled=orch.config.code_view,
            render_dir=(
                orch.config.data_dir / "code_views" / card["id"]
                if orch.config.plantuml_render
                else None
            ),
            card_id=card["id"],
        )
        payload = view.to_dict()
    except Exception as exc:  # noqa: BLE001 — never block L4 on diagrams
        payload = {
            "skipped": True,
            "reason": "build_failed",
            "error": str(exc)[:500],
        }
    orch.repo.add_artifact(card["id"], "code_sequence", payload)
    return payload

def store_mech(orch, card: dict[str, Any], diff: DiffSummary) -> MechFindings:
    """Scan + attach locate/guide/contracts/gaps/volume. Failures must not block L4."""
    mech = run_mech_scan(diff)
    payload = mech.to_dict()
    guide = safe_extra(lambda: build_read_guide(diff, mech).to_dict())
    payload["guide"] = guide
    payload["locate"] = safe_extra(
        lambda: build_change_map(
            diff,
            mech,
            entries=guide.get("entries") if isinstance(guide, dict) else None,
        ).to_dict()
    )
    payload["contracts"] = safe_extra(
        lambda: build_contracts(diff).to_dict()
    )
    payload["test_gaps"] = safe_extra(
        lambda: build_test_gaps(diff).to_dict()
    )
    payload["volume"] = safe_extra(
        lambda: build_volume_hint(diff).to_dict()
    )
    payload["repo_rules"] = safe_extra(
        lambda: repo_rules(orch, diff).to_dict()
    )
    payload["scope"] = change_scope(orch, card)
    orch.repo.add_artifact(card["id"], "mech_findings", payload)
    return mech

def change_scope(orch, card: dict[str, Any]) -> dict[str, Any]:
    try:
        return collect_change_scope(
            card["repo_path"],
            mode=card["mode"],
            base_ref=card["base_ref"] if card["mode"] == "branch" else None,
            head_ref=card["head_ref"] if card["mode"] == "branch" else "HEAD",
        ).to_dict()
    except Exception as exc:  # noqa: BLE001 — never block import/run
        return {
            "skipped": True,
            "reason": "scope_failed",
            "error": str(exc)[:200],
        }

def repo_rules(orch, diff: DiffSummary) -> RepoRules:
    try:
        return load_repo_rules(
            diff, extra_paths=orch.config.repo_rule_paths
        )
    except Exception as exc:  # noqa: BLE001
        return RepoRules(
            skipped=True, reason="load_failed", error=str(exc)[:200]
        )

def safe_extra(build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return build()
    except Exception as exc:  # noqa: BLE001
        return {
            "skipped": True,
            "reason": "build_failed",
            "error": str(exc)[:200],
        }

def retry_code_view(orch, card_id: str) -> dict[str, Any]:
    """Rebuild code_sequence only. Does not move the card."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    packet_art = orch.repo.latest_artifact(card_id, "attention_packet")
    if packet_art is None:
        raise ValueError("no attention packet; run the card first")
    packet = packet_art["payload"]
    risk_art = orch.repo.latest_artifact(card_id, "risk_report")
    risk_tier = str(card.get("risk_tier") or "R1")
    if risk_art:
        risk_tier = str(risk_art["payload"].get("tier") or risk_tier)
    diff = orch._load_diff(card)
    payload = store_code_view(
        orch,
        card,
        diff,
        risk_tier=risk_tier,
        critical_path=list(packet.get("critical_path") or []),
    )
    note = "code view retried"
    if payload.get("skipped"):
        note += f" ({payload.get('reason') or 'skipped'})"
    orch.repo.log_event(card_id, "code_view_retry", note)
    return orch.repo.get_card(card_id)  # type: ignore[return-value]
