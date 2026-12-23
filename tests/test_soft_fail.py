"""Optional review steps fail soft, and only through the shared boundary."""

from __future__ import annotations

import ast
from pathlib import Path

from layered_review_agent.soft_fail import attempt, call_or_default

SRC = Path(__file__).resolve().parents[1] / "src" / "layered_review_agent"
ALLOWED = frozenset({"soft_fail.py"})


def test_call_or_default_returns_build_result():
    assert call_or_default(lambda: 7, lambda exc: 0) == 7


def test_call_or_default_records_failure_via_fallback():
    def boom() -> int:
        raise RuntimeError("nope")

    assert call_or_default(boom, lambda exc: str(exc)) == "nope"


def test_attempt_returns_value_or_logged_error():
    assert attempt(lambda: 7) == (7, None)

    def boom() -> int:
        raise RuntimeError("nope")

    value, err = attempt(boom)
    assert value is None
    assert isinstance(err, RuntimeError)
    assert str(err) == "nope"


def _catches_exception(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names: list[str] = []
    node = handler.type
    if isinstance(node, ast.Name):
        names.append(node.id)
    elif isinstance(node, ast.Tuple):
        names.extend(elt.id for elt in node.elts if isinstance(elt, ast.Name))
    return "Exception" in names or "BaseException" in names


def _reraises(handler: ast.ExceptHandler) -> bool:
    return any(isinstance(node, ast.Raise) for node in ast.walk(handler))


def swallowed_exception_sites(src: Path = SRC) -> list[str]:
    found: list[str] = []
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(src).as_posix()
        if rel in ALLOWED:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if _catches_exception(node) and not _reraises(node):
                found.append(f"{rel}:{node.lineno}")
    return found


def test_review_code_does_not_swallow_exception():
    sites = swallowed_exception_sites()
    assert sites == [], "bare Exception swallows must go through soft_fail:\n" + "\n".join(
        sites
    )


def test_checker_flags_a_new_swallow(tmp_path: Path):
    src = tmp_path / "layered_review_agent"
    src.mkdir()
    (src / "oops.py").write_text(
        "def f():\n    try:\n        return 1\n    except Exception:\n        return 0\n",
        encoding="utf-8",
    )
    assert swallowed_exception_sites(src) == ["oops.py:4"]
