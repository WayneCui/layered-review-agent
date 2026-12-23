"""User-facing board map: names an agent can look up without guessing the DOM."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from layered_review_agent.state.machine import COLUMN_LABELS

STATIC = Path(__file__).resolve().parent / "static"


@dataclass(frozen=True)
class Feature:
    id: str
    name: str
    aliases: tuple[str, ...]
    where: str
    open: str
    needles: tuple[str, ...]
    evidence: str = ""


FEATURES: tuple[Feature, ...] = (
    Feature(
        id="import_card",
        name="导入单卡",
        aliases=("导入", "import"),
        where="顶栏导入条",
        open="填 Repo，选 Mode，点「导入单卡」",
        needles=("导入单卡", "Repo", "Mode"),
    ),
    Feature(
        id="batch_import",
        name="批量导入并 Run",
        aliases=("批量导入",),
        where="顶栏导入条，仅 branch 模式",
        open="选功能分支后点「批量导入并 Run」",
        needles=("批量导入并 Run",),
    ),
    Feature(
        id="inbox",
        name="收件箱",
        aliases=("Inbox",),
        where="看板第一列",
        open="导入成功后卡片出现在收件箱",
        needles=("收件箱",),
        evidence="01-inbox.png",
    ),
    Feature(
        id="run",
        name="Run",
        aliases=("跑卡", "重开并 Run"),
        where="卡片底部动作",
        open="在收件箱或已阻断卡片上点 Run",
        needles=("Run", "重开并 Run"),
    ),
    Feature(
        id="waiting_human",
        name="待人工",
        aliases=("Waiting Human", "waiting_human"),
        where="看板「待人工」列",
        open="R2/R3 卡片 Run 之后停在这里",
        needles=("待人工",),
    ),
    Feature(
        id="rereview",
        name="重审",
        aliases=("重跑 L4", "rerun L4"),
        where="待人工卡片底部",
        open="点「重审」，带着上次判断项再跑 L4",
        needles=("重审", "带着上次判断项重跑 L4"),
    ),
    Feature(
        id="finish_review",
        name="完成精读",
        aliases=("带着意见通过", "有 critical，确认后再过"),
        where="待人工卡片底部",
        open="点完成精读按钮，卡片进入 L5 确认",
        needles=("完成精读", "带着意见通过", "有 critical，确认后再过"),
    ),
    Feature(
        id="briefing",
        name="审阅简报",
        aliases=("简报", "briefing"),
        where="卡片抽屉上半",
        open="点卡片打开抽屉，必要时点最大化",
        needles=("审阅简报", "最大化"),
        evidence="02-briefing.png",
    ),
    Feature(
        id="locate_map",
        name="变更定位图",
        aliases=("定位图", "locate map"),
        where="审阅简报底部",
        open="打开卡片抽屉，点「放大」看全图",
        needles=("变更定位图", "放大", "map-zoom-panel"),
        evidence="03-locate-map.png",
    ),
    Feature(
        id="code_view",
        name="关键路径图",
        aliases=("时序图", "code view"),
        where="抽屉中折叠的「关键路径图」",
        open="展开该节；未生成时可点重新生成",
        needles=("关键路径图", "重新生成"),
    ),
    Feature(
        id="full_diff",
        name="打开完整 diff",
        aliases=("完整 diff", "full diff"),
        where="审阅简报动作行，以及 Diff 摘要",
        open="点「打开完整 diff」，或展开「完整 diff」",
        needles=("打开完整 diff", "完整 diff"),
    ),
    Feature(
        id="intent",
        name="意图核对",
        aliases=("L2", "intent"),
        where="抽屉中折叠的「意图核对」",
        open="展开该节查看对齐结果",
        needles=("意图核对",),
    ),
    Feature(
        id="risk",
        name="风险分级",
        aliases=("L3", "risk"),
        where="抽屉中折叠的「风险分级」",
        open="展开该节查看 R0–R3",
        needles=("风险分级",),
    ),
    Feature(
        id="l5",
        name="L5 知识确认",
        aliases=("L5", "L5确认", "知识确认"),
        where="抽屉下半，卡片在「L5 确认」列",
        open="完成精读后点 L5 列卡片",
        needles=("L5 知识确认", "L5 确认"),
        evidence="04-l5.png",
    ),
    Feature(
        id="release_context",
        name="保存发布上下文",
        aliases=("变更动机", "安全回滚方案", "回滚"),
        where="L5 知识确认表单",
        open="填写变更动机和安全回滚方案后点保存",
        needles=("变更动机", "安全回滚方案", "保存发布上下文"),
    ),
    Feature(
        id="knowledge_ok",
        name="审阅者已确认",
        aliases=("确认理解", "knowledge_ok"),
        where="L5 确认列卡片底部",
        open="保存回滚方案后点「审阅者已确认」",
        needles=("审阅者已确认",),
    ),
    Feature(
        id="knowledge_fail",
        name="讲不清",
        aliases=("knowledge_fail",),
        where="L5 确认列卡片底部",
        open="点「讲不清」，卡片进入已阻断",
        needles=("讲不清",),
    ),
    Feature(
        id="recitation",
        name="口述整理",
        aliases=("整理要点", "口述"),
        where="L5 知识确认里的折叠节",
        open="展开「口述整理（可选）」，贴入口述后点整理要点",
        needles=("口述整理（可选）", "整理要点"),
    ),
    Feature(
        id="block",
        name="阻断",
        aliases=("block",),
        where="卡片底部动作",
        open="点「阻断」",
        needles=("阻断",),
    ),
)


def ui_sources() -> str:
    parts = [
        path.read_text(encoding="utf-8")
        for path in sorted(STATIC.glob("*.html"))
    ]
    parts.append((STATIC / "board_view.js").read_text(encoding="utf-8"))
    parts.append("\n".join(COLUMN_LABELS.values()))
    return "\n".join(parts)


def feature(feature_id: str) -> Feature:
    for item in FEATURES:
        if item.id == feature_id:
            return item
    raise KeyError(feature_id)


def find_feature(query: str) -> Feature:
    """Resolve a user phrase such as 「定位图」 or 「L5」 to one feature."""
    text = (query or "").strip()
    if not text:
        raise KeyError("empty feature query")
    lowered = text.lower()
    exact: list[Feature] = []
    partial: list[Feature] = []
    for item in FEATURES:
        names = (item.id, item.name, *item.aliases)
        if any(lowered == name.lower() for name in names):
            exact.append(item)
        elif any(lowered in name.lower() or name.lower() in lowered for name in names):
            partial.append(item)
    hits = exact or partial
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise KeyError(f"unknown feature: {text}")
    ids = ", ".join(item.id for item in hits)
    raise KeyError(f"ambiguous feature {text!r}: {ids}")


def missing_needles(source: str | None = None) -> list[str]:
    blob = ui_sources() if source is None else source
    missing: list[str] = []
    for item in FEATURES:
        for needle in item.needles:
            if needle not in blob:
                missing.append(f"{item.id}: {needle}")
    return missing
