"""List local branches and commits for import UI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import (
    GitSourceError,
    _run_git,
    default_base_ref,
    resolve_ref,
    resolve_repo,
)


@dataclass
class CommitInfo:
    sha: str
    short_sha: str
    subject: str
    author: str
    date: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "short_sha": self.short_sha,
            "subject": self.subject,
            "author": self.author,
            "date": self.date,
            "label": f"{self.short_sha} {self.subject} ({self.date})",
        }


def list_branches(repo_path: str | Path) -> list[str]:
    repo = resolve_repo(repo_path)
    out = _run_git(repo, "branch", "--format=%(refname:short)")
    branches = [ln.strip() for ln in out.splitlines() if ln.strip()]
    # Prefer putting default base first
    preferred = default_base_ref(repo)
    if preferred in branches:
        branches = [preferred] + [b for b in branches if b != preferred]
    return branches


def same_revision(repo_path: str | Path, left: str, right: str) -> bool:
    """True when two refs resolve to the same commit."""
    try:
        return resolve_ref(repo_path, left or "HEAD") == resolve_ref(
            repo_path, right or "HEAD"
        )
    except GitSourceError:
        return False


def list_commits(
    repo_path: str | Path,
    *,
    base_ref: str | None = None,
    head_ref: str = "HEAD",
    limit: int = 100,
    reverse: bool = False,
    history_if_same: bool = True,
) -> list[CommitInfo]:
    repo = resolve_repo(repo_path)
    base = base_ref or default_base_ref(repo)
    head = head_ref or "HEAD"
    # Ensure refs resolve
    _run_git(repo, "rev-parse", "--verify", base)
    _run_git(repo, "rev-parse", "--verify", head)
    fmt = "%H%x09%h%x09%s%x09%an%x09%ad"
    args = [
        "log",
        f"--max-count={max(1, min(limit, 500))}",
        f"--pretty=format:{fmt}",
        "--date=short",
    ]
    if reverse:
        args.append("--reverse")
    if history_if_same and same_revision(repo, base, head):
        # Only one branch / same tip: list that line's history (skip root).
        args.append("--min-parents=1")
        args.append(head)
    else:
        args.append(f"{base}..{head}")
    out = _run_git(repo, *args, check=False)
    commits: list[CommitInfo] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        sha, short, subject, author, date = parts[0], parts[1], parts[2], parts[3], parts[4]
        commits.append(
            CommitInfo(
                sha=sha,
                short_sha=short,
                subject=subject,
                author=author,
                date=date,
            )
        )
    return commits


def _message_and_spec(raw: str) -> tuple[str, str]:
    text = (raw or "").strip()
    if not text:
        return "", ""
    body = "\n".join(text.splitlines()[1:]).strip()
    return text, (text if body else "")


def commit_message_payload(repo_path: str | Path, sha: str) -> dict[str, str]:
    """Return full %B and spec (empty when the commit is subject-only)."""
    repo = resolve_repo(repo_path)
    raw = _run_git(repo, "log", "-1", "--pretty=%B", sha, check=False)
    full, spec = _message_and_spec(raw)
    return {"sha": sha, "full": full, "spec": spec}


def spec_from_commit_message(repo_path: str | Path, sha: str) -> str:
    """Full commit message if it has a body; empty when subject-only."""
    return commit_message_payload(repo_path, sha)["spec"]


def commit_parent(repo_path: str | Path, sha: str) -> str:
    """First parent of commit; fails for root commit."""
    repo = resolve_repo(repo_path)
    parent = _run_git(repo, "rev-parse", f"{sha}^", check=False).strip()
    if not parent:
        raise GitSourceError(f"cannot resolve parent of {sha} (root commit?)")
    return parent
