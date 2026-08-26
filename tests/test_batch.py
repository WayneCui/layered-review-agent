"""Batch import + parallel run."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.api.app import create_app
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
def feature_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-b", "feature")
    for i in range(1, 4):
        (repo / "a.txt").write_text(f"{i}\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", f"feat: c{i}")
    return repo


def test_import_batch_and_parallel_run(tmp_path: Path, feature_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        max_loc=10000,
        run_concurrency=2,
        llm=LlmConfig(enabled=False),
    )
    conn = connect(cfg.resolved_db_path())
    init_db(conn)
    orch = Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())

    cards = orch.import_batch_after_start(
        repo_path=str(feature_repo),
        base_ref="main",
        head_ref="feature",
    )
    assert len(cards) == 3
    assert [c["title"] for c in cards] == ["feat: c1", "feat: c2", "feat: c3"]
    assert cards[0]["depends_on_card_id"] == ""
    assert cards[1]["depends_on_card_id"] == cards[0]["id"]
    assert cards[2]["depends_on_card_id"] == cards[1]["id"]
    batch_ids = {c["batch_id"] for c in cards}
    assert len(batch_ids) == 1
    assert cards[0]["batch_id"]

    result = orch.run_batch([c["id"] for c in cards], concurrency=2)
    assert len(result["errors"]) == 0
    assert len(result["cards"]) == 3
    statuses = {c["status"] for c in result["cards"]}
    assert statuses <= {"done", "waiting_human", "l5_knowledge", "blocked"}


def test_import_batch_after_start_sha(tmp_path: Path, feature_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "r.db",
        max_loc=10000,
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)

    # list commits newest-first: c3, c2, c1
    r = client.get(
        "/api/git/commits",
        params={
            "repo_path": str(feature_repo),
            "base_ref": "main",
            "head_ref": "feature",
        },
    )
    assert r.status_code == 200
    commits = r.json()["commits"]
    assert len(commits) == 3
    start = commits[1]["sha"]  # c2 — batch should import only c3

    r = client.post(
        "/api/cards/import-batch",
        json={
            "repo_path": str(feature_repo),
            "base_ref": "main",
            "head_ref": "feature",
            "start_sha": start,
            "auto_run": True,
            "concurrency": 2,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1
    assert body["cards"][0]["title"] == "feat: c3"
    assert body["running"] is True

    # wait briefly for background run
    deadline = time.time() + 5
    while time.time() < deadline:
        board = client.get(
            "/api/board", params={"repo_path": str(feature_repo)}
        ).json()
        inbox = next(c for c in board["columns"] if c["id"] == "inbox")
        if not inbox["cards"]:
            break
        time.sleep(0.1)


def test_import_batch_shared_spec(tmp_path: Path, feature_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "shared.db",
        max_loc=10000,
        llm=LlmConfig(enabled=False),
    )
    conn = connect(cfg.resolved_db_path())
    init_db(conn)
    orch = Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())
    cards = orch.import_batch_after_start(
        repo_path=str(feature_repo),
        base_ref="main",
        head_ref="feature",
        acceptance_criteria="一次会话的原始 prompt",
        spec_mode="shared",
    )
    assert {c["acceptance_criteria"] for c in cards} == {"一次会话的原始 prompt"}


def test_import_batch_per_commit_uses_body_only(tmp_path: Path):
    repo = tmp_path / "mixed"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-b", "feature")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: subject only")
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: with body\n\nMust keep the public API.")

    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "per.db",
        max_loc=10000,
        llm=LlmConfig(enabled=False),
    )
    conn = connect(cfg.resolved_db_path())
    init_db(conn)
    orch = Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())
    cards = orch.import_batch_after_start(
        repo_path=str(repo),
        base_ref="main",
        head_ref="feature",
        acceptance_criteria="should be ignored",
        spec_mode="per_commit",
    )
    by_title = {c["title"]: c["acceptance_criteria"] for c in cards}
    assert by_title["feat: subject only"] == ""
    assert "Must keep the public API." in by_title["feat: with body"]
    assert "should be ignored" not in by_title["feat: with body"]


def test_import_single_per_commit_fills_spec(tmp_path: Path):
    repo = tmp_path / "one"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: with body\n\nMust keep the public API.")
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "one.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    r = client.get(
        "/api/git/commit-message",
        params={"repo_path": str(repo), "sha": sha},
    )
    assert r.status_code == 200
    assert "Must keep the public API." in r.json()["spec"]

    r = client.post(
        "/api/cards/import",
        json={
            "repo_path": str(repo),
            "mode": "branch",
            "base_ref": "main",
            "head_ref": "main",
            "commit_sha": sha,
            "acceptance_criteria": "should be ignored",
            "spec_mode": "per_commit",
        },
    )
    assert r.status_code == 200
    assert "Must keep the public API." in r.json()["acceptance_criteria"]
    assert "should be ignored" not in r.json()["acceptance_criteria"]


def test_import_branch_range_without_commit_sha(tmp_path: Path):
    """No commit_sha → one card for merge-base(base, head)...head, not a single commit."""
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-b", "feature")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add b")
    (repo / "c.txt").write_text("c\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add c")
    tip = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "range.db",
        max_loc=10000,
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    whole = client.post(
        "/api/cards/import",
        json={
            "repo_path": str(repo),
            "mode": "branch",
            "base_ref": "main",
            "head_ref": "feature",
        },
    )
    assert whole.status_code == 200
    card = whole.json()
    assert sorted(card["loc_stats"]["files"]) == ["b.txt", "c.txt"]
    assert card["head_ref"] == "feature"
    assert card["base_ref"] == "main"

    one = client.post(
        "/api/cards/import",
        json={
            "repo_path": str(repo),
            "mode": "branch",
            "base_ref": "main",
            "head_ref": "feature",
            "commit_sha": tip,
        },
    )
    assert one.status_code == 200
    assert one.json()["loc_stats"]["files"] == ["c.txt"]
