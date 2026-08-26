"""Volume hint by logical themes, not LOC."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.volume_hint import build_volume_hint


def test_single_theme_no_split():
    d = DiffSummary(
        repo_path=Path("/tmp/x"),
        repo_name="x",
        base_ref="main",
        head_ref="feat",
        mode="branch",
        title="t",
        files=["README.md", "docs/guide.md"],
        additions=10,
        deletions=2,
        patch="short",
    )
    h = build_volume_hint(d)
    assert not h.needed


def test_multi_theme_suggests_split_even_when_small():
    d = DiffSummary(
        repo_path=Path("/tmp/x"),
        repo_name="x",
        base_ref="main",
        head_ref="feat",
        mode="branch",
        title="t",
        files=["db/migrations/V1.sql", "frontend/App.tsx"],
        additions=20,
        deletions=5,
        patch="small",
    )
    h = build_volume_hint(d)
    assert h.needed
    themes = {g["theme"] for g in h.groups}
    assert "data" in themes
    assert "presentation" in themes


def test_large_single_theme_rename_no_split():
    files = [f"src/util/module{i}.py" for i in range(12)]
    d = DiffSummary(
        repo_path=Path("/tmp/x"),
        repo_name="x",
        base_ref="main",
        head_ref="feat",
        mode="branch",
        title="t",
        files=files,
        additions=900,
        deletions=50,
        patch="x" * 1000,
    )
    h = build_volume_hint(d)
    assert not h.needed
    assert any("单一" in n for n in h.notes)
