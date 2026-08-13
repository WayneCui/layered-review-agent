"""Unified-diff hunk parsing: stable H1… ids, never raises."""

from __future__ import annotations

from layered_review_agent.git_source.hunks import (
    backfill_hunk_ids,
    coerce_hunk_id,
    hunk_locations,
    parse_hunks,
)

TWO_HUNKS = (
    "diff --git a/src/auth/login.py b/src/auth/login.py\n"
    "--- a/src/auth/login.py\n"
    "+++ b/src/auth/login.py\n"
    "@@ -1,2 +1,6 @@\n"
    " def login():\n"
    "+class TokenStore:\n"
    "+    pass\n"
    "diff --git a/src/auth/session.py b/src/auth/session.py\n"
    "--- a/src/auth/session.py\n"
    "+++ b/src/auth/session.py\n"
    "@@ -10,3 +10,8 @@ class Session:\n"
    "     def save(self):\n"
    "+        return True\n"
)


def test_parse_two_hunks_stable_ids():
    hunks = parse_hunks(TWO_HUNKS)
    assert [h.hunk_id for h in hunks] == ["H1", "H2"]
    assert hunks[0].path == "src/auth/login.py"
    assert hunks[0].new_start == 1
    assert hunks[1].path == "src/auth/session.py"
    assert hunks[1].new_start == 10
    assert hunks[1].header.startswith("@@ -10,3 +10,8 @@")
    assert "TokenStore" in hunks[0].preview
    assert parse_hunks(TWO_HUNKS)[0].hunk_id == "H1"


def test_hunk_locations_are_slim():
    rows = hunk_locations(TWO_HUNKS)
    assert rows == [
        {"hunk_id": "H1", "path": "src/auth/login.py", "new_start": 1},
        {"hunk_id": "H2", "path": "src/auth/session.py", "new_start": 10},
    ]
    assert hunk_locations("") == []


def test_empty_and_garbage_yield_empty():
    assert parse_hunks("") == []
    assert parse_hunks("   \n") == []
    assert parse_hunks("not a diff at all\n+++ nonsense") == []


def test_deleted_file_uses_minus_path():
    patch = (
        "diff --git a/gone.py b/gone.py\n"
        "--- a/gone.py\n"
        "+++ /dev/null\n"
        "@@ -1,2 +0,0 @@\n"
        "-def x():\n"
        "-    pass\n"
    )
    hunks = parse_hunks(patch)
    assert len(hunks) == 1
    assert hunks[0].path == "gone.py"
    assert hunks[0].old_start == 1


def test_dirty_staged_comment_still_parses():
    patch = "# staged\n" + TWO_HUNKS
    hunks = parse_hunks(patch)
    assert [h.hunk_id for h in hunks] == ["H1", "H2"]


def test_backfill_fills_missing_and_keeps_valid():
    hunks = parse_hunks(TWO_HUNKS)
    out = backfill_hunk_ids(
        [
            {"from": "login", "to": "TokenStore", "label": "发 token"},
            {"label": "session save", "hunk_id": "H2"},
            {"label": "无关步骤", "hunk_id": "H99"},
        ],
        hunks,
    )
    assert out[0]["hunk_id"] == "H1"
    assert out[1]["hunk_id"] == "H2"
    assert out[2]["hunk_id"] in {"H1", "H2"}
    assert out[2]["hunk_id"] != "H99"


def test_guess_prefers_matching_file():
    hunks = parse_hunks(TWO_HUNKS)
    out = backfill_hunk_ids(
        [{"from": "Session", "to": "Session", "label": "save"}],
        hunks,
    )
    assert out[0]["hunk_id"] == "H2"


def test_coerce_hunk_id():
    allowed = {"H1", "H2"}
    assert coerce_hunk_id("H1", allowed) == "H1"
    assert coerce_hunk_id("h2", allowed) == "H2"
    assert coerce_hunk_id("1", allowed) == "H1"
    assert coerce_hunk_id("H99", allowed) is None
    assert coerce_hunk_id("Ghost", allowed) is None
    assert coerce_hunk_id("", allowed) is None
    assert coerce_hunk_id("H1", set()) is None
