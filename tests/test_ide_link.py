"""Editor deep-link builder: file+line only, stay inside the repo."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from layered_review_agent.ide_link import (
    detect_editor,
    editor_open_url,
    idea_open_url,
)


def test_idea_open_url_joins_repo_and_line(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    url = idea_open_url(str(repo), "src/auth/login.py", 12)
    assert url is not None
    assert url.startswith("idea://open?file=")
    assert url.endswith("&line=12")
    file_part = unquote(url.split("file=", 1)[1].split("&line=", 1)[0])
    assert file_part.endswith("/src/auth/login.py")
    assert Path(file_part) == (repo / "src/auth/login.py").resolve()


def test_idea_open_url_rejects_escape(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    assert idea_open_url(str(repo), "../secret.py", 1) is None
    assert idea_open_url(str(repo), "", 1) is None
    assert idea_open_url("", "src/a.py", 1) is None


def test_idea_open_url_clamps_line(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    url = idea_open_url(str(repo), "a.py", 0)
    assert url is not None and url.endswith("&line=1")


def test_detect_editor_by_suffix(tmp_path: Path):
    repo = tmp_path / "mixed"
    repo.mkdir()
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")
    (repo / "package.json").write_text("{}", encoding="utf-8")
    assert detect_editor(repo, "src/Main.java") == "idea"
    assert detect_editor(repo, "src/app.ts") == "cursor"
    assert detect_editor(repo, "src/util.py") == "cursor"


def test_detect_editor_java_repo_even_with_package_json(tmp_path: Path):
    repo = tmp_path / "svc"
    repo.mkdir()
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")
    (repo / "package.json").write_text("{}", encoding="utf-8")
    assert detect_editor(repo, "README.md") == "idea"


def test_detect_editor_python_and_node_markers(tmp_path: Path):
    py = tmp_path / "py"
    py.mkdir()
    (py / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert detect_editor(py, "README.md") == "cursor"
    node = tmp_path / "node"
    node.mkdir()
    (node / "package.json").write_text("{}", encoding="utf-8")
    assert detect_editor(node, "README.md") == "cursor"


def test_cursor_and_vscode_urls(tmp_path: Path):
    repo = tmp_path / "proj"
    repo.mkdir()
    cur = editor_open_url(str(repo), "app.py", 9, editor="cursor")
    vs = editor_open_url(str(repo), "app.py", 9, editor="vscode")
    assert cur is not None and cur.startswith("cursor://file/")
    assert cur.endswith(":9")
    assert vs is not None and vs.startswith("vscode://file/")
    assert vs.endswith(":9")
