"""SQLite DDL for Layered Review Agent."""

from __future__ import annotations

SCHEMA_VERSION = 7

PRAGMAS = (
    "PRAGMA journal_mode=WAL;",
    "PRAGMA foreign_keys=ON;",
    "PRAGMA busy_timeout=5000;",
)

INITIAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_card (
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
    change_motivation TEXT NOT NULL DEFAULT '',
    rollback_plan TEXT NOT NULL DEFAULT '',
    batch_id TEXT NOT NULL DEFAULT '',
    depends_on_card_id TEXT NOT NULL DEFAULT '',
    loc_stats TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (mode IN ('branch', 'dirty')),
    CHECK (status IN (
        'inbox', 'l1_gate', 'l2_intent', 'l3_risk', 'l4_review',
        'waiting_human', 'l5_knowledge', 'done', 'blocked'
    ))
);

CREATE INDEX IF NOT EXISTS idx_review_card_status ON review_card(status);
CREATE INDEX IF NOT EXISTS idx_review_card_batch ON review_card(batch_id);
CREATE INDEX IF NOT EXISTS idx_review_card_depends ON review_card(depends_on_card_id);

CREATE TABLE IF NOT EXISTS card_artifact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL REFERENCES review_card(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (kind IN (
        'diff_summary', 'intent_report', 'risk_report',
        'mech_findings', 'attention_packet', 'author_quiz', 'human_decision',
        'code_sequence', 'recitation_notes'
    ))
);

CREATE INDEX IF NOT EXISTS idx_card_artifact_card ON card_artifact(card_id, kind);

CREATE TABLE IF NOT EXISTS card_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL REFERENCES review_card(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_card_event_card ON card_event(card_id, id);

CREATE TABLE IF NOT EXISTS checklist_item (
    card_id TEXT NOT NULL REFERENCES review_card(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    item_idx INTEGER NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (card_id, section, item_idx),
    CHECK (section IN ('critical_path', 'human_must_judge', 'author_quiz'))
);
"""

MIGRATION_V2 = """
CREATE TABLE IF NOT EXISTS checklist_item (
    card_id TEXT NOT NULL REFERENCES review_card(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    item_idx INTEGER NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (card_id, section, item_idx),
    CHECK (section IN ('critical_path', 'human_must_judge', 'author_quiz'))
);
"""

MIGRATION_V5 = """
ALTER TABLE review_card ADD COLUMN batch_id TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_review_card_batch ON review_card(batch_id);
"""

MIGRATION_V6 = """
ALTER TABLE review_card ADD COLUMN change_motivation TEXT NOT NULL DEFAULT '';
ALTER TABLE review_card ADD COLUMN rollback_plan TEXT NOT NULL DEFAULT '';
"""

MIGRATION_V7 = """
ALTER TABLE review_card ADD COLUMN depends_on_card_id TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_review_card_depends ON review_card(depends_on_card_id);
"""
