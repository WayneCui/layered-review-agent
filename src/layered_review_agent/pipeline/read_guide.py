"""Diff-scoped reading order and the inbound handler above the change.

Mechanical only. Tells a newcomer where to start; not a full call graph.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.git_source.hunks import parse_hunks
from layered_review_agent.git_source.search import list_matching_files
from layered_review_agent.pipeline.mech_scan import MechFindings

_MAX_ORDER = 12
_MAX_ENTRIES = 8
_MAX_ENTRY_PATHS = 8
_MAX_MID_SEEDS = 6
_MAX_SYMBOLS = 3
_MAX_SEARCH_SYMS = 16

_GIT_B = re.compile(r"^diff --git a/.+ b/(.+)$")
_HTTP_DECO = re.compile(
    r"@(?:app|router|bp|api)\.(?:get|post|put|patch|delete|route|api_route)\b"
    r"|@(?:Get|Post|Put|Patch|Delete|RequestMapping|GetMapping|PostMapping|"
    r"PutMapping|DeleteMapping|PatchMapping|RestController|Controller)\b"
    r"|(?:app|router)\.(?:get|post|put|patch|delete)\s*\(",
    re.IGNORECASE,
)
# Class-level @RestController is not a handler. Method mappings / listeners are.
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
_CLASS_ENTRY = re.compile(r"@(?:RestController|Controller)\b")
_RPC_HIT = re.compile(r"\brpc\s+\w+|@grpc\.|ImplBase\b", re.IGNORECASE)
_MSG_HIT = re.compile(
    r"@(?:KafkaListener|RabbitListener|RabbitHandler|JmsListener|"
    r"RocketMQMessageListener|EventListener|MessageMapping|SubscribeMapping)\b",
    re.IGNORECASE,
)
_CLI_HIT = re.compile(r"@click\.|typer\.Typer|app\.command\s*\(", re.IGNORECASE)
_JOB_HIT = re.compile(
    r"@(?:Scheduled|Schedules|Cron|XxlJob|JobHandler)\b"
    r"|@app\.task\b|@shared_task\b|crontab\s*\(",
    re.IGNORECASE,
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
_STEM_KIND = (
    (("controller", "resource", "endpoint", "servlet"), "http"),
    (("handler",), "http"),
    (("listener", "consumer", "subscriber"), "message"),
    (("scheduler", "job"), "job"),
)
_ROLE_RANK = {"entry": 0, "impl": 1, "test": 2, "other": 3}
_ROLE_ZH = {"entry": "入口", "impl": "实现", "test": "测试", "other": "其他"}
_KIND_ZH = {
    "http": "HTTP",
    "rpc": "RPC",
    "message": "消息",
    "cli": "CLI",
    "job": "任务",
    "unknown": "入口",
}
_ENTRY_PARTS = {
    "route",
    "routes",
    "router",
    "routers",
    "handler",
    "handlers",
    "controller",
    "controllers",
    "endpoint",
    "endpoints",
    "servlet",
    "graphql",
    "grpc",
    "cli",
    "cmd",
    "listener",
    "listeners",
    "consumer",
    "consumers",
    "subscriber",
    "subscribers",
    "api",
    "apis",
}
_TEST_DIR = {"test", "tests", "__tests__", "spec", "specs"}
_OTHER_SUFFIX = {".md", ".lock", ".svg", ".png", ".jpg", ".gif", ".webp"}
_OTHER_NAMES = {
    "readme",
    "changelog",
    "license",
    "licence",
    "package-lock",
    "pnpm-lock",
    "yarn.lock",
    "cargo.lock",
    "poetry.lock",
    "uv.lock",
    "gemfile.lock",
}


@dataclass
class ReadItem:
    path: str
    role: str
    role_zh: str
    why: str
    hunk_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.path,
            "role": self.role,
            "role_zh": self.role_zh,
            "why": self.why,
            "hunk_id": self.hunk_id,
        }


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
        kind = self.kind_zh or _KIND_ZH.get(self.kind, "入口")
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


@dataclass
class ReadGuide:
    read_order: list[ReadItem] = field(default_factory=list)
    entries: list[EntryAnchor] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "read_order": [x.to_dict() for x in self.read_order],
            "entries": [x.to_dict() for x in self.entries],
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_read_guide(diff: DiffSummary, mech: MechFindings) -> ReadGuide:
    """Never raises."""
    try:
        return _build(diff, mech)
    except Exception as exc:  # noqa: BLE001 — must not block L4
        return ReadGuide(skipped=True, reason="build_failed", error=str(exc)[:200])


def _build(diff: DiffSummary, mech: MechFindings) -> ReadGuide:
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    if not files:
        return ReadGuide(skipped=True, reason="no_files", notes=["没有变更文件"])

    patch = diff.patch or ""
    by_file = _file_patches(patch)
    first_hunk = _first_hunk_ids(patch)
    order = _read_order(files, by_file, first_hunk)
    entries = find_entry_anchors(diff, mech, files, by_file, first_hunk)
    notes = ["先读入口，再读实现，最后看测试。"]
    extra = len(files) - len(order)
    if extra > 0:
        notes.append(f"阅读顺序只列出 {_MAX_ORDER} 个文件，另有 {extra} 个未列出。")
    if not entries:
        notes.append("未找到 HTTP/RPC/消息入口；从实现文件看起。")
    return ReadGuide(read_order=order, entries=entries, notes=notes)


def _read_order(
    files: list[str],
    by_file: dict[str, str],
    first_hunk: dict[str, str],
) -> list[ReadItem]:
    ranked = sorted(
        enumerate(files),
        key=lambda pair: (_ROLE_RANK[_role(pair[1], by_file.get(pair[1], ""))], pair[0]),
    )
    out: list[ReadItem] = []
    for _, path in ranked[:_MAX_ORDER]:
        blob = by_file.get(path, "")
        role = _role(path, blob)
        out.append(
            ReadItem(
                path=path,
                role=role,
                role_zh=_ROLE_ZH[role],
                why=_why(blob, role),
                hunk_id=first_hunk.get(path, ""),
            )
        )
    return out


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
    blobs = by_file if by_file is not None else _file_patches(patch)
    hunks = first_hunk if first_hunk is not None else _first_hunk_ids(patch)
    try:
        return _entries(diff, mech, paths, blobs, hunks)
    except Exception:  # noqa: BLE001 — map/guide must not block
        return []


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
        if _role(path, blob) != "entry" and not _has_entry_deco(blob):
            continue
        kind = _kind(path, blob)
        add(
            _fill_type(
                EntryAnchor(
                    kind=kind if kind != "unknown" else "http",
                    kind_zh=_KIND_ZH[kind if kind != "unknown" else "http"],
                    path=path,
                    symbol=_handler_symbol(blob),
                    seed=Path(path).stem,
                    evidence=_in_diff_evidence(path, blob),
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
            if _role(path, blob) != "entry":
                continue
            kind = _kind(path, blob)
            methods = _handlers_using_seed(blob, called) or [""]
            for method in methods:
                add(
                    _fill_type(
                        EntryAnchor(
                            kind=kind if kind != "unknown" else "http",
                            kind_zh=_KIND_ZH[kind if kind != "unknown" else "http"],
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
        if is_test_path(path) or is_doc_path(path):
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
    if not path or path in changed or is_test_path(path):
        return []
    blob = _read_head(repo, path)
    if _role(path, blob) != "entry":
        return []
    kind = _kind(path, blob)
    if kind == "unknown":
        kind = "http"
    methods = _handlers_using_seed(blob, seed)
    if not methods:
        return []
    edge = edge_seed or seed
    rows: list[EntryAnchor] = []
    for method in methods:
        rows.append(
            _fill_type(
                EntryAnchor(
                    kind=kind,
                    kind_zh=_KIND_ZH[kind],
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
    if not path or path in changed or is_test_path(path) or is_doc_path(path):
        return False
    if not _looks_mid_injector(path):
        return False
    blob = _read_head(repo, path)
    if _role(path, blob) == "entry":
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


def _role(path: str, blob: str) -> str:
    n = path.replace("\\", "/").lower()
    stem = Path(n).stem
    raw_stem = Path(str(path).replace("\\", "/")).stem
    parts = {p.lower() for p in Path(n).parts}
    if stem.startswith("test_") or stem.endswith(("_test", ".test")):
        return "test"
    if stem.endswith(("_spec", ".spec")) or n.endswith(".test.js"):
        return "test"
    if raw_stem.endswith(("Test", "Tests", "IT", "Spec")):
        return "test"
    if parts & _TEST_DIR:
        return "test"
    if Path(n).suffix.lower() in _OTHER_SUFFIX or stem in _OTHER_NAMES:
        return "other"
    if _looks_entry_path(n, parts, stem) or _CLASS_ENTRY.search(blob or ""):
        return "entry"
    return "impl"


def is_test_path(path: str) -> bool:
    """True for tests/, test_*.py, *.test.js, *_spec, and similar."""
    return _role(str(path or ""), "") == "test"


_DOC_SUFFIX = {".md", ".rst", ".txt", ".adoc", ".mdc"}


def is_doc_path(path: str) -> bool:
    """True for prose/docs (README, docs/*.md, CHANGELOG, etc.)."""
    n = str(path or "").replace("\\", "/")
    if not n:
        return False
    p = Path(n)
    if p.suffix.lower() in _DOC_SUFFIX:
        return True
    return p.stem.lower() in _OTHER_NAMES


def _looks_entry_path(n: str, parts: set[str], stem: str) -> bool:
    if parts & _ENTRY_PARTS:
        return True
    if _stem_kind(stem):
        return True
    if stem in {"main", "__main__", "views", "app", "server"}:
        return True
    return "/cmd/" in f"/{n}/" or n.endswith("/main.go")


def _stem_kind(stem: str) -> str:
    s = stem.lower().replace("-", "").replace("_", "")
    for suffixes, kind in _STEM_KIND:
        if any(s.endswith(x) for x in suffixes):
            return kind
    return ""


_HTTP_PARTS = {
    "api",
    "apis",
    "route",
    "routes",
    "router",
    "routers",
    "controller",
    "controllers",
    "endpoint",
    "endpoints",
    "servlet",
    "graphql",
    "handler",
    "handlers",
}
_RPC_PARTS = {"grpc", "rpc", "thrift", "dubbo"}
_MSG_PARTS = {
    "consumer",
    "consumers",
    "subscriber",
    "subscribers",
    "listener",
    "listeners",
    "kafka",
    "rabbit",
    "sqs",
}
_CLI_PARTS = {"cli", "cmd"}
_JOB_PARTS = {"jobs", "job", "worker", "workers", "celery", "cron"}


def _path_bits(path: str) -> tuple[set[str], str]:
    n = path.replace("\\", "/")
    return {p.lower() for p in Path(n).parts}, Path(n).stem.lower()


def _kind(path: str, blob: str) -> str:
    parts, stem = _path_bits(path)
    blob = blob or ""
    by_stem = _stem_kind(stem)
    if _HTTP_DECO.search(blob) or parts & _HTTP_PARTS or by_stem == "http":
        if parts & _RPC_PARTS or _RPC_HIT.search(blob):
            return "rpc"
        return "http"
    if _RPC_HIT.search(blob) or parts & _RPC_PARTS:
        return "rpc"
    if _MSG_HIT.search(blob) or parts & _MSG_PARTS or by_stem == "message":
        return "message"
    if _CLI_HIT.search(blob) or parts & _CLI_PARTS:
        return "cli"
    if _JOB_HIT.search(blob) or parts & _JOB_PARTS or by_stem == "job":
        return "job"
    return "unknown"


def _has_entry_deco(blob: str) -> bool:
    text = blob or ""
    return bool(
        _HTTP_DECO.search(text)
        or _MSG_HIT.search(text)
        or _CLI_HIT.search(text)
        or _JOB_HIT.search(text)
        or _RPC_HIT.search(text)
    )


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


def _in_diff_evidence(path: str, blob: str) -> str:
    if _HTTP_DECO.search(blob or ""):
        return "本次 diff 含 HTTP 路由注解"
    if _MSG_HIT.search(blob or ""):
        return "本次 diff 含消息监听注解"
    if _JOB_HIT.search(blob or ""):
        return "本次 diff 含定时任务注解"
    if _CLI_HIT.search(blob or ""):
        return "本次 diff 含 CLI 入口"
    return "路径像入口层"


def _why(blob: str, role: str) -> str:
    bits: list[str] = []
    if "--- /dev/null" in (blob or ""):
        bits.append("新增文件")
    elif "+++ /dev/null" in (blob or ""):
        bits.append("删除文件")
    if role == "entry":
        bits.append("路径像路由/handler")
    elif role == "test":
        bits.append("测试文件")
    elif role == "other":
        bits.append("文档或锁文件")
    names = extract_added_symbols(blob)[:_MAX_SYMBOLS]
    if names:
        bits.append("新增符号 " + "、".join(names))
    return "；".join(bits) or "本次改动的文件"


def _file_patches(patch: str) -> dict[str, str]:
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


def _first_hunk_ids(patch: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in parse_hunks(patch):
        if h.path and h.path not in out:
            out[h.path] = h.hunk_id
    return out
