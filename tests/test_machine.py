"""State machine unit tests."""

import pytest

from layered_review_agent.state.machine import (
    BLOCKED,
    DONE,
    INBOX,
    L1_GATE,
    L5_KNOWLEDGE,
    WAITING_HUMAN,
    assert_transition,
    can_transition,
)


def test_inbox_to_gate():
    assert can_transition(INBOX, L1_GATE)
    assert_transition(INBOX, L1_GATE)


def test_illegal_transition():
    assert not can_transition(INBOX, DONE)
    with pytest.raises(ValueError, match="illegal transition"):
        assert_transition(DONE, INBOX)


def test_waiting_human_to_knowledge():
    assert can_transition(WAITING_HUMAN, L5_KNOWLEDGE)


def test_knowledge_to_done_or_blocked():
    assert can_transition(L5_KNOWLEDGE, DONE)
    assert can_transition(L5_KNOWLEDGE, BLOCKED)
