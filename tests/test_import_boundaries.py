"""Import boundaries: review logic must not depend on the board or CLI."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "layered_review_agent"
PACKAGE = "layered_review_agent"

# Lower layers may not import these packages.
FORBIDDEN: dict[str, frozenset[str]] = {
    "pipeline": frozenset({"api", "web", "orchestrator", "main"}),
    "git_source": frozenset({"api", "web", "orchestrator", "main", "pipeline", "db"}),
    "llm": frozenset({"api", "web", "orchestrator", "main", "pipeline", "db"}),
    "db": frozenset({"api", "web", "orchestrator", "main", "pipeline", "git_source"}),
    "state": frozenset(
        {"api", "web", "orchestrator", "main", "pipeline", "db", "git_source", "llm"}
    ),
    "config": frozenset(
        {"api", "web", "orchestrator", "main", "pipeline", "db", "git_source", "llm"}
    ),
}


def _package_root(module: str) -> str | None:
    prefix = f"{PACKAGE}."
    if module == PACKAGE or not module.startswith(prefix):
        return None
    return module[len(prefix) :].split(".", 1)[0]


def _module_name(path: Path, src: Path) -> str:
    rel = path.relative_to(src.parent)
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_from(path: Path, src: Path, node: ast.ImportFrom) -> list[str]:
    if node.level == 0:
        return [node.module] if node.module else []
    current = _module_name(path, src)
    package = current if path.name == "__init__.py" else current.rsplit(".", 1)[0]
    bits = package.split(".") if package else []
    up = node.level - 1
    if up:
        bits = bits[:-up] if up < len(bits) else []
    if node.module:
        bits.extend(node.module.split("."))
        return [".".join(bits)]
    return [".".join([*bits, alias.name]) for alias in node.names]


def _imported_roots(path: Path, src: Path = SRC) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.extend(_resolve_from(path, src, node))
        for name in names:
            root = _package_root(name)
            if root:
                found.add(root)
    return found


def _layer_files(layer: str, src: Path = SRC) -> list[Path]:
    target = src / f"{layer}.py"
    if target.is_file():
        return [target]
    directory = src / layer
    if not directory.is_dir():
        return []
    return sorted(directory.rglob("*.py"))


def collect_violations(src: Path = SRC) -> list[str]:
    violations: list[str] = []
    for layer, banned in FORBIDDEN.items():
        for path in _layer_files(layer, src):
            hit = sorted(_imported_roots(path, src) & banned)
            if hit:
                rel = path.relative_to(src)
                violations.append(f"{rel} imports {', '.join(hit)}")
    return violations


def test_lower_layers_do_not_import_board_or_cli():
    violations = collect_violations()
    assert violations == [], "import boundary broken:\n" + "\n".join(violations)


def test_checker_flags_pipeline_importing_api(tmp_path: Path):
    src = tmp_path / PACKAGE
    pipeline = src / "pipeline"
    pipeline.mkdir(parents=True)
    (src / "__init__.py").write_text("", encoding="utf-8")
    (pipeline / "__init__.py").write_text("", encoding="utf-8")
    bad = pipeline / "oops.py"
    bad.write_text(
        "from layered_review_agent.api.app import create_app\n",
        encoding="utf-8",
    )
    assert collect_violations(src) == ["pipeline/oops.py imports api"]

    bad.write_text("from ..api.app import create_app\n", encoding="utf-8")
    assert collect_violations(src) == ["pipeline/oops.py imports api"]
