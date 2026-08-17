"""L2 intent alignment: acceptance criteria vs change summary."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.llm.client import LlmClient

_PATCH_CAP = 512_000
_GIT_B = re.compile(r"^diff --git a/.+ b/(.+)$")


@dataclass
class IntentResult:
    aligned: bool
    needs_spec: bool
    summary: str
    gaps: list[str]
    alignment_table: list[dict[str, Any]]
    raw: dict[str, Any]
    omitted_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "aligned": self.aligned,
            "needs_spec": self.needs_spec,
            "summary": self.summary,
            "gaps": self.gaps,
            "alignment_table": self.alignment_table,
            "omitted_files": self.omitted_files,
        }


SYSTEM = (
    "你是代码评审助手，负责核对「代码变更」与「验收标准 / Agent prompt / 规格」是否对齐。"
    "只输出 JSON，字段：aligned (bool)、needs_spec (bool)、summary (str)、"
    "gaps (string 数组)、alignment_table (数组，元素为 {criterion, status, note})。"
    "status 只能是 met / unmet / unknown。"
    "summary、gaps、criterion、note 必须全部使用简体中文撰写。"
    "没有验收标准或规格时 needs_spec=true，summary 说明仅依据提交说明做了弱核对。"
    "若提供「仓库规则摘录」，只核对这些已写出的条款是否被违反，写入 gaps；"
    "不要发明仓库没有写过的规则。"
    "变更文件列表是完整的。Diff 正文默认是完整 patch。"
    "只有提示「已截断」时才允许说某文件正文未放入；"
    "不要把「摘录里没看到」说成「缺少该文件的 diff」。"
)


def _zh_status(status: str) -> str:
    s = (status or "").strip().lower()
    return {"met": "满足", "unmet": "未满足", "unknown": "未知"}.get(s, status or "未知")


def _path_mentioned(path: str, criteria: str) -> bool:
    if not path or not criteria:
        return False
    blob = criteria.lower()
    rel = path.lower()
    name = Path(path).name.lower()
    stem = Path(path).stem.lower()
    if rel in blob or name in blob:
        return True
    return bool(stem) and len(stem) >= 4 and stem in blob


def _file_chunks(patch: str) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    path = ""
    buf: list[str] = []

    def flush() -> None:
        nonlocal path, buf
        if buf:
            chunks.append((path, "".join(buf)))
        path = ""
        buf = []

    for raw in (patch or "").splitlines(keepends=True):
        if raw.startswith("diff --git"):
            flush()
            m = _GIT_B.match(raw.rstrip("\n"))
            path = m.group(1).strip() if m else ""
            buf = [raw]
            continue
        buf.append(raw)
    flush()
    return chunks


def select_intent_patch(
    patch: str,
    criteria: str = "",
    *,
    cap: int = _PATCH_CAP,
) -> tuple[str, list[str]]:
    """Full patch, or spec-first slice when over cap. Returns (text, omitted paths)."""
    raw = patch or ""
    if len(raw) <= cap:
        return raw, []
    mentioned: list[tuple[str, str]] = []
    rest: list[tuple[str, str]] = []
    for item in _file_chunks(raw):
        (mentioned if _path_mentioned(item[0], criteria) else rest).append(item)
    chosen: list[str] = []
    omitted: list[str] = []
    used = 0
    for path, text in mentioned + rest:
        room = cap - used
        if room <= 0:
            if path:
                omitted.append(path)
            continue
        if len(text) <= room:
            chosen.append(text)
            used += len(text)
            continue
        chosen.append(text[:room])
        used = cap
        if path:
            omitted.append(path)
    return "".join(chosen), omitted


def run_intent(
    diff: DiffSummary,
    llm: LlmClient,
    *,
    acceptance_criteria: str = "",
    repo_rules_block: str = "",
) -> IntentResult:
    criteria = (acceptance_criteria or "").strip()
    file_list = "\n".join(f"- {f}" for f in diff.files[:80])
    patch_text, omitted = select_intent_patch(diff.patch or "", criteria)
    if omitted:
        label = "Diff（过长，已按规格点名文件优先截断）"
        omit_note = "未放入 Diff 的文件：" + "、".join(omitted) + "。不要写成「变更中不存在」。"
    else:
        label = "完整 Diff"
        omit_note = ""
    user = (
        f"标题：{diff.title}\n"
        f"提交说明：{diff.commit_subject}\n"
        f"模式：{diff.mode}（{diff.base_ref}...{diff.head_ref}）\n"
        f"变更文件（{len(diff.files)}）：\n{file_list}\n\n"
        f"验收标准 / Agent prompt / 规格：\n{criteria or '（无）'}\n\n"
        f"{label}：\n{patch_text}"
    )
    if (repo_rules_block or "").strip():
        user += f"\n\n{repo_rules_block.strip()}"
    if omit_note:
        user += f"\n\n{omit_note}"
    raw = llm.complete_json(SYSTEM, user)
    aligned = bool(raw.get("aligned", True))
    needs_spec = bool(raw.get("needs_spec", not bool(criteria)))
    if not criteria:
        needs_spec = True
    gaps = [str(g) for g in (raw.get("gaps") or [])]
    if omitted:
        note = "patch 过长已截断，未放入：" + "、".join(omitted)
        if note not in gaps:
            gaps.append(note)
    table = []
    for row in raw.get("alignment_table") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "unknown")
        zh_map = {"满足": "met", "未满足": "unmet", "未知": "unknown"}
        if status in zh_map:
            status = zh_map[status]
        entry = {
            "criterion": str(row.get("criterion") or ""),
            "status": status,
            "status_zh": _zh_status(status),
            "note": str(row.get("note") or ""),
        }
        table.append(entry)
        if status.lower() == "unmet":
            aligned = False
            gap = entry["criterion"] or entry["note"] or "未满足验收点"
            if gap not in gaps:
                gaps.append(gap)
    summary = str(raw.get("summary") or "")
    return IntentResult(
        aligned=aligned,
        needs_spec=needs_spec,
        summary=summary,
        gaps=gaps,
        alignment_table=table,
        raw=raw,
        omitted_files=list(omitted),
    )
