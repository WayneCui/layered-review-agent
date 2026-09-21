"""Build a compact state object for Jev evaluations."""

from __future__ import annotations

from typing import Any

from layered_review_agent.git_source.diff import DiffSummary

_PATCH_CAP = 12_000


def build_state(
    diff: DiffSummary,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Files + subject + truncated patch. Optional extra keys (judge texts, etc.)."""
    patch = (diff.patch or "")[:_PATCH_CAP]
    state: dict[str, Any] = {
        "title": diff.title or "",
        "commit_subject": diff.commit_subject or "",
        "mode": diff.mode or "",
        "files": list(diff.files or [])[:40],
        "additions": int(diff.additions or 0),
        "deletions": int(diff.deletions or 0),
        "effective_loc": int(diff.effective_loc),
        "patch": patch,
        "patch_truncated": len(patch) < len(diff.patch or ""),
    }
    if extra:
        for key, value in extra.items():
            if key in state:
                continue
            state[key] = value
    return state
