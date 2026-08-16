"""Deep links from a local repo path + hunk location into an editor."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

Editor = str  # idea | cursor | vscode

_EXT_IDEA = {".java", ".kt", ".kts"}
_EXT_CURSOR = {
    ".py",
    ".pyi",
    ".pyw",
    ".ipynb",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".vue",
}
_MARKERS_IDEA = (
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
)
_MARKERS_PY = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "Pipfile",
    "poetry.lock",
)
_MARKERS_NODE = ("package.json",)

LABELS = {"idea": "IDEA", "cursor": "Cursor", "vscode": "VS Code"}


def resolve_target(repo_path: str, rel_path: str) -> Path | None:
    """Absolute file path if it stays under the repo root."""
    root_raw = str(repo_path or "").strip()
    rel = str(rel_path or "").strip().lstrip("/")
    if not root_raw or not rel or rel.startswith(".."):
        return None
    root = Path(root_raw).expanduser().resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def detect_editor(repo_path: str | Path, rel_path: str = "") -> Editor:
    """Pick an editor: file suffix first, then repo markers.

    Java/Kotlin files and Maven/Gradle roots → IDEA.
    Python/Node files or markers → Cursor.
    Unknown → Cursor (this tool is used from Cursor).
    A Java repo that also has package.json still defaults to IDEA
    unless the file itself is Python/JS/TS.
    """
    ext = Path(rel_path or "").suffix.lower()
    if ext in _EXT_IDEA:
        return "idea"
    if ext in _EXT_CURSOR:
        return "cursor"
    raw = str(repo_path or "").strip()
    if not raw:
        return "cursor"
    root = Path(raw).expanduser()
    if not root.is_dir():
        return "cursor"
    has_idea = any((root / name).is_file() for name in _MARKERS_IDEA)
    has_py = any((root / name).is_file() for name in _MARKERS_PY)
    has_node = any((root / name).is_file() for name in _MARKERS_NODE)
    if has_idea:
        return "idea"
    if has_py or has_node:
        return "cursor"
    return "cursor"


def editor_open_url(
    repo_path: str,
    rel_path: str,
    line: int,
    *,
    editor: Editor | None = None,
) -> str | None:
    """Return a deep link or None if the path is not under repo."""
    target = resolve_target(repo_path, rel_path)
    if target is None:
        return None
    n = int(line) if line else 1
    if n < 1:
        n = 1
    ed = editor or detect_editor(repo_path, rel_path)
    path = quote(str(target), safe="/")
    if ed == "idea":
        return f"idea://open?file={path}&line={n}"
    if ed in ("cursor", "vscode"):
        return f"{ed}://file/{path}:{n}"
    return None


def idea_open_url(repo_path: str, rel_path: str, line: int) -> str | None:
    """Return idea://open?file=…&line=… or None if the path is not under repo."""
    return editor_open_url(repo_path, rel_path, line, editor="idea")
