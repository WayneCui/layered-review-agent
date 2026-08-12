"""L1 automatic gate: size limits and CI-weakening patterns."""

from __future__ import annotations

import re
from dataclasses import dataclass

from layered_review_agent.git_source.diff import DiffSummary

# Patterns that weaken CI / tests inside a diff
CI_CHEAT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("skip_test_decorator", re.compile(r"^\+\s*@(?:pytest\.)?mark\.(?:skip|skipif)\b", re.M)),
    ("unittest_skip", re.compile(r"^\+\s*@unittest\.skip\b", re.M)),
    ("or_true", re.compile(r"\|\|\s*true\b", re.I)),
    ("exit_zero", re.compile(r"set\s+[+-]e.*\|\||continue-on-error:\s*true", re.I)),
    ("delete_test_file", re.compile(r"^diff --git a/(.*(?:test|spec).*) b/\1\ndeleted file mode", re.M | re.I)),
    ("remove_assert", re.compile(r"^-\s*assert\b", re.M)),
    ("eslint_disable_file", re.compile(r"^\+\s*/\*\s*eslint-disable\s*\*/", re.M)),
]


@dataclass
class GateResult:
    ok: bool
    reasons: list[str]
    effective_loc: int
    file_count: int

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "reasons": self.reasons,
            "effective_loc": self.effective_loc,
            "file_count": self.file_count,
        }


def run_gate(diff: DiffSummary, *, max_loc: int = 400) -> GateResult:
    reasons: list[str] = []
    loc = diff.effective_loc
    if loc > max_loc:
        reasons.append(
            f"effective_loc {loc} exceeds max_loc {max_loc}; split into stacked PRs"
        )
    if not diff.files and loc == 0:
        reasons.append("empty diff: no files changed")

    patch = diff.patch or ""
    for label, pattern in CI_CHEAT_PATTERNS:
        if pattern.search(patch):
            reasons.append(f"ci_cheat:{label}")

    return GateResult(
        ok=len(reasons) == 0,
        reasons=reasons,
        effective_loc=loc,
        file_count=len(diff.files),
    )
