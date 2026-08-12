"""Board column statuses and allowed transitions."""

from __future__ import annotations

# Canonical column / status ids used in DB and API
INBOX = "inbox"
L1_GATE = "l1_gate"
L2_INTENT = "l2_intent"
L3_RISK = "l3_risk"
L4_REVIEW = "l4_review"
WAITING_HUMAN = "waiting_human"
L5_KNOWLEDGE = "l5_knowledge"
DONE = "done"
BLOCKED = "blocked"

BOARD_COLUMNS: tuple[str, ...] = (
    INBOX,
    L1_GATE,
    L2_INTENT,
    L3_RISK,
    L4_REVIEW,
    WAITING_HUMAN,
    L5_KNOWLEDGE,
    DONE,
    BLOCKED,
)

COLUMN_LABELS: dict[str, str] = {
    INBOX: "Inbox",
    L1_GATE: "L1 Gate",
    L2_INTENT: "L2 Intent",
    L3_RISK: "L3 Risk",
    L4_REVIEW: "L4 Review",
    WAITING_HUMAN: "Waiting Human",
    L5_KNOWLEDGE: "L5 Knowledge",
    DONE: "Done",
    BLOCKED: "Blocked",
}

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    INBOX: frozenset({L1_GATE, BLOCKED}),
    L1_GATE: frozenset({L2_INTENT, BLOCKED}),
    L2_INTENT: frozenset({L3_RISK, WAITING_HUMAN, BLOCKED}),
    L3_RISK: frozenset({L4_REVIEW, DONE, BLOCKED}),
    L4_REVIEW: frozenset({WAITING_HUMAN, L5_KNOWLEDGE, DONE, BLOCKED}),
    WAITING_HUMAN: frozenset({L5_KNOWLEDGE, L4_REVIEW, BLOCKED}),
    L5_KNOWLEDGE: frozenset({DONE, BLOCKED}),
    DONE: frozenset(),
    BLOCKED: frozenset({INBOX, L1_GATE}),  # allow reopen to retry
}

RISK_TIERS = ("R0", "R1", "R2", "R3")


def can_transition(from_status: str, to_status: str) -> bool:
    return to_status in ALLOWED_TRANSITIONS.get(from_status, frozenset())


def assert_transition(from_status: str, to_status: str) -> None:
    if not can_transition(from_status, to_status):
        raise ValueError(f"illegal transition: {from_status} -> {to_status}")
