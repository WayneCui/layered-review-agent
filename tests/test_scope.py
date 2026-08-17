"""Change-scope dirty layers and resolved SHAs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from layered_review_agent.git_source.scope import collect_change_scope


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    _git(root, "init")
    _git(root, "config", "user.email", "t@e.com")
    _git(root, "config", "user.name", "T")
    (root / "a.txt").write_text("1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init")
    _git(root, "branch", "-M", "main")
    return root


def test_dirty_splits_staged_unstaged_untracked(repo: Path) -> None:
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    (repo / "staged.txt").write_text("s\n", encoding="utf-8")
    _git(repo, "add", "staged.txt")
    (repo / "loose.txt").write_text("u\n", encoding="utf-8")
    scope = collect_change_scope(repo, mode="dirty")
    d = scope.to_dict()
    assert d["mode"] == "dirty"
    assert d["resolved"]["head_sha"]
    assert "staged.txt" in d["paths"]["staged"]
    assert "a.txt" in d["paths"]["unstaged"]
    assert "loose.txt" in d["paths"]["untracked"]
    assert d["paths"]["committed"] == []


def test_branch_lists_committed_and_keeps_worktree_layers(repo: Path) -> None:
    _git(repo, "checkout", "-b", "feat")
    (repo / "feat.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat")
    (repo / "loose.txt").write_text("u\n", encoding="utf-8")
    scope = collect_change_scope(repo, mode="branch", base_ref="main", head_ref="HEAD")
    d = scope.to_dict()
    assert "feat.py" in d["paths"]["committed"]
    assert "loose.txt" in d["paths"]["untracked"]
    assert d["resolved"]["merge_base_sha"]
    assert d["resolved"]["base_sha"] != d["resolved"]["head_sha"]
