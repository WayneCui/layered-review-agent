"""Volume hint clusters large diffs by directory prefix."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.volume_hint import build_volume_hint


def test_small_diff_no_hint():
    d = DiffSummary(
        repo_path=Path("/tmp/x"),
        repo_name="x",
        base_ref="main",
        head_ref="feat",
        mode="branch",
        title="t",
        files=["a.py"],
        additions=10,
        deletions=2,
        patch="short",
    )
    h = build_volume_hint(d, loc_threshold=800, patch_threshold=80_000)
    assert not h.needed


def test_large_diff_clusters():
    files = [f"api/a{i}.py" for i in range(5)] + [f"service/b{i}.py" for i in range(4)]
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
    h = build_volume_hint(d, loc_threshold=100, patch_threshold=100)
    assert h.needed
    themes = {g["theme"] for g in h.groups}
    assert "api" in themes or any(t.startswith("api") for t in themes)
