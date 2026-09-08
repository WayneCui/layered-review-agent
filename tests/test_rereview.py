"""Incremental re-review reconcile."""

from __future__ import annotations

from layered_review_agent.pipeline.rereview import reconcile


def test_reconcile_still_open_and_fixed_and_new():
    prev = [
        {"text": "仍在的问题", "severity": "warning"},
        {"text": "已修好的", "severity": "critical"},
    ]
    curr = [
        {"text": "仍在的问题", "severity": "critical"},
        {"text": "全新问题", "severity": "suggestion"},
    ]
    out = reconcile(prev, curr)
    by = {i["text"]: i for i in out}
    assert by["仍在的问题"]["resolution"] == "still_open"
    assert by["仍在的问题"]["severity"] == "critical"
    assert by["全新问题"]["resolution"] == "new"
    assert by["已修好的"]["resolution"] == "likely_fixed"


def test_reconcile_caps_open_keeps_fixed():
    prev = [{"text": f"旧{i}", "severity": "warning"} for i in range(3)]
    curr = [{"text": f"新{i}", "severity": "warning"} for i in range(6)]
    out = reconcile(prev, curr, max_open=5)
    open_n = [i for i in out if i["resolution"] != "likely_fixed"]
    fixed = [i for i in out if i["resolution"] == "likely_fixed"]
    assert len(open_n) == 5
    assert len(fixed) == 3


def test_reconcile_empty_previous():
    curr = [{"text": "仅本次", "severity": "warning"}]
    out = reconcile([], curr)
    assert len(out) == 1
    assert out[0]["resolution"] == "new"
