"""L2 sends the full patch unless it exceeds the hard cap."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.intent import run_intent, select_intent_patch


def _file_diff(path: str, body: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\n"
        f"--- a/{path}\n"
        f"+++ b/{path}\n"
        f"@@ -1,1 +1,2 @@\n"
        f" keep\n"
        f"+{body}\n"
    )


def test_select_intent_patch_keeps_short_patch():
    patch = _file_diff("a.py", "x") + _file_diff("b.py", "y")
    text, omitted = select_intent_patch(patch, "b.py")
    assert omitted == []
    assert text == patch


def test_select_intent_patch_prefers_spec_file_when_over_cap():
    a = _file_diff("other/IgnoreMe.java", "A" * 80)
    b = _file_diff(
        "app/ScrmProjectionValidateService.java", "sourceChannel"
    )
    patch = a + b
    text, omitted = select_intent_patch(
        patch, "ScrmProjectionValidateService#validateGroup", cap=len(b) + 20
    )
    assert "ScrmProjectionValidateService.java" in text
    assert "sourceChannel" in text
    assert omitted == ["other/IgnoreMe.java"]
    assert "IgnoreMe" not in text


def test_run_intent_sends_full_patch():
    seen: list[str] = []

    class Spy:
        def complete_json(self, system: str, user: str) -> dict:
            seen.append(user)
            return {
                "aligned": True,
                "needs_spec": False,
                "summary": "对齐",
                "gaps": [],
                "alignment_table": [],
            }

    patch = _file_diff("src/Foo.java", "one") + _file_diff(
        "src/ScrmProjectionValidateService.java", "two"
    )
    diff = DiffSummary(
        repo_path=Path("/tmp/r"),
        repo_name="r",
        base_ref="WORKING_TREE",
        head_ref="DIRTY",
        mode="dirty",
        title="t",
        files=["src/Foo.java", "src/ScrmProjectionValidateService.java"],
        patch=patch,
    )
    run_intent(diff, Spy(), acceptance_criteria="校验 sourceChannel")
    assert seen
    assert "完整 Diff" in seen[0]
    assert "ScrmProjectionValidateService.java" in seen[0]
    assert "+two" in seen[0]
