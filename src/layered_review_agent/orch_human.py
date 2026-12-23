"""Human card edits and L5 / block actions.

Does not run L1–L4 except when a spec change reruns intent, or the reviewer
asks to rerun L4.
"""

from __future__ import annotations

import shutil
from typing import Any

from layered_review_agent.orch_pipeline import repo_rules
from layered_review_agent.pipeline.card_stack import stack_brief as build_stack_brief
from layered_review_agent.pipeline.card_stack import validate_link
from layered_review_agent.pipeline.intent import run_intent
from layered_review_agent.pipeline.knowledge import record_decision
from layered_review_agent.pipeline.recitation import organize_recitation
from layered_review_agent.pipeline.release_context import validate_for_knowledge_ok
from layered_review_agent.state import machine as st


def update_spec(orch, card_id: str, acceptance_criteria: str) -> dict[str, Any]:
    """Persist spec. Re-run L2 only when an intent_report already exists.

    Does not move the card between columns.
    """
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    text = (acceptance_criteria or "").strip()
    had_intent = orch.repo.latest_artifact(card_id, "intent_report") is not None
    diff = orch._load_diff(card) if had_intent else None
    card = orch.repo.update_fields(card_id, acceptance_criteria=text)
    orch.repo.log_event(
        card_id,
        "spec_updated",
        "spec updated" if text else "spec cleared",
    )
    if had_intent:
        assert orch.llm is not None
        assert diff is not None
        rules = repo_rules(orch, diff)
        intent = run_intent(
            diff, orch.llm, acceptance_criteria=text,
            repo_rules_block=rules.prompt_block(),
        )
        payload = intent.to_dict()
        payload["repo_rules"] = rules.to_dict()
        orch.repo.add_artifact(card_id, "intent_report", payload)
        note = "intent rerun"
        if intent.needs_spec:
            note += " (needs_spec)"
        if not intent.aligned:
            note += " (misaligned)"
        orch.repo.log_event(card_id, "intent_rerun", note)
    return orch.repo.get_card(card_id)  # type: ignore[return-value]

def update_release_context(
    orch,
    card_id: str,
    *,
    change_motivation: str = "",
    rollback_plan: str = "",
) -> dict[str, Any]:
    """Persist human why/rollback fields. Does not advance status."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    card = orch.repo.update_fields(
        card_id,
        change_motivation=(change_motivation or "").strip(),
        rollback_plan=(rollback_plan or "").strip(),
    )
    orch.repo.log_event(card_id, "release_context_updated", "release context saved")
    return card

def update_depends_on(
    orch, card_id: str, depends_on_card_id: str
) -> dict[str, Any]:
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    parent_id = (depends_on_card_id or "").strip()
    parent = orch.repo.get_card(parent_id) if parent_id else None
    if parent_id and parent is None:
        raise ValueError(f"parent card not found: {parent_id}")
    validate_link(card, parent, repo=orch.repo)
    card = orch.repo.update_fields(card_id, depends_on_card_id=parent_id)
    orch.repo.log_event(
        card_id,
        "depends_on_updated",
        parent_id or "cleared",
    )
    return card

def stack_brief(orch, card_id: str) -> dict[str, Any] | None:
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    return build_stack_brief(card, orch.repo)


def rerun_l4(orch, card_id: str) -> dict[str, Any]:
    """From waiting_human: re-enter L4 with previous judges, pause again."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    if card["status"] != st.WAITING_HUMAN:
        raise ValueError(
            f"rerun_l4 not valid in status {card['status']}"
        )
    orch.repo.transition(
        card_id, st.L4_REVIEW, message="human requested L4 re-review"
    )
    return orch.run_until_pause(card_id)

