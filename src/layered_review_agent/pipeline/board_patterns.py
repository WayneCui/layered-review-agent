"""Cross-card mechanical patterns within an import batch."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

SIGNALS = ("unresolved_calls", "similar_capability", "blast_radius")
SIGNAL_ZH = {
    "unresolved_calls": "未解析调用",
    "similar_capability": "疑似重复实现同类能力",
    "blast_radius": "爆炸半径",
}
MAX_PATTERNS = 20


def _symbols(items: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(items, list):
        return out
    seen: set[str] = set()
    for row in items:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol") or "").strip()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
    return out


def aggregate_batch_patterns(
    cards: list[dict[str, Any]],
    findings_by_card: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Emit (signal, symbol) pairs that appear on ≥2 cards of the same batch.

    Cards with empty batch_id are ignored. findings_by_card maps card id to
    a mech_findings payload; missing entries count as empty. Batches are
    not merged with each other.
    """
    by_batch: dict[str, list[str]] = defaultdict(list)
    for card in cards:
        bid = str(card.get("batch_id") or "").strip()
        cid = str(card.get("id") or "")
        if not bid or not cid:
            continue
        by_batch[bid].append(cid)

    patterns: list[dict[str, Any]] = []
    for ids in by_batch.values():
        if len(ids) < 2:
            continue
        local: dict[tuple[str, str], list[str]] = defaultdict(list)
        for cid in ids:
            payload = findings_by_card.get(cid) or {}
            for signal in SIGNALS:
                for sym in _symbols(payload.get(signal)):
                    row = local[(signal, sym)]
                    if cid not in row:
                        row.append(cid)
        for (signal, sym), cids in local.items():
            if len(cids) < 2:
                continue
            patterns.append(
                {
                    "signal": signal,
                    "signal_zh": SIGNAL_ZH.get(signal, signal),
                    "symbol": sym,
                    "card_ids": cids,
                }
            )
    patterns.sort(key=lambda p: (-len(p["card_ids"]), p["signal"], p["symbol"]))
    return patterns[:MAX_PATTERNS]
