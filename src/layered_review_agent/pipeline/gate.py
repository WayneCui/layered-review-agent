"""L1 automatic gate: size limits and CI-weakening patterns."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from layered_review_agent.git_source.diff import DiffSummary

# Patterns that weaken CI / tests inside a diff. These still fail the gate.
CI_CHEAT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("skip_test_decorator", re.compile(r"^\+\s*@(?:pytest\.)?mark\.(?:skip|skipif)\b", re.MULTILINE)),
    ("unittest_skip", re.compile(r"^\+\s*@unittest\.skip\b", re.MULTILINE)),
    ("or_true", re.compile(r"\|\|\s*true\b", re.IGNORECASE)),
    ("exit_zero", re.compile(r"set\s+[+-]e.*\|\||continue-on-error:\s*true", re.IGNORECASE)),
    ("delete_test_file", re.compile(r"^diff --git a/(.*(?:test|spec).*) b/\1\ndeleted file mode", re.MULTILINE | re.IGNORECASE)),
    ("eslint_disable_file", re.compile(r"^\+\s*/\*\s*eslint-disable\s*\*/", re.MULTILINE)),
]

# Common in legitimate refactors. Surface for a human; do not Block.
CI_CHEAT_WARNINGS: list[tuple[str, re.Pattern[str]]] = [
    ("remove_assert", re.compile(r"^-\s*assert\b", re.MULTILINE)),
]

WARN_ZH = {
    "remove_assert": "diff 删除了 assert，请确认不是在削弱测试",
}


@dataclass
class GateResult:
    ok: bool
    reasons: list[str]
    effective_loc: int
    file_count: int
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "reasons": self.reasons,
            "warnings": self.warnings,
            "effective_loc": self.effective_loc,
            "file_count": self.file_count,
        }


def warning_texts(warnings: list[str]) -> list[str]:
    """Human-readable lines for briefing / human_must_judge."""
    out: list[str] = []
    for raw in warnings:
        label = raw.split(":", 1)[-1] if raw.startswith("ci_cheat:") else raw
        out.append(WARN_ZH.get(label, raw))
    return out


def run_gate(diff: DiffSummary, *, max_loc: int = 400) -> GateResult:
    reasons: list[str] = []
    warnings: list[str] = []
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
    for label, pattern in CI_CHEAT_WARNINGS:
        if pattern.search(patch):
            warnings.append(f"ci_cheat:{label}")

    return GateResult(
        ok=len(reasons) == 0,
        reasons=reasons,
        warnings=warnings,
        effective_loc=loc,
        file_count=len(diff.files),
    )
