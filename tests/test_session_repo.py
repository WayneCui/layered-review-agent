"""default_repo meta + session bind + CLI --repo."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.api.app import create_app
from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.main import main, rebind_running_server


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
    return repo


def _client(tmp_path: Path, default_repo: str = "") -> TestClient:
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
        default_repo=default_repo,
    )
    return TestClient(create_app(cfg))


def test_meta_includes_default_repo(tmp_path: Path, git_repo: Path) -> None:
    client = _client(tmp_path, default_repo=str(git_repo))
    body = client.get("/api/meta").json()
    assert body["default_repo"] == str(git_repo)


def test_set_session_repo_resolves_git_root(tmp_path: Path, git_repo: Path) -> None:
    client = _client(tmp_path)
    nested = git_repo / "subdir"
    nested.mkdir()
    r = client.post("/api/session/repo", json={"repo_path": str(nested)})
    assert r.status_code == 200
    assert r.json()["default_repo"] == str(git_repo.resolve())
    assert client.get("/api/meta").json()["default_repo"] == str(git_repo.resolve())


def test_set_session_repo_rejects_non_git(tmp_path: Path) -> None:
    client = _client(tmp_path)
    r = client.post("/api/session/repo", json={"repo_path": str(tmp_path)})
    assert r.status_code == 400
    assert "not a git repository" in r.json()["detail"]


def test_serve_repo_rejects_non_git(tmp_path: Path) -> None:
    assert main(["serve", "--repo", str(tmp_path)]) == 2


def test_rebind_running_server_none_when_down() -> None:
    assert rebind_running_server("127.0.0.1", 1, "/tmp") is None
