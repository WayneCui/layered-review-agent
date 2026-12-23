"""Human-must-judge items: severity, normalize, stance. Not a parallel findings list."""

from __future__ import annotations

import hashlib
import re
from typing import Any

SEVERITIES = ("suggestion", "warning", "critical")
SOURCES = ("llm", "intent_gap", "gate", "repo_rule")
RESOLUTIONS = ("open", "still_open", "likely_fixed", "new")

STANCE_ZH = {
    "suggestion_only": "仅建议",
    "has_warning": "有警告",
    "has_critical": "有 critical",
}

_MAX_JUDGE = 5
_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return _WS.sub(" ", (text or "").strip()).lower()


def item_id(text: str, source: str = "") -> str:
    raw = f"{source}|{normalize_text(text)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def _coerce_severity(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in SEVERITIES:
        return s
    return "warning"


def _coerce_source(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in SOURCES:
        return s
    return "llm"


def _coerce_resolution(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in RESOLUTIONS:
        return s
    return "open"


def normalize_item(raw: Any, *, default_source: str = "llm") -> dict[str, Any] | None:
    """Accept str or {text, severity, ...}. Invalid → None."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text.startswith("patch 过长已截断"):
            return None
        return {
            "id": item_id(text, default_source),
            "text": text,
            "severity": "warning",
            "source": _coerce_source(default_source),
            "resolution": "open",
        }
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text or text.startswith("patch 过长已截断"):
        return None
    source = _coerce_source(raw.get("source") or default_source)
    return {
        "id": str(raw.get("id") or item_id(text, source)),
        "text": text,
        "severity": _coerce_severity(raw.get("severity")),
        "source": source,
        "resolution": _coerce_resolution(raw.get("resolution")),
    }


def normalize_items(raw: Any, *, default_source: str = "llm") -> list[dict[str, Any]]:
    """Compat: old string[] → JudgeItem dicts (severity=warning)."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in raw:
        item = normalize_item(row, default_source=default_source)
        if item is None:
            continue
        key = normalize_text(item["text"])
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def merge_judges(
    llm_items: list[Any],
    mechanical: list[Any] | None = None,
    *,
    max_open: int = _MAX_JUDGE,
) -> list[dict[str, Any]]:
    """Merge mechanical (first) then LLM; cap open items. Returns JudgeItem dicts."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in list(mechanical or []) + list(llm_items or []):
        default = "llm"
        if isinstance(row, dict) and row.get("source"):
            default = str(row.get("source") or "llm")
        item = normalize_item(row, default_source=default)
        if item is None:
            continue
        key = normalize_text(item["text"])
        if key in seen:
            continue
        seen.add(key)
        if item.get("resolution") not in ("likely_fixed",) and sum(
            1 for x in out if x.get("resolution") != "likely_fixed"
        ) >= max_open:
            continue
        out.append(item)
    return out


def judge_stance(items: list[dict[str, Any]] | list[Any]) -> str:
    """suggestion_only | has_warning | has_critical (open items only)."""
    open_items = [
        i
        for i in normalize_items(items)
        if i.get("resolution") != "likely_fixed"
    ]
    if not open_items:
        return "suggestion_only"
    if any(i["severity"] == "critical" for i in open_items):
        return "has_critical"
    if any(i["severity"] == "warning" for i in open_items):
        return "has_warning"
    return "suggestion_only"


def stance_zh(stance: str) -> str:
    return STANCE_ZH.get(stance, stance)


def finish_review_label(stance: str) -> str:
    if stance == "has_critical":
        return "有 critical，确认后再过"
    if stance == "has_warning":
        return "带着意见通过"
    return "完成精读"


def mechanical_from_sources(
    *,
    intent_gaps: list[str] | None = None,
    gate_warnings: list[str] | None = None,
    repo_rule_items: list[str] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for text in intent_gaps or []:
        item = normalize_item(text, default_source="intent_gap")
        if item:
            rows.append(item)
    for text in gate_warnings or []:
        item = normalize_item(text, default_source="gate")
        if item:
            rows.append(item)
    for text in repo_rule_items or []:
        item = normalize_item(text, default_source="repo_rule")
        if item:
            rows.append(item)
    return rows
