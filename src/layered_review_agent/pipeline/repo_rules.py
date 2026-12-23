"""Standing rules from the reviewed repo. Extract clauses; do not invent checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.soft_fail import attempt

_MAX_FILE = 80_000
_MAX_CLAUSES = 12
_MAX_CLAUSE = 360
_MAX_INVARIANT_ONLY = 4
_MAX_EXTRA_GLOB = 8

DEFAULT_RULE_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    "ARCHITECTURE.md",
    "CONTRIBUTING.md",
    "docs/ARCHITECTURE.md",
    "docs/defensive-patterns.md",
    "docs/testing.md",
)
DEFAULT_GLOBS = (
    ".cursor/rules/*.mdc",
    ".cursor/rules/*.md",
)

_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
_INVARIANT = re.compile(
    r"不变量|不得|禁止|必须|MUST NOT|MUST\b|Never |Don't |Do not |不做|不要",
    re.IGNORECASE,
)
_FRONT = re.compile(r"^---\n.*?\n---\n", re.DOTALL)
_STANDING = frozenset(
    {"AGENTS.md", "CLAUDE.md", "ARCHITECTURE.md", "CONTRIBUTING.md"}
)

_LAYER_LABEL = {"tool": "工具/组织规则", "repo": "仓库规则"}


@dataclass
class RepoRules:
    """Mechanical excerpts from standing repo docs. Failures never block review."""

    sources: list[dict[str, Any]] = field(default_factory=list)
    clauses: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "sources": list(self.sources),
            "clauses": list(self.clauses),
            "notes": list(self.notes),
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }

    def prompt_block(self) -> str:
        if self.skipped or not self.clauses:
            return ""
        by_layer: dict[str, list[dict[str, Any]]] = {"tool": [], "repo": []}
        for c in self.clauses:
            layer = c.get("layer") if c.get("layer") in by_layer else "repo"
            by_layer[str(layer)].append(c)
        lines = [
            "规则摘录（机械匹配，不是完整清单；按层分区，不要跨层发明条款）："
        ]
        for layer in ("tool", "repo"):
            rows = by_layer[layer]
            if not rows:
                continue
            lines.append(f"【{_LAYER_LABEL[layer]}】")
            for c in rows:
                heading = c.get("heading") or ""
                src = c.get("source") or ""
                text = c.get("text") or ""
                lines.append(f"- [{src} / {heading}] {text}")
        lines.append("只核对本层已摘条款；不要发明仓库没有写过的规则。")
        return "\n".join(lines)

    def judge_items(self) -> list[str]:
        items: list[str] = []
        for c in self.clauses:
            if c.get("why") == "path_hit":
                src = c.get("source") or "仓规"
                heading = c.get("heading") or "规则"
                layer = c.get("layer") or "repo"
                tag = "工具规则" if layer == "tool" else "仓规"
                items.append(f"对照{tag} {src}「{heading}」是否仍成立。")
            if len(items) >= 3:
                break
        return items

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> RepoRules:
        data = raw or {}
        return cls(
            sources=list(data.get("sources") or []),
            clauses=list(data.get("clauses") or []),
            notes=list(data.get("notes") or []),
            skipped=bool(data.get("skipped")),
            reason=str(data.get("reason") or ""),
            error=str(data.get("error") or ""),
        )


def _stems(files: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in files:
        p = Path(raw)
        for token in (raw.lower(), p.name.lower(), p.stem.lower()):
            if len(token) < 4 or token in seen:
                continue
            seen.add(token)
            out.append(token)
    return out


def _strip_frontmatter(text: str) -> str:
    return _FRONT.sub("", text, count=1)


def _candidate_paths(
    repo: Path, extra: list[str]
) -> list[tuple[Path, str]]:
    """Return (path, layer) where layer is tool|repo."""
    found: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def add(path: Path, layer: str) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            return
        if resolved in seen or not resolved.is_file():
            return
        try:
            resolved.relative_to(repo)
        except ValueError:
            return
        seen.add(resolved)
        found.append((resolved, layer))

    for rel in DEFAULT_RULE_FILES:
        add(repo / rel, "repo")
    for pattern in DEFAULT_GLOBS:
        for hit in sorted(repo.glob(pattern))[:_MAX_EXTRA_GLOB]:
            add(hit, "repo")
    for rel in extra:
        rel = (rel or "").strip()
        if not rel:
            continue
        if any(ch in rel for ch in "*?["):
            for hit in sorted(repo.glob(rel))[:_MAX_EXTRA_GLOB]:
                add(hit, "tool")
        else:
            add(repo / rel, "tool")
    return found


def _chunks(section: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    for line in section.splitlines():
        if _BULLET.match(line):
            if buf:
                parts.append(" ".join(buf).strip())
            buf = [line.strip()]
            continue
        if not line.strip():
            if buf:
                parts.append(" ".join(buf).strip())
                buf = []
            continue
        buf.append(line.strip())
    if buf:
        parts.append(" ".join(buf).strip())
    return [p for p in parts if len(p) >= 12]


def _sections(text: str) -> list[tuple[str, str]]:
    heading = "(root)"
    buf: list[str] = []
    out: list[tuple[str, str]] = []
    for line in text.splitlines():
        m = _HEADING.match(line)
        if m:
            if buf:
                out.append((heading, "\n".join(buf)))
            heading = m.group(2).strip()
            buf = []
            continue
        buf.append(line)
    if buf:
        out.append((heading, "\n".join(buf)))
    return out


def _clip(text: str) -> str:
    t = " ".join(text.split())
    if len(t) <= _MAX_CLAUSE:
        return t
    return t[: _MAX_CLAUSE - 1] + "…"


def load_repo_rules(
    diff: DiffSummary,
    *,
    extra_paths: list[str] | None = None,
) -> RepoRules:
    """Read standing rule files and keep clauses that name changed paths."""
    repo = Path(diff.repo_path)
    if not repo.is_dir():
        return RepoRules(skipped=True, reason="repo_missing")
    stems = _stems(list(diff.files or []))
    paths, list_error = attempt(
        lambda: _candidate_paths(repo, list(extra_paths or []))
    )
    if list_error is not None:
        return RepoRules(
            skipped=True, reason="list_failed", error=str(list_error)[:200]
        )
    assert paths is not None
    if not paths:
        return RepoRules(notes=["未发现 AGENTS.md / ARCHITECTURE.md 等仓规文件。"])

    sources: list[dict[str, Any]] = []
    path_hits: list[dict[str, Any]] = []
    invariants: list[dict[str, Any]] = []
    for path, layer in paths:
        rel = str(path.relative_to(repo))
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")[:_MAX_FILE]
        except OSError as exc:
            sources.append(
                {"path": rel, "ok": False, "error": str(exc)[:80], "layer": layer}
            )
            continue
        text = _strip_frontmatter(raw)
        sources.append(
            {"path": rel, "ok": True, "chars": len(text), "layer": layer}
        )
        for heading, body in _sections(text):
            for chunk in _chunks(body):
                low = chunk.lower()
                hit = next((s for s in stems if s in low or s in heading.lower()), "")
                if hit:
                    path_hits.append(
                        {
                            "source": rel,
                            "heading": heading,
                            "text": _clip(chunk),
                            "why": "path_hit",
                            "matched": hit,
                            "layer": layer,
                        }
                    )
                elif _INVARIANT.search(chunk) and Path(rel).name in _STANDING:
                    invariants.append(
                        {
                            "source": rel,
                            "heading": heading,
                            "text": _clip(chunk),
                            "why": "invariant",
                            "matched": "",
                            "layer": layer,
                        }
                    )

    clauses: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in path_hits + invariants[:_MAX_INVARIANT_ONLY]:
        key = row["source"] + "|" + row["text"]
        if key in seen:
            continue
        seen.add(key)
        clauses.append(row)
        if len(clauses) >= _MAX_CLAUSES:
            break

    notes = []
    if not clauses:
        notes.append("仓规文件存在，但没有条款点名本次变更路径。")
    return RepoRules(sources=sources, clauses=clauses, notes=notes)
