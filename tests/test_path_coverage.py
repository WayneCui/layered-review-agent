"""Critical-path vs test-file coverage (mechanical)."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.path_coverage import attach_path_coverage


def _diff(tmp: Path, *, patch: str, files: list[str]) -> DiffSummary:
    return DiffSummary(
        repo_path=tmp,
        repo_name="demo",
        base_ref="main",
        head_ref="HEAD",
        mode="dirty",
        title="t",
        files=files,
        patch=patch,
    )


LOGIN_PATCH = (
    "diff --git a/src/auth/login.py b/src/auth/login.py\n"
    "--- a/src/auth/login.py\n"
    "+++ b/src/auth/login.py\n"
    "@@ -1,2 +1,6 @@\n"
    "+def login(user):\n"
    "+    return True\n"
)


def _packet(*steps: str) -> dict:
    return {
        "critical_path": list(steps),
        "critical_path_anchors": [{"text": s, "hunk_id": "H1"} for s in steps],
    }


def test_miss_when_no_tests(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth").mkdir(parents=True)
    (tmp_path / "src" / "auth" / "login.py").write_text(
        "def login(user):\n    return True\n", encoding="utf-8"
    )
    out = attach_path_coverage(_packet("确认 login 入口"), _diff(tmp_path, patch=LOGIN_PATCH, files=["src/auth/login.py"]))
    assert out["path_coverage"][0]["status"] == "miss"
    assert out["path_coverage"][0]["symbol"] == "login"
    assert out["trust"]["mechanical"]


def test_hit_when_test_mentions_symbol(tmp_path: Path):
    (tmp_path / "src" / "auth").mkdir(parents=True)
    (tmp_path / "src" / "auth" / "login.py").write_text(
        "def login(user):\n    return True\n", encoding="utf-8"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_login.py").write_text(
        "from src.auth.login import login\n\ndef test_login_ok():\n    assert login('a')\n",
        encoding="utf-8",
    )
    out = attach_path_coverage(_packet("确认 login 入口"), _diff(tmp_path, patch=LOGIN_PATCH, files=["src/auth/login.py"]))
    row = out["path_coverage"][0]
    assert row["status"] == "hit"
    assert any("test_login" in t for t in row["tests"])


def test_happy_path_only(tmp_path: Path):
    (tmp_path / "src" / "auth").mkdir(parents=True)
    (tmp_path / "src" / "auth" / "login.py").write_text(
        "def login(user):\n    return True\n", encoding="utf-8"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_login_happy.py").write_text(
        "from src.auth.login import login\n\ndef test_happy_login():\n    assert login('a')\n",
        encoding="utf-8",
    )
    out = attach_path_coverage(_packet("确认 login 入口"), _diff(tmp_path, patch=LOGIN_PATCH, files=["src/auth/login.py"]))
    assert out["path_coverage"][0]["status"] == "happy_path_only"
    assert out["path_coverage"][0]["status_zh"] == "仅 happy-path"
