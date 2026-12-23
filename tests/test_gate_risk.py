"""Gate and risk rule tests."""

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.gate import run_gate
from layered_review_agent.pipeline.risk import classify_risk


def _diff(**kwargs) -> DiffSummary:
    base = {
        "repo_path": Path("/tmp/repo"),
        "repo_name": "repo",
        "base_ref": "main",
        "head_ref": "HEAD",
        "mode": "branch",
        "title": "t",
        "files": ["src/foo.py"],
        "additions": 10,
        "deletions": 2,
        "patch": "",
        "commit_subject": "feat",
    }
    base.update(kwargs)
    return DiffSummary(**base)


def test_gate_blocks_large_diff():
    d = _diff(additions=300, deletions=200)
    r = run_gate(d, max_loc=400)
    assert not r.ok
    assert any("max_loc" in x for x in r.reasons)


def test_gate_blocks_or_true():
    d = _diff(patch="+ pytest || true\n")
    r = run_gate(d)
    assert not r.ok
    assert any("ci_cheat" in x for x in r.reasons)


def test_gate_warns_remove_assert_does_not_block():
    d = _diff(patch="- assert x is not None\n+ x = x or default\n")
    r = run_gate(d)
    assert r.ok
    assert r.reasons == []
    assert "ci_cheat:remove_assert" in r.warnings


def test_gate_passes_small_clean():
    d = _diff(additions=20, deletions=5, patch="+ def hello():\n+    return 1\n")
    r = run_gate(d)
    assert r.ok


def test_risk_r3_auth():
    d = _diff(files=["src/auth/login.py"])
    r = classify_risk(d)
    assert r.tier == "R3"
    assert r.route == "deep"


def test_risk_r0_markdown():
    d = _diff(files=["README.md", "docs/guide.md"])
    r = classify_risk(d)
    assert r.tier == "R1"
    assert r.route == "skim"
    assert "prose_needs_semantic_review" in r.reasons


def test_risk_r0_lockfile():
    d = _diff(files=["yarn.lock", "LICENSE"])
    r = classify_risk(d)
    assert r.tier == "R0"
    assert r.route == "done"


def test_risk_r1_default():
    d = _diff(files=["src/feature/widget.py"])
    r = classify_risk(d)
    assert r.tier == "R1"
    assert r.route == "skim"
