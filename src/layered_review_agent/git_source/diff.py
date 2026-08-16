"""Read local git repos: resolve paths, diffs, and loc stats."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class GitSourceError(RuntimeError):
    pass


@dataclass
class DiffSummary:
    repo_path: Path
    repo_name: str
    base_ref: str
    head_ref: str
    mode: str
    title: str
    files: list[str] = field(default_factory=list)
    additions: int = 0
    deletions: int = 0
    patch: str = ""
    commit_subject: str = ""

    @property
    def effective_loc(self) -> int:
        return self.additions + self.deletions

    def to_stats(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "file_count": len(self.files),
            "additions": self.additions,
            "deletions": self.deletions,
            "effective_loc": self.effective_loc,
            "commit_subject": self.commit_subject,
        }


def _run_git(repo: Path, *args: str, check: bool = True) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitSourceError("git executable not found") from exc
    if check and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise GitSourceError(err or f"git {' '.join(args)} failed")
    return proc.stdout


def resolve_repo(path: str | Path) -> Path:
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise GitSourceError(f"path does not exist: {p}")
    # Find git root
    try:
        root = _run_git(p if p.is_dir() else p.parent, "rev-parse", "--show-toplevel")
    except GitSourceError as exc:
        raise GitSourceError(f"not a git repository: {p}") from exc
    return Path(root.strip())


def repo_identity(path: str | Path) -> str:
    """Stable key for comparing two repo path strings.

    Prefers git toplevel. Falls back to expanduser+resolve, then the raw text.
    """
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        return str(resolve_repo(text))
    except GitSourceError:
        try:
            return str(Path(text).expanduser().resolve())
        except OSError:
            return text


def default_base_ref(repo: Path) -> str:
    for candidate in ("main", "master"):
        out = _run_git(
            repo, "rev-parse", "--verify", f"refs/heads/{candidate}", check=False
        )
        if out.strip():
            return candidate
    # fall back to remote HEAD or empty tree
    remote = _run_git(repo, "rev-parse", "--abbrev-ref", "origin/HEAD", check=False)
    if remote.strip():
        # origin/HEAD -> origin/main
        name = remote.strip().split("/")[-1]
        if name:
            return name
    return "HEAD~1"


def _numstat(repo: Path, *diff_args: str) -> tuple[list[str], int, int]:
    out = _run_git(repo, "diff", "--numstat", *diff_args, check=False)
    files: list[str] = []
    adds = 0
    dels = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a, d, path = parts[0], parts[1], parts[2]
        if a == "-" or d == "-":
            # binary
            files.append(path)
            continue
        files.append(path)
        adds += int(a)
        dels += int(d)
    return files, adds, dels


def collect_diff(
    repo_path: str | Path,
    *,
    mode: str = "branch",
    base_ref: str | None = None,
    head_ref: str = "HEAD",
) -> DiffSummary:
    if mode not in ("branch", "dirty"):
        raise GitSourceError(f"invalid mode: {mode}")
    repo = resolve_repo(repo_path)
    name = repo.name

    if mode == "dirty":
        files_u, adds_u, dels_u = _numstat(repo, "--")
        files_s, adds_s, dels_s = _numstat(repo, "--cached")
        # Combined unique files; sum stats (overlap possible for same file staged+unstaged)
        files = sorted(set(files_u) | set(files_s))
        adds = adds_u + adds_s
        dels = dels_u + dels_s
        patch_u = _run_git(repo, "diff", "--", check=False)
        patch_s = _run_git(repo, "diff", "--cached", check=False)
        patch = ""
        if patch_s.strip():
            patch += "# staged\n" + patch_s
        if patch_u.strip():
            patch += "# unstaged\n" + patch_u
        subject = "Uncommitted local changes"
        base = "WORKING_TREE"
        head = "DIRTY"
        title = f"{name}: dirty working tree ({len(files)} files)"
    else:
        base = base_ref or default_base_ref(repo)
        head = head_ref or "HEAD"
        # Prefer merge-base for accurate PR-like diff
        merge_base = _run_git(repo, "merge-base", base, head, check=False).strip()
        compare = merge_base or base
        files, adds, dels = _numstat(repo, f"{compare}...{head}")
        patch = _run_git(repo, "diff", f"{compare}...{head}", check=False)
        subject = _run_git(
            repo, "log", "-1", "--pretty=%s", head, check=False
        ).strip()
        title = subject or f"{name}: {base}...{head}"

    return DiffSummary(
        repo_path=repo,
        repo_name=name,
        base_ref=base,
        head_ref=head,
        mode=mode,
        title=title[:200],
        files=files,
        additions=adds,
        deletions=dels,
        patch=patch,
        commit_subject=subject,
    )


def resolve_ref(repo_path: str | Path, ref: str) -> str:
    """Resolve a ref to a commit SHA. Raises GitSourceError if unknown."""
    repo = resolve_repo(repo_path)
    out = _run_git(repo, "rev-parse", "--verify", ref)
    sha = out.strip()
    if not sha:
        raise GitSourceError(f"unknown ref: {ref}")
    return sha


def suggest_auto_import(repo_path: str | Path) -> DiffSummary | None:
    """Pick the current review unit: dirty if uncommitted, else default-base…HEAD.

    Returns None when the working tree is clean and the branch has no commits
    ahead of the default base. Does not create a card.
    """
    dirty = collect_diff(repo_path, mode="dirty")
    if dirty.files:
        return dirty
    branch = collect_diff(repo_path, mode="branch")
    if branch.files:
        return branch
    return None


_DEF_BODY = (
    r"(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|"
    r"(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\(|"
    r"def\s+(\w+)\s*\(|"
    r"fn\s+(\w+)\s*[<(])"
)
_DEF_ADDED = re.compile(r"^\+\s*" + _DEF_BODY, re.MULTILINE)
_DEF_REMOVED = re.compile(r"^-\s*" + _DEF_BODY, re.MULTILINE)


def extract_added_symbols(patch: str) -> list[str]:
    return _names(_DEF_ADDED, patch)


def extract_removed_symbols(patch: str) -> list[str]:
    """Function/method names on deleted ``-`` lines (not ``---`` headers)."""
    return _names(_DEF_REMOVED, patch)


def _names(regex: re.Pattern[str], patch: str) -> list[str]:
    names: list[str] = []
    for m in regex.finditer(patch or ""):
        name = next((g for g in m.groups() if g), None)
        if name and name not in names:
            names.append(name)
    return names
