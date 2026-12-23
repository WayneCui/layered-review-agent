"""L3 risk classification from paths and keywords."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary

R3_PATH = re.compile(
    r"(auth|oauth|permission|rbac|acl|payment|billing|stripe|paypal|"
    r"secret|credential|\.env|keystore|migration|migrate|"
    r"public.?api|openapi|webhook)",
    re.IGNORECASE,
)
R2_PATH = re.compile(
    r"(schema|model|entity|concurrent|lock|mutex|queue|"
    r"error.?handl|retry|transaction|dockerfile|compose|"
    r"requirements\.|package\.json|go\.mod|Cargo\.toml|pyproject)",
    re.IGNORECASE,
)
R0_ONLY = re.compile(
    r"(\.lock$|package-lock\.json$|pnpm-lock\.yaml$|yarn\.lock$|"
    r"Cargo\.lock$|poetry\.lock$|\.svg$|\.png$|\.jpg$|"
    r"prettier|eslint\.cache|LICENSE|CHANGELOG)",
    re.IGNORECASE,
)
PROSE_ONLY = re.compile(r"(\.md$|\.rst$|\.txt$|\.adoc$)", re.IGNORECASE)
FORMAT_HINT = re.compile(r"(format|prettier|eslint --fix|black|ruff format)", re.IGNORECASE)


@dataclass
class RiskResult:
    tier: str  # R0..R3
    reasons: list[str]
    route: str  # done | skim | deep
    jev: dict[str, Any] | None = field(default=None)

    def to_dict(self) -> dict:
        out: dict[str, Any] = {
            "tier": self.tier,
            "reasons": self.reasons,
            "route": self.route,
        }
        if self.jev is not None:
            out["jev"] = self.jev
        return out


def classify_risk(diff: DiffSummary) -> RiskResult:
    reasons: list[str] = []
    files = diff.files
    joined = "\n".join(files) + "\n" + (diff.commit_subject or "")

    if not files:
        return RiskResult(tier="R0", reasons=["empty"], route="done")

    if any(R3_PATH.search(f) for f in files) or R3_PATH.search(joined):
        hits = [f for f in files if R3_PATH.search(f)]
        reasons.append("r3_path:" + ",".join(hits[:5]))
        return RiskResult(tier="R3", reasons=reasons, route="deep")

    # Lockfile / generated asset / license only — before R2 so "*lock*" paths stay R0
    if files and all(R0_ONLY.search(f) for f in files):
        reasons.append("lockfile_or_asset_only")
        return RiskResult(tier="R0", reasons=reasons, route="done")

    # Markdown / prose is a public contract — skim, do not auto-complete
    if (
        files
        and all(PROSE_ONLY.search(f) or R0_ONLY.search(f) for f in files)
        and any(PROSE_ONLY.search(f) for f in files)
    ):
        reasons.append("prose_needs_semantic_review")
        return RiskResult(tier="R1", reasons=reasons, route="skim")

    if any(R2_PATH.search(f) for f in files):
        hits = [f for f in files if R2_PATH.search(f)]
        reasons.append("r2_path:" + ",".join(hits[:5]))
        return RiskResult(tier="R2", reasons=reasons, route="deep")

    if FORMAT_HINT.search(diff.patch or "") and diff.effective_loc < 80:
        reasons.append("likely_format_only")
        return RiskResult(tier="R0", reasons=reasons, route="done")

    reasons.append("feature_or_refactor_default")
    return RiskResult(tier="R1", reasons=reasons, route="skim")
