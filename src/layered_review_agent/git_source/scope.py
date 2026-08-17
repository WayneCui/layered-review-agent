"""Change scope: dirty layers and resolved SHAs. Does not collect the patch."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import (
    GitSourceError,
    _numstat,
    _run_git,
    default_base_ref,
    resolve_ref,
    resolve_repo,
)


@dataclass
class ChangeScope:
    """Mechanical map of what is dirty. Never invents review judgments."""

    repository_root: str
    mode: str
    input_base: str
    input_head: str
    resolved_base_sha: str = ""
    resolved_head_sha: str = ""
    merge_base_sha: str = ""
    committed: list[str] = field(default_factory=list)
    staged: list[str] = field(default_factory=list)
    unstaged: list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "repository_root": self.repository_root,
            "mode": self.mode,
            "input": {"base": self.input_base, "head": self.input_head},
            "resolved": {
                "base_sha": self.resolved_base_sha,
                "head_sha": self.resolved_head_sha,
                "merge_base_sha": self.merge_base_sha,
            },
            "paths": {
                "committed": list(self.committed),
                "staged": list(self.staged),
                "unstaged": list(self.unstaged),
                "untracked": list(self.untracked),
            },
        }


def _safe_sha(repo: Path, ref: str) -> str:
    try:
        return resolve_ref(repo, ref)
    except GitSourceError:
        return ""


def _untracked(repo: Path) -> list[str]:
    out = _run_git(
        repo, "ls-files", "--others", "--exclude-standard", check=False
    )
    return [line.strip() for line in out.splitlines() if line.strip()]


def collect_change_scope(
    repo_path: str | Path,
    *,
    mode: str = "branch",
    base_ref: str | None = None,
    head_ref: str = "HEAD",
) -> ChangeScope:
    """Report committed / staged / unstaged / untracked plus resolved SHAs."""
    if mode not in ("branch", "dirty"):
        raise GitSourceError(f"invalid mode: {mode}")
    repo = resolve_repo(repo_path)
    if mode == "dirty":
        staged, _, _ = _numstat(repo, "--cached")
        unstaged, _, _ = _numstat(repo, "--")
        head_sha = _safe_sha(repo, "HEAD")
        return ChangeScope(
            repository_root=str(repo),
            mode=mode,
            input_base="WORKING_TREE",
            input_head="DIRTY",
            resolved_base_sha=head_sha,
            resolved_head_sha=head_sha,
            merge_base_sha=head_sha,
            staged=list(staged),
            unstaged=list(unstaged),
            untracked=_untracked(repo),
        )

    base = base_ref or default_base_ref(repo)
    head = head_ref or "HEAD"
    merge_base = _run_git(repo, "merge-base", base, head, check=False).strip()
    compare = merge_base or base
    committed, _, _ = _numstat(repo, f"{compare}...{head}")
    return ChangeScope(
        repository_root=str(repo),
        mode=mode,
        input_base=base,
        input_head=head,
        resolved_base_sha=_safe_sha(repo, base),
        resolved_head_sha=_safe_sha(repo, head),
        merge_base_sha=merge_base or _safe_sha(repo, compare),
        committed=list(committed),
        staged=_numstat(repo, "--cached")[0],
        unstaged=_numstat(repo, "--")[0],
        untracked=_untracked(repo),
    )
