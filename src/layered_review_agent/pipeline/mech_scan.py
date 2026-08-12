"""Mechanical scan: duplicate helpers and suspicious API usage hints."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols


@dataclass
class MechFindings:
    duplicate_helpers: list[dict]
    suspicious_calls: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "duplicate_helpers": self.duplicate_helpers,
            "suspicious_calls": self.suspicious_calls,
            "notes": self.notes,
        }


_CALL = re.compile(r"^\+.*?\b([A-Za-z_][A-Za-z0-9_]{2,})\s*\(", re.M)


def _rg_count(repo: Path, symbol: str) -> int:
    try:
        proc = subprocess.run(
            ["rg", "-l", "--glob", "!**/.git/**", rf"\b{re.escape(symbol)}\b", str(repo)],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        # fall back to git grep
        proc = subprocess.run(
            ["git", "-C", str(repo), "grep", "-l", "-E", rf"\b{symbol}\b"],
            capture_output=True,
            text=True,
            check=False,
        )
    files = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    return len(files)


def run_mech_scan(diff: DiffSummary) -> MechFindings:
    symbols = extract_added_symbols(diff.patch or "")
    duplicates: list[dict] = []
    for sym in symbols[:30]:
        # Skip very generic names
        if sym.lower() in {"main", "init", "test", "run", "get", "set", "data"}:
            continue
        count = _rg_count(diff.repo_path, sym)
        # Symbol appears in many files already → possible reimplementation
        if count >= 3:
            duplicates.append({"symbol": sym, "existing_files": count})

    suspicious: list[str] = []
    for m in _CALL.finditer(diff.patch or ""):
        name = m.group(1)
        if name.endswith("Async") or name.startswith("deprecated"):
            suspicious.append(name)
    # unique preserve order
    seen: set[str] = set()
    uniq_sus: list[str] = []
    for s in suspicious:
        if s not in seen:
            seen.add(s)
            uniq_sus.append(s)

    notes: list[str] = []
    if not symbols:
        notes.append("未在 patch 中检测到新增函数/方法定义")
    return MechFindings(
        duplicate_helpers=duplicates,
        suspicious_calls=uniq_sus[:20],
        notes=notes,
    )
