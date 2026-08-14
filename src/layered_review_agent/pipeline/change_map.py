"""Diff-scoped change location map: who uses this, what changed, what it calls.

Mechanical only. Not a full-repo C4 diagram.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings

_MAX_CHANGED = 8
_MAX_UP = 6
_MAX_DOWN = 6
_MAX_EDGES = 16


@dataclass
class ChangeMap:
    mermaid: str = ""
    upstream: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    downstream: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mermaid": self.mermaid,
            "upstream": self.upstream,
            "changed": self.changed,
            "downstream": self.downstream,
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_change_map(diff: DiffSummary, mech: MechFindings) -> ChangeMap:
    """Never raises."""
    try:
        return _build(diff, mech)
    except Exception as exc:  # noqa: BLE001 — must not block L4
        return ChangeMap(skipped=True, reason="build_failed", error=str(exc)[:200])


def _build(diff: DiffSummary, mech: MechFindings) -> ChangeMap:
    changed_files = [str(p) for p in (diff.files or []) if str(p).strip()]
    changed = changed_files[:_MAX_CHANGED]
    changed_set = set(changed_files)
    if not changed:
        return ChangeMap(skipped=True, reason="no_files", notes=["没有变更文件"])

    upstream = _unique(
        [
            f
            for row in (mech.blast_radius or [])
            for f in (row.get("sample_files") or [])
            if f not in changed_set
        ],
        _MAX_UP,
    )
    downstream = _unique(
        [str(u.get("module") or "") for u in (mech.unresolved_imports or [])]
        + [str(u.get("symbol") or "") for u in (mech.unresolved_calls or [])],
        _MAX_DOWN,
    )
    notes = ["只画 diff 一跳邻居，不是全仓架构。"]
    extra = len(changed_files) - len(changed)
    if extra > 0:
        notes.append(f"变更文件只显示 {_MAX_CHANGED} 个，另有 {extra} 个未画出。")
    mermaid = _to_mermaid(upstream, changed, downstream)
    return ChangeMap(
        mermaid=mermaid,
        upstream=upstream,
        changed=changed,
        downstream=downstream,
        notes=notes,
    )


def _unique(items: list[str], limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = str(raw or "").strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def _short(path: str) -> str:
    p = Path(path)
    if p.name and p.parent.name and p.parent.name not in (".", ""):
        return f"{p.parent.name}/{p.name}"
    return p.name or path


def _esc(text: str) -> str:
    return text.replace('"', "'").replace("\n", " ").replace("]", ")")[:56]


def _to_mermaid(upstream: list[str], changed: list[str], downstream: list[str]) -> str:
    lines = ["flowchart TB"]
    nodes: dict[str, str] = {}
    n = 0

    def add(prefix: str, items: list[str], title: str) -> list[str]:
        nonlocal n
        ids: list[str] = []
        if not items:
            return ids
        lines.append(f'  subgraph {prefix}["{title}"]')
        for item in items:
            nid = f"{prefix}{n}"
            n += 1
            nodes[nid] = item
            lines.append(f'    {nid}["{_esc(_short(item))}"]')
            ids.append(nid)
        lines.append("  end")
        return ids

    up_ids = add("up", upstream, "谁在用")
    ch_ids = add("ch", changed, "本次改动")
    dn_ids = add("dn", downstream, "它依赖")
    edges = 0
    targets = ch_ids[:3] if len(ch_ids) > 3 else ch_ids
    for u in up_ids:
        for c in targets:
            if edges >= _MAX_EDGES:
                break
            lines.append(f"  {u} --> {c}")
            edges += 1
        if edges >= _MAX_EDGES:
            break
    for c in ch_ids[:3]:
        for d in dn_ids:
            if edges >= _MAX_EDGES:
                break
            lines.append(f"  {c} --> {d}")
            edges += 1
        if edges >= _MAX_EDGES:
            break
    return "\n".join(lines)
