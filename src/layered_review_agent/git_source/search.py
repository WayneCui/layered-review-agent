"""Search a git working tree for regex matches. No LLM."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from layered_review_agent.soft_fail import call_or_default

_TIMEOUT = 5.0
_MAX_FILES = 40


def list_matching_files(
    repo: Path,
    pattern: str,
    *,
    max_files: int = _MAX_FILES,
) -> list[str]:
    """Repo-relative paths whose contents match ``pattern``. Never raises."""
    if not repo or not pattern:
        return []
    root = Path(repo)
    raw = call_or_default(
        lambda: _rg(root, pattern) or _git_grep(root, pattern),
        lambda _exc: [],
    )
    out: list[str] = []
    seen: set[str] = set()
    for line in raw:
        rel = _rel(root, line)
        if not rel or rel in seen:
            continue
        seen.add(rel)
        out.append(rel)
        if len(out) >= max_files:
            break
    return out


def count_files(repo: Path, pattern: str) -> int:
    return len(list_matching_files(repo, pattern))


def sample_files(repo: Path, pattern: str, *, limit: int = 5) -> list[str]:
    return list_matching_files(repo, pattern, max_files=limit)


def _rg(root: Path, pattern: str) -> list[str] | None:
    try:
        proc = subprocess.run(
            [
                "rg",
                "-l",
                "--glob",
                "!**/.git/**",
                "-e",
                pattern,
                str(root),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1):
        return []
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _git_grep(root: Path, pattern: str) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "grep", "-l", "-I", "-E", pattern],
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if proc.returncode not in (0, 1):
        return []
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _rel(root: Path, raw: str) -> str:
    p = Path(raw.strip())
    try:
        if p.is_absolute():
            return str(p.resolve().relative_to(root.resolve()))
    except ValueError:
        return raw.strip()
    return str(p).replace("\\", "/")


def definition_pattern(symbol: str) -> str:
    """Regex: def/function/fn/class/fun or Java-like ``Type name(``."""
    name = re.escape(symbol)
    return (
        rf"(def|function|fn|class|interface|enum|fun)\s+{name}\b"
        rf"|(?:public|protected|private|static|final|default|abstract|"
        rf"synchronized|native|void|[\w.]+(?:<[^>\n]+>)?)\s+{name}\s*\("
    )
