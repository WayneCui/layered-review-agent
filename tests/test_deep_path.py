"""R2/R3 and knowledge gate path."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from layered_review_agent.config import AgentConfig, LlmConfig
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
def orch(tmp_path: Path) -> Orchestrator:
    db = tmp_path / "review.db"
    conn = connect(db)
    init_db(conn)
    cfg = AgentConfig(data_dir=tmp_path, db_path=db, llm=LlmConfig(enabled=False))
    return Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())


def test_auth_change_waits_for_human(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "sec"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    assert card["risk_tier"] == "R3"
    arts = orch.repo.list_artifacts(card["id"])
    kinds = {a["kind"] for a in arts}
    assert "attention_packet" in kinds
    assert "author_quiz" in kinds
    assert "code_sequence" in kinds
    seq = next(a["payload"] for a in arts if a["kind"] == "code_sequence")
    assert seq["skipped"] is False
    assert seq["puml"].startswith("@startuml")
    assert "sequenceDiagram" in seq["mermaid"]

    card = orch.advance(card["id"], "finish_review")
    assert card["status"] == "l5_knowledge"
    card = orch.advance(card["id"], "knowledge_ok", note="understood")
    assert card["status"] == "done"
