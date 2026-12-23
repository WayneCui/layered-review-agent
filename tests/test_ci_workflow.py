"""CI must run the same lint, typecheck, and test commands as the README."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
README = ROOT / "README.md"

RUFF = "uv run ruff check src tests scripts"
MYPY = "uv run mypy"
PYTEST = "uv run pytest -q"
BOARD = "uv run python scripts/verify_board.py"


def test_ci_runs_ruff_mypy_and_pytest():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert RUFF in text
    assert MYPY in text
    assert PYTEST in text
    assert BOARD in text


def test_readme_lists_the_ci_commands():
    text = README.read_text(encoding="utf-8")
    assert RUFF in text
    assert MYPY in text
    assert PYTEST in text
    assert BOARD in text
