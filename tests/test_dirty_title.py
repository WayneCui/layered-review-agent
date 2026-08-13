"""Custom titles override the default dirty working-tree label."""

from __future__ import annotations

from layered_review_agent.orchestrator import _card_title


def test_card_title_uses_custom_when_set():
    class _Diff:
        title = "demo: dirty working tree (3 files)"

    assert _card_title("好友申请渠道", _Diff()) == "好友申请渠道"
    assert _card_title("  ", _Diff()) == "demo: dirty working tree (3 files)"
    assert _card_title(None, _Diff()) == "demo: dirty working tree (3 files)"


def test_card_title_keeps_commit_subject_on_branch():
    class _Diff:
        title = "fix login timeout"

    assert _card_title(None, _Diff()) == "fix login timeout"
    assert _card_title("手工标题", _Diff()) == "手工标题"
