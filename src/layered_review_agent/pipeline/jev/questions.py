"""Jev question defs (English — Jev's primary training language)."""

from __future__ import annotations

from typing import Any

RISK_QUESTIONS: dict[str, Any] = {
    "tier": {
        "type": "choice",
        "instructions": (
            "Given `files`, `commit_subject`, and `patch`, what risk tier "
            "does this change warrant?"
        ),
        "criteria": {
            "R0": (
                "Lockfiles, formatting-only, generated assets, or empty — "
                "safe to auto-complete after gate."
            ),
            "R1": (
                "Normal feature/refactor or prose docs — skim then knowledge "
                "confirm is enough."
            ),
            "R2": (
                "Schema/models, infrastructure, concurrency, or other "
                "meaningful structural risk — needs human deep review."
            ),
            "R3": (
                "Auth, payments, secrets, migrations, or public API trust "
                "boundaries — highest attention."
            ),
        },
    },
    "touches_auth": {
        "type": "noul",
        "instructions": (
            "Does this change touch authentication, authorization, sessions, "
            "or credential handling?"
        ),
        "criteria": {
            "true": "Auth or credential boundaries are in the diff.",
            "false": "No auth/credential boundary is affected.",
        },
    },
    "user_facing": {
        "type": "noul",
        "instructions": (
            "If this change is wrong, would a user-facing capability break "
            "(behavior, performance, or presentation)?"
        ),
    },
    "format_only": {
        "type": "noul",
        "instructions": (
            "Is this change formatting/whitespace/lockfile/generated assets "
            "only, with no behavior change?"
        ),
    },
}

SEVERITY_CRITERIA = [
    "Suggestion: style or optional improvement; safe to skip.",
    "Warning: concrete risk or measurable regression; reviewer should decide.",
    "Critical: exploitable, outage-prone, or production-safety issue.",
]


def judge_item_questions(item_id: str, text: str) -> dict[str, Any]:
    """Three questions for one human_must_judge item."""
    return {
        f"sev_{item_id}": {
            "type": "score",
            "instructions": (
                f"How severe is this review judgment about the change in "
                f"`patch` / `files`?\nJudgment: {text}"
            ),
            "criteria": list(SEVERITY_CRITERIA),
        },
        f"nit_{item_id}": {
            "type": "noul",
            "instructions": (
                f"Is this judgment a style/naming nitpick rather than a "
                f"concrete risk?\nJudgment: {text}"
            ),
        },
        f"theory_{item_id}": {
            "type": "noul",
            "instructions": (
                f"Is this judgment a theoretical risk on unchanged code that "
                f"this diff does not touch?\nJudgment: {text}"
            ),
        },
    }


def still_present_question(item_id: str, text: str) -> dict[str, Any]:
    return {
        f"still_{item_id}": {
            "type": "noul",
            "instructions": (
                "Does the current `patch` still exhibit the issue described "
                f"by this previous review judgment?\nJudgment: {text}"
            ),
            "criteria": {
                "true": "The issue is still visible in the current diff.",
                "false": "The issue appears fixed or no longer present.",
            },
        }
    }
