"""L5 knowledge confirmation: author quiz helpers."""

from __future__ import annotations

from typing import Any


def build_author_quiz(packet: dict[str, Any] | None) -> dict[str, Any]:
    questions = []
    if packet:
        questions = list(packet.get("author_quiz") or [])
    if not questions:
        questions = [
            "Agent 采用了什么方案，为什么这样设计？",
            "关键路径为什么正确（边界、权限）？",
            "合入后还剩哪些残余风险？",
        ]
    return {
        "questions": questions,
        "instruction": "合入前审阅者须能用自己的话回答下列问题；若讲不清，应阻断合入。",
    }


def record_decision(passed: bool, note: str = "") -> dict[str, Any]:
    return {
        "passed": passed,
        "note": note,
        "decision": "reviewer_understood" if passed else "reviewer_unclear",
        "decision_zh": "审阅者已理解" if passed else "审阅者讲不清",
    }
