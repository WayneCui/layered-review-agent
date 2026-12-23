"""Whether newly added symbols have test-file hits. Mechanical, no CI.

Orthogonal to path_coverage (which checks Packet step ↔ test files).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.git_source.search import list_matching_files
from layered_review_agent.soft_fail import call_or_default

_MAX = 12
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)s?(/|$)|_test\.\w+$|\.spec\.\w+$|\.test\.\w+$",
    re.IGNORECASE,
)
_GENERIC = {
    "main",
    "init",
    "test",
    "run",
    "get",
    "set",
    "data",
    "setup",
    "teardown",
}


@dataclass
class TestGapItem:
    symbol: str
    status: str  # hit | miss
    status_zh: str
    sample_tests: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "status": self.status,
            "status_zh": self.status_zh,
            "sample_tests": self.sample_tests,
        }


@dataclass
class TestGapScan:
    items: list[TestGapItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [x.to_dict() for x in self.items],
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_test_gaps(diff: DiffSummary) -> TestGapScan:
    """Never raises."""
    return call_or_default(
        lambda: _build(diff),
        lambda exc: TestGapScan(
            skipped=True, reason="build_failed", error=str(exc)[:200]
        ),
    )


def _build(diff: DiffSummary) -> TestGapScan:
    added = [
        s
        for s in extract_added_symbols(diff.patch or "")
        if s.lower() not in _GENERIC and len(s) >= 3
    ]
    if not added:
        return TestGapScan(skipped=True, reason="no_symbols", notes=["未检测到新增符号"])
    repo = diff.repo_path
    if not repo or not Path(repo).is_dir():
        return TestGapScan(skipped=True, reason="no_repo")

    items: list[TestGapItem] = []
    for sym in added[:_MAX]:
        hits = list_matching_files(repo, rf"\b{re.escape(sym)}\b", max_files=12)
        tests = [f for f in hits if _TEST_PATH.search(f.replace("\\", "/"))]
        if tests:
            items.append(
                TestGapItem(
                    symbol=sym,
                    status="hit",
                    status_zh="有测试",
                    sample_tests=tests[:3],
                )
            )
        else:
            items.append(
                TestGapItem(symbol=sym, status="miss", status_zh="无测试", sample_tests=[])
            )
    # miss first for briefing
    items.sort(key=lambda x: 0 if x.status == "miss" else 1)
    notes = ["查仓内测试路径是否引用新增符号，不是跑 CI。"]
    return TestGapScan(items=items, notes=notes)
