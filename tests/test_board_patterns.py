"""Cross-card batch patterns and schema v5 batch_id."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from layered_review_agent.api.app import create_app
from layered_review_agent.config import AgentConfig, LlmConfig
from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.db.schema import SCHEMA_VERSION
from layered_review_agent.pipeline.board_patterns import aggregate_batch_patterns


def test_aggregate_skips_empty_batch_and_singletons():
    cards = [
        {"id": "a", "batch_id": ""},
        {"id": "b", "batch_id": ""},
        {"id": "c", "batch_id": "one"},
    ]
    findings = {
        "a": {"unresolved_calls": [{"symbol": "ghost"}]},
        "b": {"unresolved_calls": [{"symbol": "ghost"}]},
        "c": {"unresolved_calls": [{"symbol": "ghost"}]},
    }
    assert aggregate_batch_patterns(cards, findings) == []


def test_aggregate_same_batch_repeated_symbol():
    cards = [
        {"id": "a", "batch_id": "b1"},
        {"id": "b", "batch_id": "b1"},
        {"id": "c", "batch_id": "b2"},
        {"id": "d", "batch_id": "b2"},
    ]
    findings = {
        "a": {
            "unresolved_calls": [{"symbol": "ghostFn"}],
            "blast_radius": [{"symbol": "shared_util"}],
        },
        "b": {
            "unresolved_calls": [{"symbol": "ghostFn"}],
            "similar_capability": [{"symbol": "pay"}],
        },
        "c": {"blast_radius": [{"symbol": "shared_util"}]},
        "d": {"similar_capability": [{"symbol": "pay"}]},
    }
    rows = aggregate_batch_patterns(cards, findings)
    by_key = {(r["signal"], r["symbol"]): r for r in rows}
    assert ("unresolved_calls", "ghostFn") in by_key
    assert by_key[("unresolved_calls", "ghostFn")]["card_ids"] == ["a", "b"]
    assert by_key[("unresolved_calls", "ghostFn")]["signal_zh"]
    # different batches must not merge
    assert ("blast_radius", "shared_util") not in by_key
    assert ("similar_capability", "pay") not in by_key


def test_v5_fresh_schema_has_batch_id(tmp_path: Path):
    assert SCHEMA_VERSION == 7
    db = tmp_path / "n.db"
    conn = connect(db)
    init_db(conn)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(review_card)")}
    assert "batch_id" in cols
    assert "change_motivation" in cols
    assert "rollback_plan" in cols
    assert "depends_on_card_id" in cols


def test_migrate_v4_adds_batch_id(tmp_path: Path):
    db = tmp_path / "old.db"
    raw = sqlite3.connect(str(db))
    raw.executescript(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        CREATE TABLE review_card (
            id TEXT PRIMARY KEY,
            repo_path TEXT NOT NULL,
            repo_name TEXT NOT NULL,
            base_ref TEXT NOT NULL DEFAULT '',
            head_ref TEXT NOT NULL DEFAULT 'HEAD',
            mode TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            risk_tier TEXT,
            block_reason TEXT,
            acceptance_criteria TEXT NOT NULL DEFAULT '',
            loc_stats TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO schema_migrations(version, applied_at)
        VALUES (4, '2024-01-01T00:00:00+00:00');
        """
    )
    raw.commit()
    raw.close()
    conn = connect(db)
    init_db(conn)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(review_card)")}
    assert "batch_id" in cols
    ver = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()["v"]
    assert ver == 7
    assert "change_motivation" in cols
    assert "rollback_plan" in cols
    assert "depends_on_card_id" in cols


def test_board_api_patterns(tmp_path: Path):
    cfg = AgentConfig(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "review.db",
        llm=LlmConfig(enabled=False),
    )
    app = create_app(cfg)
    client = TestClient(app)
    repo: CardRepository = app.state.repo
    a = repo.create_card(
        repo_path="/tmp/r",
        repo_name="r",
        base_ref="main",
        head_ref="c1",
        mode="branch",
        title="feat a",
        batch_id="batch9",
    )
    b = repo.create_card(
        repo_path="/tmp/r",
        repo_name="r",
        base_ref="main",
        head_ref="c2",
        mode="branch",
        title="feat b",
        batch_id="batch9",
    )
    lone = repo.create_card(
        repo_path="/tmp/r",
        repo_name="r",
        base_ref="main",
        head_ref="c3",
        mode="branch",
        title="solo",
        batch_id="",
    )
    payload = {"unresolved_calls": [{"symbol": "ghostFn", "evidence": "added_call"}]}
    repo.add_artifact(a["id"], "mech_findings", payload)
    repo.add_artifact(b["id"], "mech_findings", payload)
    repo.add_artifact(lone["id"], "mech_findings", payload)

    body = client.get("/api/board", params={"repo_path": "/tmp/r"}).json()
    assert "patterns" in body
    hit = next(p for p in body["patterns"] if p["symbol"] == "ghostFn")
    assert hit["signal"] == "unresolved_calls"
    assert set(hit["card_ids"]) == {a["id"], b["id"]}
    assert lone["id"] not in hit["card_ids"]