def advance(orch, card_id: str, action: str, note: str = "") -> dict[str, Any]:
    """Human actions: confirm_intent | finish_review | knowledge_ok | knowledge_fail."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    status = card["status"]

    if action == "confirm_intent":
        if status == st.WAITING_HUMAN:
            # resume to risk if paused for intent — normally intent blocks
            orch.repo.add_artifact(
                card_id,
                "human_decision",
                {"action": action, "note": note},
            )
            return orch.repo.transition(
                card_id, st.L3_RISK, message=note or "human confirmed intent"
            )
        raise ValueError(f"confirm_intent not valid in status {status}")

    if action == "finish_review":
        if status != st.WAITING_HUMAN:
            raise ValueError(f"finish_review not valid in status {status}")
        orch.repo.add_artifact(
            card_id,
            "human_decision",
            {"action": action, "note": note},
        )
        card = orch.repo.transition(
            card_id, st.L5_KNOWLEDGE, message=note or "human finished deep review"
        )
        return card

    if action == "knowledge_ok":
        if status != st.L5_KNOWLEDGE:
            raise ValueError(f"knowledge_ok not valid in status {status}")
        validate_for_knowledge_ok(card)
        decision = record_decision(True, note)
        rec = orch.repo.latest_artifact(card_id, "recitation_notes")
        if rec:
            payload = rec["payload"]
            decision["recitation_summary"] = payload.get("summary") or ""
            decision["recitation_all_covered"] = bool(payload.get("all_covered"))
            if not decision.get("note"):
                decision["note"] = str(payload.get("summary") or "")
        orch.repo.add_artifact(card_id, "human_decision", decision)
        return orch.repo.transition(
            card_id, st.DONE, message=note or "author understanding confirmed"
        )

    if action == "knowledge_fail":
        if status != st.L5_KNOWLEDGE:
            raise ValueError(f"knowledge_fail not valid in status {status}")
        orch.repo.add_artifact(
            card_id, "human_decision", record_decision(False, note)
        )
        return orch.repo.transition(
            card_id,
            st.BLOCKED,
            message=note or "author unclear",
            block_reason=note or "author could not explain the change",
        )

    raise ValueError(f"unknown action: {action}")

def save_recitation(orch, card_id: str, transcript: str) -> dict[str, Any]:
    """Organize IME/speech transcript against L5 quiz. Does not advance status."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    if card["status"] != st.L5_KNOWLEDGE:
        raise ValueError(f"recitation not valid in status {card['status']}")
    assert orch.llm is not None
    quiz = orch.repo.latest_artifact(card_id, "author_quiz")
    questions = list((quiz or {}).get("payload", {}).get("questions") or [])
    if not questions:
        packet = orch.repo.latest_artifact(card_id, "attention_packet")
        questions = list(
            (packet or {}).get("payload", {}).get("author_quiz") or []
        )
    result = organize_recitation(
        orch.llm,
        questions=questions,
        transcript=transcript,
        title=card.get("title") or "",
    )
    if result.error == "empty_transcript":
        raise ValueError("transcript required")
    orch.repo.add_artifact(card_id, "recitation_notes", result.to_dict())
    return result.to_dict()

def delete_card(orch, card_id: str) -> None:
    """Remove a card and its on-disk code views. Missing card is KeyError."""
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    orch.repo.delete_card(card_id)
    view_dir = orch.config.data_dir / "code_views" / card_id
    if view_dir.is_dir():
        shutil.rmtree(view_dir, ignore_errors=True)

def block(orch, card_id: str, reason: str) -> dict[str, Any]:
    card = orch.repo.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    if card["status"] == st.BLOCKED:
        return card
    # From most statuses we can go blocked if transition allows;
    # if not, force via inbox reopen path — use allowed graph.
    from_status = card["status"]
    if not st.can_transition(from_status, st.BLOCKED):
        raise ValueError(f"cannot block from {from_status}")
    orch.repo.add_artifact(
        card_id, "human_decision", {"action": "block", "note": reason}
    )
    return orch.repo.transition(
        card_id, st.BLOCKED, message=reason, block_reason=reason
    )
