"""Diff-scoped change location map: who uses this, what changed, what it calls.

Mechanical only. Not a full-repo C4 diagram.
One-hop neighbors plus inbound HTTP/MQ/job handlers; mid-layers omitted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.read_guide import EntryAnchor, find_entry_anchors

_MAX_CHANGED = 8
_MAX_UP = 6
_MAX_DOWN = 6
_MAX_ENTRIES = 8
_MAX_EDGES = 36


@dataclass
class ChangeMap:
    mermaid: str = ""
    entries: list[str] = field(default_factory=list)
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
            "entries": self.entries,
            "upstream": self.upstream,
            "changed": self.changed,
            "downstream": self.downstream,
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_change_map(
    diff: DiffSummary,
    mech: MechFindings,
    entries: list[EntryAnchor] | list[dict[str, Any]] | None = None,
) -> ChangeMap:
    """Never raises."""
    try:
        return _build(diff, mech, entries)
    except Exception as exc:  # noqa: BLE001 — must not block L4
        return ChangeMap(skipped=True, reason="build_failed", error=str(exc)[:200])


def _build(
    diff: DiffSummary,
    mech: MechFindings,
    entries: list[EntryAnchor] | list[dict[str, Any]] | None,
) -> ChangeMap:
    changed_files = [str(p) for p in (diff.files or []) if str(p).strip()]
    changed = changed_files[:_MAX_CHANGED]
    changed_set = set(changed_files)
    if not changed:
        return ChangeMap(skipped=True, reason="no_files", notes=["没有变更文件"])

    anchors = _coerce_entries(entries, diff, mech)
    entry_labels = _unique([a.label() for a in anchors], _MAX_ENTRIES)
    entry_paths = {a.path for a in anchors}
    upstream = _unique(
        [
            f
            for row in (mech.blast_radius or [])
            for f in (row.get("sample_files") or [])
            if f not in changed_set and f not in entry_paths
        ],
        _MAX_UP,
    )
    downstream = _unique(
        [str(u.get("module") or "") for u in (mech.unresolved_imports or [])]
        + [str(u.get("symbol") or "") for u in (mech.unresolved_calls or [])],
        _MAX_DOWN,
    )
    notes = ["一跳邻居 + 入口（HTTP/RPC/消息/任务）；中间层不画。"]
    extra = len(changed_files) - len(changed)
    if extra > 0:
        notes.append(f"变更文件只显示 {_MAX_CHANGED} 个，另有 {extra} 个未画出。")
    if not entry_labels:
        notes.append("未找到入口级类/方法，只画一跳邻居。")
    mermaid = _to_mermaid(anchors[:_MAX_ENTRIES], upstream, changed, downstream)
    return ChangeMap(
        mermaid=mermaid,
        entries=entry_labels,
        upstream=upstream,
        changed=changed,
        downstream=downstream,
        notes=notes,
    )


def _coerce_entries(
    entries: list[EntryAnchor] | list[dict[str, Any]] | None,
    diff: DiffSummary,
    mech: MechFindings,
) -> list[EntryAnchor]:
    if entries:
        out: list[EntryAnchor] = []
        for raw in entries:
            if isinstance(raw, EntryAnchor):
                out.append(raw)
                continue
            kind = str(raw.get("kind") or "unknown")
            out.append(
                EntryAnchor(
                    kind=kind,
                    kind_zh=str(raw.get("kind_zh") or ""),
                    path=str(raw.get("path") or ""),
                    symbol=str(raw.get("symbol") or ""),
                    type_name=str(raw.get("type_name") or ""),
                    seed=str(raw.get("seed") or ""),
                    evidence=str(raw.get("evidence") or ""),
                    in_diff=bool(raw.get("in_diff")),
                    hunk_id=str(raw.get("hunk_id") or ""),
                )
            )
        return out[:_MAX_ENTRIES]
    return find_entry_anchors(diff, mech)[:_MAX_ENTRIES]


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


def _stem_aliases(stem: str) -> set[str]:
    names = {stem}
    if stem.endswith("Impl") and len(stem) > 4:
        names.add(stem[:-4])
    extra: set[str] = set()
    for name in names:
        if name.startswith("I") and len(name) > 2 and name[1].isupper():
            extra.add(name[1:])
        else:
            extra.add("I" + name)
    return names | extra


def _entry_targets(anchor: EntryAnchor, changed: list[str]) -> list[str]:
    if anchor.in_diff and anchor.path in changed:
        return [anchor.path]
    seed = (anchor.seed or "").strip()
    if not seed:
        return []
    wanted = _stem_aliases(seed)
    return [f for f in changed if _stem_aliases(Path(f).stem) & wanted]


def _to_mermaid(
    anchors: list[EntryAnchor],
    upstream: list[str],
    changed: list[str],
    downstream: list[str],
) -> str:
    lines = ["flowchart TB"]
    n = 0

    def add(prefix: str, items: list[str], title: str, *, shorten: bool) -> list[str]:
        nonlocal n
        ids: list[str] = []
        if not items:
            return ids
        lines.append(f'  subgraph {prefix}["{title}"]')
        for item in items:
            nid = f"{prefix}{n}"
            n += 1
            label = _short(item) if shorten else item
            lines.append(f'    {nid}["{_esc(label)}"]')
            ids.append(nid)
        lines.append("  end")
        return ids

    entry_labels = [a.label() for a in anchors]
    en_ids = add("en", entry_labels, "入口", shorten=False)
    up_ids = add("up", upstream, "谁在用", shorten=True)
    ch_ids = add("ch", changed, "本次改动", shorten=True)
    dn_ids = add("dn", downstream, "它依赖", shorten=True)
    ch_by_path = {path: nid for path, nid in zip(changed, ch_ids, strict=False)}
    edges = 0
    for src, anchor in zip(en_ids, anchors, strict=False):
        targets = _entry_targets(anchor, changed)
        for path in targets:
            nid = ch_by_path.get(path)
            if not nid or edges >= _MAX_EDGES:
                continue
            lines.append(f"  {src} --> {nid}")
            edges += 1
    if up_ids:
        mid_targets = ch_ids[:3]
        for src in up_ids:
            for c in mid_targets:
                if edges >= _MAX_EDGES:
                    break
                lines.append(f"  {src} --> {c}")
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
