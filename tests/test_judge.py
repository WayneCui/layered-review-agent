"""Judge item normalize, merge, stance."""

from __future__ import annotations

from layered_review_agent.pipeline.judge import (
    finish_review_label,
    judge_stance,
    mechanical_from_sources,
    merge_judges,
    normalize_items,
)


def test_normalize_legacy_strings():
    items = normalize_items(["检查回滚", "  ", "patch 过长已截断…"])
    assert len(items) == 1
    assert items[0]["text"] == "检查回滚"
    assert items[0]["severity"] == "warning"
    assert items[0]["source"] == "llm"
    assert items[0]["resolution"] == "open"


def test_normalize_dict_and_bad_severity():
    items = normalize_items(
        [{"text": "密钥外泄？", "severity": "CRITICAL"}, {"text": "命名", "severity": "nit"}]
    )
    assert items[0]["severity"] == "critical"
    assert items[1]["severity"] == "warning"


def test_merge_mechanical_first_and_cap():
    mech = mechanical_from_sources(
        intent_gaps=["意图缺口 A"],
        gate_warnings=["闸门警告 B"],
        repo_rule_items=["仓规 C"],
    )
    llm = [
        {"text": f"LLM {i}", "severity": "suggestion"} for i in range(10)
    ]
    out = merge_judges(llm, mechanical=mech)
    assert out[0]["source"] == "intent_gap"
    assert out[1]["source"] == "gate"
    assert out[2]["source"] == "repo_rule"
    assert len([x for x in out if x["resolution"] != "likely_fixed"]) <= 5


def test_judge_stance_levels():
    assert judge_stance([]) == "suggestion_only"
    assert (
        judge_stance([{"text": "a", "severity": "suggestion"}]) == "suggestion_only"
    )
    assert judge_stance([{"text": "a", "severity": "warning"}]) == "has_warning"
    assert judge_stance([{"text": "a", "severity": "critical"}]) == "has_critical"
    assert (
        judge_stance(
            [
                {"text": "fixed", "severity": "critical", "resolution": "likely_fixed"},
                {"text": "open", "severity": "suggestion"},
            ]
        )
        == "suggestion_only"
    )


def test_finish_review_label():
    assert finish_review_label("suggestion_only") == "完成精读"
    assert finish_review_label("has_warning") == "带着意见通过"
    assert finish_review_label("has_critical") == "有 critical，确认后再过"
