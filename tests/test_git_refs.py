"""Git branch / commit listing helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from layered_review_agent.git_source.refs import (
    commit_parent,
    list_branches,
    list_commits,
    same_revision,
    spec_from_commit_message,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo_with_commits(tmp_path: Path) -> Path:
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-b", "feature")
    (repo / "a.txt").write_text("1\n2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: one")
    (repo / "a.txt").write_text("1\n2\n3\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: two")
    return repo


def test_list_branches(repo_with_commits: Path):
    branches = list_branches(repo_with_commits)
    assert "main" in branches
    assert "feature" in branches


def test_list_commits_on_only_main_lists_history(tmp_path: Path):
    repo = tmp_path / "solo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "second")
    (repo / "a.txt").write_text("3\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "third")
    assert same_revision(repo, "main", "HEAD")
    exclusive = list_commits(
        repo, base_ref="main", head_ref="main", history_if_same=False
    )
    assert exclusive == []
    history = list_commits(repo, base_ref="main", head_ref="main")
    assert [c.subject for c in history] == ["third", "second"]


def test_list_commits_and_parent(repo_with_commits: Path):
    commits = list_commits(repo_with_commits, base_ref="main", head_ref="feature")
    assert len(commits) == 2
    assert commits[0].subject == "feat: two"  # newest first
    assert commits[1].subject == "feat: one"
    parent = commit_parent(repo_with_commits, commits[0].sha)
    assert parent
    # parent of newest should be the older feature commit
    assert parent.startswith(commits[1].sha[:7]) or parent == commits[1].sha


def test_spec_from_commit_message_requires_body(tmp_path: Path):
    repo = tmp_path / "msg"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: subject only")
    _git(repo, "branch", "-M", "main")
    subject_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert spec_from_commit_message(repo, subject_sha) == ""

    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: with body\n\nKeep the public API stable.")
    body_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    spec = spec_from_commit_message(repo, body_sha)
    assert "Keep the public API stable." in spec
    assert spec.startswith("feat: with body")
