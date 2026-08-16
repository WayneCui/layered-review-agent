"""Import + board + pipeline integration tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.api.app import create_app
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.llm.client import FakeLlm
from layered_review_agent.orchestrator import Orchestrator


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    # Prefer main branch name
    _git(repo, "branch", "-M", "main")
    (repo / "README.md").write_text("# demo\n\nmore\n", encoding="utf-8")
    return repo


@pytest.fixture
def orch(tmp_path: Path) -> Orchestrator:
    db = tmp_path / "review.db"
    conn = connect(db)
    init_db(conn)
    cfg = AgentConfig(
        data_dir=tmp_path,
        db_path=db,
        max_loc=400,
        llm=LlmConfig(enabled=False),
    )
    return Orchestrator(repo=CardRepository(conn), config=cfg, llm=FakeLlm())


def test_import_dirty_into_inbox(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    assert card["status"] == "inbox"
    assert card["title"] == "demo: dirty working tree (1 files)"
    assert card["repo_name"] == "demo"
    assert card["batch_id"] == ""
    assert card["loc_stats"]["file_count"] >= 1
    board = orch.repo.board()
    assert any(c["id"] == card["id"] for c in board["inbox"])


def test_custom_title_then_clear_restores_mechanical(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(
        repo_path=str(git_repo), mode="dirty", title="好友申请渠道"
    )
    assert card["title"] == "好友申请渠道"
    assert card["status"] == "inbox"
    card = orch.update_title(card["id"], "改个名字")
    assert card["title"] == "改个名字"
    assert card["status"] == "inbox"
    card = orch.update_title(card["id"], "   ")
    assert card["title"] == "demo: dirty working tree (1 files)"


def test_delete_card_removes_row_and_artifacts(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    cid = card["id"]
    orch.repo.add_artifact(cid, "diff_summary", {"files": ["README.md"]})
    orch.repo.set_checklist_item(cid, "critical_path", 0, True)
    orch.delete_card(cid)
    assert orch.repo.get_card(cid) is None
    assert orch.repo.list_artifacts(cid) == []
    assert orch.repo.list_events(cid) == []
    assert orch.repo.get_checklist(cid) == {}


def test_r0_pipeline_auto_done(orch: Orchestrator, git_repo: Path):
    # dirty README-only change -> R0 after gate
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "done"
    assert card["risk_tier"] == "R0"


def test_run_from_blocked_reopens(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    orch.block(card["id"], "ci_cheat:remove_assert")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "done"
    assert not card.get("block_reason")


def test_remove_assert_warns_but_does_not_block(orch: Orchestrator, git_repo: Path):
    src = git_repo / "util.py"
    src.write_text("def f(x):\n    assert x\n    return x\n", encoding="utf-8")
    _git(git_repo, "add", "util.py")
    _git(git_repo, "commit", "-m", "add util")
    src.write_text("def f(x):\n    return x\n", encoding="utf-8")
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] != "blocked"
    gate = (orch.repo.latest_artifact(card["id"], "diff_summary") or {}).get(
        "payload", {}
    ).get("gate", {})
    assert "ci_cheat:remove_assert" in (gate.get("warnings") or [])


def test_import_only_main_reviews_tip_commit(tmp_path: Path):
    repo = tmp_path / "solo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# v1\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (repo / "README.md").write_text("# v2\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "bump")
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    listed = client.get(
        "/api/git/commits",
        params={"repo_path": str(repo), "base_ref": "main", "head_ref": "main"},
    ).json()
    assert listed["same_ref"] is True
    assert listed["commits"][0]["subject"] == "bump"
    r = client.post(
        "/api/cards/import",
        json={
            "repo_path": str(repo),
            "mode": "branch",
            "base_ref": "main",
            "head_ref": "main",
        },
    )
    assert r.status_code == 200
    card = r.json()
    assert card["mode"] == "branch"
    assert card["loc_stats"]["file_count"] >= 1
    assert card["status"] == "inbox"


def test_update_spec_before_run_does_not_create_intent(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    card = orch.update_spec(card["id"], "README 必须保留一级标题")
    assert card["acceptance_criteria"] == "README 必须保留一级标题"
    assert card["status"] == "inbox"
    kinds = {a["kind"] for a in orch.repo.list_artifacts(card["id"])}
    assert "intent_report" not in kinds


def test_update_spec_reruns_intent_keeps_status(tmp_path: Path, git_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    r = client.post(
        "/api/cards/import",
        json={"repo_path": str(git_repo), "mode": "dirty"},
    )
    card_id = r.json()["id"]
    r = client.post(f"/api/cards/{card_id}/run")
    assert r.json()["card"]["status"] == "done"
    before = [
        a for a in r.json()["artifacts"] if a["kind"] == "intent_report"
    ]
    assert before
    assert before[-1]["payload"]["needs_spec"] is True

    r = client.post(
        f"/api/cards/{card_id}/spec",
        json={"acceptance_criteria": "README 必须保留一级标题"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["card"]["status"] == "done"
    assert body["card"]["acceptance_criteria"] == "README 必须保留一级标题"
    intents = [a for a in body["artifacts"] if a["kind"] == "intent_report"]
    assert len(intents) == len(before) + 1
    assert intents[-1]["payload"]["needs_spec"] is False
    assert intents[-1]["payload"]["aligned"] is True


def test_api_board_and_import(tmp_path: Path, git_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    r = client.get("/api/board")
    assert r.status_code == 200
    assert len(r.json()["columns"]) == 9

    r = client.post(
        "/api/cards/import",
        json={"repo_path": str(git_repo), "mode": "dirty"},
    )
    assert r.status_code == 200
    card_id = r.json()["id"]

    r = client.post(f"/api/cards/{card_id}/run")
    assert r.status_code == 200
    assert r.json()["card"]["status"] == "done"

    r = client.post(
        f"/api/cards/{card_id}/checklist",
        json={"section": "critical_path", "item_idx": 0, "checked": True},
    )
    assert r.status_code == 200

    r = client.get(f"/api/cards/{card_id}")
    assert r.status_code == 200
    assert r.json()["checklist"]["critical_path"][0] is True

    r = client.get(f"/api/cards/{card_id}/diff")
    assert r.status_code == 200
    assert r.json()["stats"]["file_count"] >= 1
    hunks = r.json()["hunks"]
    assert hunks
    assert hunks[0]["hunk_id"] == "H1"
    assert "path" in hunks[0] and "new_start" in hunks[0]

    r = client.get("/")
    assert r.status_code == 200
    assert "Layered Review" in r.text


def test_board_filters_by_repo(tmp_path: Path):
    def _make(name: str) -> Path:
        repo = tmp_path / name
        repo.mkdir()
        _git(repo, "init")
        _git(repo, "config", "user.email", "t@e.com")
        _git(repo, "config", "user.name", "T")
        (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "init")
        _git(repo, "branch", "-M", "main")
        (repo / "README.md").write_text(f"# {name}\nmore\n", encoding="utf-8")
        return repo

    a = _make("alpha")
    b = _make("beta")
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    id_a = client.post(
        "/api/cards/import", json={"repo_path": str(a), "mode": "dirty"}
    ).json()["id"]
    id_b = client.post(
        "/api/cards/import", json={"repo_path": str(b), "mode": "dirty"}
    ).json()["id"]

    empty = client.get("/api/board").json()
    assert all(not col["cards"] for col in empty["columns"])
    assert empty["patterns"] == []

    board_a = client.get("/api/board", params={"repo_path": str(a)}).json()
    ids_a = {c["id"] for col in board_a["columns"] for c in col["cards"]}
    assert id_a in ids_a
    assert id_b not in ids_a

    board_b = client.get("/api/board", params={"repo_path": str(b)}).json()
    ids_b = {c["id"] for col in board_b["columns"] for c in col["cards"]}
    assert id_b in ids_b
    assert id_a not in ids_b
