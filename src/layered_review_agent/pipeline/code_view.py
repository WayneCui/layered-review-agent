"""L4 code view: diff-scoped sequence (and optional collab) from evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from layered_review_agent.git_source.diff import DiffSummary, extract_added_symbols
from layered_review_agent.git_source.hunks import (
    DiffHunk,
    backfill_hunk_ids,
    coerce_hunk_id,
    format_hunks_for_prompt,
    parse_hunks,
)
from layered_review_agent.llm.client import LlmClient
from layered_review_agent.pipeline.plantuml import render_png
from layered_review_agent.pipeline.read_guide import is_doc_path, is_test_path
from layered_review_agent.soft_fail import call_or_default

SYSTEM = (
    "You produce a diff-scoped code sequence for human code review. "
    "Reply JSON with keys: title (str), participants (array of "
    "{name, kind}), messages (array of {from, to, label, async, hunk_id}), "
    "collab_edges (array of {from, to, label}), notes (str). "
    "kind is actor|module|class|function. async is bool. "
    "Use ONLY participant names from the EVIDENCE list (exact name). "
    "hunk_id is required when HUNKS is non-empty and MUST be one of "
    "those ids (H1, H2, …). Do not invent hunk ids. "
    "5 to 9 participants. Messages must follow the critical path. "
    "collab_edges only if 3+ modules interact; otherwise []. "
    "Participants are production modules only — never test files, "
    "test_* functions, tests/ packages, or prose/docs (README, docs/, "
    ".md/.rst/.txt). "
    "title, label, notes MUST be Simplified Chinese. "
    "Do not invent names that are not in EVIDENCE."
)

_CLASS = re.compile(
    r"^\+\s*(?:export\s+)?(?:abstract\s+)?(?:class|interface|struct|enum|trait)\s+(\w+)",
    re.MULTILINE,
)
_IMPORT = re.compile(
    r"^\+\s*(?:from\s+([\w.]+)\s+import\s+([\w* ,]+)|import\s+([\w.]+))",
    re.MULTILINE,
)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class EvidenceItem:
    name: str
    kind: str  # file | module | class | function
    source: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "kind": self.kind, "source": self.source}


@dataclass
class CodeView:
    skipped: bool
    reason: str
    participants: list[dict[str, str]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    collab_edges: list[dict[str, str]] = field(default_factory=list)
    title: str = ""
    notes: str = ""
    puml: str = ""
    mermaid: str = ""
    collab_puml: str = ""
    sequence_png: str | None = None
    collab_png: str | None = None
    render_error: str | None = None
    evidence: list[dict[str, str]] = field(default_factory=list)
    hunks: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "skipped": self.skipped,
            "reason": self.reason,
            "title": self.title,
            "notes": self.notes,
            "participants": self.participants,
            "messages": self.messages,
            "collab_edges": self.collab_edges,
            "puml": self.puml,
            "mermaid": self.mermaid,
            "collab_puml": self.collab_puml,
            "sequence_png": self.sequence_png,
            "collab_png": self.collab_png,
            "render_error": self.render_error,
            "evidence": self.evidence,
            "hunks": self.hunks,
            "error": self.error,
        }


def should_build_code_view(
    *,
    risk_tier: str,
    critical_path: list[str],
    enabled: bool = True,
) -> tuple[bool, str]:
    if not enabled:
        return False, "disabled"
    if risk_tier == "R0":
        return False, "r0_skip"
    if risk_tier in ("R2", "R3"):
        return True, "risk_deep"
    if len(critical_path) >= 3:
        return True, "critical_path"
    return False, "r1_short_path"


def diagram_files(diff: DiffSummary) -> list[str]:
    """Files that may appear on sequence/collab diagrams.

    Test and doc paths are dropped when any production file changed.
    A test-only diff keeps the tests; a doc-only diff returns [].
    """
    files = [str(p) for p in (diff.files or []) if str(p).strip()]
    code = [f for f in files if not is_test_path(f) and not is_doc_path(f)]
    if code:
        return code
    non_doc = [f for f in files if not is_doc_path(f)]
    return non_doc if non_doc else []


def extract_evidence(diff: DiffSummary) -> list[EvidenceItem]:
    """Deterministic participant candidates from the patch. No LLM."""
    items: list[EvidenceItem] = []
    seen: set[str] = set()

    def _add(name: str, kind: str, source: str) -> None:
        name = (name or "").strip()
        if not name or name in seen or not _IDENT.match(name):
            return
        if name.lower() in {"self", "this", "cls", "super", "none", "true", "false"}:
            return
        seen.add(name)
        items.append(EvidenceItem(name=name, kind=kind, source=source))

    files = diagram_files(diff)
    for path in files[:24]:
        p = Path(path)
        _add(p.stem, "module", path)
        if p.parent.name and p.parent.name not in {".", "src", "lib", "app"}:
            _add(p.parent.name, "module", str(p.parent))

    hunks = parse_hunks(diff.patch or "")
    allow = set(files)
    blob = "\n".join(h.preview for h in hunks if h.path in allow) if allow else ""
    for m in _CLASS.finditer(blob):
        _add(m.group(1), "class", "patch")
    for sym in extract_added_symbols(blob)[:24]:
        _add(sym, "function", "patch")
    for m in _IMPORT.finditer(blob):
        pkg, names, single = m.group(1), m.group(2), m.group(3)
        if single:
            _add(single.split(".")[-1], "module", "import")
        if pkg:
            _add(pkg.split(".")[-1], "module", "import")
        if names:
            for part in names.split(","):
                part = part.strip().split(" as ")[-1].strip()
                if part and part != "*":
                    _add(part, "class", "import")
    return items[:40]


def build_code_view(
    diff: DiffSummary,
    llm: LlmClient,
    *,
    risk_tier: str,
    critical_path: list[str] | None = None,
    enabled: bool = True,
    render_dir: Path | None = None,
    card_id: str = "",
) -> CodeView:
    """Build sequence (+ optional collab). Never raises to caller intent."""
    path = list(critical_path or [])
    ok, reason = should_build_code_view(
        risk_tier=risk_tier, critical_path=path, enabled=enabled
    )
    evidence = extract_evidence(diff)
    hunks = parse_hunks(diff.patch or "")
    hunk_dicts = [h.to_dict() for h in hunks]
    if not ok:
        return CodeView(
            skipped=True,
            reason=reason,
            evidence=[e.to_dict() for e in evidence],
            hunks=hunk_dicts,
        )
    all_files = [str(f) for f in (diff.files or []) if str(f).strip()]
    if all_files and not diagram_files(diff) and all(is_doc_path(f) for f in all_files):
        return CodeView(
            skipped=True,
            reason="doc_only_skip",
            evidence=[e.to_dict() for e in evidence],
            hunks=hunk_dicts,
        )
    return call_or_default(
        lambda: _build(
            diff,
            llm,
            evidence=evidence,
            hunks=hunks,
            critical_path=path,
            reason=reason,
            render_dir=render_dir,
            card_id=card_id,
        ),
        lambda exc: CodeView(
            skipped=True,
            reason="build_failed",
            evidence=[e.to_dict() for e in evidence],
            hunks=hunk_dicts,
            error=str(exc)[:500],
        ),
    )


def _build(
    diff: DiffSummary,
    llm: LlmClient,
    *,
    evidence: list[EvidenceItem],
    hunks: list[DiffHunk],
    critical_path: list[str],
    reason: str,
    render_dir: Path | None,
    card_id: str,
) -> CodeView:
    allowed = {e.name: e for e in evidence}
    prompt_hunks = _hunks_for_diagram(diff, hunks)
    allowed_hunks = {h.hunk_id for h in prompt_hunks}
    raw: dict[str, Any] = {}
    if evidence:
        user = _user_prompt(diff, evidence, critical_path, prompt_hunks)
        raw = llm.complete_json(SYSTEM, user)
    participants, messages, edges = _sanitize(raw, allowed, allowed_hunks)
    if len(participants) < 2 or not messages:
        participants, messages, edges = _fallback(
            evidence, critical_path, hunks
        )
    messages = backfill_hunk_ids(messages, hunks)
    title = str(raw.get("title") or "").strip() or (diff.commit_subject or "关键路径")
    notes = str(raw.get("notes") or "").strip()
    puml = to_plantuml(title, participants, messages)
    mermaid = to_mermaid(title, participants, messages)
    collab_puml = ""
    if len(edges) >= 2:
        collab_puml = to_collab_puml(title, participants, edges)

    view = CodeView(
        skipped=False,
        reason=reason,
        title=title,
        notes=notes,
        participants=participants,
        messages=messages,
        collab_edges=edges,
        puml=puml,
        mermaid=mermaid,
        collab_puml=collab_puml,
        evidence=[e.to_dict() for e in evidence],
        hunks=[h.to_dict() for h in hunks],
    )
    if render_dir is not None:
        _maybe_render(view, render_dir, card_id)
    return view


def _hunks_for_diagram(diff: DiffSummary, hunks: list[DiffHunk]) -> list[DiffHunk]:
    allow = set(diagram_files(diff))
    if not allow:
        return []
    filtered = [h for h in hunks if h.path in allow]
    return filtered if filtered else hunks


def _user_prompt(
    diff: DiffSummary,
    evidence: list[EvidenceItem],
    critical_path: list[str],
    hunks: list[DiffHunk],
) -> str:
    ev_lines = "\n".join(
        f"- {e.name} [{e.kind}] {e.source}" for e in evidence
    )
    path_lines = "\n".join(f"- {s}" for s in critical_path[:12]) or "- （无）"
    files = "\n".join(f"- {f}" for f in diagram_files(diff)[:24])
    return (
        f"Title: {diff.title}\n"
        f"Commit: {diff.commit_subject}\n"
        f"Files:\n{files}\n\n"
        f"CRITICAL_PATH:\n{path_lines}\n\n"
        f"EVIDENCE:\n{ev_lines}\n\n"
        f"HUNKS (use only these hunk_id values):\n"
        f"{format_hunks_for_prompt(hunks)}\n\n"
        f"Diff excerpt:\n{(diff.patch or '')[:4000]}"
    )


def _sanitize(
    raw: dict[str, Any],
    allowed: dict[str, EvidenceItem],
    allowed_hunks: set[str],
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, str]]]:
    lookup = {k.lower(): k for k in allowed}

    def resolve(name: Any) -> str | None:
        n = str(name or "").strip()
        if not n:
            return None
        if n in allowed:
            return n
        return lookup.get(n.lower())

    parts: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in raw.get("participants") or []:
        if not isinstance(row, dict):
            continue
        name = resolve(row.get("name"))
        if name is None or name in seen:
            continue
        seen.add(name)
        kind = str(row.get("kind") or allowed[name].kind)
        if kind not in {"actor", "module", "class", "function"}:
            kind = allowed[name].kind
        parts.append({"name": name, "kind": kind})

    messages: list[dict[str, Any]] = []
    used: set[str] = set()
    for row in raw.get("messages") or []:
        if not isinstance(row, dict):
            continue
        src = resolve(row.get("from"))
        dst = resolve(row.get("to"))
        if src is None or dst is None or src == dst:
            continue
        label = str(row.get("label") or "调用").strip()[:80]
        msg: dict[str, Any] = {
            "from": src,
            "to": dst,
            "label": label,
            "async": bool(row.get("async")),
        }
        hid = coerce_hunk_id(row.get("hunk_id"), allowed_hunks)
        if hid:
            msg["hunk_id"] = hid
        messages.append(msg)
        used.add(src)
        used.add(dst)

    edges: list[dict[str, str]] = []
    for row in raw.get("collab_edges") or []:
        if not isinstance(row, dict):
            continue
        src = resolve(row.get("from"))
        dst = resolve(row.get("to"))
        if src is None or dst is None or src == dst:
            continue
        edges.append(
            {
                "from": src,
                "to": dst,
                "label": str(row.get("label") or "依赖").strip()[:40],
            }
        )
        used.add(src)
        used.add(dst)

    if used:
        parts = [p for p in parts if p["name"] in used] or parts
    # keep declaration order, cap
    return parts[:9], messages[:16], edges[:12]


def _fallback(
    evidence: list[EvidenceItem],
    critical_path: list[str],
    hunks: list[DiffHunk] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, str]]]:
    names = evidence[:6]
    if not names:
        return (
            [{"name": "Change", "kind": "actor"}],
            [],
            [],
        )
    labels = [s[:40] for s in critical_path[: max(1, len(names) - 1)]] or ["修改"]
    first_hunk = hunks[0].hunk_id if hunks else None

    def _msg(src: str, dst: str, label: str) -> dict[str, Any]:
        row: dict[str, Any] = {
            "from": src,
            "to": dst,
            "label": label,
            "async": False,
        }
        if first_hunk:
            row["hunk_id"] = first_hunk
        return row

    if len(names) == 1:
        return (
            [
                {"name": "Caller", "kind": "actor"},
                {"name": names[0].name, "kind": names[0].kind},
            ],
            [_msg("Caller", names[0].name, labels[0])],
            [],
        )
    parts = [{"name": e.name, "kind": e.kind} for e in names]
    messages: list[dict[str, Any]] = []
    for i in range(len(names) - 1):
        messages.append(
            _msg(names[i].name, names[i + 1].name, labels[i % len(labels)])
        )
    edges: list[dict[str, str]] = []
    modules = [e for e in names if e.kind in {"module", "class"}]
    if len(modules) >= 3:
        for i in range(len(modules) - 1):
            edges.append(
                {
                    "from": modules[i].name,
                    "to": modules[i + 1].name,
                    "label": "协作",
                }
            )
    return parts, messages, edges


def _puml_id(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not s:
        return "p"
    if s[0].isdigit():
        return "p_" + s
    return s


def to_plantuml(
    title: str,
    participants: list[dict[str, str]],
    messages: list[dict[str, Any]],
) -> str:
    lines = [
        "@startuml",
        "skinparam shadowing false",
        "skinparam sequenceArrowThickness 1",
        f"title { _escape(title) }",
    ]
    declared: set[str] = set()
    for p in participants:
        ident = _puml_id(p["name"])
        if ident in declared:
            continue
        declared.add(ident)
        kind = p.get("kind") or "module"
        if kind == "actor":
            lines.append(f'actor "{p["name"]}" as {ident}')
        else:
            lines.append(f'participant "{p["name"]}" as {ident}')
    for msg in messages:
        a = _puml_id(str(msg["from"]))
        b = _puml_id(str(msg["to"]))
        arrow = "->>" if msg.get("async") else "->"
        lines.append(f"{a} {arrow} {b}: {_escape(str(msg.get('label') or ''))}")
    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def to_mermaid(
    _title: str,
    participants: list[dict[str, str]],
    messages: list[dict[str, Any]],
) -> str:
    lines = ["sequenceDiagram", "    autonumber"]
    seen: set[str] = set()
    for p in participants:
        ident = _puml_id(p["name"])
        if ident in seen:
            continue
        seen.add(ident)
        kind = "actor" if p.get("kind") == "actor" else "participant"
        lines.append(f"    {kind} {ident} as {p['name']}")
    for msg in messages:
        a = _puml_id(str(msg["from"]))
        b = _puml_id(str(msg["to"]))
        arrow = "-->>" if msg.get("async") else "->>"
        label = str(msg.get("label") or "").replace(":", "：")
        lines.append(f"    {a}{arrow}{b}: {label}")
    return "\n".join(lines) + "\n"


def to_collab_puml(
    title: str,
    participants: list[dict[str, str]],
    edges: list[dict[str, str]],
) -> str:
    used = {e["from"] for e in edges} | {e["to"] for e in edges}
    lines = [
        "@startuml",
        "skinparam shadowing false",
        f"title { _escape(title) } — 协作",
    ]
    for p in participants:
        if p["name"] not in used:
            continue
        ident = _puml_id(p["name"])
        lines.append(f'component "{p["name"]}" as {ident}')
    for e in edges:
        a = _puml_id(e["from"])
        b = _puml_id(e["to"])
        lines.append(f"{a} --> {b}: {_escape(e.get('label') or '')}")
    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def _escape(text: str) -> str:
    return text.replace("\n", " ").replace('"', "'")[:120]


def _maybe_render(view: CodeView, render_dir: Path, card_id: str) -> None:
    rel_root = Path("code_views") / (card_id or render_dir.name)
    seq_path = render_dir / "sequence.png"
    err = render_png(view.puml, seq_path)
    if err:
        view.render_error = err
        return
    view.sequence_png = str(rel_root / "sequence.png")
    if view.collab_puml:
        collab_path = render_dir / "collab.png"
        cerr = render_png(view.collab_puml, collab_path)
        if cerr:
            view.render_error = (view.render_error or "") + ("; collab: " + cerr)
        else:
            view.collab_png = str(rel_root / "collab.png")
