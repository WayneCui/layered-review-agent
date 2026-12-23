"""Inbound HTTP/RPC/MQ/CLI/job handlers that reach a diff.

Mechanical only. Not a full call graph.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.git_source.hunks import parse_hunks
from layered_review_agent.git_source.search import list_matching_files
from layered_review_agent.pipeline import path_kind
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.path_kind import KIND_ZH
from layered_review_agent.soft_fail import call_or_default

_MAX_ENTRY_PATHS = 8
_MAX_MID_SEEDS = 6
_MAX_SEARCH_SYMS = 16

_GIT_B = re.compile(r"^diff --git a/.+ b/(.+)$")

_METHOD_DECO = re.compile(
    r"@(?:app|router|bp|api)\.(?:get|post|put|patch|delete|route|api_route)\b"
    r"|@(?:Get|Post|Put|Patch|Delete|GetMapping|PostMapping|"
    r"PutMapping|DeleteMapping|PatchMapping|RequestMapping|"
    r"KafkaListener|RabbitListener|RabbitHandler|JmsListener|"
    r"RocketMQMessageListener|EventListener|MessageMapping|SubscribeMapping|"
    r"Scheduled|Schedules|Cron|XxlJob|JobHandler)\b"
    r"|@click\.|@app\.task\b|@shared_task\b"
    r"|(?:app|router)\.(?:get|post|put|patch|delete)\s*\(",
    re.IGNORECASE,
)
_INJECT_FIELD = re.compile(
    r"(?:private|protected|public)\s+(?:static\s+)?(?:final\s+)?"
    r"(\w+)\s+(\w+)\s*[;=]",
)

_NEXT_DEF = re.compile(
    r"^\+\s*(?:export\s+)?(?:async\s+)?(?:def|function|fn|fun)\s+(\w+)",
    re.MULTILINE,
)
_ANY_DEF = re.compile(
    r"^[+\s]*(?:export\s+)?(?:async\s+)?(?:public\s+|private\s+|protected\s+)?"
    r"(?:static\s+)?(?:async\s+)?(?:def|function|fn|fun)\s+(\w+)"
    r"|^[+\s]*(?:public|protected|private|internal|open|override|suspend)"
    r"(?:[\w\s<>,?\[\].]+?)\s+(\w+)\s*\(",
    re.MULTILINE,
)
_CLASS_DEF = re.compile(
    r"^[+\s]*(?:export\s+)?(?:public\s+)?(?:abstract\s+)?"
    r"(?:class|interface)\s+(\w+)",
    re.MULTILINE,
)


@dataclass
class EntryAnchor:
    kind: str
    kind_zh: str
    path: str
    symbol: str = ""
    type_name: str = ""
    seed: str = ""
    via: str = ""
    via_path: str = ""
    methods: list[str] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)
    hops: list[dict[str, str]] = field(default_factory=list)
    evidence: str = ""
    in_diff: bool = False
    hunk_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "kind_zh": self.kind_zh,
            "path": self.path,
            "symbol": self.symbol,
            "type_name": self.type_name,
            "seed": self.seed,
            "via": self.via,
            "via_path": self.via_path,
            "methods": list(self.methods),
            "seeds": list(self.seeds),
            "hops": list(self.hops),
            "evidence": self.evidence,
            "in_diff": self.in_diff,
            "hunk_id": self.hunk_id,
        }

    def label(self) -> str:
        """HTTP ChatController · 4 — class first; methods inside the node."""
        cls = self.type_name or Path(self.path).stem
        kind = self.kind_zh or KIND_ZH.get(self.kind, "入口")
        names = [m for m in self.methods if m] or ([self.symbol] if self.symbol and self.symbol != cls else [])
        if not names:
            return f"{kind} {cls}"
        if len(names) == 1:
            return f"{kind} {cls}.{names[0]}"
        shown = ", ".join(names[:8])
        extra = len(names) - min(len(names), 8)
        if extra > 0:
            shown += f" +{extra}"
        return f"{kind} {cls} · {len(names)}<br/>{shown}"


def find_entry_anchors(
    diff: DiffSummary,
    mech: MechFindings,
    files: list[str] | None = None,
    by_file: dict[str, str] | None = None,
    first_hunk: dict[str, str] | None = None,
) -> list[EntryAnchor]:
    """HTTP/RPC/MQ/CLI/job handlers that reach this diff. Never raises."""
    paths = [str(p) for p in (files if files is not None else diff.files or []) if str(p).strip()]
    if not paths:
        return []
    patch = diff.patch or ""
    blobs = by_file if by_file is not None else file_patches(patch)
    hunks = first_hunk if first_hunk is not None else first_hunk_ids(patch)
    return call_or_default(
        lambda: _entries(diff, mech, paths, blobs, hunks),
        lambda _exc: [],
    )


def _entries(
    diff: DiffSummary,
    mech: MechFindings,
    files: list[str],
    by_file: dict[str, str],
    first_hunk: dict[str, str],
) -> list[EntryAnchor]:
    changed = set(files)
    found: list[EntryAnchor] = []
    seen: set[tuple[str, str]] = set()
    repo = diff.repo_path if diff.repo_path and Path(diff.repo_path).is_dir() else None

    def add(row: EntryAnchor) -> None:
        key = (row.path, row.symbol or row.type_name)
        if not row.path or key in seen:
            return
        seen.add(key)
        found.append(row)

    for path in files:
        blob = by_file.get(path, "")
        if path_kind.role(path, blob) != "entry" and not path_kind.has_entry_deco(blob):
            continue
        found_kind = path_kind.kind(path, blob)
        add(
            _fill_type(
                EntryAnchor(
                    kind=found_kind if found_kind != "unknown" else "http",
                    kind_zh=KIND_ZH[found_kind if found_kind != "unknown" else "http"],
                    path=path,
                    symbol=_handler_symbol(blob),
                    seed=Path(path).stem,
                    evidence=path_kind.in_diff_evidence(path, blob),
                    in_diff=True,
                    hunk_id=first_hunk.get(path, ""),
                ),
                blob,
            )
        )

    for row in mech.blast_radius or []:
        called = str(row.get("symbol") or "").strip()
        for sample in row.get("sample_files") or []:
            path = str(sample or "").strip()
            if not path or path in changed:
                continue
            blob = _read_head(repo, path)
            if path_kind.role(path, blob) != "entry":
                continue
            found_kind = path_kind.kind(path, blob)
            methods = _handlers_using_seed(blob, called) or [""]
            for method in methods:
                add(
                    _fill_type(
                        EntryAnchor(
                            kind=found_kind if found_kind != "unknown" else "http",
                            kind_zh=KIND_ZH[found_kind if found_kind != "unknown" else "http"],
                            path=path,
                            symbol=method,
                            seed=called,
                            evidence=f"调用了本次改动的 {called}" if called else "调用了本次改动的符号",
                            in_diff=False,
                        ),
                        blob,
                    )
                )

    added = extract_added_symbols(diff.patch or "")
    extras: list[EntryAnchor] = []
    if repo:
        mid_seeds: list[tuple[str, str, str]] = []
        seen_mid: set[str] = set()
        for sym in added[:_MAX_SEARCH_SYMS]:
            hits = list_matching_files(repo, rf"\b{re.escape(sym)}\s*\(", max_files=8)
            for path in hits:
                extras.extend(
                    _anchors_for_seed(
                        repo, path, changed, seed=sym, why=f"入口层调用了新增符号 {sym}"
                    )
                )

        for seed in _changed_type_seeds(files):
            hits = list_matching_files(repo, rf"\b{re.escape(seed)}\b", max_files=16)
            mid_hits: list[str] = []
            for path in hits:
                extras.extend(
                    _anchors_for_seed(
                        repo,
                        path,
                        changed,
                        seed=seed,
                        edge_seed=seed,
                        why=f"入口注入/引用了本次改动的 {seed}",
                    )
                )
                if _is_mid_injector(repo, path, changed, seed):
                    mid_hits.append(path)
            for mid_path in mid_hits:
                if len(mid_seeds) >= _MAX_MID_SEEDS:
                    break
                mid_stem = Path(mid_path).stem
                if mid_stem.lower() in seen_mid:
                    continue
                seen_mid.add(mid_stem.lower())
                mid_seeds.append((mid_stem, seed, mid_path))

        for mid_stem, origin, mid_path in mid_seeds:
            hits = list_matching_files(repo, rf"\b{re.escape(mid_stem)}\b", max_files=12)
            for path in hits:
                extras.extend(
                    _anchors_for_seed(
                        repo,
                        path,
                        changed,
                        seed=mid_stem,
                        edge_seed=origin,
                        via=mid_stem,
                        via_path=mid_path,
                        why=f"经 {mid_stem} 上溯到入口",
                    )
                )

    for row in extras:
        if row is None:
            continue
        add(row)

    found.sort(key=lambda e: (not e.in_diff, e.path, e.symbol))
    return _cap_by_path(found, _MAX_ENTRY_PATHS)


def _changed_type_seeds(files: list[str]) -> list[str]:
    """File stems of changed impl types (+ Impl strip, Java I* interface)."""
    out: list[str] = []
    seen: set[str] = set()
    for path in files:
        if path_kind.is_test_path(path) or path_kind.is_doc_path(path):
            continue
        stem = Path(path).stem
        if not stem or len(stem) < 3:
            continue
        for name in _type_aliases(stem):
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            out.append(name)
            if len(out) >= _MAX_SEARCH_SYMS:
                return out
    return out


def _type_aliases(stem: str) -> list[str]:
    names = [stem]
    if stem.endswith("Impl") and len(stem) > 4:
        names.append(stem[:-4])
    extra: list[str] = []
    for name in names:
        if name.startswith("I") and len(name) > 2 and name[1].isupper():
            extra.append(name[1:])
        else:
            extra.append("I" + name)
    for name in extra:
        if name not in names:
            names.append(name)
    return names


def _anchors_for_seed(
    repo: Path,
    path: str,
    changed: set[str],
    *,
    seed: str,
    why: str,
    edge_seed: str = "",
    via: str = "",
    via_path: str = "",
) -> list[EntryAnchor]:
    if not path or path in changed or path_kind.is_test_path(path):
        return []
    blob = _read_head(repo, path)
    if path_kind.role(path, blob) != "entry":
        return []
    found_kind = path_kind.kind(path, blob)
    if found_kind == "unknown":
        found_kind = "http"
    methods = _handlers_using_seed(blob, seed)
    if not methods:
        return []
    edge = edge_seed or seed
    rows: list[EntryAnchor] = []
    for method in methods:
        rows.append(
            _fill_type(
                EntryAnchor(
                    kind=found_kind,
                    kind_zh=KIND_ZH[found_kind],
                    path=path,
                    symbol=method,
                    seed=edge,
                    via=via,
                    via_path=via_path,
                    evidence=why,
                    in_diff=False,
                ),
                blob,
            )
        )
    return rows


_MID_STEM_END = ("logic", "service", "facade", "manager")


def _looks_mid_injector(path: str) -> bool:
    stem = Path(path).stem.lower().replace("-", "").replace("_", "")
    return any(stem.endswith(s) for s in _MID_STEM_END)


def _is_mid_injector(repo: Path, path: str, changed: set[str], seed: str) -> bool:
    if (
        not path
        or path in changed
        or path_kind.is_test_path(path)
        or path_kind.is_doc_path(path)
    ):
        return False
    if not _looks_mid_injector(path):
        return False
    blob = _read_head(repo, path)
    if path_kind.role(path, blob) == "entry":
        return False
    return bool(_injected_field_names(blob, seed))


def _cap_by_path(rows: list[EntryAnchor], max_paths: int) -> list[EntryAnchor]:
    """Keep every method on the first ``max_paths`` entry files."""
    allowed: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if row.path in seen:
            continue
        seen.add(row.path)
        allowed.append(row.path)
        if len(allowed) >= max_paths:
            break
    keep = set(allowed)
    return [row for row in rows if row.path in keep]



def _handler_symbol(blob: str) -> str:
    lines = (blob or "").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("+") or line.startswith("+++"):
            continue
        if not _METHOD_DECO.search(line):
            continue
        rest = "\n".join(lines[i : i + 8])
        m = _NEXT_DEF.search(rest) or _ANY_DEF.search(rest)
        if m:
            return next((g for g in m.groups() if g), "")
    m = _NEXT_DEF.search(blob or "") or _ANY_DEF.search(blob or "")
    return next((g for g in m.groups() if g), "") if m else ""


def _handler_in_text(blob: str) -> str:
    lines = (blob or "").splitlines()
    for i, line in enumerate(lines):
        if not _METHOD_DECO.search(line):
            continue
        rest = "\n".join(lines[i : i + 8])
        m = _ANY_DEF.search(rest) or _NEXT_DEF.search(rest)
        if m:
            return next((g for g in m.groups() if g), "")
    return ""


def _injected_field_names(blob: str, seed: str) -> list[str]:
    aliases = set(_type_aliases(seed))
    names: list[str] = []
    for typ, name in _INJECT_FIELD.findall(blob or ""):
        if typ in aliases and name not in names:
            names.append(name)
    return names


def _method_name_after(lines: list[str], start: int) -> str:
    rest = "\n".join(lines[start : start + 8])
    m = _ANY_DEF.search(rest) or _NEXT_DEF.search(rest)
    if not m:
        return ""
    name = next((g for g in m.groups() if g), "")
    if name in {"class", "interface", "enum"}:
        return ""
    return name


def _handlers_using_seed(blob: str, seed: str) -> list[str]:
    """Handler methods that call an injected field of ``seed``, not the first mapping."""
    if not blob or not seed:
        return []
    fields = _injected_field_names(blob, seed)
    needles: list[str] = []
    for name in fields:
        needles.append(f"{name}.")
        needles.append(f"{name}::")
    if seed and not needles:
        # method body names the type (rare) — still skip field declarations
        needles = []
    lines = blob.splitlines()
    current = ""
    hits: list[str] = []
    for i, line in enumerate(lines):
        if _METHOD_DECO.search(line):
            current = _method_name_after(lines, i)
            continue
        if not current:
            continue
        if fields and any(n in line for n in needles):
            if current not in hits:
                hits.append(current)
            continue
        if not fields and re.search(rf"\b{re.escape(seed)}\b", line):
            stripped = line.strip()
            if stripped.startswith("import ") or _INJECT_FIELD.search(line):
                continue
            if current not in hits:
                hits.append(current)
    return hits


def _class_in_text(blob: str) -> str:
    m = _CLASS_DEF.search(blob or "")
    return m.group(1) if m else ""


def _fill_type(row: EntryAnchor, blob: str) -> EntryAnchor:
    row.type_name = row.type_name or _class_in_text(blob) or Path(row.path).stem
    # Never invent a method from the first @PostMapping when we were matching a seed.
    if not row.symbol and not row.seed:
        row.symbol = _handler_in_text(blob) or _handler_symbol(blob)
    return row


def _read_head(repo: Path | None, rel: str, limit: int = 12_000) -> str:
    if not repo or not rel:
        return ""
    try:
        return (Path(repo) / rel).read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""



def file_patches(patch: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not patch.strip():
        return out
    chunks = re.split(r"(?=^diff --git )", patch, flags=re.MULTILINE)
    for chunk in chunks:
        first = next((ln for ln in chunk.splitlines() if ln.strip()), "")
        m = _GIT_B.match(first)
        if not m:
            continue
        out[m.group(1)] = chunk
    return out


def first_hunk_ids(patch: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in parse_hunks(patch):
        if h.path and h.path not in out:
            out[h.path] = h.hunk_id
    return out
