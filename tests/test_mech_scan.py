"""Mechanical scan: unresolved calls, blast radius, similar capability."""

from __future__ import annotations

import subprocess
from pathlib import Path

from layered_review_agent.git_source.diff import collect_diff, extract_removed_symbols
from layered_review_agent.pipeline.mech_scan import run_mech_scan


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "srcproj"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "helpers.py").write_text(
        "def real_helper():\n    return 1\n\ndef shared_util():\n    return 2\n",
        encoding="utf-8",
    )
    (repo / "a.py").write_text("from helpers import shared_util\n\nx = shared_util()\n", encoding="utf-8")
    (repo / "b.py").write_text("from helpers import shared_util\n\ny = shared_util()\n", encoding="utf-8")
    (repo / "c.py").write_text("from helpers import shared_util\n\nz = shared_util()\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    return repo


def test_unresolved_missing_call_not_existing(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "caller.py").write_text(
        "def caller():\n    definitelyMissingFn()\n    real_helper()\n",
        encoding="utf-8",
    )
    _git(repo, "add", "caller.py")
    diff = collect_diff(repo, mode="dirty")
    findings = run_mech_scan(diff)
    names = [u["symbol"] for u in findings.unresolved_calls]
    assert "definitelyMissingFn" in names
    assert "real_helper" not in names
    assert "caller" not in names


def test_blast_radius_on_modified_helper(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "helpers.py").write_text(
        "def real_helper():\n    return 1\n\ndef shared_util():\n    return 99\n",
        encoding="utf-8",
    )
    diff = collect_diff(repo, mode="dirty")
    findings = run_mech_scan(diff)
    blast = {b["symbol"]: b for b in findings.blast_radius}
    assert "shared_util" in blast
    assert blast["shared_util"]["callers"] >= 3
    assert blast["shared_util"]["sample_files"]


def test_similar_capability_same_name(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "copy.py").write_text("def shared_util():\n    return 0\n", encoding="utf-8")
    _git(repo, "add", "copy.py")
    diff = collect_diff(repo, mode="dirty")
    findings = run_mech_scan(diff)
    sim = {s["symbol"]: s for s in findings.similar_capability}
    assert "shared_util" in sim
    assert sim["shared_util"]["reason"] == "same_name"
    assert sim["shared_util"]["existing_files"] >= 3
    assert any(d["symbol"] == "shared_util" for d in findings.duplicate_helpers)


def test_extract_removed_symbols():
    patch = (
        "--- a/helpers.py\n"
        "+++ b/helpers.py\n"
        "@@ -1,3 +1,3 @@\n"
        "-def shared_util():\n"
        "+def shared_util():\n"
        "     return 2\n"
    )
    assert extract_removed_symbols(patch) == ["shared_util"]


def test_scan_never_raises_on_missing_repo(tmp_path: Path):
    from layered_review_agent.git_source.diff import DiffSummary

    diff = DiffSummary(
        repo_path=tmp_path / "nope",
        repo_name="x",
        base_ref="main",
        head_ref="HEAD",
        mode="dirty",
        title="t",
        patch="+def foo():\n+    missingThing()\n",
    )
    findings = run_mech_scan(diff)
    assert isinstance(findings.unresolved_calls, list)
    assert isinstance(findings.notes, list)
