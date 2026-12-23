"""Parse a unified diff into stable, clickable hunk anchors. No LLM."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_HUNK_HEADER = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$"
)
_GIT_B = re.compile(r"^diff --git a/.+ b/(.+)$")
_HUNK_ID = re.compile(r"^H\d+$")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

_PREVIEW_LINES = 12
_PREVIEW_CHARS = 400
_MAX_HUNKS = 80


@dataclass(frozen=True)
class DiffHunk:
    """One ``@@`` hunk. ``hunk_id`` is stable for the same patch (H1, H2, …)."""

    hunk_id: str
    path: str
    old_start: int
    new_start: int
    header: str
    preview: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "hunk_id": self.hunk_id,
            "path": self.path,
            "old_start": self.old_start,
            "new_start": self.new_start,
            "header": self.header,
            "preview": self.preview,
        }

    def to_location(self) -> dict[str, Any]:
        return {
            "hunk_id": self.hunk_id,
            "path": self.path,
            "new_start": self.new_start,
        }


def parse_hunks(patch: str) -> list[DiffHunk]:
    """Split a unified diff into hunks.

    Never raises: empty or malformed input yields ``[]``.
    ``hunk_id`` is ``H{n}`` in the order ``@@`` headers appear.
    """
    if not patch or not patch.strip():
        return []
    hunks: list[DiffHunk] = []
    path = ""
    minus_path = ""
    current: dict[str, Any] | None = None
    body: list[str] = []

    def flush() -> None:
        nonlocal current, body
        if current is None:
            return
        preview = "\n".join(body[:_PREVIEW_LINES])[:_PREVIEW_CHARS]
        hunks.append(
            DiffHunk(
                hunk_id=str(current["hunk_id"]),
                path=str(current["path"]),
                old_start=int(current["old_start"]),
                new_start=int(current["new_start"]),
                header=str(current["header"]),
                preview=preview,
            )
        )
        current = None
        body = []

    for raw in patch.splitlines():
        line = raw.rstrip("\n")
        if line.startswith("diff --git"):
            flush()
            m = _GIT_B.match(line)
            path = m.group(1) if m else ""
            minus_path = ""
            continue
        if line.startswith("--- "):
            minus_path = _strip_ab_prefix(line[4:])
            continue
        if line.startswith("+++ "):
            plus = _strip_ab_prefix(line[4:])
            if plus != "/dev/null":
                path = plus
            elif minus_path and minus_path != "/dev/null":
                path = minus_path
            continue
        hm = _HUNK_HEADER.match(line)
        if hm:
            flush()
            if len(hunks) >= _MAX_HUNKS:
                break
            current = {
                "hunk_id": f"H{len(hunks) + 1}",
                "path": path,
                "old_start": int(hm.group(1)),
                "new_start": int(hm.group(3)),
                "header": line if len(line) <= 120 else line[:120],
            }
            body = []
            continue
        if current is not None:
            body.append(line)
    flush()
    return hunks


def hunk_locations(patch: str) -> list[dict[str, Any]]:
    """Slim {hunk_id, path, new_start} for IDE jump. Never raises."""
    return [h.to_location() for h in parse_hunks(patch or "")]


def coerce_hunk_id(raw: Any, allowed: set[str]) -> str | None:
    """Accept ``H1`` / ``h1`` / ``1``; drop ids not in ``allowed``."""
    if raw is None or not allowed:
        return None
    s = str(raw).strip().upper()
    if not s:
        return None
    if s.isdigit():
        s = f"H{int(s)}"
    if not s.startswith("H"):
        s = f"H{s}"
    if _HUNK_ID.match(s) and s in allowed:
        return s
    return None


def guess_hunk_id(
    text: str,
    hunks: Sequence[DiffHunk],
    *,
    used: set[str] | None = None,
) -> str | None:
    """Pick the best hunk for ``text``. Falls back to first unused, then H1.

    Never invents ids. Returns ``None`` only when ``hunks`` is empty.
    """
    if not hunks:
        return None
    taken = used or set()
    best_id: str | None = None
    best_score = -1
    for h in hunks:
        score = _score_hunk(text, h)
        if h.hunk_id in taken:
            score -= 1
        if score > best_score:
            best_score = score
            best_id = h.hunk_id
    if best_score > 0 and best_id:
        return best_id
    for h in hunks:
        if h.hunk_id not in taken:
            return h.hunk_id
    return hunks[0].hunk_id


def backfill_hunk_ids(
    items: list[dict[str, Any]],
    hunks: Sequence[DiffHunk],
    *,
    text_keys: tuple[str, ...] = ("from", "to", "label", "text"),
) -> list[dict[str, Any]]:
    """Keep valid hunk_id; fill missing/invalid from hunk path/preview."""
    if not hunks or not items:
        return items
    allowed = {h.hunk_id for h in hunks}
    used: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        row = dict(item)
        hid = coerce_hunk_id(row.get("hunk_id"), allowed)
        if not hid:
            blob = " ".join(str(row.get(k) or "") for k in text_keys)
            hid = guess_hunk_id(blob, hunks, used=used)
        if hid:
            row["hunk_id"] = hid
            used.add(hid)
        out.append(row)
    return out


def _tokens(text: str) -> set[str]:
    found: set[str] = set()
    for m in _IDENT.finditer(text or ""):
        w = m.group(0)
        found.add(w.lower())
        for part in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", w):
            if len(part) >= 3:
                found.add(part.lower())
    return found


def _score_hunk(text: str, hunk: DiffHunk) -> int:
    toks = _tokens(text)
    if not toks:
        return 0
    score = 0
    stem = Path(hunk.path).stem.lower()
    if stem and stem in toks:
        score += 8
    parent = Path(hunk.path).parent.name.lower()
    if parent and parent in toks:
        score += 3
    hay = _tokens(hunk.path) | _tokens(hunk.preview) | _tokens(hunk.header)
    score += 2 * len(toks & hay)
    return score


def format_hunks_for_prompt(
    hunks: Sequence[DiffHunk], *, limit: int = 40
) -> str:
    """EVIDENCE block: LLM may only use these hunk_id values."""
    if not hunks:
        return "（无）"
    lines: list[str] = []
    for h in hunks[:limit]:
        lines.append(f"- {h.hunk_id} {h.path} {h.header}")
        for pl in (h.preview or "").splitlines()[:4]:
            lines.append(f"  {pl[:120]}")
    return "\n".join(lines)


def _strip_ab_prefix(path: str) -> str:
    p = path.strip()
    if p.startswith(("a/", "b/")):
        return p[2:]
    return p
