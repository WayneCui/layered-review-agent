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
_MAX_ENTRIES = 4
_MAX_SYMBOLS = 3
_MAX_SEARCH_SYMS = 8

_GIT_B = re.compile(r"^diff --git a/.+ b/(.+)$")
_HTTP_DECO = re.compile(
    r"@(?:app|router|bp|api)\.(?:get|post|put|patch|delete|route|api_route)\b"
    r"|@(?:Get|Post|Put|Patch|Delete|RequestMapping|GetMapping|PostMapping|"
    r"PutMapping|DeleteMapping|PatchMapping)\b"
    r"|(?:app|router)\.(?:get|post|put|patch|delete)\s*\(",
    re.I,
)
_RPC_HIT = re.compile(r"\brpc\s+\w+|@grpc\.|ImplBase\b", re.I)
_MSG_HIT = re.compile(
    r"@(?:KafkaListener|RabbitListener|JmsListener|EventListener|"
    r"MessageMapping|SubscribeMapping)\b",
    re.I,
)
_CLI_HIT = re.compile(r"@click\.|typer\.Typer|app\.command\s*\(", re.I)
_NEXT_DEF = re.compile(
    r"^\+\s*(?:export\s+)?(?:async\s+)?(?:def|function|fn|fun)\s+(\w+)",
    re.M,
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
    evidence: str = ""
    in_diff: bool = False
    hunk_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "kind_zh": self.kind_zh,
            "path": self.path,
            "symbol": self.symbol,
            "evidence": self.evidence,
            "in_diff": self.in_diff,
            "hunk_id": self.hunk_id,
        }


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
    entries = _entries(diff, mech, files, by_file, first_hunk)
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

    def add(row: EntryAnchor) -> None:
        key = (row.path, row.symbol)
        if not row.path or key in seen:
            return
        seen.add(key)
        found.append(row)

    for path in files:
        blob = by_file.get(path, "")
        has_deco = bool(
            _HTTP_DECO.search(blob)
            or _MSG_HIT.search(blob)
            or _CLI_HIT.search(blob)
            or _RPC_HIT.search(blob)
        )
        if _role(path, blob) != "entry" and not has_deco:
            continue
        kind = _kind(path, blob)
        add(
            EntryAnchor(
                kind=kind if kind != "unknown" else "http",
                kind_zh=_KIND_ZH[kind if kind != "unknown" else "http"],
                path=path,
                symbol=_handler_symbol(blob),
                evidence=_in_diff_evidence(path, blob),
                in_diff=True,
                hunk_id=first_hunk.get(path, ""),
            )
        )

    for row in mech.blast_radius or []:
        sym = str(row.get("symbol") or "").strip()
        for sample in row.get("sample_files") or []:
            path = str(sample or "").strip()
            if not path or path in changed:
                continue
            if _role(path, "") != "entry":
                continue
            kind = _kind(path, "")
            add(
                EntryAnchor(
                    kind=kind if kind != "unknown" else "http",
                    kind_zh=_KIND_ZH[kind if kind != "unknown" else "http"],
                    path=path,
                    symbol=sym,
                    evidence=f"调用了本次改动的 {sym}" if sym else "调用了本次改动的符号",
                    in_diff=False,
                )
            )

    added = extract_added_symbols(diff.patch or "")
    repo = diff.repo_path
    if repo and Path(repo).is_dir():
        for sym in added[:_MAX_SEARCH_SYMS]:
            if len(found) >= _MAX_ENTRIES:
                break
            hits = list_matching_files(repo, rf"\b{re.escape(sym)}\s*\(", max_files=8)
            for path in hits:
                if path in changed or _role(path, "") != "entry":
                    continue
                kind = _kind(path, "")
                add(
                    EntryAnchor(
                        kind=kind if kind != "unknown" else "http",
                        kind_zh=_KIND_ZH[kind if kind != "unknown" else "http"],
                        path=path,
                        symbol=sym,
                        evidence=f"入口层调用了新增符号 {sym}",
                        in_diff=False,
                    )
                )

    found.sort(key=lambda e: (not e.in_diff, e.path, e.symbol))
    return found[:_MAX_ENTRIES]


def _role(path: str, blob: str) -> str:
    n = path.replace("\\", "/").lower()
    stem = Path(n).stem
    parts = {p.lower() for p in Path(n).parts}
    if stem.startswith("test_") or stem.endswith("_test") or stem.endswith(".test"):
        return "test"
    if stem.endswith("_spec") or stem.endswith(".spec") or n.endswith(".test.js"):
        return "test"
    if parts & _TEST_DIR:
        return "test"
    if Path(n).suffix.lower() in _OTHER_SUFFIX or stem in _OTHER_NAMES:
        return "other"
    if _looks_entry_path(n, parts, stem) or _kind(path, blob) != "unknown":
        return "entry"
    return "impl"


def is_test_path(path: str) -> bool:
    """True for tests/, test_*.py, *.test.js, *_spec, and similar."""
    return _role(str(path or ""), "") == "test"


def _looks_entry_path(n: str, parts: set[str], stem: str) -> bool:
    if parts & _ENTRY_PARTS:
        return True
    if stem in {"main", "__main__", "views", "app", "server"}:
        return True
    return "/cmd/" in f"/{n}/" or n.endswith("/main.go")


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
    parts, _stem = _path_bits(path)
    blob = blob or ""
    if _HTTP_DECO.search(blob) or parts & _HTTP_PARTS:
        if parts & _RPC_PARTS or _RPC_HIT.search(blob):
            return "rpc"
        return "http"
    if _RPC_HIT.search(blob) or parts & _RPC_PARTS:
        return "rpc"
    if _MSG_HIT.search(blob) or parts & _MSG_PARTS:
        return "message"
    if _CLI_HIT.search(blob) or parts & _CLI_PARTS:
        return "cli"
    if parts & _JOB_PARTS:
        return "job"
    return "unknown"


def _handler_symbol(blob: str) -> str:
    lines = (blob or "").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("+") or line.startswith("+++"):
            continue
        if not _HTTP_DECO.search(line) and not _MSG_HIT.search(line) and not _CLI_HIT.search(line):
            continue
        rest = "\n".join(lines[i : i + 8])
        m = _NEXT_DEF.search(rest)
        if m:
            return m.group(1)
    m = _NEXT_DEF.search(blob or "")
    return m.group(1) if m else ""


def _in_diff_evidence(path: str, blob: str) -> str:
    if _HTTP_DECO.search(blob or ""):
        return "本次 diff 含 HTTP 路由注解"
    if _MSG_HIT.search(blob or ""):
        return "本次 diff 含消息监听注解"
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
    chunks = re.split(r"(?=^diff --git )", patch, flags=re.M)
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
