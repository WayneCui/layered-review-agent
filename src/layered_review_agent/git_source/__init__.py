"""Public API for git_source package."""

from layered_review_agent.git_source.diff import (
    DiffSummary,
    GitSourceError,
    collect_diff,
    default_base_ref,
    extract_added_symbols,
    extract_removed_symbols,
    repo_identity,
    resolve_ref,
    resolve_repo,
    suggest_auto_import,
)
from layered_review_agent.git_source.hunks import (
    DiffHunk,
    backfill_hunk_ids,
    coerce_hunk_id,
    format_hunks_for_prompt,
    hunk_locations,
    parse_hunks,
)
from layered_review_agent.git_source.refs import (
    CommitInfo,
    commit_message_payload,
    commit_parent,
    list_branches,
    list_commits,
    same_revision,
    spec_from_commit_message,
)
from layered_review_agent.git_source.scope import ChangeScope, collect_change_scope

__all__ = [
    "ChangeScope",
    "CommitInfo",
    "DiffHunk",
    "DiffSummary",
    "GitSourceError",
    "backfill_hunk_ids",
    "coerce_hunk_id",
    "collect_change_scope",
    "collect_diff",
    "commit_message_payload",
    "commit_parent",
    "default_base_ref",
    "extract_added_symbols",
    "extract_removed_symbols",
    "format_hunks_for_prompt",
    "hunk_locations",
    "list_branches",
    "list_commits",
    "parse_hunks",
    "repo_identity",
    "resolve_ref",
    "resolve_repo",
    "same_revision",
    "spec_from_commit_message",
    "suggest_auto_import",
]
