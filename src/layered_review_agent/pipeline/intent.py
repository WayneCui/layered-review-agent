"""L2 intent alignment: acceptance criteria vs change summary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.llm.client import LlmClient


@dataclass
class IntentResult:
    aligned: bool
    needs_spec: bool
    summary: str
    gaps: list[str]
    alignment_table: list[dict[str, Any]]
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "aligned": self.aligned,
            "needs_spec": self.needs_spec,
            "summary": self.summary,
            "gaps": self.gaps,
            "alignment_table": self.alignment_table,
        }


SYSTEM = (
    "你是代码评审助手，负责核对「代码变更」与「验收标准 / Agent prompt / 规格」是否对齐。"
    "只输出 JSON，字段：aligned (bool)、needs_spec (bool)、summary (str)、"
    "gaps (string 数组)、alignment_table (数组，元素为 {criterion, status, note})。"
    "status 只能是 met / unmet / unknown。"
    "summary、gaps、criterion、note 必须全部使用简体中文撰写。"
    "没有验收标准或规格时 needs_spec=true，summary 说明仅依据提交说明做了弱核对。"
)


def _zh_status(status: str) -> str:
    s = (status or "").strip().lower()
    return {"met": "满足", "unmet": "未满足", "unknown": "未知"}.get(s, status or "未知")


def run_intent(
    diff: DiffSummary,
    llm: LlmClient,
    *,
    acceptance_criteria: str = "",
) -> IntentResult:
    criteria = (acceptance_criteria or "").strip()
    file_list = "\n".join(f"- {f}" for f in diff.files[:80])
    user = (
        f"标题：{diff.title}\n"
        f"提交说明：{diff.commit_subject}\n"
        f"模式：{diff.mode}（{diff.base_ref}...{diff.head_ref}）\n"
        f"变更文件（{len(diff.files)}）：\n{file_list}\n\n"
        f"验收标准 / Agent prompt / 规格：\n{criteria or '（无）'}\n\n"
        f"Diff 摘录（截断）：\n{(diff.patch or '')[:8000]}"
    )
    raw = llm.complete_json(SYSTEM, user)
    aligned = bool(raw.get("aligned", True))
    needs_spec = bool(raw.get("needs_spec", not bool(criteria)))
    if not criteria:
        needs_spec = True
    gaps = [str(g) for g in (raw.get("gaps") or [])]
    table = []
    for row in raw.get("alignment_table") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "unknown")
        # Accept Chinese status from model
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
    )
