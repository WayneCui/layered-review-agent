"""Public API for git_source package."""

from layered_review_agent.git_source.diff import (
    DiffSummary,
    GitSourceError,
    collect_diff,
    default_base_ref,
    extract_added_symbols,
    resolve_repo,
)
from layered_review_agent.git_source.refs import (
    CommitInfo,
    commit_parent,
    list_branches,
    list_commits,
)

__all__ = [
    "CommitInfo",
    "DiffSummary",
    "GitSourceError",
    "collect_diff",
    "commit_parent",
    "default_base_ref",
    "extract_added_symbols",
    "list_branches",
    "list_commits",
    "resolve_repo",
]
