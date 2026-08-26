"""Database connection and migrations."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from layered_review_agent.db.schema import (
    INITIAL_SCHEMA,
    MIGRATION_V2,
    MIGRATION_V5,
    MIGRATION_V6,
    MIGRATION_V7,
    PRAGMAS,
    SCHEMA_VERSION,
)


def _rebuild_artifact_kinds(conn: sqlite3.Connection, *kinds: str) -> None:
    """Recreate card_artifact so CHECK allows the given kinds."""
    kinds_sql = ", ".join(f"'{k}'" for k in kinds)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute(
        f"""
        CREATE TABLE card_artifact_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            card_id TEXT NOT NULL REFERENCES review_card(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL,
            CHECK (kind IN ({kinds_sql}))
        )
        """
    )
    conn.execute("INSERT INTO card_artifact_new SELECT * FROM card_artifact")
    conn.execute("DROP TABLE card_artifact")
    conn.execute("ALTER TABLE card_artifact_new RENAME TO card_artifact")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_card_artifact_card "
        "ON card_artifact(card_id, kind)"
    )
    conn.execute("PRAGMA foreign_keys=ON")


_KINDS_V3 = (
    "diff_summary",
    "intent_report",
    "risk_report",
    "mech_findings",
    "attention_packet",
    "author_quiz",
    "human_decision",
    "code_sequence",
)
_KINDS_V4 = _KINDS_V3 + ("recitation_notes",)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for pragma in PRAGMAS:
        conn.execute(pragma)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if row is None:
        conn.executescript(INITIAL_SCHEMA)
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, utc_now()),
        )
        conn.commit()
        return

    current = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations"
    ).fetchone()["v"]
    if current < SCHEMA_VERSION:
        for version in range(current + 1, SCHEMA_VERSION + 1):
            if version == 2:
                conn.executescript(MIGRATION_V2)
            elif version == 3:
                _rebuild_artifact_kinds(conn, *_KINDS_V3)
            elif version == 4:
                _rebuild_artifact_kinds(conn, *_KINDS_V4)
            elif version == 5:
                conn.executescript(MIGRATION_V5)
            elif version == 6:
                conn.executescript(MIGRATION_V6)
            elif version == 7:
                conn.executescript(MIGRATION_V7)
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, utc_now()),
            )
        conn.commit()
