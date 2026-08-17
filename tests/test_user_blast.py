"""User-facing blast radius helpers."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.risk import RiskResult, classify_risk
from layered_review_agent.pipeline.user_blast import (
    build_mechanical_user_blast,
    merge_user_blast,
)


def test_mechanical_auth_surface():
    diff = DiffSummary(
        repo_path=Path("."),
        repo_name="demo",
        base_ref="main",
        head_ref="HEAD",
        mode="dirty",
        title="auth",
        files=["src/auth/login.py"],
        patch="",
        commit_subject="auth",
    )
    risk = classify_risk(diff)
    mech = MechFindings(duplicate_helpers=[])
    blast = build_mechanical_user_blast(diff, risk, mech)
    assert blast.change_class == "behavior"
    assert any("认证" in s["name"] for s in blast.surfaces)


def test_merge_prefers_llm_summary():
    mech = build_mechanical_user_blast(
        DiffSummary(
            repo_path=Path("."),
            repo_name="d",
            base_ref="",
            head_ref="HEAD",
            mode="dirty",
            title="x",
            files=["README.md"],
            patch="",
            commit_subject="",
        ),
        RiskResult(tier="R1", reasons=[], route="skim"),
        MechFindings(duplicate_helpers=[]),
    )
    merged = merge_user_blast(
        {
            "summary": "用户看不到新文案。",
            "change_class": "presentation",
            "confidence": "medium",
            "surfaces": [{"name": "帮助页", "severity": "low", "reason": "仅文案"}],
        },
        mech,
    )
    assert merged["summary"] == "用户看不到新文案。"
    assert merged["change_class"] == "presentation"
    assert merged["source"] in ("merged", "llm")


def test_release_context_requires_rollback_r1():
    from layered_review_agent.pipeline.release_context import validate_for_knowledge_ok

    validate_for_knowledge_ok(
        {"risk_tier": "R1", "change_motivation": "", "rollback_plan": "git revert HEAD"}
    )
    try:
        validate_for_knowledge_ok(
            {"risk_tier": "R1", "change_motivation": "", "rollback_plan": ""}
        )
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "回滚" in str(exc)


def test_release_context_requires_motivation_r3():
    from layered_review_agent.pipeline.release_context import validate_for_knowledge_ok

    try:
        validate_for_knowledge_ok(
            {
                "risk_tier": "R3",
                "change_motivation": "",
                "rollback_plan": "revert",
            }
        )
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "动机" in str(exc)
