"""Pipeline orchestrator: advance cards through L1–L5 until a human gate."""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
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
from layered_review_agent.git_source.scope import collect_change_scope
from layered_review_agent.git_source.hunks import hunk_locations
from layered_review_agent.git_source.refs import (
    commit_parent,
    list_commits,
    spec_from_commit_message,
)
from layered_review_agent.llm.client import LlmClient, build_llm
from layered_review_agent.pipeline.deep_path import build_attention_packet
from layered_review_agent.pipeline.gate import run_gate, warning_texts
from layered_review_agent.pipeline.intent import IntentResult, run_intent
from layered_review_agent.pipeline.jev import build_jev, build_state, refine_risk
from layered_review_agent.pipeline.jev.client import JevClient
from layered_review_agent.pipeline.knowledge import build_author_quiz, record_decision
from layered_review_agent.pipeline.change_map import build_change_map
from layered_review_agent.pipeline.contracts import build_contracts
from layered_review_agent.pipeline.mech_scan import MechFindings, run_mech_scan
from layered_review_agent.pipeline.read_guide import build_read_guide
from layered_review_agent.pipeline.test_gap import build_test_gaps
from layered_review_agent.pipeline.volume_hint import build_volume_hint
from layered_review_agent.pipeline.path_coverage import attach_path_coverage
from layered_review_agent.pipeline.recitation import organize_recitation
from layered_review_agent.pipeline.release_context import validate_for_knowledge_ok
from layered_review_agent.pipeline.card_stack import stack_brief, validate_link
from layered_review_agent.pipeline.repo_rules import RepoRules, load_repo_rules
from layered_review_agent.pipeline.risk import RiskResult, classify_risk
from layered_review_agent.pipeline.code_view import build_code_view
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
        change_motivation: str = "",
        rollback_plan: str = "",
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
        try:
            scope = collect_change_scope(
                repo_path, mode=mode, base_ref=base_ref, head_ref=head_ref
            ).to_dict()
        except Exception as exc:  # noqa: BLE001
            scope = {
                "skipped": True,
                "reason": "scope_failed",
                "error": str(exc)[:200],
            }
        with self._lock:
            card = self.repo.create_card(
                repo_path=str(diff.repo_path),
                repo_name=diff.repo_name,
                base_ref=diff.base_ref,
                head_ref=diff.head_ref,
                mode=diff.mode,
                title=_card_title(title, diff),
                acceptance_criteria=acceptance_criteria,
                change_motivation=(change_motivation or "").strip(),
                rollback_plan=(rollback_plan or "").strip(),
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
                try:
                    results.append(fut.result())
                except Exception as exc:  # noqa: BLE001
                    errors.append({"card_id": cid, "error": str(exc)})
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
        """Persist spec. Re-run L2 only when an intent_report already exists.

        Does not move the card between columns.
        """
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        text = (acceptance_criteria or "").strip()
        had_intent = self.repo.latest_artifact(card_id, "intent_report") is not None
        diff = self._load_diff(card) if had_intent else None
        card = self.repo.update_fields(card_id, acceptance_criteria=text)
        self.repo.log_event(
            card_id,
            "spec_updated",
            "spec updated" if text else "spec cleared",
        )
        if had_intent:
            assert self.llm is not None
            assert diff is not None
            rules = self._repo_rules(diff)
            intent = run_intent(
                diff, self.llm, acceptance_criteria=text,
                repo_rules_block=rules.prompt_block(),
            )
            payload = intent.to_dict()
            payload["repo_rules"] = rules.to_dict()
            self.repo.add_artifact(card_id, "intent_report", payload)
            note = "intent rerun"
            if intent.needs_spec:
                note += " (needs_spec)"
            if not intent.aligned:
                note += " (misaligned)"
            self.repo.log_event(card_id, "intent_rerun", note)
        return self.repo.get_card(card_id)  # type: ignore[return-value]

    def update_release_context(
        self,
        card_id: str,
        *,
        change_motivation: str = "",
        rollback_plan: str = "",
    ) -> dict[str, Any]:
        """Persist human why/rollback fields. Does not advance status."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        card = self.repo.update_fields(
            card_id,
            change_motivation=(change_motivation or "").strip(),
            rollback_plan=(rollback_plan or "").strip(),
        )
        self.repo.log_event(card_id, "release_context_updated", "release context saved")
        return card

    def update_depends_on(
        self, card_id: str, depends_on_card_id: str
    ) -> dict[str, Any]:
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        parent_id = (depends_on_card_id or "").strip()
        parent = self.repo.get_card(parent_id) if parent_id else None
        if parent_id and parent is None:
            raise ValueError(f"parent card not found: {parent_id}")
        validate_link(card, parent, repo=self.repo)
        card = self.repo.update_fields(card_id, depends_on_card_id=parent_id)
        self.repo.log_event(
            card_id,
            "depends_on_updated",
            parent_id or "cleared",
        )
        return card

    def stack_brief(self, card_id: str) -> dict[str, Any] | None:
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        return stack_brief(card, self.repo)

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
            card = self.repo.get_card(card_id)  # type: ignore[assignment]
            status = card["status"]
            if status in (st.DONE, st.BLOCKED, st.WAITING_HUMAN, st.L5_KNOWLEDGE):
                break
            if status == st.L1_GATE:
                self._step_gate(card)
            elif status == st.L2_INTENT:
                self._step_intent(card)
            elif status == st.L3_RISK:
                self._step_risk(card)
            elif status == st.L4_REVIEW:
                self._step_l4(card)
            else:
                break
        return self.repo.get_card(card_id)  # type: ignore[return-value]

    def _step_gate(self, card: dict[str, Any]) -> None:
        diff = self._load_diff(card)
        result = run_gate(diff, max_loc=self.config.max_loc)
        self.repo.add_artifact(card["id"], "diff_summary", {
            **diff.to_stats(),
            "gate": result.to_dict(),
            "patch_preview": (diff.patch or "")[:2000],
            "hunks": hunk_locations(diff.patch or ""),
            "scope": self._change_scope(card),
        })
        if not result.ok:
            self.repo.transition(
                card["id"],
                st.BLOCKED,
                message="gate failed",
                block_reason="; ".join(result.reasons),
            )
            return
        self.repo.transition(card["id"], st.L2_INTENT, message="gate passed")

    def _step_intent(self, card: dict[str, Any]) -> None:
        assert self.llm is not None
        diff = self._load_diff(card)
        rules = self._repo_rules(diff)
        intent = run_intent(
            diff,
            self.llm,
            acceptance_criteria=card.get("acceptance_criteria") or "",
            repo_rules_block=rules.prompt_block(),
        )
        payload = intent.to_dict()
        payload["repo_rules"] = rules.to_dict()
        self.repo.add_artifact(card["id"], "intent_report", payload)
        # unmet → human_must_judge later; do not Block on LLM alignment alone
        note = "intent ok"
        if not intent.aligned:
            note = "intent gaps deferred to human judge"
        if intent.needs_spec:
            note += " (needs_spec)"
        self.repo.transition(card["id"], st.L3_RISK, message=note)

    def _step_risk(self, card: dict[str, Any]) -> None:
        diff = self._load_diff(card)
        mech_risk = classify_risk(diff)
        jev_cfg = self.config.jev
        risk = refine_risk(
            mech_risk,
            build_state(diff),
            self.jev,
            enabled=bool(jev_cfg.enabled and jev_cfg.risk),
            low_confidence=float(jev_cfg.low_confidence),
        )
        self.repo.add_artifact(card["id"], "risk_report", risk.to_dict())
        if risk.route == "done":
            # Still attach a minimal packet then Done
            from layered_review_agent.pipeline.judge import (
                judge_stance,
                mechanical_from_sources,
                stance_zh,
            )

            mech = self._store_mech(card, diff)
            judges = mechanical_from_sources(
                gate_warnings=self._gate_warning_texts(card)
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
            self.repo.add_artifact(card["id"], "attention_packet", packet)
            self.repo.transition(
                card["id"],
                st.DONE,
                message="R0 auto done",
                risk_tier=risk.tier,
            )
            return
        self.repo.transition(
            card["id"],
            st.L4_REVIEW,
            message=f"risk {risk.tier} -> {risk.route}",
            risk_tier=risk.tier,
        )

    def _step_l4(self, card: dict[str, Any]) -> None:
        assert self.llm is not None
        diff = self._load_diff(card)
        risk_art = self.repo.latest_artifact(card["id"], "risk_report")
        intent_art = self.repo.latest_artifact(card["id"], "intent_report")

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

        mech = self._store_mech(card, diff)
        rules_payload = (self.repo.latest_artifact(card["id"], "mech_findings") or {}).get(
            "payload", {}
        ).get("repo_rules")
        prev_packet = self.repo.latest_artifact(card["id"], "attention_packet")
        previous_judges = None
        if prev_packet:
            previous_judges = list(
                (prev_packet.get("payload") or {}).get("human_must_judge") or []
            )
        jev_cfg = self.config.jev
        packet = build_attention_packet(
            diff,
            self.llm,
            intent=intent,
            risk=risk,
            mech=mech,
            acceptance_criteria=card.get("acceptance_criteria") or "",
            gate_warnings=self._gate_warning_texts(card),
            repo_rules=rules_payload,
            previous_judges=previous_judges or None,
            jev=self.jev,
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
        self.repo.add_artifact(card["id"], "attention_packet", packet)
        self._store_code_view(
            card,
            diff,
            risk_tier=risk.tier,
            critical_path=list(packet.get("critical_path") or []),
        )
        quiz = build_author_quiz(packet)
        self.repo.add_artifact(card["id"], "author_quiz", quiz)

        if risk.route == "deep" or risk.tier in ("R2", "R3"):
            self.repo.transition(
                card["id"],
                st.WAITING_HUMAN,
                message="await human deep review",
                risk_tier=risk.tier,
            )
        else:
            # R1 skim -> knowledge
            self.repo.transition(
                card["id"],
                st.L5_KNOWLEDGE,
                message="skim complete -> knowledge",
                risk_tier=risk.tier,
            )

    def _gate_warning_texts(self, card: dict[str, Any]) -> list[str]:
        art = self.repo.latest_artifact(card["id"], "diff_summary")
        gate = ((art or {}).get("payload") or {}).get("gate") or {}
        return warning_texts(list(gate.get("warnings") or []))

    def _store_code_view(
        self,
        card: dict[str, Any],
        diff: DiffSummary,
        *,
        risk_tier: str,
        critical_path: list[str],
    ) -> dict[str, Any]:
        assert self.llm is not None
        try:
            view = build_code_view(
                diff,
                self.llm,
                risk_tier=risk_tier,
                critical_path=critical_path,
                enabled=self.config.code_view,
                render_dir=(
                    self.config.data_dir / "code_views" / card["id"]
                    if self.config.plantuml_render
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
        self.repo.add_artifact(card["id"], "code_sequence", payload)
        return payload

    def _store_mech(self, card: dict[str, Any], diff: DiffSummary) -> MechFindings:
        """Scan + attach locate/guide/contracts/gaps/volume. Failures must not block L4."""
        mech = run_mech_scan(diff)
        payload = mech.to_dict()
        guide = self._safe_extra(lambda: build_read_guide(diff, mech).to_dict())
        payload["guide"] = guide
        payload["locate"] = self._safe_extra(
            lambda: build_change_map(
                diff,
                mech,
                entries=guide.get("entries") if isinstance(guide, dict) else None,
            ).to_dict()
        )
        payload["contracts"] = self._safe_extra(
            lambda: build_contracts(diff).to_dict()
        )
        payload["test_gaps"] = self._safe_extra(
            lambda: build_test_gaps(diff).to_dict()
        )
        payload["volume"] = self._safe_extra(
            lambda: build_volume_hint(diff).to_dict()
        )
        payload["repo_rules"] = self._safe_extra(
            lambda: self._repo_rules(diff).to_dict()
        )
        payload["scope"] = self._change_scope(card)
        self.repo.add_artifact(card["id"], "mech_findings", payload)
        return mech

    def _change_scope(self, card: dict[str, Any]) -> dict[str, Any]:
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

    def _repo_rules(self, diff: DiffSummary) -> RepoRules:
        try:
            return load_repo_rules(
                diff, extra_paths=self.config.repo_rule_paths
            )
        except Exception as exc:  # noqa: BLE001
            return RepoRules(
                skipped=True, reason="load_failed", error=str(exc)[:200]
            )

    @staticmethod
    def _safe_extra(build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return build()
        except Exception as exc:  # noqa: BLE001
            return {
                "skipped": True,
                "reason": "build_failed",
                "error": str(exc)[:200],
            }

    def retry_code_view(self, card_id: str) -> dict[str, Any]:
        """Rebuild code_sequence only. Does not move the card."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        packet_art = self.repo.latest_artifact(card_id, "attention_packet")
        if packet_art is None:
            raise ValueError("no attention packet; run the card first")
        packet = packet_art["payload"]
        risk_art = self.repo.latest_artifact(card_id, "risk_report")
        risk_tier = str(card.get("risk_tier") or "R1")
        if risk_art:
            risk_tier = str(risk_art["payload"].get("tier") or risk_tier)
        diff = self._load_diff(card)
        payload = self._store_code_view(
            card,
            diff,
            risk_tier=risk_tier,
            critical_path=list(packet.get("critical_path") or []),
        )
        note = "code view retried"
        if payload.get("skipped"):
            note += f" ({payload.get('reason') or 'skipped'})"
        self.repo.log_event(card_id, "code_view_retry", note)
        return self.repo.get_card(card_id)  # type: ignore[return-value]

    def rerun_l4(self, card_id: str) -> dict[str, Any]:
        """From waiting_human: re-enter L4 with previous judges, pause again."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        if card["status"] != st.WAITING_HUMAN:
            raise ValueError(
                f"rerun_l4 not valid in status {card['status']}"
            )
        self.repo.transition(
            card_id, st.L4_REVIEW, message="human requested L4 re-review"
        )
        return self.run_until_pause(card_id)

    def advance(self, card_id: str, action: str, note: str = "") -> dict[str, Any]:
        """Human actions: confirm_intent | finish_review | knowledge_ok | knowledge_fail."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        status = card["status"]

        if action == "confirm_intent":
            if status == st.WAITING_HUMAN:
                # resume to risk if paused for intent — normally intent blocks
                self.repo.add_artifact(
                    card_id,
                    "human_decision",
                    {"action": action, "note": note},
                )
                return self.repo.transition(
                    card_id, st.L3_RISK, message=note or "human confirmed intent"
                )
            raise ValueError(f"confirm_intent not valid in status {status}")

        if action == "finish_review":
            if status != st.WAITING_HUMAN:
                raise ValueError(f"finish_review not valid in status {status}")
            self.repo.add_artifact(
                card_id,
                "human_decision",
                {"action": action, "note": note},
            )
            card = self.repo.transition(
                card_id, st.L5_KNOWLEDGE, message=note or "human finished deep review"
            )
            return card

        if action == "knowledge_ok":
            if status != st.L5_KNOWLEDGE:
                raise ValueError(f"knowledge_ok not valid in status {status}")
            validate_for_knowledge_ok(card)
            decision = record_decision(True, note)
            rec = self.repo.latest_artifact(card_id, "recitation_notes")
            if rec:
                payload = rec["payload"]
                decision["recitation_summary"] = payload.get("summary") or ""
                decision["recitation_all_covered"] = bool(payload.get("all_covered"))
                if not decision.get("note"):
                    decision["note"] = str(payload.get("summary") or "")
            self.repo.add_artifact(card_id, "human_decision", decision)
            return self.repo.transition(
                card_id, st.DONE, message=note or "author understanding confirmed"
            )

        if action == "knowledge_fail":
            if status != st.L5_KNOWLEDGE:
                raise ValueError(f"knowledge_fail not valid in status {status}")
            self.repo.add_artifact(
                card_id, "human_decision", record_decision(False, note)
            )
            return self.repo.transition(
                card_id,
                st.BLOCKED,
                message=note or "author unclear",
                block_reason=note or "author could not explain the change",
            )

        raise ValueError(f"unknown action: {action}")

    def save_recitation(self, card_id: str, transcript: str) -> dict[str, Any]:
        """Organize IME/speech transcript against L5 quiz. Does not advance status."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        if card["status"] != st.L5_KNOWLEDGE:
            raise ValueError(f"recitation not valid in status {card['status']}")
        assert self.llm is not None
        quiz = self.repo.latest_artifact(card_id, "author_quiz")
        questions = list((quiz or {}).get("payload", {}).get("questions") or [])
        if not questions:
            packet = self.repo.latest_artifact(card_id, "attention_packet")
            questions = list(
                (packet or {}).get("payload", {}).get("author_quiz") or []
            )
        result = organize_recitation(
            self.llm,
            questions=questions,
            transcript=transcript,
            title=card.get("title") or "",
        )
        if result.error == "empty_transcript":
            raise ValueError("transcript required")
        self.repo.add_artifact(card_id, "recitation_notes", result.to_dict())
        return result.to_dict()

    def delete_card(self, card_id: str) -> None:
        """Remove a card and its on-disk code views. Missing card is KeyError."""
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        self.repo.delete_card(card_id)
        view_dir = self.config.data_dir / "code_views" / card_id
        if view_dir.is_dir():
            shutil.rmtree(view_dir, ignore_errors=True)

    def block(self, card_id: str, reason: str) -> dict[str, Any]:
        card = self.repo.get_card(card_id)
        if card is None:
            raise KeyError(card_id)
        if card["status"] == st.BLOCKED:
            return card
        # From most statuses we can go blocked if transition allows;
        # if not, force via inbox reopen path — use allowed graph.
        from_status = card["status"]
        if not st.can_transition(from_status, st.BLOCKED):
            raise ValueError(f"cannot block from {from_status}")
        self.repo.add_artifact(
            card_id, "human_decision", {"action": "block", "note": reason}
        )
        return self.repo.transition(
            card_id, st.BLOCKED, message=reason, block_reason=reason
        )
