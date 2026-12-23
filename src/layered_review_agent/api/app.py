"""FastAPI application: board API + static kanban."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from layered_review_agent.config import AgentConfig, load_config
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.git_source import (
    GitSourceError,
    commit_message_payload,
    commit_parent,
    default_base_ref,
    list_branches,
    list_commits,
    repo_identity,
    resolve_repo,
    same_revision,
    spec_from_commit_message,
)
from layered_review_agent.ide_link import detect_editor
from layered_review_agent.orchestrator import Orchestrator
from layered_review_agent.pipeline.board_patterns import aggregate_batch_patterns
from layered_review_agent.pipeline.card_stack import stack_brief
from layered_review_agent.state.machine import BOARD_COLUMNS, COLUMN_LABELS

_LOG = logging.getLogger(__name__)
_STATIC_ASSET_REF = re.compile(
    r'(?P<attr>(?:href|src)=")(?P<url>/static/(?P<name>[\w.-]+\.(?:css|js)))'
    r'(?:\?[^"]*)?(?P<end>")'
)
_HTML_INCLUDE = re.compile(r"<!-- include:([\w.-]+\.html) -->")


def static_fingerprint(path: Path) -> str:
    """Short content hash used as a cache-busting query on board assets."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _expand_includes(html: str, static_dir: Path) -> str:
    def _include(match: re.Match[str]) -> str:
        name = match.group(1)
        path = (static_dir / name).resolve()
        if path.parent != static_dir.resolve() or not path.is_file():
            raise FileNotFoundError(f"missing board partial: {name}")
        return path.read_text(encoding="utf-8")

    prev = None
    while prev != html:
        prev = html
        html = _HTML_INCLUDE.sub(_include, html)
    return html


def render_index(static_dir: Path) -> str:
    """Serve index.html with partials inlined and asset URLs keyed by file content."""
    html = _expand_includes(
        (static_dir / "index.html").read_text(encoding="utf-8"),
        static_dir,
    )

    def _rewrite(match: re.Match[str]) -> str:
        name = match.group("name")
        version = static_fingerprint(static_dir / name)
        return f'{match.group("attr")}{match.group("url")}?v={version}{match.group("end")}'

    return _STATIC_ASSET_REF.sub(_rewrite, html)


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str
    mode: str = Field(default="branch", pattern="^(branch|dirty)$")
    base_ref: str | None = None
    head_ref: str = "HEAD"
    commit_sha: str | None = None  # set: parent..sha; omit: base...head stacked diff
    acceptance_criteria: str = ""
    spec_mode: str = "shared"  # shared | per_commit
    title: str | None = None
    depends_on_card_id: str = ""


class AdvanceBody(BaseModel):
    action: str
    note: str = ""


class BlockBody(BaseModel):
    reason: str


class ChecklistItemBody(BaseModel):
    section: str
    item_idx: int
    checked: bool


class ImportBatchBody(BaseModel):
    repo_path: str
    head_ref: str
    base_ref: str | None = None
    start_sha: str | None = None  # exclusive: import commits after this
    acceptance_criteria: str = ""
    spec_mode: str = "shared"  # shared | per_commit
    limit: int = 100
    auto_run: bool = True
    concurrency: int | None = None


class RunBatchBody(BaseModel):
    card_ids: list[str]
    concurrency: int | None = None


class RecitationBody(BaseModel):
    transcript: str


class SpecBody(BaseModel):
    acceptance_criteria: str = ""


class ReleaseContextBody(BaseModel):
    change_motivation: str = ""
    rollback_plan: str = ""


class DependsBody(BaseModel):
    depends_on_card_id: str = ""


class TitleBody(BaseModel):
    title: str = ""


class SessionRepoBody(BaseModel):
    repo_path: str
    auto_import: bool = False


