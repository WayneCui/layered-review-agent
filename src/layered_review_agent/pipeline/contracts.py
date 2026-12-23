"""Diff-scoped data-contract hunks: schema / DTO / config / proto field adds.

Mechanical only. Highlights contract surface changes for reviewers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.git_source.hunks import parse_hunks
from layered_review_agent.soft_fail import call_or_default

_MAX_ITEMS = 20

_SQL = re.compile(
    r"^\+\s*.*\b(CREATE\s+TABLE|ALTER\s+TABLE|ADD\s+COLUMN|DROP\s+COLUMN|"
    r"CREATE\s+INDEX|DROP\s+TABLE)\b",
    re.IGNORECASE,
)
_PROTO = re.compile(
    r"^\+\s*(optional|required|repeated|map<)\s+\S+\s+\w+\s*=\s*\d+",
    re.IGNORECASE,
)
_ENV_KEY = re.compile(r"^\+\s*([A-Z][A-Z0-9_]{2,})\s*=")
_YAML_KEY = re.compile(r"^\+\s*([a-zA-Z_][\w.-]*)\s*:")
_DTO_FIELD = re.compile(
    r"^\+\s*(?:public\s+|private\s+|protected\s+|readonly\s+|final\s+)?"
    r"(?:[\w.<>,\[\]|]+\s+)+(\w+)\s*(?:=|;|\()",
)
_FLAG = re.compile(
    r"^\+\s*.*\b(feature[_-]?flag|FeatureFlag|ff\.[a-z]|enable[A-Z]\w+)\b",
    re.IGNORECASE,
)

_DTO_PARTS = re.compile(
    r"(^|/)(dto|model|models|schema|schemas|types|entity|entities|vo|bean)s?(/|$)",
    re.IGNORECASE,
)
_SQL_PATH = re.compile(r"\.(sql)$|(^|/)(migration|migrations|schema)s?(/|$)", re.IGNORECASE)
_PROTO_PATH = re.compile(r"\.proto$", re.IGNORECASE)
_ENV_PATH = re.compile(r"(^|/)\.env|\.env\.|application.*\.(ya?ml|properties)$", re.IGNORECASE)


@dataclass
class ContractItem:
    path: str
    kind: str
    kind_zh: str
    excerpt: str
    hunk_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.path,
            "kind": self.kind,
            "kind_zh": self.kind_zh,
            "excerpt": self.excerpt,
            "hunk_id": self.hunk_id,
        }


@dataclass
class ContractScan:
    items: list[ContractItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [x.to_dict() for x in self.items],
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_contracts(diff: DiffSummary) -> ContractScan:
    """Never raises."""
    return call_or_default(
        lambda: _build(diff),
        lambda exc: ContractScan(
            skipped=True, reason="build_failed", error=str(exc)[:200]
        ),
    )


def _build(diff: DiffSummary) -> ContractScan:
    patch = diff.patch or ""
    if not patch.strip():
        return ContractScan(skipped=True, reason="no_patch", notes=["没有 patch"])
    first_hunk = {}
    for h in parse_hunks(patch):
        if h.path and h.path not in first_hunk:
            first_hunk[h.path] = h.hunk_id

    items: list[ContractItem] = []
    path = ""
    for raw in patch.splitlines():
        if raw.startswith("diff --git"):
            m = re.match(r"^diff --git a/.+ b/(.+)$", raw)
            path = m.group(1) if m else ""
            continue
        if raw.startswith("+++ "):
            plus = raw[4:].strip()
            if plus.startswith("b/"):
                path = plus[2:]
            continue
        if not path or not raw.startswith("+") or raw.startswith("+++"):
            continue
        hit = _classify(path, raw)
        if not hit:
            continue
        kind, kind_zh = hit
        excerpt = raw[1:].strip()[:80]
        items.append(
            ContractItem(
                path=path,
                kind=kind,
                kind_zh=kind_zh,
                excerpt=excerpt,
                hunk_id=first_hunk.get(path, ""),
            )
        )
        if len(items) >= _MAX_ITEMS:
            break
    notes = []
    if items:
        notes.append("只标 diff 内合同面增删，不是全仓 schema diff。")
    return ContractScan(items=items, notes=notes)


def _classify(path: str, line: str) -> tuple[str, str] | None:
    n = path.replace("\\", "/")
    if _SQL_PATH.search(n) and _SQL.search(line):
        return "sql", "SQL/迁移"
    if _PROTO_PATH.search(n) and _PROTO.search(line):
        return "proto", "Protobuf"
    if _ENV_PATH.search(n) and (_ENV_KEY.search(line) or _YAML_KEY.search(line)):
        return "config", "配置"
    if _FLAG.search(line):
        return "flag", "Feature flag"
    if _DTO_PARTS.search(n) and _DTO_FIELD.search(line):
        # skip method-looking lines with (
        if re.search(r"\([^;]*\)\s*\{?\s*$", line):
            return None
        return "dto", "DTO/类型"
    return None
