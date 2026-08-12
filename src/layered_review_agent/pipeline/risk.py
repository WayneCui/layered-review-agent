"""L3 risk classification from paths and keywords."""

from __future__ import annotations

import re
from dataclasses import dataclass

from layered_review_agent.git_source.diff import DiffSummary

R3_PATH = re.compile(
    r"(auth|oauth|permission|rbac|acl|payment|billing|stripe|paypal|"
    r"secret|credential|\.env|keystore|migration|migrate|"
    r"public.?api|openapi|webhook)",
    re.I,
)
R2_PATH = re.compile(
    r"(schema|model|entity|concurrent|lock|mutex|queue|"
    r"error.?handl|retry|transaction|dockerfile|compose|"
    r"requirements\.|package\.json|go\.mod|Cargo\.toml|pyproject)",
    re.I,
)
R0_ONLY = re.compile(
    r"(\.md$|\.txt$|\.json$|\.ya?ml$|\.lock$|\.svg$|\.png$|"
    r"prettier|eslint\.cache|LICENSE|CHANGELOG)",
    re.I,
)
FORMAT_HINT = re.compile(r"(format|prettier|eslint --fix|black|ruff format)", re.I)


@dataclass
class RiskResult:
    tier: str  # R0..R3
    reasons: list[str]
    route: str  # done | skim | deep

    def to_dict(self) -> dict:
        return {"tier": self.tier, "reasons": self.reasons, "route": self.route}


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

    if any(R2_PATH.search(f) for f in files):
        hits = [f for f in files if R2_PATH.search(f)]
        reasons.append("r2_path:" + ",".join(hits[:5]))
        return RiskResult(tier="R2", reasons=reasons, route="deep")

    # Lockfile / docs / format only
    if files and all(R0_ONLY.search(f) for f in files):
        reasons.append("docs_or_lockfile_only")
        return RiskResult(tier="R0", reasons=reasons, route="done")

    if FORMAT_HINT.search(diff.patch or "") and diff.effective_loc < 80:
        reasons.append("likely_format_only")
        return RiskResult(tier="R0", reasons=reasons, route="done")

    reasons.append("feature_or_refactor_default")
    return RiskResult(tier="R1", reasons=reasons, route="skim")