def create_app(config: AgentConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(cfg.resolved_db_path())
    init_db(conn)
    repo = CardRepository(conn)
    orch = Orchestrator(repo=repo, config=cfg)

    static_dir = Path(__file__).resolve().parent.parent / "web" / "static"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        conn.close()

    app = FastAPI(title="Layered Review Agent", lifespan=lifespan)
    app.state.config = cfg
    app.state.repo = repo
    app.state.orch = orch

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        return {
            "columns": [
                {"id": c, "label": COLUMN_LABELS[c]} for c in BOARD_COLUMNS
            ],
            "llm_enabled": cfg.llm.enabled,
            "max_loc": cfg.max_loc,
            "code_view": cfg.code_view,
            "default_repo": cfg.default_repo or "",
            "ide": detect_editor(cfg.default_repo) if cfg.default_repo else "cursor",
        }

    @app.post("/api/session/repo")
    def set_session_repo(body: SessionRepoBody) -> dict[str, Any]:
        try:
            root = resolve_repo(body.repo_path)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cfg.default_repo = str(root)
        out = meta()
        if body.auto_import:
            result = orch.auto_import(str(root))
            out["import_kind"] = result.kind
            out["imported"] = result.card
        return out

    @app.get("/api/board")
    def board(repo_path: str | None = None) -> dict[str, Any]:
        raw = (repo_path or "").strip()
        if not raw:
            return {
                "columns": [
                    {"id": c, "label": COLUMN_LABELS[c], "cards": []}
                    for c in BOARD_COLUMNS
                ],
                "patterns": [],
                "repo_path": "",
            }
        want = repo_identity(raw)
        columns = repo.board()
        filtered = {
            col: [c for c in cards if repo_identity(c.get("repo_path") or "") == want]
            for col, cards in columns.items()
        }
        cards = [c for col in BOARD_COLUMNS for c in filtered.get(col, [])]
        findings = repo.latest_payloads("mech_findings")
        return {
            "columns": [
                {
                    "id": c,
                    "label": COLUMN_LABELS[c],
                    "cards": filtered.get(c, []),
                }
                for c in BOARD_COLUMNS
            ],
            "patterns": aggregate_batch_patterns(cards, findings),
            "repo_path": want,
        }

    @app.get("/api/git/branches")
    def git_branches(repo_path: str) -> dict[str, Any]:
        try:
            branches = list_branches(repo_path)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"branches": branches}

    @app.get("/api/git/commits")
    def git_commits(
        repo_path: str,
        base_ref: str | None = None,
        head_ref: str = "HEAD",
        limit: int = 100,
    ) -> dict[str, Any]:
        try:
            repo = resolve_repo(repo_path)
            base = base_ref or default_base_ref(repo)
            head = head_ref or "HEAD"
            commits = list_commits(
                repo_path, base_ref=base, head_ref=head, limit=limit
            )
            same = same_revision(repo, base, head)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "commits": [c.to_dict() for c in commits],
            "same_ref": same,
        }

    @app.get("/api/git/commit-message")
    def git_commit_message(repo_path: str, sha: str) -> dict[str, Any]:
        try:
            return commit_message_payload(repo_path, sha)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cards/import")
    def import_card(body: ImportBody) -> dict[str, Any]:
        try:
            base_ref = body.base_ref
            head_ref = body.head_ref
            criteria = body.acceptance_criteria
            if body.mode == "branch" and body.commit_sha:
                # Single-commit card: parent..sha
                head_ref = body.commit_sha
                base_ref = commit_parent(body.repo_path, body.commit_sha)
                if (body.spec_mode or "shared").strip() == "per_commit":
                    criteria = spec_from_commit_message(
                        body.repo_path, body.commit_sha
                    )
            elif body.mode == "branch" and not body.commit_sha:
                # Only one line (main…main): empty merge-base diff.
                # Review the tip commit instead of failing the gate.
                repo = resolve_repo(body.repo_path)
                base = base_ref or default_base_ref(repo)
                head = head_ref or "HEAD"
                if same_revision(repo, base, head):
                    head_ref = head
                    base_ref = commit_parent(body.repo_path, head)
            card = orch.import_card(
                repo_path=body.repo_path,
                mode=body.mode,
                base_ref=base_ref,
                head_ref=head_ref,
                acceptance_criteria=criteria,
                title=body.title,
                depends_on_card_id=body.depends_on_card_id,
            )
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return card

    @app.post("/api/cards/import-batch")
    def import_batch(body: ImportBatchBody) -> dict[str, Any]:
        try:
            cards = orch.import_batch_after_start(
                repo_path=body.repo_path,
                head_ref=body.head_ref,
                base_ref=body.base_ref,
                start_sha=body.start_sha,
                acceptance_criteria=body.acceptance_criteria,
                spec_mode=body.spec_mode,
                limit=body.limit,
            )
        except (GitSourceError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not cards:
            return {
                "cards": [],
                "count": 0,
                "running": False,
                "message": "no commits in range",
            }
        running = False
        if body.auto_run:
            ids = [c["id"] for c in cards]
            concurrency = body.concurrency or cfg.run_concurrency

            def _bg() -> None:
                orch.run_batch(ids, concurrency=concurrency)

            threading.Thread(target=_bg, daemon=True, name="lra-run-batch").start()
            running = True
        return {
            "cards": cards,
            "count": len(cards),
            "running": running,
            "concurrency": body.concurrency or cfg.run_concurrency,
        }

    @app.post("/api/cards/run-batch")
    def run_batch(body: RunBatchBody) -> dict[str, Any]:
        if not body.card_ids:
            raise HTTPException(status_code=400, detail="card_ids required")
        concurrency = body.concurrency or cfg.run_concurrency

        def _bg() -> None:
            orch.run_batch(body.card_ids, concurrency=concurrency)

        threading.Thread(target=_bg, daemon=True, name="lra-run-batch").start()
        return {
            "started": True,
            "count": len(body.card_ids),
            "concurrency": concurrency,
        }

    @app.get("/api/cards/{card_id}")
    def get_card(card_id: str) -> dict[str, Any]:
        card = repo.get_card(card_id)
        if card is None:
            raise HTTPException(status_code=404, detail="card not found")
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
            "ide": detect_editor(card.get("repo_path") or ""),
            "stack": stack_brief(card, repo),
        }

    @app.post("/api/cards/{card_id}/checklist")
    def set_checklist_item(card_id: str, body: ChecklistItemBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        if body.section not in ("critical_path", "human_must_judge", "author_quiz"):
            raise HTTPException(status_code=400, detail="invalid section")
        if body.item_idx < 0:
            raise HTTPException(status_code=400, detail="invalid item_idx")
        repo.set_checklist_item(card_id, body.section, body.item_idx, body.checked)
        return {"checklist": repo.get_checklist(card_id)}

    @app.get("/api/cards/{card_id}/diff")
    def get_card_diff(card_id: str) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            return orch.get_diff(card_id)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cards/{card_id}/code-view/retry")
    def retry_code_view(card_id: str) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            orch.retry_code_view(card_id)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": repo.get_card(card_id),
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
        }

    @app.get("/api/cards/{card_id}/code-view/{name}")
    def get_code_view_image(card_id: str, name: str) -> FileResponse:
        if name not in ("sequence", "collab"):
            raise HTTPException(status_code=404, detail="unknown diagram")
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        art = repo.latest_artifact(card_id, "code_sequence")
        if art is None:
            raise HTTPException(status_code=404, detail="no code view")
        key = "sequence_png" if name == "sequence" else "collab_png"
        rel = art["payload"].get(key)
        if not rel:
            raise HTTPException(status_code=404, detail="image not rendered")
        base = (cfg.data_dir / "code_views").resolve()
        path = (cfg.data_dir / str(rel)).resolve()
        if not str(path).startswith(str(base)) or not path.is_file():
            raise HTTPException(status_code=404, detail="image missing")
        return FileResponse(path, media_type="image/png")

    @app.post("/api/cards/{card_id}/title")
    def update_title(card_id: str, body: TitleBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.update_title(card_id, body.title)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
        }

    @app.post("/api/cards/{card_id}/spec")
    def update_spec(card_id: str, body: SpecBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.update_spec(card_id, body.acceptance_criteria)
        except GitSourceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
        }

    @app.post("/api/cards/{card_id}/depends-on")
    def update_depends_on(card_id: str, body: DependsBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.update_depends_on(card_id, body.depends_on_card_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": card,
            "stack": stack_brief(card, repo),
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
        }

    @app.post("/api/cards/{card_id}/release-context")
    def update_release_context(card_id: str, body: ReleaseContextBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.update_release_context(
                card_id,
                change_motivation=body.change_motivation,
                rollback_plan=body.rollback_plan,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
            "checklist": repo.get_checklist(card_id),
        }

    @app.post("/api/cards/{card_id}/run")
    def run_card(card_id: str) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.run_until_pause(card_id)
        except Exception as exc:
            _LOG.exception("run failed for %s", card_id)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
        }

    @app.post("/api/cards/{card_id}/rerun-l4")
    def rerun_l4(card_id: str) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.rerun_l4(card_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            _LOG.exception("rerun-l4 failed for %s", card_id)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "card": card,
            "artifacts": repo.list_artifacts(card_id),
            "events": repo.list_events(card_id),
        }

    @app.post("/api/cards/{card_id}/advance")
    def advance_card(card_id: str, body: AdvanceBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.advance(card_id, body.action, body.note)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"card": card}

    @app.post("/api/cards/{card_id}/recitation")
    def save_recitation(card_id: str, body: RecitationBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            notes = orch.save_recitation(card_id, body.transcript)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {
            "card": repo.get_card(card_id),
            "recitation": notes,
            "artifacts": repo.list_artifacts(card_id),
        }

    @app.delete("/api/cards/{card_id}")
    def delete_card(card_id: str) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            orch.delete_card(card_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="card not found") from None
        return {"ok": True, "id": card_id}

    @app.post("/api/cards/{card_id}/block")
    def block_card(card_id: str, body: BlockBody) -> dict[str, Any]:
        if repo.get_card(card_id) is None:
            raise HTTPException(status_code=404, detail="card not found")
        try:
            card = orch.block(card_id, body.reason)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"card": card}

    @app.get("/")
    def index() -> HTMLResponse:
        return HTMLResponse(
            render_index(static_dir),
            headers={"Cache-Control": "no-store"},
        )

    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    return app
