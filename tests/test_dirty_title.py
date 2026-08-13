"""Dirty-card titles stay short and mechanical."""

from __future__ import annotations

from layered_review_agent.git_source.diff import dirty_card_title
from layered_review_agent.orchestrator import _card_title


def test_dirty_card_title_caps_names():
    assert dirty_card_title([]) == "未提交变更"
    assert dirty_card_title(["src/auth/login.py"]) == "login.py"
    assert (
        dirty_card_title(["src/auth/login.py", "src/auth/session.py"])
        == "login.py · session.py"
    )
    assert (
        dirty_card_title(["a/login.py", "b/session.py", "c/token.py"])
        == "login.py · session.py +1"
    )


def test_dirty_card_title_truncates_long_name():
    name = "x" * 80 + ".py"
    out = dirty_card_title([f"src/{name}"])
    assert out.endswith("…")
    assert len(out) <= 72


def test_card_title_prefers_spec_on_dirty():
    class _Diff:
        mode = "dirty"
        title = "login.py"

    assert _card_title(None, "登录必须校验 token\n更多", _Diff()) == "登录必须校验 token"
    assert _card_title("手工标题", "规格", _Diff()) == "手工标题"


def test_card_title_keeps_commit_subject_on_branch():
    class _Diff:
        mode = "branch"
        title = "fix login timeout"

    assert _card_title(None, "规格第一行", _Diff()) == "fix login timeout"
