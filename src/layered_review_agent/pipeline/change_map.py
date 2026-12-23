"""Diff-scoped change location map: who uses this, what changed, what it calls.

Mechanical only. Not a full-repo C4 diagram.
One-hop neighbors, inbound HTTP/MQ/job handlers, and one Logic/Service hop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.read_guide import (
    EntryAnchor,
    find_entry_anchors,
    is_doc_path,
    is_test_path,
)
from layered_review_agent.soft_fail import call_or_default

_MAX_CHANGED = 8
_MAX_UP = 6
_MAX_DOWN = 6
_MAX_ISO_DEPS = 6
_MAX_ISO_DEP_PER_FILE = 3
_MAX_ENTRIES = 8
_MAX_MIDS = 6
_MAX_EDGES = 36

_DIFF_HEADER = re.compile(r"^diff --git a/.+ b/(.+)$")
_JAVA_IMPORT = re.compile(r"^\+\s*import\s+(?:static\s+)?([\w.]+)\s*;", re.MULTILINE)
_PY_FROM_IMPORT = re.compile(r"^\+\s*from\s+([\w.]+)\s+import\s+(.+)$", re.MULTILINE)
_VENDOR_ROOTS = {"java", "javax", "jakarta", "org", "net", "reactor", "kotlin", "scala", "io"}
_VENDOR_PKGS = ("com.google.", "com.fasterxml.", "com.sun.")


@dataclass
class ChangeMap:
    mermaid: str = ""
    entries: list[str] = field(default_factory=list)
    mid: list[str] = field(default_factory=list)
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
            "mid": self.mid,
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
    return call_or_default(
        lambda: _build(diff, mech, entries),
        lambda exc: ChangeMap(
            skipped=True, reason="build_failed", error=str(exc)[:200]
        ),
    )


def _build(
    diff: DiffSummary,
    mech: MechFindings,
    entries: list[EntryAnchor] | list[dict[str, Any]] | None,
) -> ChangeMap:
    all_files = [str(p) for p in (diff.files or []) if str(p).strip()]
    prod = [f for f in all_files if not is_test_path(f) and not is_doc_path(f)]
    changed = prod[:_MAX_CHANGED]
    changed_set = set(all_files)
    if not all_files:
        return ChangeMap(skipped=True, reason="no_files", notes=["没有变更文件"])
    if not changed:
        return ChangeMap(
            skipped=True,
            reason="tests_only",
            notes=["本次改动只有测试或文档，定位图不画。"],
        )

    anchors = _collapse_by_path(_coerce_entries(entries, diff, mech))[:_MAX_ENTRIES]
    entry_labels = [a.label().replace("<br/>", " · ") for a in anchors]
    entry_paths = {a.path for a in anchors}
    mids = _collect_mids(anchors, changed)
    mid_labels = [_mid_label(m) for m in mids]
    mid_paths = {m["path"] for m in mids if m.get("path")}
    mid_stems = {m["via"].lower() for m in mids if m.get("via")}
    upstream = _unique(
        [
            f
            for row in (mech.blast_radius or [])
            for f in (row.get("sample_files") or [])
            if f not in changed_set
            and f not in entry_paths
            and f not in mid_paths
            and Path(f).stem.lower() not in mid_stems
            and not is_test_path(f)
        ],
        _MAX_UP,
    )
    downstream = _unique(
        [str(u.get("module") or "") for u in (mech.unresolved_imports or [])]
        + [str(u.get("symbol") or "") for u in (mech.unresolved_calls or [])],
        _MAX_DOWN,
    )
    notes = ["一跳邻居 + 入口（HTTP/RPC/消息/任务）；中间层画出 Logic/Service 一跳。"]
    extra = len(prod) - len(changed)
    if extra > 0:
        notes.append(f"变更文件只显示 {_MAX_CHANGED} 个，另有 {extra} 个未画出。")
    tests_hidden = len(all_files) - len(prod)
    if tests_hidden > 0:
        notes.append(f"测试/文档 {tests_hidden} 个未画进定位图。")
    if not anchors:
        notes.append("未找到入口级类/方法，只画一跳邻居。")
    connected: set[str] = set()
    for a in anchors:
        connected.update(_reachable_changed(a, changed))
    isolated = [f for f in changed if f not in connected]
    change_edges: list[tuple[str, str]] = []
    dep_edges: list[tuple[str, str]] = []
    iso_deps: list[str] = []
    if isolated:
        sections = _patch_sections(diff.patch or "")
        for f in isolated:
            for source in _isolated_inbound(f, sections, changed):
                change_edges.append((source, f))
            intra, deps = _isolated_outbound(f, sections.get(f, ""), changed)
            for target in intra:
                change_edges.append((f, target))
            for name in deps:
                dep_edges.append((f, name))
                if name not in iso_deps and len(iso_deps) < _MAX_ISO_DEPS:
                    iso_deps.append(name)
        if change_edges or dep_edges:
            notes.append(
                f"{len(isolated)} 个改动文件无入口可达（多为新增类），按改动内引用连接。"
            )
        else:
            notes.append(f"{len(isolated)} 个改动文件无入口可达，也未发现改动内引用。")
    mech_dn_count = len(downstream)
    downstream = downstream + [d for d in iso_deps if d not in downstream]
    mermaid = _to_mermaid(
        anchors, mids, upstream, changed, downstream,
        change_edges=change_edges,
        dep_edges=dep_edges,
        mech_dn_count=mech_dn_count,
    )
    return ChangeMap(
        mermaid=mermaid,
        entries=entry_labels,
        mid=mid_labels,
        upstream=upstream,
        changed=changed,
        downstream=downstream,
        notes=notes,
    )


def _row_hops(row: EntryAnchor) -> list[dict[str, str]]:
    hops = [dict(h) for h in row.hops if h.get("via")]
    if row.via and not hops:
        hops = [{"via": row.via, "via_path": row.via_path, "origin": row.seed}]
    return hops


def _row_direct(row: EntryAnchor) -> list[str]:
    if _row_hops(row):
        return [s for s in row.seeds if s]
    seeds = [s for s in row.seeds if s]
    if row.seed and row.seed not in seeds:
        seeds.append(row.seed)
    return seeds


def _merge_hop(hops: list[dict[str, str]], hop: dict[str, str]) -> None:
    key = (hop.get("via") or "", hop.get("origin") or "")
    for existing in hops:
        if (existing.get("via") or "", existing.get("origin") or "") == key:
            if hop.get("via_path") and not existing.get("via_path"):
                existing["via_path"] = hop["via_path"]
            return
    hops.append(hop)


def _collapse_by_path(rows: list[EntryAnchor]) -> list[EntryAnchor]:
    """One node per entry class; keep every handler method on the label."""
    groups: dict[str, EntryAnchor] = {}
    order: list[str] = []
    for row in rows:
        key = row.path
        hops = _row_hops(row)
        direct = _row_direct(row)
        if key not in groups:
            order.append(key)
            methods = [row.symbol] if row.symbol else list(row.methods)
            groups[key] = EntryAnchor(
                kind=row.kind,
                kind_zh=row.kind_zh,
                path=row.path,
                symbol=row.symbol,
                type_name=row.type_name,
                seed=direct[0] if direct else row.seed,
                via=row.via,
                via_path=row.via_path,
                methods=list(dict.fromkeys(m for m in methods if m)),
                seeds=list(dict.fromkeys(s for s in direct if s)),
                hops=list(hops),
                evidence=row.evidence,
                in_diff=row.in_diff,
                hunk_id=row.hunk_id,
            )
            continue
        g = groups[key]
        if row.symbol and row.symbol not in g.methods:
            g.methods.append(row.symbol)
        for seed in direct:
            if seed and seed not in g.seeds:
                g.seeds.append(seed)
        for hop in hops:
            _merge_hop(g.hops, hop)
        g.in_diff = g.in_diff or row.in_diff
    out: list[EntryAnchor] = []
    for key in order:
        g = groups[key]
        if len(g.methods) == 1:
            g.symbol = g.methods[0]
        else:
            g.symbol = ""
        if g.seeds:
            g.seed = g.seeds[0]
        elif g.hops:
            g.seed = g.hops[0].get("origin") or ""
            g.via = g.hops[0].get("via") or ""
            g.via_path = g.hops[0].get("via_path") or ""
        out.append(g)
    return out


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
                    via=str(raw.get("via") or ""),
                    via_path=str(raw.get("via_path") or ""),
                    methods=list(raw.get("methods") or []),
                    seeds=list(raw.get("seeds") or []),
                    hops=[dict(h) for h in (raw.get("hops") or [])],
                    evidence=str(raw.get("evidence") or ""),
                    in_diff=bool(raw.get("in_diff")),
                    hunk_id=str(raw.get("hunk_id") or ""),
                )
            )
        return out
    return find_entry_anchors(diff, mech)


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
    return text.replace('"', "'").replace("\n", " ").replace("]", ")")[:160]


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


def _match_changed(wanted: set[str], changed: list[str]) -> list[str]:
    return [f for f in changed if _stem_aliases(Path(f).stem) & wanted]


def _changed_aliases(changed: list[str]) -> set[str]:
    names: set[str] = set()
    for path in changed:
        names |= _stem_aliases(Path(path).stem)
    return names


def _direct_targets(anchor: EntryAnchor, changed: list[str]) -> list[str]:
    if anchor.in_diff and anchor.path in changed:
        return [anchor.path]
    wanted: set[str] = set()
    for seed in anchor.seeds:
        if seed:
            wanted |= _stem_aliases(seed)
    if not wanted and not _row_hops(anchor) and anchor.seed:
        wanted |= _stem_aliases(anchor.seed)
    if not wanted:
        return []
    return _match_changed(wanted, changed)


def _reachable_changed(anchor: EntryAnchor, changed: list[str]) -> list[str]:
    wanted: set[str] = set()
    for seed in list(anchor.seeds) + [anchor.seed]:
        if seed:
            wanted |= _stem_aliases(seed)
    for hop in _row_hops(anchor):
        for name in (hop.get("origin"), hop.get("via")):
            if name:
                wanted |= _stem_aliases(name)
    if anchor.in_diff and anchor.path in changed:
        wanted |= _stem_aliases(Path(anchor.path).stem)
    if not wanted:
        return []
    return _match_changed(wanted, changed)


def _entry_targets(anchor: EntryAnchor, changed: list[str]) -> list[str]:
    return _reachable_changed(anchor, changed)


def _patch_sections(patch: str) -> dict[str, str]:
    """path -> raw patch body for that file."""
    sections: dict[str, str] = {}
    cur = ""
    buf: list[str] = []
    for line in (patch or "").splitlines():
        m = _DIFF_HEADER.match(line)
        if m:
            if cur:
                sections[cur] = "\n".join(buf)
            cur = m.group(1)
            buf = []
        elif cur:
            buf.append(line)
    if cur:
        sections[cur] = "\n".join(buf)
    return sections


def _dep_name(dotted: str) -> str:
    name = dotted.rsplit(".", 1)[-1].strip()
    if not name or not name[0].isupper():
        return ""
    root = dotted.split(".", 1)[0]
    if root in _VENDOR_ROOTS or dotted.startswith(_VENDOR_PKGS):
        return ""
    return name


def _added_text(section: str) -> str:
    return "\n".join(l[1:] for l in section.splitlines() if l.startswith("+"))


def _section_text(section: str) -> str:
    """Added + context lines (removed lines dropped)."""
    out: list[str] = []
    for line in section.splitlines():
        if line.startswith("-"):
            continue
        out.append(line[1:] if line[:1] in ("+", " ") else line)
    return "\n".join(out)


def _isolated_inbound(
    path: str, sections: dict[str, str], changed: list[str]
) -> list[str]:
    """Sibling changed files whose patch (added or context) uses this type."""
    stem = Path(path).stem
    out: list[str] = []
    for other in changed:
        if other == path:
            continue
        if re.search(rf"\b{re.escape(stem)}\b", _section_text(sections.get(other, ""))):
            out.append(other)
    return out


def _isolated_outbound(
    path: str, section: str, changed: list[str]
) -> tuple[list[str], list[str]]:
    """Truthful outbound refs for a changed file no entry reaches.

    Returns (intra-diff targets, external type names) from added lines only.
    """
    added = _added_text(section)
    if not added.strip():
        return [], []
    self_stem = Path(path).stem
    intra: list[str] = []
    for other in changed:
        if other == path:
            continue
        stem = Path(other).stem
        if stem != self_stem and re.search(rf"\b{re.escape(stem)}\b", added):
            intra.append(other)
    deps: list[str] = []
    names = [m.group(1) for m in _JAVA_IMPORT.finditer(section)]
    for m in _PY_FROM_IMPORT.finditer(section):
        names.extend(n.strip() for n in m.group(2).split(","))
    for dotted in names:
        name = _dep_name(dotted)
        if not name or name in deps:
            continue
        if any(name in _stem_aliases(Path(c).stem) for c in changed):
            continue  # already an intra-diff edge
        deps.append(name)
        if len(deps) >= _MAX_ISO_DEP_PER_FILE:
            break
    return intra, deps


def _mid_label(mid: dict[str, str]) -> str:
    path = mid.get("path") or ""
    via = mid.get("via") or ""
    return _short(path) if path else via


def _collect_mids(anchors: list[EntryAnchor], changed: list[str]) -> list[dict[str, Any]]:
    """One node per Logic/Service hop; skip types already in 本次改动."""
    occupied = _changed_aliases(changed)
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for anchor in anchors:
        for hop in _row_hops(anchor):
            via = (hop.get("via") or "").strip()
            if not via or _stem_aliases(via) & occupied:
                continue
            key = via.lower()
            origin = hop.get("origin") or ""
            path = hop.get("via_path") or ""
            if key not in groups:
                if len(order) >= _MAX_MIDS:
                    continue
                order.append(key)
                groups[key] = {"via": via, "path": path, "origins": []}
            node = groups[key]
            if path and not node.get("path"):
                node["path"] = path
            if origin and origin not in node["origins"]:
                node["origins"].append(origin)
    return [groups[k] for k in order]


def _to_mermaid(
    anchors: list[EntryAnchor],
    mids: list[dict[str, Any]],
    upstream: list[str],
    changed: list[str],
    downstream: list[str],
    *,
    change_edges: list[tuple[str, str]] | None = None,
    dep_edges: list[tuple[str, str]] | None = None,
    mech_dn_count: int | None = None,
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

    occupied = _changed_aliases(changed)
    entry_labels = [a.label() for a in anchors]
    en_ids = add("en", entry_labels, "入口", shorten=False)
    mid_ids = add("mid", [_mid_label(m) for m in mids], "中间层", shorten=False)
    up_ids = add("up", upstream, "谁在用", shorten=True)
    ch_ids = add("ch", changed, "本次改动", shorten=True)
    dn_ids = add("dn", downstream, "它依赖", shorten=True)
    ch_by_path = {path: nid for path, nid in zip(changed, ch_ids, strict=False)}
    mid_by_via = {(m.get("via") or "").lower(): nid for m, nid in zip(mids, mid_ids, strict=False)}
    dn_by_name = {name: nid for name, nid in zip(downstream, dn_ids, strict=False)}
    edges = 0
    drawn: set[tuple[str, str]] = set()

    def link(src: str, dst: str, seen: set[str]) -> None:
        nonlocal edges
        if not src or not dst or dst in seen or (src, dst) in drawn:
            return
        if edges >= _MAX_EDGES:
            return
        seen.add(dst)
        drawn.add((src, dst))
        lines.append(f"  {src} --> {dst}")
        edges += 1

    for src, anchor in zip(en_ids, anchors, strict=False):
        seen_nid: set[str] = set()
        for hop in _row_hops(anchor):
            via = hop.get("via") or ""
            if _stem_aliases(via) & occupied:
                wanted = _stem_aliases(via)
                for path in _match_changed(wanted, changed):
                    link(src, ch_by_path.get(path, ""), seen_nid)
                continue
            link(src, mid_by_via.get(via.lower(), ""), seen_nid)
        for path in _direct_targets(anchor, changed):
            link(src, ch_by_path.get(path, ""), seen_nid)
    for mid, nid in zip(mids, mid_ids, strict=False):
        seen_mid: set[str] = set()
        wanted_mid: set[str] = set()
        for origin in mid.get("origins") or []:
            wanted_mid |= _stem_aliases(str(origin))
        for path in _match_changed(wanted_mid, changed):
            link(nid, ch_by_path.get(path, ""), seen_mid)
    for src_path, dst_path in change_edges or []:
        link(ch_by_path.get(src_path, ""), ch_by_path.get(dst_path, ""), set())
    for src_path, dep in dep_edges or []:
        link(ch_by_path.get(src_path, ""), dn_by_name.get(dep, ""), set())
    if mech_dn_count is None:
        mech_dn_count = len(downstream)
    mech_dn_ids = dn_ids[:mech_dn_count]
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
        for d in mech_dn_ids:
            if edges >= _MAX_EDGES:
                break
            lines.append(f"  {c} --> {d}")
            edges += 1
        if edges >= _MAX_EDGES:
            break
    return "\n".join(lines)
