"""Test-gap scan: new symbols vs test-path hits."""

from __future__ import annotations

import subprocess
from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary, collect_diff
from layered_review_agent.pipeline.test_gap import build_test_gaps


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_miss_when_no_test(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "svc.py").write_text("def old():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    (repo / "svc.py").write_text(
        "def old():\n    return 1\n\ndef brandNewHelper():\n    return 2\n",
        encoding="utf-8",
    )
    diff = collect_diff(repo, mode="dirty")
    gaps = build_test_gaps(diff)
    assert not gaps.skipped
    by = {i.symbol: i for i in gaps.items}
    assert "brandNewHelper" in by
    assert by["brandNewHelper"].status == "miss"


def test_hit_when_test_mentions(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "svc.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_svc.py").write_text(
        "from svc import brandNewHelper\n\ndef test_it():\n    assert brandNewHelper()\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    (repo / "svc.py").write_text(
        "def brandNewHelper():\n    return 1\n",
        encoding="utf-8",
    )
    _git(repo, "add", "svc.py")
    diff = collect_diff(repo, mode="dirty")
    gaps = build_test_gaps(diff)
    by = {i.symbol: i for i in gaps.items}
    assert by["brandNewHelper"].status == "hit"
