"""Diff-scoped reading order and the inbound handler above the change.

Mechanical only. Tells a newcomer where to start; not a full call graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.pipeline.entry_anchors import (
    EntryAnchor,
    file_patches,
    find_entry_anchors,
    first_hunk_ids,
)
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.path_kind import (
    ROLE_RANK,
    ROLE_ZH,
    is_doc_path,
    is_test_path,
)
from layered_review_agent.pipeline.path_kind import role as path_role
from layered_review_agent.soft_fail import call_or_default

_MAX_ORDER = 12
_MAX_SYMBOLS = 3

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
    return call_or_default(
        lambda: _build(diff, mech),
        lambda exc: ReadGuide(
            skipped=True, reason="build_failed", error=str(exc)[:200]
        ),
    )


def _build(diff: DiffSummary, mech: MechFindings) -> ReadGuide:
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    if not files:
        return ReadGuide(skipped=True, reason="no_files", notes=["没有变更文件"])

    patch = diff.patch or ""
    by_file = file_patches(patch)
    first_hunk = first_hunk_ids(patch)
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
        key=lambda pair: (
            ROLE_RANK[path_role(pair[1], by_file.get(pair[1], ""))],
            pair[0],
        ),
    )
    out: list[ReadItem] = []
    for _, path in ranked[:_MAX_ORDER]:
        blob = by_file.get(path, "")
        file_role = path_role(path, blob)
        out.append(
            ReadItem(
                path=path,
                role=file_role,
                role_zh=ROLE_ZH[file_role],
                why=_why(blob, file_role),
                hunk_id=first_hunk.get(path, ""),
            )
        )
    return out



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



__all__ = [
    "EntryAnchor",
    "ReadGuide",
    "ReadItem",
    "build_read_guide",
    "find_entry_anchors",
    "is_doc_path",
    "is_test_path",
]
