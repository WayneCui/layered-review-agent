"""CRUD helpers for review cards, artifacts, and events."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from typing import Any

from layered_review_agent.db.migrations import utc_now
from layered_review_agent.state.machine import BOARD_COLUMNS, assert_transition


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class CardRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = threading.RLock()

    def create_card(
        self,
        *,
        repo_path: str,
        repo_name: str,
        base_ref: str,
        head_ref: str,
        mode: str,
        title: str,
        acceptance_criteria: str = "",
        change_motivation: str = "",
        rollback_plan: str = "",
        batch_id: str = "",
        depends_on_card_id: str = "",
        loc_stats: dict[str, Any] | None = None,
        status: str = "inbox",
    ) -> dict[str, Any]:
        with self._lock:
            card_id = new_id()
            now = utc_now()
            stats = json.dumps(loc_stats or {})
            self.conn.execute(
                """
                INSERT INTO review_card(
                    id, repo_path, repo_name, base_ref, head_ref, mode, title,
                    status, risk_tier, block_reason, acceptance_criteria,
                    change_motivation, rollback_plan, batch_id,
                    depends_on_card_id, loc_stats, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card_id,
                    repo_path,
                    repo_name,
                    base_ref,
                    head_ref,
                    mode,
                    title,
                    status,
                    acceptance_criteria,
                    change_motivation,
                    rollback_plan,
                    batch_id,
                    (depends_on_card_id or "").strip(),
                    stats,
                    now,
                    now,
                ),
            )
            self.add_event(card_id, "created", None, status, "card imported")
            self.conn.commit()
            return self.get_card(card_id)  # type: ignore[return-value]

    def delete_card(self, card_id: str) -> bool:
        """Hard-delete a card. Clears child depends_on refs. Returns False if missing."""
        with self._lock:
            self.clear_depends_on(card_id)
            cur = self.conn.execute(
                "DELETE FROM review_card WHERE id = ?", (card_id,)
            )
            self.conn.commit()
            return cur.rowcount > 0

    def clear_depends_on(self, parent_id: str) -> None:
        """Clear depends_on_card_id for cards pointing at parent_id."""
        with self._lock:
            self.conn.execute(
                """
                UPDATE review_card
                SET depends_on_card_id = '', updated_at = ?
                WHERE depends_on_card_id = ?
                """,
                (utc_now(), parent_id),
            )
            self.conn.commit()

    def get_card(self, card_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM review_card WHERE id = ?", (card_id,)
            ).fetchone()
            if row is None:
                return None
            return self._row_to_card(row)

    def list_cards(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM review_card ORDER BY updated_at DESC"
            ).fetchall()
            return [self._row_to_card(r) for r in rows]

    def board(self) -> dict[str, list[dict[str, Any]]]:
        columns: dict[str, list[dict[str, Any]]] = {c: [] for c in BOARD_COLUMNS}
        for card in self.list_cards():
            status = card["status"]
            if status in columns:
                columns[status].append(card)
        return columns

    def transition(
        self,
        card_id: str,
        to_status: str,
        *,
        message: str = "",
        risk_tier: str | None = None,
        block_reason: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            card = self.get_card(card_id)
            if card is None:
                raise KeyError(f"card not found: {card_id}")
            from_status = card["status"]
            assert_transition(from_status, to_status)
            now = utc_now()
            fields = ["status = ?", "updated_at = ?"]
            values: list[Any] = [to_status, now]
            if risk_tier is not None:
                fields.append("risk_tier = ?")
                values.append(risk_tier)
            if block_reason is not None:
                fields.append("block_reason = ?")
                values.append(block_reason)
            elif to_status != "blocked":
                fields.append("block_reason = NULL")
            values.append(card_id)
            self.conn.execute(
                f"UPDATE review_card SET {', '.join(fields)} WHERE id = ?",
                values,
            )
            self.add_event(card_id, "transition", from_status, to_status, message)
            self.conn.commit()
            return self.get_card(card_id)  # type: ignore[return-value]

    def update_fields(self, card_id: str, **kwargs: Any) -> dict[str, Any]:
        card = self.get_card(card_id)
        if card is None:
            raise KeyError(f"card not found: {card_id}")
        allowed = {
            "title",
            "risk_tier",
            "block_reason",
            "acceptance_criteria",
            "change_motivation",
            "rollback_plan",
            "depends_on_card_id",
            "loc_stats",
        }
        fields: list[str] = []
        values: list[Any] = []
        for key, value in kwargs.items():
            if key not in allowed:
                raise ValueError(f"cannot update field: {key}")
            if key == "loc_stats" and not isinstance(value, str):
                value = json.dumps(value)
            fields.append(f"{key} = ?")
            values.append(value)
        if not fields:
            return card
        fields.append("updated_at = ?")
        values.append(utc_now())
        values.append(card_id)
        self.conn.execute(
            f"UPDATE review_card SET {', '.join(fields)} WHERE id = ?",
            values,
        )
        self.conn.commit()
        return self.get_card(card_id)  # type: ignore[return-value]

    def log_event(self, card_id: str, event_type: str, message: str = "") -> None:
        with self._lock:
            card = self.get_card(card_id)
            if card is None:
                raise KeyError(f"card not found: {card_id}")
            self.add_event(card_id, event_type, None, None, message)
            self.conn.commit()

    def add_artifact(self, card_id: str, kind: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO card_artifact(card_id, kind, payload, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (card_id, kind, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
            self.conn.commit()

    def list_artifacts(self, card_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT id, kind, payload, created_at
                FROM card_artifact WHERE card_id = ? ORDER BY id
                """,
                (card_id,),
            ).fetchall()
            result = []
            for r in rows:
                result.append(
                    {
                        "id": r["id"],
                        "kind": r["kind"],
                        "payload": json.loads(r["payload"]),
                        "created_at": r["created_at"],
                    }
                )
            return result

    def latest_artifact(self, card_id: str, kind: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT id, kind, payload, created_at
                FROM card_artifact
                WHERE card_id = ? AND kind = ?
                ORDER BY id DESC LIMIT 1
                """,
                (card_id, kind),
            ).fetchone()
            if row is None:
                return None
            return {
                "id": row["id"],
                "kind": row["kind"],
                "payload": json.loads(row["payload"]),
                "created_at": row["created_at"],
            }

    def latest_payloads(self, kind: str) -> dict[str, dict[str, Any]]:
        """Map card_id → latest artifact payload for a kind."""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT a.card_id, a.payload
                FROM card_artifact a
                INNER JOIN (
                    SELECT card_id, MAX(id) AS max_id
                    FROM card_artifact
                    WHERE kind = ?
                    GROUP BY card_id
                ) t ON a.id = t.max_id
                """,
                (kind,),
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                try:
                    payload = json.loads(r["payload"])
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    out[r["card_id"]] = payload
            return out

    def add_event(
        self,
        card_id: str,
        event_type: str,
        from_status: str | None,
        to_status: str | None,
        message: str = "",
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO card_event(
                card_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (card_id, event_type, from_status, to_status, message, utc_now()),
        )

    def list_events(self, card_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, event_type, from_status, to_status, message, created_at
            FROM card_event WHERE card_id = ? ORDER BY id
            """,
            (card_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_checklist(self, card_id: str) -> dict[str, list[bool]]:
        rows = self.conn.execute(
            """
            SELECT section, item_idx, checked
            FROM checklist_item WHERE card_id = ?
            ORDER BY section, item_idx
            """,
            (card_id,),
        ).fetchall()
        out: dict[str, dict[int, bool]] = {}
        for r in rows:
            out.setdefault(r["section"], {})[r["item_idx"]] = bool(r["checked"])
        return {sec: [vals.get(i, False) for i in sorted(vals)] for sec, vals in out.items()}

    def set_checklist_item(
        self,
        card_id: str,
        section: str,
        item_idx: int,
        checked: bool,
    ) -> None:
        with self._lock:
            now = utc_now()
            checked_at = now if checked else None
            self.conn.execute(
                """
                INSERT INTO checklist_item(
                    card_id, section, item_idx, checked, checked_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id, section, item_idx)
                DO UPDATE SET checked=excluded.checked, checked_at=excluded.checked_at, updated_at=excluded.updated_at
                """,
                (card_id, section, item_idx, 1 if checked else 0, checked_at, now),
            )
            self.conn.commit()

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "repo_path": row["repo_path"],
            "repo_name": row["repo_name"],
            "base_ref": row["base_ref"],
            "head_ref": row["head_ref"],
            "mode": row["mode"],
            "title": row["title"],
            "status": row["status"],
            "risk_tier": row["risk_tier"],
            "block_reason": row["block_reason"],
            "acceptance_criteria": row["acceptance_criteria"],
            "change_motivation": row["change_motivation"]
            if "change_motivation" in row.keys()
            else "",
            "rollback_plan": row["rollback_plan"]
            if "rollback_plan" in row.keys()
            else "",
            "batch_id": row["batch_id"] if "batch_id" in row.keys() else "",
            "depends_on_card_id": row["depends_on_card_id"]
            if "depends_on_card_id" in row.keys()
            else "",
            "loc_stats": json.loads(row["loc_stats"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
