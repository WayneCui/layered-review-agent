"""Card dependency stack."""

from __future__ import annotations

from pathlib import Path

import pytest

from layered_review_agent.db.migrations import connect, init_db
from layered_review_agent.db.repository import CardRepository
from layered_review_agent.pipeline.card_stack import (
    StackError,
    stack_brief,
    validate_link,
)


@pytest.fixture
def repo(tmp_path: Path) -> CardRepository:
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return CardRepository(conn)


def _card(repo: CardRepository, title: str, **kw: str) -> dict:
    return repo.create_card(
        repo_path="/tmp/r",
        repo_name="r",
        base_ref="main",
        head_ref="HEAD",
        mode="dirty",
        title=title,
        **kw,
    )


def test_batch_chain_link(repo: CardRepository):
    a = _card(repo, "step1")
    b = _card(repo, "step2", depends_on_card_id=a["id"])
    assert b["depends_on_card_id"] == a["id"]
    validate_link(b, a, repo=repo)


def test_self_link_rejected(repo: CardRepository):
    a = _card(repo, "solo")
    with pytest.raises(StackError, match="itself"):
        validate_link(a, a, repo=repo)


def test_cycle_rejected(repo: CardRepository):
    a = _card(repo, "a")
    b = _card(repo, "b", depends_on_card_id=a["id"])
    with pytest.raises(StackError, match="cycle"):
        validate_link(a, b, repo=repo)


def test_delete_parent_clears_child_ref(repo: CardRepository):
    a = _card(repo, "a")
    b = _card(repo, "b", depends_on_card_id=a["id"])
    repo.delete_card(a["id"])
    b2 = repo.get_card(b["id"])
    assert b2 is not None
    assert b2["depends_on_card_id"] == ""


def test_stack_brief_includes_parent_proposition(repo: CardRepository):
    a = _card(repo, "lower")
    repo.add_artifact(
        a["id"],
        "intent_report",
        {"summary": "迁移加 locale 列并有默认值", "aligned": True},
    )
    b = _card(repo, "upper", depends_on_card_id=a["id"])
    brief = stack_brief(b, repo)
    assert brief is not None
    assert brief["parent_id"] == a["id"]
    assert "locale" in brief["proposition"]
    assert brief["parent_title"] == "lower"
