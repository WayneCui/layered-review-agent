"""Jev risk merge / refine — no network."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.jev.client import FakeJev
from layered_review_agent.pipeline.jev.risk_eval import merge_risk, refine_risk
from layered_review_agent.pipeline.jev.state import build_state
from layered_review_agent.pipeline.risk import RiskResult, classify_risk


def _diff(**kwargs) -> DiffSummary:
    defaults = {
        "repo_path": Path("."),
        "repo_name": "demo",
        "base_ref": "main",
        "head_ref": "HEAD",
        "mode": "branch",
        "title": "t",
        "files": ["src/foo.py"],
        "additions": 3,
        "deletions": 1,
        "patch": "+def foo():\n+    pass\n",
        "commit_subject": "x",
    }
    defaults.update(kwargs)
    return DiffSummary(**defaults)


def test_merge_takes_max_tier():
    mech = RiskResult(tier="R1", reasons=["feature"], route="skim")
    out = merge_risk(mech, jev_tier="R2", confidence=0.9, used=True)
    assert out.tier == "R2"
    assert out.route == "deep"
    assert out.jev and out.jev["used"] is True


def test_merge_mech_r3_path_cannot_downgrade():
    mech = RiskResult(
        tier="R3", reasons=["r3_path:src/auth/login.py"], route="deep"
    )
    out = merge_risk(mech, jev_tier="R0", confidence=0.99, used=True)
    assert out.tier == "R3"
    assert out.route == "deep"


def test_merge_jev_r0_low_confidence_blocks_auto_done():
    mech = RiskResult(tier="R0", reasons=["lockfile_or_asset_only"], route="done")
    out = merge_risk(
        mech, jev_tier="R0", confidence=0.3, low_confidence=0.5, used=True
    )
    assert out.tier == "R1"
    assert out.route == "skim"
    assert any("jev_r0_low_confidence" in r for r in out.reasons)


def test_merge_skipped_keeps_mech():
    mech = RiskResult(tier="R1", reasons=["feature"], route="skim")
    out = merge_risk(
        mech, jev_tier=None, confidence=None, used=False, skip_reason="jev_skipped"
    )
    assert out.tier == "R1"
    assert "jev_skipped" in out.reasons
    assert out.jev["used"] is False


def test_refine_risk_disabled_skips():
    mech = RiskResult(tier="R1", reasons=["feature"], route="skim")
    out = refine_risk(mech, {}, FakeJev(), enabled=False)
    assert out.tier == "R1"
    assert out.jev["skip_reason"] == "jev_skipped"


def test_refine_risk_failure_falls_back():
    mech = RiskResult(tier="R2", reasons=["r2_path:x"], route="deep")
    out = refine_risk(
        mech, {"files": ["x"]}, FakeJev(fail=True), enabled=True
    )
    assert out.tier == "R2"
    assert "jev_failed" in out.reasons


def test_refine_risk_upgrades_with_canned_answers():
    mech = RiskResult(tier="R1", reasons=["feature"], route="skim")
    client = FakeJev(
        answers={
            "tier": {
                "type": "choice",
                "choice": "R2",
                "probabilities": {"R0": 0, "R1": 0.1, "R2": 0.8, "R3": 0.1},
                "confidence": 0.85,
            },
            "touches_auth": {"type": "noul", "noul": 0.1},
            "user_facing": {"type": "noul", "noul": 0.5},
            "format_only": {"type": "noul", "noul": 0.1},
        }
    )
    out = refine_risk(mech, build_state(_diff()), client, enabled=True)
    assert out.tier == "R2"
    assert out.jev["used"] is True


def test_classify_risk_unchanged_without_jev():
    d = _diff(files=["package-lock.json"])
    r = classify_risk(d)
    assert r.tier == "R0"
    assert r.jev is None
