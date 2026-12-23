"""User-facing blast radius: if this change is wrong, what breaks for users?"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.risk import RiskResult

_USER_SENSITIVE = re.compile(
    r"(auth|login|oauth|permission|rbac|payment|billing|stripe|webhook|"
    r"public.?api|signup|register)",
    re.IGNORECASE,
)
_DATA_PATH = re.compile(r"(migration|migrate|schema|model|entity|db/)", re.IGNORECASE)
_UI_PATH = re.compile(
    r"(\.(tsx|jsx|vue|css|scss|html)$|/ui/|/components/|frontend/)", re.IGNORECASE
)
_PERF_PATH = re.compile(r"(cache|perf|index|optimize|batch|latency)", re.IGNORECASE)

_VALID_CLASS = frozenset({"behavior", "performance", "presentation", "internal"})
_VALID_SEVERITY = frozenset({"high", "medium", "low"})
_VALID_CONFIDENCE = frozenset({"low", "medium", "high"})

_CLASS_ZH = {
    "behavior": "业务行为",
    "performance": "性能",
    "presentation": "界面展示",
    "internal": "内部/运维",
}


@dataclass
class UserFacingBlast:
    summary: str = ""
    surfaces: list[dict[str, Any]] = field(default_factory=list)
    change_class: str = "internal"
    change_class_zh: str = "内部/运维"
    confidence: str = "low"
    source: str = "mechanical"

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "surfaces": self.surfaces,
            "change_class": self.change_class,
            "change_class_zh": self.change_class_zh,
            "confidence": self.confidence,
            "source": self.source,
        }


def build_mechanical_user_blast(
    diff: DiffSummary,
    risk: RiskResult,
    mech: MechFindings,
) -> UserFacingBlast:
    """Never raises. Mechanical guess from paths, tier, and blast_radius."""
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    surfaces: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(name: str, severity: str, reason: str) -> None:
        key = f"{name}|{reason}"
        if key in seen:
            return
        seen.add(key)
        surfaces.append(
            {"name": name, "severity": severity, "reason": reason[:160]}
        )

    for path in files[:20]:
        if _USER_SENSITIVE.search(path):
            add("认证 / 支付 / 敏感用户路径", "high", f"触及 {path}")
        elif _DATA_PATH.search(path):
            add("数据持久化 / 迁移一致性", "high", f"触及 {path}")

    for row in (mech.blast_radius or [])[:4]:
        sym = str(row.get("symbol") or "").strip()
        if not sym:
            continue
        callers = int(row.get("callers") or 0)
        sev = "medium" if callers >= 3 else "low"
        add(
            f"依赖 {sym} 的上下游",
            sev,
            f"共享符号 {sym}，约 {callers} 处引用",
        )

    if risk.tier in ("R2", "R3") and not surfaces:
        add("高风险路径变更", "high", "、".join(risk.reasons[:2]) or risk.tier)

    change_class = _infer_change_class(files, risk)
    summary = _mechanical_summary(change_class, surfaces, risk, files)
    confidence = "medium" if surfaces else "low"
    if risk.tier == "R3" and surfaces:
        confidence = "high"

    return UserFacingBlast(
        summary=summary,
        surfaces=surfaces[:6],
        change_class=change_class,
        change_class_zh=_CLASS_ZH.get(change_class, change_class),
        confidence=confidence,
        source="mechanical",
    )


def merge_user_blast(
    llm_raw: Any,
    mechanical: UserFacingBlast,
) -> dict[str, Any]:
    """Prefer LLM narrative; keep mechanical surfaces when LLM is thin."""
    base = mechanical.to_dict()
    if not isinstance(llm_raw, dict):
        return base

    summary = str(llm_raw.get("summary") or "").strip() or base["summary"]
    change_class = str(llm_raw.get("change_class") or "").strip().lower()
    if change_class not in _VALID_CLASS:
        change_class = base["change_class"]
    confidence = str(llm_raw.get("confidence") or "").strip().lower()
    if confidence not in _VALID_CONFIDENCE:
        confidence = base["confidence"]

    llm_surfaces = _normalize_surfaces(llm_raw.get("surfaces"))
    surfaces = llm_surfaces if llm_surfaces else base["surfaces"]
    if llm_surfaces and base["surfaces"]:
        surfaces = _dedupe_surfaces(llm_surfaces + base["surfaces"])[:6]

    source = "merged" if llm_surfaces else ("llm" if summary != base["summary"] else "mechanical")
    return {
        "summary": summary[:300],
        "surfaces": surfaces,
        "change_class": change_class,
        "change_class_zh": _CLASS_ZH.get(change_class, change_class),
        "confidence": confidence,
        "source": source,
    }


def _infer_change_class(files: list[str], risk: RiskResult) -> str:
    if any(_USER_SENSITIVE.search(f) or _DATA_PATH.search(f) for f in files):
        return "behavior"
    if risk.tier in ("R2", "R3"):
        return "behavior"
    if files and all(_UI_PATH.search(f) for f in files):
        return "presentation"
    if any(_PERF_PATH.search(f) for f in files):
        return "performance"
    if any(_UI_PATH.search(f) for f in files):
        return "presentation"
    return "internal"


def _mechanical_summary(
    change_class: str,
    surfaces: list[dict[str, Any]],
    risk: RiskResult,
    files: list[str],
) -> str:
    if surfaces:
        names = "、".join(s["name"] for s in surfaces[:3])
        return f"若变更有误，可能影响：{names}（{_CLASS_ZH.get(change_class, change_class)}）。"
    if risk.tier == "R0":
        return "低风险变更：主要影响构建/依赖，面向用户功能影响有限。"
    hint = _path_hint(files)
    if hint:
        return f"需核对 {hint} 是否在面向用户路径上产生非预期行为。"
    return "未能从路径机械推断用户面影响，请结合 diff 与业务上下文判断。"


def _path_hint(files: list[str]) -> str:
    if not files:
        return ""
    return files[0] if len(files) == 1 else f"{files[0]} 等 {len(files)} 个文件"


def _normalize_surfaces(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if not name:
            continue
        sev = str(item.get("severity") or "medium").strip().lower()
        if sev not in _VALID_SEVERITY:
            sev = "medium"
        out.append({"name": name[:80], "severity": sev, "reason": reason[:160]})
    return out


def _dedupe_surfaces(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = row.get("name") or ""
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out
