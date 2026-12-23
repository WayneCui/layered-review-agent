"""September locate-map misses, locked against a Java-shaped fixture repo.

The fixture keeps the traps that unit snippets missed: first mapping is not
the handler, I* injection hides a listener, and a new type is referenced by
sibling files in the same diff.
"""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.change_map import build_change_map
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.read_guide import build_read_guide

REPO = Path(__file__).resolve().parent / "fixtures" / "locate_java"

CHANGED = [
    "chat/logic/ChatQueryService.java",
    "chat/logic/ChatHistoryLogService.java",
    "catalog/logic/CatalogDetailService.java",
    "database/impl/CatalogItemServiceImpl.java",
    "database/service/CatalogLookupService.java",
    "database/service/impl/CatalogLookupServiceImpl.java",
    "chat/logic/ChatQueryServiceTest.java",
]

NEW_FILES = {
    "database/service/CatalogLookupService.java",
    "database/service/impl/CatalogLookupServiceImpl.java",
}

SIBLING_ADDS = {
    "chat/logic/ChatQueryService.java": [
        "    private CatalogLookupService catalogLookupService;",
    ],
    "chat/logic/ChatHistoryLogService.java": [
        "    private CatalogLookupService catalogLookupService;",
    ],
    "catalog/logic/CatalogDetailService.java": [
        "    private CatalogLookupService catalogLookupService;",
    ],
    "database/impl/CatalogItemServiceImpl.java": [
        "    private CatalogLookupService catalogLookupService;",
    ],
    "chat/logic/ChatQueryServiceTest.java": [
        "    private CatalogLookupService catalogLookupService;",
    ],
}


def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def _new_file_patch(rel: str) -> str:
    body = _read(rel)
    lines = body.splitlines()
    plus = "\n".join(f"+{line}" for line in lines)
    return (
        f"diff --git a/{rel} b/{rel}\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        f"+++ b/{rel}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
        f"{plus}\n"
    )


def _modify_patch(rel: str, added: list[str]) -> str:
    plus = "\n".join(f"+{line}" for line in added)
    return (
        f"diff --git a/{rel} b/{rel}\n"
        f"--- a/{rel}\n"
        f"+++ b/{rel}\n"
        f"@@ -1,1 +1,{1 + len(added)} @@\n"
        f"{plus}\n"
    )


def _patch() -> str:
    chunks: list[str] = []
    for rel in CHANGED:
        if rel in NEW_FILES:
            chunks.append(_new_file_patch(rel))
        else:
            chunks.append(_modify_patch(rel, SIBLING_ADDS.get(rel, ["// touch"])))
    return "".join(chunks)


def _diff() -> DiffSummary:
    return DiffSummary(
        repo_path=REPO,
        repo_name="locate_java",
        base_ref="HEAD",
        head_ref="HEAD",
        mode="dirty",
        title="locate map fixture",
        files=list(CHANGED),
        patch=_patch(),
    )


def _mech() -> MechFindings:
    return MechFindings(duplicate_helpers=[])


def _symbols(entries, suffix: str) -> set[str]:
    return {e.symbol for e in entries if e.path.endswith(suffix) and e.symbol}


def _node_id(mermaid: str, label_part: str) -> str:
    for line in mermaid.splitlines():
        if label_part in line and '["' in line:
            return line.strip().split("[", 1)[0]
    raise AssertionError(f"missing node containing {label_part!r}\n{mermaid}")


def test_fixture_repo_exists():
    assert REPO.is_dir()
    for rel in CHANGED:
        assert (REPO / rel).is_file(), rel


def test_false_entry_recent_is_not_detail_handler():
    guide = build_read_guide(_diff(), _mech())
    symbols = _symbols(guide.entries, "CatalogController.java")
    assert "detail" in symbols
    assert "recent" not in symbols


def test_missed_entries_from_real_repo_shape():
    guide = build_read_guide(_diff(), _mech())
    chat = _symbols(guide.entries, "ChatController.java")
    assert {"recent", "search", "detail", "query"} <= chat
    history = _symbols(guide.entries, "ChatHistoryLogController.java")
    assert "searchSessions" in history
    assert "getSessionByDocId" in history
    listener = [e for e in guide.entries if e.path.endswith("FeedbackListener.java")]
    assert listener
    assert listener[0].kind == "message"
    assert listener[0].symbol == "handleFeedbackEvent"
    job = [e for e in guide.entries if e.path.endswith("NotifyJob.java")]
    assert job
    assert job[0].via == "NotifyLogic"
    assert not any(e.path.endswith("NotifyLogic.java") for e in guide.entries)
    chat_modify = [
        e
        for e in guide.entries
        if e.path.endswith("ChatController.java") and e.symbol == "modifyTitle"
    ]
    assert chat_modify == []


def test_referenced_new_class_is_not_drawn_isolated():
    diff = _diff()
    guide = build_read_guide(diff, _mech())
    mapped = build_change_map(diff, _mech(), entries=guide.entries)
    assert "chat/logic/ChatQueryServiceTest.java" not in mapped.changed
    lookup = "database/service/CatalogLookupService.java"
    impl = "database/service/impl/CatalogLookupServiceImpl.java"
    assert lookup in mapped.changed
    assert impl in mapped.changed
    assert not any("也未发现改动内引用" in note for note in mapped.notes)
    lookup_id = _node_id(mapped.mermaid, "CatalogLookupService.java")
    impl_id = _node_id(mapped.mermaid, "CatalogLookupServiceImpl.java")
    query_id = _node_id(mapped.mermaid, "ChatQueryService.java")
    history_id = _node_id(mapped.mermaid, "ChatHistoryLogService.java")
    detail_id = _node_id(mapped.mermaid, "CatalogDetailService.java")
    item_id = _node_id(mapped.mermaid, "CatalogItemServiceImpl.java")
    edges = {
        line.strip()
        for line in mapped.mermaid.splitlines()
        if "-->" in line
    }
    assert f"{impl_id} --> {lookup_id}" in edges
    assert f"{query_id} --> {lookup_id}" in edges
    assert f"{history_id} --> {lookup_id}" in edges
    assert f"{detail_id} --> {lookup_id}" in edges
    assert f"{item_id} --> {lookup_id}" in edges
    assert "CatalogController.detail" in mapped.mermaid
    assert "CatalogController.recent" not in mapped.mermaid
    assert "CatalogItemMapper" in mapped.mermaid
    assert "Mockito" not in mapped.mermaid
