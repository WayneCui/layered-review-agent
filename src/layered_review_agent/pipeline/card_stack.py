"""Explicit card dependency stack (single parent, chain DAG)."""

from __future__ import annotations

from typing import Any, Protocol

from layered_review_agent.state.machine import COLUMN_LABELS


class CardRepo(Protocol):
    def get_card(self, card_id: str) -> dict[str, Any] | None: ...
    def latest_artifact(self, card_id: str, kind: str) -> dict[str, Any] | None: ...


class StackError(ValueError):
    """Invalid parent link (self, cross-repo, cycle, missing)."""


def validate_link(
    child: dict[str, Any],
    parent: dict[str, Any] | None,
    *,
    repo: CardRepo,
) -> None:
    """Raise StackError when parent cannot be linked to child."""
    parent_id = str((parent or {}).get("id") or "").strip()
    if not parent_id:
        return
    child_id = str(child.get("id") or "").strip()
    if child_id and parent_id == child_id:
        raise StackError("card cannot depend on itself")
    if parent is None:
        raise StackError(f"parent card not found: {parent_id}")
    if str(child.get("repo_path") or "") != str(parent.get("repo_path") or ""):
        raise StackError("parent must be in the same repo")
    if _would_cycle(child_id, parent_id, repo):
        raise StackError("dependency would create a cycle")


def _would_cycle(child_id: str, parent_id: str, repo: CardRepo) -> bool:
    if not child_id:
        return False
    seen: set[str] = set()
    cur = parent_id
    while cur:
        if cur == child_id:
            return True
        if cur in seen:
            return False
        seen.add(cur)
        row = repo.get_card(cur)
        if row is None:
            return False
        cur = str(row.get("depends_on_card_id") or "").strip()
    return False


def stack_brief(card: dict[str, Any], repo: CardRepo) -> dict[str, Any] | None:
    """Parent summary for briefing; None when stack bottom."""
    parent_id = str(card.get("depends_on_card_id") or "").strip()
    if not parent_id:
        return None
    parent = repo.get_card(parent_id)
    if parent is None:
        return {
            "parent_id": parent_id,
            "missing": True,
            "note": "父卡已删除或不可用",
        }
    status = str(parent.get("status") or "")
    intent = (repo.latest_artifact(parent_id, "intent_report") or {}).get(
        "payload", {}
    )
    packet = (repo.latest_artifact(parent_id, "attention_packet") or {}).get(
        "payload", {}
    )
    proposition = str(
        intent.get("summary")
        or packet.get("attention_summary")
        or parent.get("acceptance_criteria")
        or ""
    ).strip()
    blast = packet.get("user_facing_blast") or {}
    blast_summary = str(blast.get("summary") or "").strip()
    waiting = status == "waiting_human"
    return {
        "parent_id": parent_id,
        "parent_title": parent.get("title") or parent_id,
        "parent_status": status,
        "parent_status_zh": COLUMN_LABELS.get(status, status),
        "proposition": proposition[:500],
        "user_blast_summary": blast_summary[:300],
        "waiting_human": waiting,
        "note": (
            "下层仍在待人工：本卡流水线已跑完，精读前请确认下层命题已被本卡当作成立。"
            if waiting
            else ""
        ),
    }


def clear_parent_refs(repo: CardRepo, deleted_id: str) -> None:
    """Clear depends_on pointing at deleted card. Caller commits."""
    if not hasattr(repo, "clear_depends_on"):
        return
    repo.clear_depends_on(deleted_id)  # type: ignore[attr-defined]
