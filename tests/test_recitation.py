"""L5 recitation notes from IME/speech transcript."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.llm.client import FakeLlm
from layered_review_agent.orchestrator import Orchestrator
from layered_review_agent.pipeline.recitation import organize_recitation


def test_empty_transcript_does_not_invent_answers():
    class Boom:
        def complete_json(self, system: str, user: str) -> dict:
            raise AssertionError("LLM must not run on empty transcript")

    result = organize_recitation(
        Boom(),  # type: ignore[arg-type]
        questions=["方案是什么？", "边界怎么处理？"],
        transcript="   ",
    )
    assert result.error == "empty_transcript"
    assert result.all_covered is False
    assert [a["status"] for a in result.answers] == ["unanswered", "unanswered"]


def test_sanitize_drops_unknown_status_and_aligns_questions():
    class Invent:
        def complete_json(self, system: str, user: str) -> dict:
            return {
                "summary": "乱答",
                "answers": [
                    {
                        "question": "方案是什么？",
                        "status": "invented",
                        "points": ["口述里说用了锁"],
                        "gap": "",
                    },
                    {
                        "question": "没问过的题",
                        "status": "covered",
                        "points": ["不该出现"],
                        "gap": "",
                    },
                ],
            }

    result = organize_recitation(
        Invent(),  # type: ignore[arg-type]
        questions=["方案是什么？", "边界怎么处理？"],
        transcript="我用了文件锁，避免并发写。",
    )
    assert result.error is None
    assert result.answers[0]["status"] == "unanswered"
    assert result.answers[1]["question"] == "边界怎么处理？"
    assert result.answers[1]["status"] == "unanswered"
    assert result.all_covered is False


def test_llm_failure_keeps_transcript():
    class Boom:
        def complete_json(self, system: str, user: str) -> dict:
            raise RuntimeError("llm down")

    result = organize_recitation(
        Boom(),  # type: ignore[arg-type]
        questions=["方案是什么？"],
        transcript="用队列削峰。",
    )
    assert result.transcript == "用队列削峰。"
    assert result.error
    assert result.answers[0]["status"] == "unanswered"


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


def test_save_recitation_on_l5(orch: Orchestrator, tmp_path: Path):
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
    with pytest.raises(ValueError, match="recitation not valid"):
        orch.save_recitation(card["id"], "还没到 L5")

    card = orch.advance(card["id"], "finish_review")
    assert card["status"] == "l5_knowledge"
    orch.update_release_context(
        card["id"],
        change_motivation="login 只允许 admin",
        rollback_plan="git revert",
    )
    notes = orch.save_recitation(
        card["id"], "登录改成校验 user 是否等于 admin，没改别的鉴权。"
    )
    assert notes["transcript"].startswith("登录改成")
    assert notes["answers"]
    art = orch.repo.latest_artifact(card["id"], "recitation_notes")
    assert art is not None

    card = orch.advance(card["id"], "knowledge_ok")
    assert card["status"] == "done"
    decision = orch.repo.latest_artifact(card["id"], "human_decision")
    assert decision is not None
    assert "recitation_summary" in decision["payload"]
