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
    INBOX: "收件箱",
    L1_GATE: "L1 闸门",
    L2_INTENT: "L2 意图",
    L3_RISK: "L3 风险",
    L4_REVIEW: "L4 精读",
    WAITING_HUMAN: "待人工",
    L5_KNOWLEDGE: "L5 确认",
    DONE: "完成",
    BLOCKED: "已阻断",
}

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    INBOX: frozenset({L1_GATE, BLOCKED}),
    L1_GATE: frozenset({L2_INTENT, BLOCKED}),
    # Intent gaps stay on the card and go to L3; they do not pause for a human.
    L2_INTENT: frozenset({L3_RISK, BLOCKED}),
    # Done is only R0 from L3, or a human confirm at L5.
    # L4 must stop at waiting_human or skim into L5.
    L3_RISK: frozenset({L4_REVIEW, DONE, BLOCKED}),
    L4_REVIEW: frozenset({WAITING_HUMAN, L5_KNOWLEDGE, BLOCKED}),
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
