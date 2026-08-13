"""Build JetBrains IDEA deep links from a local repo path + hunk location."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote


def idea_open_url(repo_path: str, rel_path: str, line: int) -> str | None:
    """Return idea://open?file=…&line=… or None if the path is not under repo."""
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
    n = int(line) if line else 1
    if n < 1:
        n = 1
    return f"idea://open?file={quote(str(target), safe='/')}&line={n}"
