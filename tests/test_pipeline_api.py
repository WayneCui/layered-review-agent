"""Import + board + pipeline integration tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from layered_review_agent.api.app import create_app
from layered_review_agent.config import AgentConfig, LlmConfig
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


def test_r0_pipeline_auto_done(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "locks"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "yarn.lock").write_text("a\n", encoding="utf-8")
    _git(repo, "add", "yarn.lock")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (repo / "yarn.lock").write_text("b\n", encoding="utf-8")
    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "done"
    assert card["risk_tier"] == "R0"


def test_prose_markdown_skims_not_auto_done(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "l5_knowledge"
    assert card["risk_tier"] == "R1"
    scope = (orch.repo.latest_artifact(card["id"], "diff_summary") or {}).get(
        "payload", {}
    ).get("scope") or {}
    assert "README.md" in ((scope.get("paths") or {}).get("unstaged") or [])


def test_repo_rules_surface_on_intent_and_packet(orch: Orchestrator, tmp_path: Path):
    repo = tmp_path / "ruled"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "T")
    (repo / "AGENTS.md").write_text(
        "# 约定\n\n- widget.py 必须保留公开函数签名。\n",
        encoding="utf-8",
    )
    src = repo / "src"
    src.mkdir()
    (src / "widget.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "branch", "-M", "main")
    (src / "widget.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    card = orch.import_card(repo_path=str(repo), mode="dirty")
    card = orch.run_until_pause(card["id"])
    intent = (orch.repo.latest_artifact(card["id"], "intent_report") or {}).get(
        "payload", {}
    )
    rules = intent.get("repo_rules") or {}
    assert any(s.get("path") == "AGENTS.md" for s in (rules.get("sources") or []))
    assert any("widget.py" in (c.get("text") or "") for c in (rules.get("clauses") or []))
    packet = (orch.repo.latest_artifact(card["id"], "attention_packet") or {}).get(
        "payload", {}
    )
    assert packet.get("repo_rules", {}).get("clauses")


def test_run_from_blocked_reopens(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    orch.block(card["id"], "ci_cheat:remove_assert")
    card = orch.run_until_pause(card["id"])
    assert card["status"] == "l5_knowledge"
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
    assert r.json()["card"]["status"] == "l5_knowledge"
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
    assert body["card"]["status"] == "l5_knowledge"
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
    assert r.json()["card"]["status"] == "l5_knowledge"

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


def test_import_rejects_release_context_fields(tmp_path: Path, git_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    r = client.post(
        "/api/cards/import",
        json={
            "repo_path": str(git_repo),
            "mode": "dirty",
            "change_motivation": "prefilled by importer",
            "rollback_plan": "git revert",
        },
    )
    assert r.status_code == 422


def test_confirm_intent_is_unknown_action(orch: Orchestrator, git_repo: Path):
    card = orch.import_card(repo_path=str(git_repo), mode="dirty")
    with pytest.raises(ValueError, match="unknown action: confirm_intent"):
        orch.advance(card["id"], "confirm_intent")


def test_knowledge_ok_requires_rollback_via_api(tmp_path: Path, git_repo: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    card_id = client.post(
        "/api/cards/import",
        json={"repo_path": str(git_repo), "mode": "dirty"},
    ).json()["id"]
    ran = client.post(f"/api/cards/{card_id}/run")
    assert ran.status_code == 200
    assert ran.json()["card"]["status"] == "l5_knowledge"
    assert ran.json()["card"]["rollback_plan"] == ""

    blocked = client.post(
        f"/api/cards/{card_id}/advance",
        json={"action": "knowledge_ok"},
    )
    assert blocked.status_code == 400
    assert "回滚" in blocked.json()["detail"]

    saved = client.post(
        f"/api/cards/{card_id}/release-context",
        json={"change_motivation": "", "rollback_plan": "git checkout -- README.md"},
    )
    assert saved.status_code == 200
    done = client.post(
        f"/api/cards/{card_id}/advance",
        json={"action": "knowledge_ok"},
    )
    assert done.status_code == 200
    assert done.json()["card"]["status"] == "done"


def test_index_asset_urls_follow_file_hash(tmp_path: Path):
    import layered_review_agent.api.app as api_app
    from layered_review_agent.api.app import static_fingerprint

    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    client = TestClient(create_app(cfg))
    html = client.get("/").text
    static_dir = Path(api_app.__file__).resolve().parent.parent / "web" / "static"
    css_ver = static_fingerprint(static_dir / "styles.css")
    assert f"/static/styles.css?v={css_ver}" in html
    for name in ("board_format.js", "board_view.js", "board_diff.js", "app.js"):
        ver = static_fingerprint(static_dir / name)
        assert f"/static/{name}?v={ver}" in html
    assert "jev-1" not in html
    assert "审阅简报" in html
    assert "L5 知识确认" in html
    assert "<!-- include:" not in html
