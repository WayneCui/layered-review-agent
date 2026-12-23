"""Split-card hints by independently verifiable logical steps, not LOC."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.soft_fail import call_or_default

_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|_test\.\w+$|\.spec\.\w+$|\.test\.\w+$",
    re.IGNORECASE,
)
_DATA = re.compile(r"(migration|migrate|schema|/db/|\.sql$)", re.IGNORECASE)
_CONTRACT = re.compile(
    r"(openapi|swagger|\.proto$|public.?api|/api/|graphql)", re.IGNORECASE
)
_BEHAVIOR = re.compile(
    r"(auth|login|oauth|permission|payment|billing|webhook|rbac)", re.IGNORECASE
)
_PRESENTATION = re.compile(
    r"(\.(tsx|jsx|vue|css|scss|html)$|/ui/|/components/|frontend/)", re.IGNORECASE
)

_THEME_ZH = {
    "data": "数据层（迁移/持久化）",
    "contract": "契约层（API/schema）",
    "behavior": "业务行为（鉴权/支付等）",
    "presentation": "界面展示",
    "internal": "内部实现",
}

_HINTS = {
    "data": "可另开一张卡：仅验证数据层可回滚（迁移/默认值/数据修复），不要按行数再切。",
    "contract": "可另开一张卡：仅验证对外契约与兼容策略，单独做契约测试。",
    "behavior": "可另开一张卡：仅验证业务行为变更与失败路径，不要与 UI 混在同一张。",
    "presentation": "可另开一张卡：仅验证界面/文案展示，flag 关时行为不变。",
    "internal": "可另开一张卡：仅验证内部重构/工具变更，与数据/契约步骤分开。",
}

_SPLIT_NOTES = [
    "拆卡标准：一个可独立验证的逻辑步骤——本步能否单独验收、爆炸半径是否落在本卡、能否只回滚本卡。",
    "不要按行数或「尽量小」拆；单主题的大 rename 不必拆。",
]


@dataclass
class VolumeHint:
    needed: bool = False
    groups: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "needed": self.needed,
            "groups": self.groups,
            "notes": self.notes,
            "skipped": self.skipped,
            "reason": self.reason,
            "error": self.error,
        }


def build_volume_hint(
    diff: DiffSummary,
    *,
    loc_threshold: int = 800,
    patch_threshold: int = 80_000,
) -> VolumeHint:
    """Never raises. Suggests logical-step re-import scopes, not LOC splits."""
    return call_or_default(
        lambda: _build(diff, loc_threshold, patch_threshold),
        lambda exc: VolumeHint(
            skipped=True, reason="build_failed", error=str(exc)[:200]
        ),
    )


def _build(diff: DiffSummary, loc_threshold: int, patch_threshold: int) -> VolumeHint:
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    if not files:
        return VolumeHint(skipped=True, reason="no_files")

    loc = int(diff.effective_loc or 0)
    patch_len = len(diff.patch or "")
    buckets: dict[str, list[str]] = defaultdict(list)

    for path in files:
        theme = _theme_for_path(path)
        buckets[theme].append(path)

    themes = [t for t, paths in buckets.items() if paths]
    if len(themes) < 2:
        notes = list(_SPLIT_NOTES[:1])
        notes.append(f"当前为单一逻辑主题（{_THEME_ZH.get(themes[0], themes[0]) if themes else '—'}），不必拆卡。")
        if loc >= loc_threshold or patch_len >= patch_threshold:
            notes.append(f"体量大（有效行 {loc}）但主题单一，建议整卡审而非按行数切。")
        return VolumeHint(needed=False, notes=notes)

    groups: list[dict[str, Any]] = []
    for theme in sorted(themes, key=_theme_rank):
        paths = buckets[theme]
        groups.append(
            {
                "theme": theme,
                "theme_zh": _THEME_ZH.get(theme, theme),
                "files": paths[:8],
                "file_count": len(paths),
                "hint": _HINTS.get(theme, _HINTS["internal"]),
            }
        )

    notes = list(_SPLIT_NOTES)
    notes.append(
        f"检测到 {len(themes)} 个可独立验证主题；有效行 {loc}，patch 约 {patch_len} 字符（体量仅供参考）。"
    )
    return VolumeHint(needed=True, groups=groups, notes=notes)


def _theme_for_path(path: str) -> str:
    if _TEST_PATH.search(path):
        return _theme_for_path(_paired_source(path))
    if _DATA.search(path):
        return "data"
    if _CONTRACT.search(path):
        return "contract"
    if _BEHAVIOR.search(path):
        return "behavior"
    if _PRESENTATION.search(path):
        return "presentation"
    return "internal"


def _paired_source(test_path: str) -> str:
    p = Path(test_path.replace("\\", "/"))
    name = p.name
    for suffix in (".test.ts", ".spec.ts", ".test.js", ".spec.js", ".test.py"):
        if name.endswith(suffix):
            return str(p.parent.parent / "src" / (name[: -len(suffix)] + ".ts"))
    if name.startswith("test_") and name.endswith(".py"):
        return str(p.parent / name[5:])
    return test_path


def _theme_rank(theme: str) -> int:
    order = {"data": 0, "contract": 1, "behavior": 2, "presentation": 3, "internal": 4}
    return order.get(theme, 99)
