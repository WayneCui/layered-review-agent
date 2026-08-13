"""IDEA deep-link builder: file+line only, stay inside the repo."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from layered_review_agent.ide_link import idea_open_url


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
