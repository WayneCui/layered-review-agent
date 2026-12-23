"""Diff-scoped code view: evidence, sanitize, skip rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.llm.client import FakeLlm
from layered_review_agent.pipeline.code_view import (
    build_code_view,
    diagram_files,
    extract_evidence,
    should_build_code_view,
    to_mermaid,
    to_plantuml,
)


def _diff(**kwargs) -> DiffSummary:
    defaults = {
        "repo_path": Path("."),
        "repo_name": "demo",
        "base_ref": "main",
        "head_ref": "HEAD",
        "mode": "branch",
        "title": "auth change",
        "files": ["src/auth/login.py"],
        "additions": 10,
        "deletions": 2,
        "patch": (
            "diff --git a/src/auth/login.py b/src/auth/login.py\n"
            "--- a/src/auth/login.py\n"
            "+++ b/src/auth/login.py\n"
            "@@ -1,2 +1,6 @@\n"
            "+class TokenStore:\n"
            "+    pass\n"
            "+def login(user):\n"
            "+    return TokenStore()\n"
        ),
        "commit_subject": "tighten login",
    }
    defaults.update(kwargs)
    return DiffSummary(**defaults)


def test_should_build_r2_r3_not_r0():
    assert should_build_code_view(risk_tier="R3", critical_path=[])[0] is True
    assert should_build_code_view(risk_tier="R2", critical_path=["a"])[0] is True
    assert should_build_code_view(risk_tier="R0", critical_path=["a", "b", "c"])[0] is False
    ok, reason = should_build_code_view(risk_tier="R1", critical_path=["a", "b"])
    assert ok is False
    assert reason == "r1_short_path"
    assert should_build_code_view(risk_tier="R1", critical_path=["a", "b", "c"])[0] is True
    assert should_build_code_view(
        risk_tier="R3", critical_path=[], enabled=False
    ) == (False, "disabled")


def test_extract_evidence_from_patch():
    items = extract_evidence(_diff())
    names = {e.name for e in items}
    assert "login" in names
    assert "auth" in names
    assert "TokenStore" in names


def test_diagram_skips_test_files_when_production_changed():
    d = _diff(
        files=["src/auth/login.py", "tests/test_login.py"],
        patch=(
            "diff --git a/src/auth/login.py b/src/auth/login.py\n"
            "--- a/src/auth/login.py\n"
            "+++ b/src/auth/login.py\n"
            "@@ -1,2 +1,4 @@\n"
            "+class TokenStore:\n"
            "+    pass\n"
            "diff --git a/tests/test_login.py b/tests/test_login.py\n"
            "--- a/tests/test_login.py\n"
            "+++ b/tests/test_login.py\n"
            "@@ -1,2 +1,6 @@\n"
            "+class FakeClient:\n"
            "+    pass\n"
            "+def test_login():\n"
            "+    return FakeClient()\n"
        ),
    )
    assert diagram_files(d) == ["src/auth/login.py"]
    names = {e.name for e in extract_evidence(d)}
    assert "login" in names
    assert "TokenStore" in names
    assert "test_login" not in names
    assert "FakeClient" not in names


def test_diagram_keeps_tests_when_only_tests_changed():
    d = _diff(
        files=["tests/test_login.py"],
        patch=(
            "diff --git a/tests/test_login.py b/tests/test_login.py\n"
            "--- a/tests/test_login.py\n"
            "+++ b/tests/test_login.py\n"
            "@@ -1,2 +1,4 @@\n"
            "+def test_login():\n"
            "+    pass\n"
        ),
    )
    assert diagram_files(d) == ["tests/test_login.py"]
    names = {e.name for e in extract_evidence(d)}
    assert "test_login" in names


def test_diagram_skips_doc_files_when_production_changed():
    d = _diff(
        files=["src/auth/login.py", "README.md"],
        patch=(
            "diff --git a/src/auth/login.py b/src/auth/login.py\n"
            "--- a/src/auth/login.py\n"
            "+++ b/src/auth/login.py\n"
            "@@ -1,2 +1,4 @@\n"
            "+class TokenStore:\n"
            "+    pass\n"
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -1,2 +1,4 @@\n"
            "+## Auth\n"
            "+Login docs.\n"
        ),
    )
    assert diagram_files(d) == ["src/auth/login.py"]
    names = {e.name for e in extract_evidence(d)}
    assert "login" in names
    assert "TokenStore" in names
    assert "README" not in names


def test_diagram_empty_for_doc_only_diff():
    d = _diff(
        files=["docs/guide.md", "CHANGELOG.md"],
        patch=(
            "diff --git a/docs/guide.md b/docs/guide.md\n"
            "--- a/docs/guide.md\n"
            "+++ b/docs/guide.md\n"
            "@@ -1,2 +1,4 @@\n"
            "+## New section\n"
            "+Details.\n"
        ),
    )
    assert diagram_files(d) == []
    assert extract_evidence(d) == []


def test_doc_only_skips_code_view():
    view = build_code_view(
        _diff(
            files=["README.md"],
            patch=(
                "diff --git a/README.md b/README.md\n"
                "--- a/README.md\n"
                "+++ b/README.md\n"
                "@@ -1,2 +1,4 @@\n"
                "+## Setup\n"
                "+Run make.\n"
            ),
        ),
        FakeLlm(),
        risk_tier="R3",
        critical_path=["a", "b", "c"],
    )
    assert view.skipped is True
    assert view.reason == "doc_only_skip"
    assert view.puml == ""


def test_sanitize_drops_invented_names():
    class InventLlm:
        def complete_json(self, system: str, user: str) -> dict:
            return {
                "title": "幻觉测试",
                "participants": [
                    {"name": "login", "kind": "function"},
                    {"name": "GhostService", "kind": "class"},
                ],
                "messages": [
                    {
                        "from": "login",
                        "to": "GhostService",
                        "label": "发明的调用",
                        "async": False,
                    },
                    {
                        "from": "login",
                        "to": "TokenStore",
                        "label": "发 token",
                        "async": False,
                    },
                ],
                "collab_edges": [
                    {"from": "GhostService", "to": "login", "label": "x"},
                ],
                "notes": "",
            }

    view = build_code_view(
        _diff(),
        InventLlm(),  # type: ignore[arg-type]
        risk_tier="R3",
        critical_path=["确认入口", "发 token", "返回"],
        enabled=True,
    )
    assert view.skipped is False
    names = {p["name"] for p in view.participants}
    assert "GhostService" not in names
    assert "login" in names
    assert "TokenStore" in names
    for msg in view.messages:
        assert msg["from"] in names
        assert msg["to"] in names
        assert msg.get("hunk_id") == "H1"
    assert "GhostService" not in view.puml
    assert "login" in view.puml
    assert "sequenceDiagram" in view.mermaid


def test_sanitize_drops_invented_hunk_id():
    class InventHunkLlm:
        def complete_json(self, system: str, user: str) -> dict:
            return {
                "title": "hunk 校验",
                "participants": [
                    {"name": "login", "kind": "function"},
                    {"name": "TokenStore", "kind": "class"},
                ],
                "messages": [
                    {
                        "from": "login",
                        "to": "TokenStore",
                        "label": "发明 hunk",
                        "async": False,
                        "hunk_id": "H99",
                    },
                    {
                        "from": "TokenStore",
                        "to": "login",
                        "label": "真实 hunk",
                        "async": False,
                        "hunk_id": "H1",
                    },
                ],
                "collab_edges": [],
                "notes": "",
            }

    view = build_code_view(
        _diff(),
        InventHunkLlm(),  # type: ignore[arg-type]
        risk_tier="R3",
        critical_path=["确认入口", "发 token", "返回"],
        enabled=True,
    )
    assert view.skipped is False
    assert view.hunks and view.hunks[0]["hunk_id"] == "H1"
    by_label = {m["label"]: m for m in view.messages}
    assert by_label["发明 hunk"].get("hunk_id") == "H1"
    assert by_label["发明 hunk"].get("hunk_id") != "H99"
    assert by_label["真实 hunk"]["hunk_id"] == "H1"


def test_r0_skips_without_llm():
    class Boom:
        def complete_json(self, system: str, user: str) -> dict:
            raise AssertionError("LLM should not be called for R0")

    view = build_code_view(_diff(), Boom(), risk_tier="R0", critical_path=["a", "b", "c"])
    assert view.skipped is True
    assert view.reason == "r0_skip"
    assert view.puml == ""


def test_render_failure_still_keeps_puml(tmp_path: Path):
    view = build_code_view(
        _diff(),
        FakeLlm(),
        risk_tier="R3",
        critical_path=["入口", "变换", "边界"],
        render_dir=tmp_path / "code_views" / "abc",
        card_id="abc",
    )
    assert view.skipped is False
    assert view.puml.startswith("@startuml")
    assert to_plantuml(view.title, view.participants, view.messages)
    assert to_mermaid(view.title, view.participants, view.messages)
    assert view.sequence_png is None
    assert view.render_error


def test_render_success_sets_png_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def fake_ok(puml: str, dest: Path, timeout: float = 30.0) -> str | None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        return None

    monkeypatch.setattr(
        "layered_review_agent.pipeline.code_view.render_png", fake_ok
    )
    view = build_code_view(
        _diff(),
        FakeLlm(),
        risk_tier="R3",
        critical_path=["入口", "变换", "边界"],
        render_dir=tmp_path / "code_views" / "abc",
        card_id="abc",
    )
    assert view.sequence_png == "code_views/abc/sequence.png"
    assert (tmp_path / "code_views" / "abc" / "sequence.png").is_file()
    assert view.render_error is None
