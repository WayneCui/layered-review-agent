"""Test-file hits for each critical-path step. Mechanical, no CI, no LLM."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.git_source.hunks import DiffHunk, parse_hunks
from layered_review_agent.git_source.search import list_matching_files
from layered_review_agent.soft_fail import call_or_default

_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|_test\.\w+$|\.spec\.\w+$|\.test\.\w+$",
    re.IGNORECASE,
)
_DEF = re.compile(r"(?:def|function|fn|class|fun)\s+(\w+)")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_HAPPY = re.compile(r"happy|basic|smoke", re.IGNORECASE)
_ERROR = re.compile(r"error|fail|raise|exception|catch", re.IGNORECASE)

STATUS_ZH = {
    "hit": "有测试",
    "miss": "无测试",
    "happy_path_only": "仅 happy-path",
}

TRUST = {
    "mechanical": ["risk_reasons", "mech_findings", "path_coverage", "repo_rules", "scope"],
    "llm": ["attention_summary", "critical_path", "author_quiz", "failure_story"],
    "human": ["human_must_judge"],
}


def attach_path_coverage(packet: dict[str, Any], diff: DiffSummary) -> dict[str, Any]:
    """Fill ``path_coverage`` + ``trust``. Never raises."""
    packet["path_coverage"] = call_or_default(
        lambda: _cover(packet, diff),
        lambda _exc: [],
    )
    packet["trust"] = dict(TRUST)
    return packet


def _cover(packet: dict[str, Any], diff: DiffSummary) -> list[dict[str, Any]]:
    steps = [str(s) for s in (packet.get("critical_path") or [])]
    anchors = list(packet.get("critical_path_anchors") or [])
    hunks = {h.hunk_id: h for h in parse_hunks(diff.patch or "")}
    repo = diff.repo_path
    out: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        anchor = anchors[i] if i < len(anchors) and isinstance(anchors[i], dict) else {}
        hid = str(anchor.get("hunk_id") or "") or None
        hunk = hunks.get(hid) if hid else None
        symbol, path = _symbol_and_path(step, hunk)
        tests = _test_hits(repo, symbol) if symbol else []
        status = _classify(tests, repo)
        row: dict[str, Any] = {
            "step": step,
            "status": status,
            "status_zh": STATUS_ZH[status],
            "tests": tests[:8],
        }
        if hid:
            row["hunk_id"] = hid
        if symbol:
            row["symbol"] = symbol
        if path:
            row["path"] = path
        out.append(row)
    return out


def _symbol_and_path(step: str, hunk: DiffHunk | None) -> tuple[str | None, str | None]:
    path = hunk.path if hunk else None
    blob = ""
    if hunk:
        blob = f"{hunk.header}\n{hunk.preview}"
    m = _DEF.search(blob)
    if m:
        return m.group(1), path
    idents = [t for t in _IDENT.findall(step) if t.lower() not in {"http", "json", "this"}]
    if idents:
        return idents[0], path
    if path:
        stem = Path(path).stem
        if stem and stem.lower() not in {"index", "init", "mod"}:
            return stem, path
    return None, path


def _test_hits(repo: Path, symbol: str) -> list[str]:
    files = list_matching_files(repo, rf"\b{re.escape(symbol)}\b")
    return [f for f in files if _TEST_PATH.search(f.replace("\\", "/"))]


def _classify(tests: list[str], repo: Path) -> str:
    if not tests:
        return "miss"
    only_happy = True
    for rel in tests:
        name_h, name_e = bool(_HAPPY.search(rel)), bool(_ERROR.search(rel))
        text = _read_head(repo, rel)
        body_h, body_e = bool(_HAPPY.search(text)), bool(_ERROR.search(text))
        if name_e or body_e:
            return "hit"
        if not (name_h or body_h):
            only_happy = False
    return "happy_path_only" if only_happy else "hit"


def _read_head(repo: Path, rel: str) -> str:
    try:
        return (Path(repo) / rel).read_text(encoding="utf-8", errors="ignore")[:4000]
    except OSError:
        return ""
