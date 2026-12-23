"""State machine unit tests."""

import pytest

from layered_review_agent.state.machine import (
    BLOCKED,
    DONE,
    INBOX,
    L1_GATE,
    L2_INTENT,
    L3_RISK,
    L4_REVIEW,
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


def test_only_r0_and_l5_can_reach_done():
    """L4 must not skip the human gate. R0 finishes from L3."""
    assert can_transition(L3_RISK, DONE)
    assert not can_transition(L4_REVIEW, DONE)
    assert not can_transition(WAITING_HUMAN, DONE)
    with pytest.raises(ValueError, match="illegal transition"):
        assert_transition(L4_REVIEW, DONE)


def test_intent_gaps_do_not_pause_for_human():
    """L2 always continues to L3. Waiting human starts after L4."""
    assert can_transition(L2_INTENT, L3_RISK)
    assert not can_transition(L2_INTENT, WAITING_HUMAN)
    assert not can_transition(WAITING_HUMAN, L3_RISK)
