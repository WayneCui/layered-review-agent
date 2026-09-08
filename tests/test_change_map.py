"""Diff-scoped change location map (who uses / changed / depends on)."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.change_map import build_change_map
from layered_review_agent.pipeline.mech_scan import MechFindings


def _diff(files: list[str], patch: str = "") -> DiffSummary:
    return DiffSummary(
        repo_path=Path("/tmp/x"),
        repo_name="x",
        base_ref="HEAD",
        head_ref="HEAD",
        mode="dirty",
        title="t",
        files=files,
        patch=patch,
    )


def _mech(**kwargs: object) -> MechFindings:
    return MechFindings(duplicate_helpers=[], **kwargs)


def test_files_only_has_changed_subgraph():
    m = build_change_map(_diff(["src/a.py", "src/b.py"]), _mech())
    assert not m.skipped
    assert "本次改动" in m.mermaid
    assert "src/a.py" in m.changed
    assert "谁在用" not in m.mermaid
    assert "它依赖" not in m.mermaid


def test_blast_radius_as_upstream():
    m = build_change_map(
        _diff(["helpers.py"]),
        _mech(
            blast_radius=[
                {"symbol": "shared_util", "sample_files": ["a.py", "b.py", "helpers.py"]}
            ]
        ),
    )
    assert "谁在用" in m.mermaid
    assert "a.py" in m.upstream
    assert "helpers.py" not in m.upstream


def test_entry_promoted_out_of_upstream():
    m = build_change_map(
        _diff(["helpers.py"]),
        _mech(
            blast_radius=[
                {
                    "symbol": "shared_util",
                    "sample_files": ["src/api/handler.py", "pkg/util.py"],
                }
            ]
        ),
    )
    assert "入口" in m.mermaid
    assert "HTTP" in m.mermaid
    assert "handler" in m.mermaid
    assert "src/api/handler.py" not in m.upstream
    assert "pkg/util.py" in m.upstream
    assert m.entries


def test_in_diff_http_method_on_map():
    patch = (
        'diff --git a/api/orders.py b/api/orders.py\n'
        "--- a/api/orders.py\n"
        "+++ b/api/orders.py\n"
        "@@ -1,2 +1,5 @@\n"
        " x = 1\n"
        "+@router.post(\"/orders\")\n"
        "+def create_order():\n"
        "+    return 1\n"
    )
    m = build_change_map(
        _diff(["api/orders.py"], patch=patch),
        _mech(),
    )
    assert "入口" in m.mermaid
    assert "create_order" in m.mermaid
    assert any("create_order" in e for e in m.entries)


def test_map_collapses_methods_and_drops_tests():
    from layered_review_agent.pipeline.read_guide import EntryAnchor

    m = build_change_map(
        _diff(
            [
                "chat/logic/ChatQueryService.java",
                "chat/logic/ChatQueryServiceTest.java",
                "catalog/logic/CatalogLookupService.java",
            ]
        ),
        _mech(),
        entries=[
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="recent",
                type_name="ChatController",
                seed="ChatQueryService",
            ),
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="search",
                type_name="ChatController",
                seed="ChatQueryService",
            ),
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="detail",
                type_name="ChatController",
                seed="ChatQueryService",
            ),
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="query",
                type_name="ChatController",
                seed="ChatQueryService",
            ),
        ],
    )
    assert "ChatController · 4" in m.mermaid
    assert m.mermaid.count("ChatController") == 1
    assert "ChatQueryServiceTest" not in m.changed
    assert any("无入口可达" in n for n in m.notes)
    assert "chat/logic/ChatQueryService.java" in m.changed
    assert "ChatQueryServiceTest" not in "".join(m.changed)


def test_entry_edge_follows_seed_not_first_changed(tmp_path: Path):
    from layered_review_agent.pipeline.read_guide import EntryAnchor

    m = build_change_map(
        _diff(
            [
                "chat/logic/ChatHistoryLogService.java",
                "chat/logic/ChatQueryService.java",
                "catalog/logic/CatalogDetailService.java",
            ]
        ),
        _mech(),
        entries=[
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="catalog/controller/CatalogController.java",
                symbol="detail",
                type_name="CatalogController",
                seed="CatalogDetailService",
            )
        ],
    )
    assert "CatalogController.detail" in m.mermaid
    assert "en0 --> ch3" in m.mermaid
    assert "en0 --> ch1" not in m.mermaid


def test_map_draws_mid_layer():
    from layered_review_agent.pipeline.read_guide import EntryAnchor

    m = build_change_map(
        _diff(["database/impl/CatalogItemServiceImpl.java"]),
        _mech(),
        entries=[
            EntryAnchor(
                kind="job",
                kind_zh="任务",
                path="chat/controller/job/NotifyJob.java",
                symbol="handleFeedback",
                type_name="NotifyJob",
                seed="ICatalogItemService",
                via="NotifyLogic",
                via_path="chat/logic/NotifyLogic.java",
            )
        ],
    )
    assert "中间层" in m.mermaid
    assert "NotifyLogic" in m.mermaid
    assert "NotifyLogic" not in "".join(m.entries)
    assert any("NotifyLogic" in x for x in m.mid)
    assert "en0 --> mid1" in m.mermaid
    assert "mid1 --> ch2" in m.mermaid
    assert "en0 --> ch2" not in m.mermaid


def test_map_mixed_direct_and_mid():
    from layered_review_agent.pipeline.read_guide import EntryAnchor

    m = build_change_map(
        _diff(
            [
                "chat/logic/ChatQueryService.java",
                "database/impl/CatalogItemServiceImpl.java",
            ]
        ),
        _mech(),
        entries=[
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="detail",
                type_name="ChatController",
                seed="ChatQueryService",
            ),
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="pin",
                type_name="ChatController",
                seed="ICatalogItemService",
                via="ChatSessionService",
                via_path="chat/logic/ChatSessionService.java",
            ),
        ],
    )
    assert "ChatController · 2" in m.mermaid
    assert "ChatSessionService" in m.mermaid
    assert "en0 --> ch2" in m.mermaid
    assert "en0 --> mid1" in m.mermaid
    assert "mid1 --> ch3" in m.mermaid
    assert "en0 --> ch3" not in m.mermaid


def test_map_skips_mid_already_in_changed():
    from layered_review_agent.pipeline.read_guide import EntryAnchor

    m = build_change_map(
        _diff(["chat/logic/ChatQueryService.java"]),
        _mech(),
        entries=[
            EntryAnchor(
                kind="http",
                kind_zh="HTTP",
                path="chat/controller/ChatController.java",
                symbol="detail",
                type_name="ChatController",
                seed="ChatQueryService",
                via="ChatQueryService",
                via_path="chat/logic/ChatQueryService.java",
            )
        ],
    )
    assert "中间层" not in m.mermaid
    assert "en0 --> ch1" in m.mermaid


def test_isolated_new_class_connected_by_own_refs():
    patch = (
        "diff --git a/database/service/CatalogLookupService.java "
        "b/database/service/CatalogLookupService.java\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/database/service/CatalogLookupService.java\n"
        "@@ -0,0 +1,3 @@\n"
        "+public interface CatalogLookupService {\n"
        "+}\n"
        "diff --git a/database/service/impl/CatalogLookupServiceImpl.java "
        "b/database/service/impl/CatalogLookupServiceImpl.java\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/database/service/impl/CatalogLookupServiceImpl.java\n"
        "@@ -0,0 +1,6 @@\n"
        "+import com.example.catalog.database.mapper.CatalogItemMapper;\n"
        "+import org.mockito.Mockito;\n"
        "+public class CatalogLookupServiceImpl\n"
        "+    implements CatalogLookupService {\n"
        "+  private CatalogItemMapper catalogItemMapper;\n"
        "+}\n"
    )
    m = build_change_map(
        _diff(
            [
                "database/service/CatalogLookupService.java",
                "database/service/impl/CatalogLookupServiceImpl.java",
            ],
            patch=patch,
        ),
        _mech(),
        entries=[],
    )
    assert "ch1 --> ch0" in m.mermaid  # Impl implements the new interface
    assert "CatalogItemMapper" in m.mermaid
    assert "Mockito" not in m.mermaid
    assert "ch1 --> dn" in m.mermaid
    assert any("无入口可达" in n and "新增类" in n for n in m.notes)


def test_isolated_new_class_connected_by_sibling_ref():
    patch = (
        "diff --git a/chat/logic/ChatQueryService.java "
        "b/chat/logic/ChatQueryService.java\n"
        "--- a/chat/logic/ChatQueryService.java\n"
        "+++ b/chat/logic/ChatQueryService.java\n"
        "@@ -50,2 +50,3 @@\n"
        "+import com.example.catalog.database.service.CatalogLookupService;\n"
        "+  private CatalogLookupService catalogLookupService;\n"
        "diff --git a/database/service/CatalogLookupService.java "
        "b/database/service/CatalogLookupService.java\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/database/service/CatalogLookupService.java\n"
        "@@ -0,0 +1,3 @@\n"
        "+public interface CatalogLookupService {\n"
        "+}\n"
    )
    m = build_change_map(
        _diff(
            [
                "chat/logic/ChatQueryService.java",
                "database/service/CatalogLookupService.java",
            ],
            patch=patch,
        ),
        _mech(),
        entries=[],
    )
    assert "ch0 --> ch1" in m.mermaid  # sibling injects the new interface


def test_empty_files_skipped():
    m = build_change_map(_diff([]), _mech())
    assert m.skipped
    assert m.reason == "no_files"
    assert not m.mermaid
