"""Pipeline orchestrator: advance cards through L1–L5 until a human gate."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.config import AgentConfig
from layered_review_agent.db.repository import CardRepository, new_id
from layered_review_agent.git_source.diff import (
    DiffSummary,
    GitSourceError,
    collect_diff,
    repo_identity,
    resolve_ref,
    suggest_auto_import,
)
from layered_review_agent.git_source.hunks import hunk_locations
from layered_review_agent.git_source.refs import (
    commit_parent,
    list_commits,
    spec_from_commit_message,
)
from layered_review_agent.git_source.scope import collect_change_scope
from layered_review_agent.llm.client import LlmClient, build_llm
from layered_review_agent.orch_human import (
    advance,
    block,
    delete_card,
    rerun_l4,
    save_recitation,
    stack_brief,
    update_depends_on,
    update_release_context,
    update_spec,
)
from layered_review_agent.orch_pipeline import (
    retry_code_view,
    step_gate,
    step_intent,
    step_l4,
    step_risk,
)
from layered_review_agent.pipeline.card_stack import validate_link
from layered_review_agent.pipeline.jev import build_jev
from layered_review_agent.pipeline.jev.client import JevClient
from layered_review_agent.soft_fail import attempt, call_or_default
from layered_review_agent.state import machine as st

_TITLE_MAX = 72


def _normalize_title(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    if len(t) > _TITLE_MAX:
        return t[: _TITLE_MAX - 1] + "…"
    return t


def _card_title(title: str | None, diff: DiffSummary) -> str:
    return _normalize_title(title or "") or diff.title


@dataclass
class AutoImportResult:
    kind: str
    card: dict[str, Any] | None = None


def _same_branch_range(card: dict[str, Any], diff: DiffSummary) -> bool:
    repo = str(diff.repo_path)
    try:
        return resolve_ref(repo, card["base_ref"]) == resolve_ref(
            repo, diff.base_ref
        ) and resolve_ref(repo, card["head_ref"]) == resolve_ref(
            repo, diff.head_ref
        )
    except GitSourceError:
        return (
            card["base_ref"] == diff.base_ref and card["head_ref"] == diff.head_ref
        )


@dataclass
class Orchestrator:
    repo: CardRepository
    config: AgentConfig
    llm: LlmClient | None = None
    jev: JevClient | None = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def __post_init__(self) -> None:
        if self.llm is None:
            self.llm = build_llm(self.config.llm)
        if self.jev is None:
            self.jev = build_jev(self.config.jev)

    def import_card(
        self,
        *,
        repo_path: str,
        mode: str = "branch",
        base_ref: str | None = None,
        head_ref: str = "HEAD",
        acceptance_criteria: str = "",
        title: str | None = None,
        batch_id: str = "",
        depends_on_card_id: str = "",
    ) -> dict[str, Any]:
        parent_id = (depends_on_card_id or "").strip()
        parent = self.repo.get_card(parent_id) if parent_id else None
        if parent_id and parent is None:
            raise ValueError(f"parent card not found: {parent_id}")
        diff = collect_diff(
            repo_path, mode=mode, base_ref=base_ref, head_ref=head_ref
        )
        scope = call_or_default(
            lambda: collect_change_scope(
                repo_path, mode=mode, base_ref=base_ref, head_ref=head_ref
            ).to_dict(),
            lambda exc: {
                "skipped": True,
                "reason": "scope_failed",
                "error": str(exc)[:200],
            },
        )
        with self._lock:
            card = self.repo.create_card(
                repo_path=str(diff.repo_path),
                repo_name=diff.repo_name,
                base_ref=diff.base_ref,
                head_ref=diff.head_ref,
                mode=diff.mode,
                title=_card_title(title, diff),
                acceptance_criteria=acceptance_criteria,
                batch_id=batch_id,
                depends_on_card_id=parent_id,
                loc_stats=diff.to_stats(),
                status=st.INBOX,
            )
            if parent_id:
                validate_link(card, parent, repo=self.repo)
            self.repo.add_artifact(
                card["id"],
                "diff_summary",
                {
                    "files": diff.files,
                    "additions": diff.additions,
                    "deletions": diff.deletions,
                    "effective_loc": diff.effective_loc,
                    "commit_subject": diff.commit_subject,
                    "patch_preview": (diff.patch or "")[:4000],
                    "hunks": hunk_locations(diff.patch or ""),
                    "scope": scope,
                },
            )
        return card

    def auto_import(self, repo_path: str) -> AutoImportResult:
        """Create or reuse a card for the current dirty/branch unit. Does not Run."""
        diff = suggest_auto_import(repo_path)
        if diff is None:
            return AutoImportResult(kind="empty")
        existing = self._find_open_matching(diff)
        if existing is not None:
            return AutoImportResult(kind=f"existing_{diff.mode}", card=existing)
        card = self.import_card(
            repo_path=str(diff.repo_path),
            mode=diff.mode,
            base_ref=diff.base_ref if diff.mode == "branch" else None,
            head_ref=diff.head_ref if diff.mode == "branch" else "HEAD",
        )
        return AutoImportResult(kind=diff.mode, card=card)

    def _find_open_matching(self, diff: DiffSummary) -> dict[str, Any] | None:
        want = repo_identity(diff.repo_path)
        for card in self.repo.list_cards():
            if card["status"] in (st.DONE, st.BLOCKED):
                continue
            if repo_identity(card["repo_path"]) != want:
                continue
            if card["mode"] != diff.mode:
                continue
            if diff.mode == "dirty" or _same_branch_range(card, diff):
                return card
        return None

    def import_batch_after_start(
        self,
        *,
        repo_path: str,
        head_ref: str,
        base_ref: str | None = None,
        start_sha: str | None = None,
        acceptance_criteria: str = "",
        spec_mode: str = "shared",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Create one card per commit in start..head (or base..head), oldest first.

        spec_mode=shared: every card gets acceptance_criteria.
        spec_mode=per_commit: each card gets that commit's full message when
        it has a body; subject-only commits stay without spec.
        """
        mode = (spec_mode or "shared").strip()
        if mode not in ("shared", "per_commit"):
            raise ValueError(f"invalid spec_mode: {spec_mode}")
        range_base = start_sha or base_ref
        commits = list_commits(
            repo_path,
            base_ref=range_base,
            head_ref=head_ref,
            limit=limit,
            reverse=True,
            history_if_same=False,
        )
        if not commits:
            return []
        batch_id = new_id()
        shared = (acceptance_criteria or "").strip()
        cards: list[dict[str, Any]] = []
        prev_id = ""
        for c in commits:
            parent = commit_parent(repo_path, c.sha)
            criteria = (
                spec_from_commit_message(repo_path, c.sha)
                if mode == "per_commit"
                else shared
            )
            card = self.import_card(
                repo_path=repo_path,
                mode="branch",
                base_ref=parent,
                head_ref=c.sha,
                acceptance_criteria=criteria,
                title=c.subject,
                batch_id=batch_id,
                depends_on_card_id=prev_id,
            )
            cards.append(card)
            prev_id = card["id"]
        return cards

    def run_batch(
        self,
        card_ids: list[str],
        *,
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        workers = max(1, concurrency or self.config.run_concurrency)
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        def _one(cid: str) -> dict[str, Any]:
            return self.run_until_pause(cid)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_one, cid): cid for cid in card_ids}
            for fut in as_completed(futs):
                cid = futs[fut]
                card, run_error = attempt(fut.result)
                if run_error is not None:
                    errors.append({"card_id": cid, "error": str(run_error)})
                else:
                    assert card is not None
                    results.append(card)
        return {"cards": results, "errors": errors}

    def get_diff(self, card_id: str) -> dict[str, Any]:
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        diff = self._load_diff(card)
        return {
            "stats": diff.to_stats(),
            "patch": diff.patch or "",
            "truncated": False,
            "hunks": hunk_locations(diff.patch or ""),
        }

    def _load_diff(self, card: dict[str, Any]) -> DiffSummary:
        return collect_diff(
            card["repo_path"],
            mode=card["mode"],
            base_ref=card["base_ref"] if card["mode"] == "branch" else None,
            head_ref=card["head_ref"] if card["mode"] == "branch" else "HEAD",
        )

    def update_title(self, card_id: str, title: str) -> dict[str, Any]:
        """Rename the card. Empty title restores the mechanical default.

        Does not move the card or re-run layers.
        """
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        text = _normalize_title(title)
        if not text:
            diff = self._load_diff(card)
            text = _card_title(None, diff)
        if text == (card.get("title") or ""):
            return card
        card = self.repo.update_fields(card_id, title=text)
        self.repo.log_event(card_id, "title_update", text)
        return card

    def update_spec(self, card_id: str, acceptance_criteria: str) -> dict[str, Any]:
        return update_spec(self, card_id, acceptance_criteria)

    def update_release_context(
        self,
        card_id: str,
        *,
        change_motivation: str = "",
        rollback_plan: str = "",
    ) -> dict[str, Any]:
        return update_release_context(
            self,
            card_id,
            change_motivation=change_motivation,
            rollback_plan=rollback_plan,
        )

    def update_depends_on(
        self, card_id: str, depends_on_card_id: str
    ) -> dict[str, Any]:
        return update_depends_on(self, card_id, depends_on_card_id)

    def stack_brief(self, card_id: str) -> dict[str, Any] | None:
        return stack_brief(self, card_id)

    def run_until_pause(self, card_id: str) -> dict[str, Any]:
        """Auto-advance until Waiting Human / L5 / Done / Blocked / needs advance."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)

        # Move inbox / blocked -> l1 when run is requested
        if card["status"] == st.INBOX:
            card = self.repo.transition(card_id, st.L1_GATE, message="start gate")
        elif card["status"] == st.BLOCKED:
            card = self.repo.transition(card_id, st.L1_GATE, message="reopen gate")

        safety = 0
        while safety < 12:
            safety += 1
            card = self.repo.get_card(card_id)
            if card is None:
                raise KeyError(card_id)
            status = card["status"]
            if status in (st.DONE, st.BLOCKED, st.WAITING_HUMAN, st.L5_KNOWLEDGE):
                break
            if status == st.L1_GATE:
                step_gate(self, card)
            elif status == st.L2_INTENT:
                step_intent(self, card)
            elif status == st.L3_RISK:
                step_risk(self, card)
            elif status == st.L4_REVIEW:
                step_l4(self, card)
            else:
                break
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        return card

    def retry_code_view(self, card_id: str) -> dict[str, Any]:
        return retry_code_view(self, card_id)

    def rerun_l4(self, card_id: str) -> dict[str, Any]:
        return rerun_l4(self, card_id)

    def advance(self, card_id: str, action: str, note: str = "") -> dict[str, Any]:
        return advance(self, card_id, action, note)

    def save_recitation(self, card_id: str, transcript: str) -> dict[str, Any]:
        return save_recitation(self, card_id, transcript)

    def delete_card(self, card_id: str) -> None:
        delete_card(self, card_id)

    def block(self, card_id: str, reason: str) -> dict[str, Any]:
        return block(self, card_id, reason)
