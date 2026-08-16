"""Auto-import: dirty if uncommitted, else default-base…HEAD. No Run."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.api.app import create_app
from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.git_source.diff import suggest_auto_import
from layered_review_agent.llm.client import FakeLlm
from layered_review_agent.orchestrator import Orchestrator


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def clean_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    return repo


@pytest.fixture
def orch(tmp_path: Path) -> Orchestrator:
    db = tmp_path / "review.db"
    conn = connect(db)
    init_db(conn)
    cfg = AgentConfig(
        data_dir=tmp_path,
        db_path=db,
        llm=LlmConfig(enabled=False),
    )
    return Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())


def test_suggest_dirty_wins_over_branch(clean_repo: Path) -> None:
    _git(clean_repo, "checkout", "-b", "feat")
    (clean_repo / "feat.py").write_text("x = 1\n", encoding="utf-8")
    _git(clean_repo, "add", "feat.py")
    _git(clean_repo, "commit", "-m", "feat")
    (clean_repo / "README.md").write_text("# demo\ndirty\n", encoding="utf-8")
    picked = suggest_auto_import(clean_repo)
    assert picked is not None
    assert picked.mode == "dirty"
    assert "README.md" in picked.files


def test_suggest_branch_when_clean_feature(clean_repo: Path) -> None:
    _git(clean_repo, "checkout", "-b", "feat")
    (clean_repo / "feat.py").write_text("x = 1\n", encoding="utf-8")
    _git(clean_repo, "add", "feat.py")
    _git(clean_repo, "commit", "-m", "feat")
    picked = suggest_auto_import(clean_repo)
    assert picked is not None
    assert picked.mode == "branch"
    assert "feat.py" in picked.files


def test_suggest_empty_on_clean_main(clean_repo: Path) -> None:
    assert suggest_auto_import(clean_repo) is None


def test_auto_import_dirty_stays_inbox(orch: Orchestrator, clean_repo: Path) -> None:
    (clean_repo / "README.md").write_text("# demo\nmore\n", encoding="utf-8")
    result = orch.auto_import(str(clean_repo))
    assert result.kind == "dirty"
    assert result.card is not None
    assert result.card["status"] == "inbox"
    assert result.card["mode"] == "dirty"


def test_auto_import_reuses_open_dirty(orch: Orchestrator, clean_repo: Path) -> None:
    (clean_repo / "README.md").write_text("# demo\nmore\n", encoding="utf-8")
    first = orch.auto_import(str(clean_repo))
    second = orch.auto_import(str(clean_repo))
    assert second.kind == "existing_dirty"
    assert first.card is not None and second.card is not None
    assert first.card["id"] == second.card["id"]
    assert len(orch.repo.list_cards()) == 1


def test_auto_import_new_after_blocked(orch: Orchestrator, clean_repo: Path) -> None:
    (clean_repo / "README.md").write_text("# demo\nmore\n", encoding="utf-8")
    first = orch.auto_import(str(clean_repo))
    assert first.card is not None
    orch.block(first.card["id"], "abandoned")
    again = orch.auto_import(str(clean_repo))
    assert again.kind == "dirty"
    assert again.card is not None
    assert again.card["id"] != first.card["id"]


def test_session_repo_auto_import(tmp_path: Path, clean_repo: Path) -> None:
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    (clean_repo / "README.md").write_text("# demo\nmore\n", encoding="utf-8")
    r = client.post(
        "/api/session/repo",
        json={"repo_path": str(clean_repo), "auto_import": True},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["default_repo"] == str(clean_repo.resolve())
    assert body["import_kind"] == "dirty"
    assert body["imported"]["status"] == "inbox"

    skip = client.post(
        "/api/session/repo",
        json={"repo_path": str(clean_repo), "auto_import": False},
    )
    assert "imported" not in skip.json()
