"""Mechanical scan: unresolved calls, blast radius, similar capability."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from layered_review_agent.git_source.diff import (
    DiffSummary,
    extract_added_symbols,
    extract_removed_symbols,
)
from layered_review_agent.git_source.search import (
    definition_pattern,
    list_matching_files,
)
from layered_review_agent.soft_fail import call_or_default

_CALL = re.compile(
    r"^\+(?!\+\+).*(?<![\w.])([A-Za-z_][A-Za-z0-9_]{2,})\s*\(",
    re.MULTILINE,
)
_CTX_DEF = re.compile(
    r"^ (?:export\s+)?(?:async\s+)?(?:def|function|fn|class|fun)\s+(\w+)",
    re.MULTILINE,
)
_IMPORT = re.compile(
    r"^\+\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+)|"
    r"import\s+(?:type\s+)?['\"](\.?[\w./-]+)['\"])",
    re.MULTILINE,
)
_GENERIC = {
    "main",
    "init",
    "test",
    "run",
    "get",
    "set",
    "data",
    "push",
    "pop",
    "map",
    "log",
    "error",
}
_MOCKITO = {
    "any",
    "anystring",
    "anyint",
    "anylong",
    "anyboolean",
    "anylists",
    "anymap",
    "eq",
    "when",
    "given",
    "verify",
    "mock",
    "spy",
    "thenreturn",
    "thenthrow",
    "doreturn",
    "dothrow",
    "donothing",
    "argumentcaptor",
    "extendwith",
    "assertthat",
    "asserttrue",
    "assertfalse",
    "assertequals",
    "assertnotnull",
    "assertj",
}
_KEYWORDS = {
    "if",
    "for",
    "while",
    "switch",
    "catch",
    "return",
    "new",
    "await",
    "yield",
    "print",
    "len",
    "str",
    "int",
    "list",
    "dict",
    "tuple",
    "range",
    "super",
    "this",
    "self",
    "cls",
    "type",
    "isinstance",
    "console",
    "require",
    "assert",
    "typeof",
    "void",
    "delete",
    "throw",
    "raise",
    "except",
    "try",
    "with",
    "from",
    "import",
    "class",
    "def",
    "function",
    "async",
    "true",
    "false",
    "null",
    "none",
    "undefined",
    "then",
    "finally",
    "promise",
    "object",
    "array",
    "string",
    "number",
    "math",
    "json",
    "date",
    "system",
    "exception",
    "export",
    "default",
}
_STDLIB_ROOTS = {
    "os",
    "sys",
    "re",
    "json",
    "typing",
    "pathlib",
    "collections",
    "itertools",
    "functools",
    "datetime",
    "java",
    "javax",
    "kotlin",
    "scala",
    "android",
    "react",
    "vue",
    "lodash",
    "numpy",
    "pandas",
}


@dataclass
class MechFindings:
    duplicate_helpers: list[dict]
    suspicious_calls: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unresolved_calls: list[dict] = field(default_factory=list)
    unresolved_imports: list[dict] = field(default_factory=list)
    blast_radius: list[dict] = field(default_factory=list)
    similar_capability: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "duplicate_helpers": self.duplicate_helpers,
            "similar_capability": self.similar_capability,
            "unresolved_calls": self.unresolved_calls,
            "unresolved_imports": self.unresolved_imports,
            "blast_radius": self.blast_radius,
            "suspicious_calls": self.suspicious_calls,
            "notes": self.notes,
        }


def run_mech_scan(diff: DiffSummary) -> MechFindings:
    """Never raises: empty lists + notes on failure."""
    return call_or_default(
        lambda: _scan(diff),
        lambda exc: MechFindings(
            duplicate_helpers=[],
            notes=[f"机械扫描失败：{str(exc)[:200]}"],
        ),
    )


def _scan(diff: DiffSummary) -> MechFindings:
    patch = diff.patch or ""
    repo = diff.repo_path
    added = extract_added_symbols(patch)
    removed = extract_removed_symbols(patch)
    enclosed = _enclosing_defs(patch)
    defined = set(added)

    unresolved = _unresolved_calls(patch, repo, defined)
    imports = _unresolved_imports(patch, repo)
    similar = _similar_capability(added, removed, repo)
    blast = _blast_radius(added, removed, enclosed, repo, set(diff.files or []))
    suspicious = _suspicious(patch)

    notes: list[str] = []
    if not added:
        notes.append("未在 patch 中检测到新增函数/方法定义")

    return MechFindings(
        duplicate_helpers=[
            {"symbol": s["symbol"], "existing_files": s["existing_files"]}
            for s in similar
            if s.get("reason") == "same_name"
        ],
        similar_capability=similar,
        unresolved_calls=unresolved,
        unresolved_imports=imports,
        blast_radius=blast,
        suspicious_calls=suspicious,
        notes=notes,
    )


def _unresolved_calls(
    patch: str, repo: Path, defined: set[str]
) -> list[dict]:
    found: list[str] = []
    seen: set[str] = set()
    for m in _CALL.finditer(patch):
        name = m.group(1)
        if name in seen or name in defined:
            continue
        low = name.lower()
        if low in _KEYWORDS or low in _GENERIC or low in _MOCKITO:
            continue
        seen.add(name)
        files = list_matching_files(repo, definition_pattern(name), max_files=1)
        if files:
            continue
        found.append(name)
        if len(found) >= 20:
            break
    return [{"symbol": n, "evidence": "added_call"} for n in found]


def _unresolved_imports(patch: str, repo: Path) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for m in _IMPORT.finditer(patch):
        mod = next((g for g in m.groups() if g), None)
        if not mod or mod in seen:
            continue
        seen.add(mod)
        if _looks_external(mod):
            continue
        stem = mod.strip("./").split("/")[-1].split(".")[-1]
        if not stem or stem.lower() in _STDLIB_ROOTS:
            continue
        hits = list_matching_files(repo, rf"\b{re.escape(stem)}\b", max_files=3)
        path_hits = [
            f
            for f in hits
            if stem in Path(f).stem or stem.replace("-", "_") in f.replace("\\", "/")
        ]
        if path_hits or hits:
            continue
        out.append({"module": mod, "evidence": "added_import"})
        if len(out) >= 10:
            break
    return out


def _looks_external(mod: str) -> bool:
    if mod.startswith("."):
        return False
    root = mod.split(".")[0].split("/")[0]
    return root.lower() in _STDLIB_ROOTS


def _similar_capability(
    added: list[str], removed: list[str], repo: Path
) -> list[dict]:
    new_defs = [s for s in added if s not in set(removed)]
    out: list[dict] = []
    for sym in new_defs[:30]:
        if sym.lower() in _GENERIC:
            continue
        files = list_matching_files(repo, rf"\b{re.escape(sym)}\b")
        if len(files) >= 3:
            out.append(
                {
                    "symbol": sym,
                    "existing_files": len(files),
                    "reason": "same_name",
                    "reason_zh": "同名已存在",
                    "sample_files": files[:5],
                }
            )
            continue
        variant = _nearest_variant(sym, repo)
        if variant:
            out.append(variant)
        if len(out) >= 15:
            break
    return out


def _nearest_variant(sym: str, repo: Path) -> dict | None:
    for alt in _name_variants(sym):
        if alt == sym:
            continue
        files = list_matching_files(repo, definition_pattern(alt), max_files=5)
        if files:
            return {
                "symbol": sym,
                "existing_files": len(files),
                "reason": "name_variant",
                "reason_zh": "近名已存在",
                "variant": alt,
                "sample_files": files[:5],
            }
    return None


def _name_variants(name: str) -> list[str]:
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    parts = [p for p in snake.split("_") if p]
    variants = [name, snake]
    if parts:
        variants.append("".join(p.title() for p in parts))
        variants.append(parts[0] + "".join(p.title() for p in parts[1:]))
    out: list[str] = []
    for v in variants:
        if v and v not in out:
            out.append(v)
    return out


def _enclosing_defs(patch: str) -> list[str]:
    """Nearest context ``def`` above a +/- line (body-only edits)."""
    names: list[str] = []
    last: str | None = None
    for raw in (patch or "").splitlines():
        if raw.startswith(("@@", "diff ", "+++", "---")):
            last = None
            continue
        ctx = _CTX_DEF.match(raw)
        if ctx:
            last = ctx.group(1)
            continue
        if (
            last
            and raw.startswith(("+", "-"))
            and not raw.startswith(("+++", "---"))
            and last not in names
        ):
            names.append(last)
    return names


def _blast_radius(
    added: list[str],
    removed: list[str],
    enclosed: list[str],
    repo: Path,
    changed_files: set[str],
) -> list[dict]:
    """Callers of modified (not brand-new) symbols."""
    changed: list[str] = []
    for s in list(added) + list(removed) + list(enclosed):
        if s not in changed:
            changed.append(s)
    # brand-new defs (added, not removed, not only enclosed-from-old-body) stay in similar
    brand_new = set(added) - set(removed) - set(enclosed)
    changed = [s for s in changed if s not in brand_new]
    out: list[dict] = []
    for sym in changed[:30]:
        if sym.lower() in _GENERIC:
            continue
        files = list_matching_files(repo, rf"\b{re.escape(sym)}\b")
        others = [f for f in files if f not in changed_files]
        if len(files) < 3:
            continue
        out.append(
            {
                "symbol": sym,
                "callers": len(files),
                "sample_files": (others or files)[:5],
            }
        )
        if len(out) >= 15:
            break
    return out


def _suspicious(patch: str) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for m in _CALL.finditer(patch):
        name = m.group(1)
        if (name.endswith("Async") or name.startswith("deprecated")) and name not in seen:
            seen.add(name)
            names.append(name)
    return names[:20]
