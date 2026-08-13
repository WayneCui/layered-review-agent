"""Import + board + pipeline integration tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.api.app import create_app
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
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
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    # Prefer main branch name
    _git(repo, "branch", "-M", "main")
    (repo / "README.md").write_text("# demo\n\nmore\n", encoding="utf-8")
    return repo


@pytest.fixture
def orch(tmp_path: Path) -> Orchestrator:
    db = tmp_path / "review.db"
    conn = connect(db)
    init_db(conn)
    cfg = AgentConfig(
        data_dir=tmp_path,
        db_path=db,
        max_loc=400,
        llm=LlmConfig(enabled=False),
    )
    return Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())


def test_import_dirty_into_inbox(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    assert card["status"] == "inbox"
    assert card["repo_name"] == "demo"
    assert card["batch_id"] == ""
    assert card["loc_stats"]["file_count"] >= 1
    board = orch.repo.board()
    assert any(c["id"] == card["id"] for c in board["inbox"])


def test_r0_pipeline_auto_done(orch: Orchestrator, git_repo: Path):
    # dirty README-only change -> R0 after gate
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "done"
    assert card["risk_tier"] == "R0"


def test_api_board_and_import(tmp_path: Path, git_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    r = client.get("/api/board")
    assert r.status_code == 200
    assert len(r.json()["columns"]) == 9

    r = client.post(
        "/api/cards/import",
        json={"repo_path": str(git_repo), "mode": "dirty"},
    )
    assert r.status_code == 200
    card_id = r.json()["id"]

    r = client.post(f"/api/cards/{card_id}/run")
    assert r.status_code == 200
    assert r.json()["card"]["status"] == "done"

    r = client.post(
        f"/api/cards/{card_id}/checklist",
        json={"section": "critical_path", "item_idx": 0, "checked": True},
    )
    assert r.status_code == 200

    r = client.get(f"/api/cards/{card_id}")
    assert r.status_code == 200
    assert r.json()["checklist"]["critical_path"][0] is True

    r = client.get(f"/api/cards/{card_id}/diff")
    assert r.status_code == 200
    assert r.json()["stats"]["file_count"] >= 1

    r = client.get("/")
    assert r.status_code == 200
    assert "Layered Review" in r.text
