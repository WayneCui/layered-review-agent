"""Mechanical theme split hint when a branch diff is too large to review at once."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary

# Soft thresholds — hint only, never blocks.
_LOC_HINT = 800
_PATCH_HINT = 80_000
_MAX_GROUPS = 4
_MIN_GROUP = 2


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
    loc_threshold: int = _LOC_HINT,
    patch_threshold: int = _PATCH_HINT,
) -> VolumeHint:
    """Never raises. Suggests directory-clustered re-import scopes."""
    try:
        return _build(diff, loc_threshold, patch_threshold)
    except Exception as exc:  # noqa: BLE001
        return VolumeHint(skipped=True, reason="build_failed", error=str(exc)[:200])


def _build(diff: DiffSummary, loc_threshold: int, patch_threshold: int) -> VolumeHint:
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    loc = int(diff.effective_loc or 0)
    patch_len = len(diff.patch or "")
    if loc < loc_threshold and patch_len < patch_threshold:
        return VolumeHint(needed=False, notes=["体量未超过提示阈值。"])
    if not files:
        return VolumeHint(skipped=True, reason="no_files")

    buckets: dict[str, list[str]] = defaultdict(list)
    for path in files:
        buckets[_prefix(path)].append(path)

    ranked = sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    groups: list[dict[str, Any]] = []
    for prefix, paths in ranked:
        if len(groups) >= _MAX_GROUPS:
            break
        if len(paths) < _MIN_GROUP and len(ranked) > 1 and len(groups) > 0:
            # fold tiny leftovers into last group note
            continue
        groups.append(
            {
                "theme": prefix,
                "theme_zh": f"目录 {prefix}" if prefix != "." else "仓库根目录",
                "files": paths[:8],
                "file_count": len(paths),
                "hint": f"可另开一张卡，规格里点名这些路径后人工扫：{prefix}",
            }
        )
    notes = [
        "这不是自动拆 PR，只提示可按主题再导入净 diff。",
        f"当前有效行 {loc}，patch 约 {patch_len} 字符。",
    ]
    return VolumeHint(needed=True, groups=groups, notes=notes)


def _prefix(path: str) -> str:
    p = Path(path.replace("\\", "/"))
    parts = [x for x in p.parts if x not in (".", "")]
    if not parts:
        return "."
    dirs = parts[:-1]  # drop filename
    if not dirs:
        return "."
    return "/".join(dirs[:2])
