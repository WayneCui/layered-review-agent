"""R2/R3 and knowledge gate path."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.llm.client import FakeLlm
from layered_review_agent.orchestrator import Orchestrator
from layered_review_agent.pipeline.deep_path import (
    build_attention_packet,
    sanitize_failure_story,
)
from layered_review_agent.pipeline.intent import IntentResult
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.risk import RiskResult


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def orch(tmp_path: Path) -> Orchestrator:
    db = tmp_path / "review.db"
    conn = connect(db)
    init_db(conn)
    cfg = AgentConfig(data_dir=tmp_path, db_path=db, llm=LlmConfig(enabled=False))
    return Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())


def test_auth_change_waits_for_human(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "sec"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    assert card["risk_tier"] == "R3"
    arts = orch.repo.list_artifacts(card["id"])
    kinds = {a["kind"] for a in arts}
    assert "attention_packet" in kinds
    assert "author_quiz" in kinds
    assert "code_sequence" in kinds
    seq = next(a["payload"] for a in arts if a["kind"] == "code_sequence")
    assert seq["skipped"] is False
    assert seq["puml"].startswith("@startuml")
    assert "sequenceDiagram" in seq["mermaid"]
    assert any(m.get("hunk_id") for m in (seq.get("messages") or []))
    packet = next(a["payload"] for a in arts if a["kind"] == "attention_packet")
    assert packet["critical_path"]
    assert packet.get("user_facing_blast", {}).get("summary")
    assert len(packet["critical_path_anchors"]) == len(packet["critical_path"])
    assert any(a.get("hunk_id") for a in packet["critical_path_anchors"])
    assert "path_coverage" in packet
    assert packet.get("trust", {}).get("mechanical")
    assert packet.get("judge_stance")
    assert isinstance(packet.get("human_must_judge"), list)
    if packet["human_must_judge"]:
        assert isinstance(packet["human_must_judge"][0], dict)
        assert "text" in packet["human_must_judge"][0]
    assert "login" in (packet.get("failure_story") or "").lower() or "login.py" in (
        packet.get("failure_story") or ""
    )

    card = orch.advance(card["id"], "finish_review")
    assert card["status"] == "l5_knowledge"
    orch.update_release_context(
        card["id"],
        change_motivation="收紧 login 校验，只允许 admin",
        rollback_plan="revert 本次 commit；无数据迁移",
    )
    card = orch.advance(card["id"], "knowledge_ok", note="understood")
    assert card["status"] == "done"


def test_retry_code_view_after_failure(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "sec"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    orch.repo.add_artifact(
        card["id"],
        "code_sequence",
        {"skipped": True, "reason": "build_failed", "error": "boom"},
    )
    latest = orch.repo.latest_artifact(card["id"], "code_sequence")
    assert latest and latest["payload"]["skipped"] is True

    card = orch.retry_code_view(card["id"])
    assert card["status"] == "waiting_human"
    latest = orch.repo.latest_artifact(card["id"], "code_sequence")
    assert latest and latest["payload"]["skipped"] is False
    assert "sequenceDiagram" in (latest["payload"].get("mermaid") or "")


def test_packet_drops_invalid_hunk_anchors():
    class AnchorLlm:
        def complete_json(self, system: str, user: str) -> dict:
            return {
                "critical_path": ["入口", "变换"],
                "critical_path_anchors": [
                    {"text": "入口", "hunk_id": "H1"},
                    {"text": "变换", "hunk_id": "H99"},
                ],
                "human_must_judge": [],
                "attention_summary": "测锚点",
                "author_quiz": [],
            }

    diff = DiffSummary(
        repo_path=Path("."),
        repo_name="demo",
        base_ref="main",
        head_ref="HEAD",
        mode="branch",
        title="x",
        files=["src/auth/login.py"],
        patch=(
            "diff --git a/src/auth/login.py b/src/auth/login.py\n"
            "--- a/src/auth/login.py\n"
            "+++ b/src/auth/login.py\n"
            "@@ -1,2 +1,6 @@\n"
            "+def login():\n"
            "+    pass\n"
        ),
        commit_subject="x",
    )
    packet = build_attention_packet(
        diff,
        AnchorLlm(),  # type: ignore[arg-type]
        intent=IntentResult(
            aligned=True,
            needs_spec=True,
            summary="",
            gaps=[],
            alignment_table=[],
            raw={},
        ),
        risk=RiskResult(tier="R2", reasons=[], route="deep"),
        mech=MechFindings(duplicate_helpers=[]),
    )
    assert packet["critical_path"] == ["入口", "变换"]
    assert packet["critical_path_anchors"][0]["hunk_id"] == "H1"
    assert packet["critical_path_anchors"][1].get("hunk_id") == "H1"
    assert packet["critical_path_anchors"][1].get("hunk_id") != "H99"
    assert packet["judge_stance"] in (
        "suggestion_only",
        "has_warning",
        "has_critical",
    )
    assert "judge_stance_zh" in packet


def test_packet_judge_items_structured_with_severity():
    class JudgeLlm:
        def complete_json(self, system: str, user: str) -> dict:
            assert "What NOT to Flag" in system
            return {
                "critical_path": ["读 login"],
                "critical_path_anchors": [{"text": "读 login", "hunk_id": "H1"}],
                "human_must_judge": [
                    {"text": "鉴权是否可绕过？", "severity": "critical"},
                    {"text": "命名是否清晰？", "severity": "suggestion"},
                ],
                "attention_summary": "测严重级",
                "author_quiz": [],
                "failure_story": "",
            }

    diff = DiffSummary(
        repo_path=Path("."),
        repo_name="demo",
        base_ref="main",
        head_ref="HEAD",
        mode="branch",
        title="x",
        files=["src/auth/login.py"],
        patch=(
            "diff --git a/src/auth/login.py b/src/auth/login.py\n"
            "--- a/src/auth/login.py\n"
            "+++ b/src/auth/login.py\n"
            "@@ -1,2 +1,4 @@\n"
            "+def login():\n"
            "+    pass\n"
        ),
        commit_subject="x",
    )
    packet = build_attention_packet(
        diff,
        JudgeLlm(),  # type: ignore[arg-type]
        intent=None,
        risk=RiskResult(tier="R3", reasons=[], route="deep"),
        mech=MechFindings(duplicate_helpers=[]),
    )
    assert packet["judge_stance"] == "has_critical"
    texts = [j["text"] for j in packet["human_must_judge"]]
    assert "鉴权是否可绕过？" in texts
    assert all(isinstance(j, dict) and "severity" in j for j in packet["human_must_judge"])


def test_rerun_l4_from_waiting_human(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "sec2"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    before = [
        a for a in orch.repo.list_artifacts(card["id"]) if a["kind"] == "attention_packet"
    ]
    assert len(before) == 1

    card = orch.rerun_l4(card["id"])
    assert card["status"] == "waiting_human"
    after = [
        a for a in orch.repo.list_artifacts(card["id"]) if a["kind"] == "attention_packet"
    ]
    assert len(after) == 2
    latest = after[-1]["payload"]
    assert "human_must_judge" in latest
    assert latest.get("judge_stance")


def test_packet_llm_failure_still_advances(orch: Orchestrator, tmp_path: Path):
    class BoomPacketLlm:
        def complete_json(self, system: str, user: str) -> dict:
            if "Human Attention Packet" in system:
                raise TimeoutError("timed out")
            return FakeLlm().complete_json(system, user)

    orch.llm = BoomPacketLlm()  # type: ignore[assignment]
    repo = tmp_path / "sec2"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    packet = orch.repo.latest_artifact(card["id"], "attention_packet")
    assert packet is not None
    assert "timed out" in (packet["payload"].get("llm_error") or "")
    assert packet["payload"]["critical_path"]
    assert packet["payload"]["merge_gate"] == "needs_human_review"
    texts = [j.get("text") or "" for j in packet["payload"].get("human_must_judge") or []]
    assert not any("注意力包 LLM 失败" in t for t in texts)


def test_packet_llm_timeout_retries_once(orch: Orchestrator, tmp_path: Path):
    class FlakyPacketLlm:
        calls = 0

        def complete_json(self, system: str, user: str) -> dict:
            if "Human Attention Packet" in system:
                FlakyPacketLlm.calls += 1
                if FlakyPacketLlm.calls == 1:
                    raise TimeoutError("timed out")
            return FakeLlm().complete_json(system, user)

    orch.llm = FlakyPacketLlm()  # type: ignore[assignment]
    repo = tmp_path / "sec3"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    auth = repo / "src" / "auth"
    auth.mkdir(parents=True)
    (auth / "login.py").write_text("def login():\n    return True\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (auth / "login.py").write_text(
        "def login(user):\n    return user == 'admin'\n", encoding="utf-8"
    )

    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "waiting_human"
    packet = orch.repo.latest_artifact(card["id"], "attention_packet")
    assert packet is not None
    assert not packet["payload"].get("llm_error")
    assert FlakyPacketLlm.calls == 2
    assert packet["payload"]["critical_path"]


def test_transient_llm_error_kinds():
    import httpx

    from layered_review_agent.llm.client import is_transient_llm_error

    assert is_transient_llm_error(TimeoutError("timed out"))
    assert is_transient_llm_error(RuntimeError("429 Too Many Requests"))
    assert not is_transient_llm_error(ValueError("bad json"))
    req = httpx.Request("POST", "https://x/v1/chat")
    assert is_transient_llm_error(
        httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))
    )
    assert not is_transient_llm_error(
        httpx.HTTPStatusError("400", request=req, response=httpx.Response(400, request=req))
    )


def test_failure_story_kept_when_file_named():
    from layered_review_agent.git_source.hunks import parse_hunks

    patch = (
        "diff --git a/src/auth/login.py b/src/auth/login.py\n"
        "--- a/src/auth/login.py\n"
        "+++ b/src/auth/login.py\n"
        "@@ -1,2 +1,6 @@\n"
        "+def login():\n"
        "+    pass\n"
    )
    diff = DiffSummary(
        repo_path=Path("."),
        repo_name="demo",
        base_ref="main",
        head_ref="HEAD",
        mode="branch",
        title="x",
        files=["src/auth/login.py"],
        patch=patch,
        commit_subject="x",
    )
    hunks = parse_hunks(patch)
    keep = sanitize_failure_story(
        "若 login.py 校验写错，未授权用户会被放行。", diff, hunks
    )
    assert "login.py" in keep
    drop = sanitize_failure_story("系统可能会出问题。", diff, hunks)
    assert drop == ""
    by_hunk = sanitize_failure_story("H1 映射错会导致前端空白。", diff, hunks)
    assert by_hunk.startswith("H1")
