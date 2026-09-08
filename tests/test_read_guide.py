"""Reading order (entry → impl → test) and inbound handler anchors."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.mech_scan import MechFindings
from layered_review_agent.pipeline.read_guide import build_read_guide

PATCH = (
    'diff --git a/api/orders.py b/api/orders.py\n'
    "--- a/api/orders.py\n"
    "+++ b/api/orders.py\n"
    "@@ -1,2 +1,6 @@\n"
    " from service.orders import apply_discount\n"
    "+@router.post(\"/orders\")\n"
    "+def create_order():\n"
    "+    return apply_discount()\n"
    "diff --git a/service/orders.py b/service/orders.py\n"
    "--- a/service/orders.py\n"
    "+++ b/service/orders.py\n"
    "@@ -1,2 +1,4 @@\n"
    " x = 1\n"
    "+def apply_discount():\n"
    "+    return 1\n"
    "diff --git a/tests/test_orders.py b/tests/test_orders.py\n"
    "--- /dev/null\n"
    "+++ b/tests/test_orders.py\n"
    "@@ -0,0 +1,3 @@\n"
    "+def test_create():\n"
    "+    assert True\n"
)


def _diff(*, files: list[str], patch: str = "") -> DiffSummary:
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


def test_read_order_entry_then_impl_then_test():
    g = build_read_guide(
        _diff(
            files=["tests/test_orders.py", "service/orders.py", "api/orders.py"],
            patch=PATCH,
        ),
        _mech(),
    )
    assert not g.skipped
    assert [r.path for r in g.read_order] == [
        "api/orders.py",
        "service/orders.py",
        "tests/test_orders.py",
    ]
    assert [r.role for r in g.read_order] == ["entry", "impl", "test"]
    assert g.read_order[0].hunk_id == "H1"
    assert "新增文件" in g.read_order[2].why


def test_http_decorator_becomes_entry_anchor():
    g = build_read_guide(
        _diff(
            files=["api/orders.py", "service/orders.py", "tests/test_orders.py"],
            patch=PATCH,
        ),
        _mech(),
    )
    assert g.entries
    top = g.entries[0]
    assert top.in_diff
    assert top.path == "api/orders.py"
    assert top.symbol == "create_order"
    assert top.kind == "http"
    assert top.hunk_id == "H1"


def test_blast_radius_handler_outside_diff():
    g = build_read_guide(
        _diff(files=["lib/core.py"]),
        _mech(
            blast_radius=[
                {
                    "symbol": "apply_discount",
                    "sample_files": ["src/api/handler.py", "pkg/util.py"],
                }
            ]
        ),
    )
    paths = [e.path for e in g.entries]
    assert "src/api/handler.py" in paths
    row = next(e for e in g.entries if e.path == "src/api/handler.py")
    assert row.in_diff is False
    assert row.type_name == "handler"
    assert row.kind == "http"
    assert "pkg/util.py" not in paths


def test_controller_stem_and_scheduled_job():
    patch = (
        "diff --git a/src/jobs/SettleJob.java b/src/jobs/SettleJob.java\n"
        "--- a/src/jobs/SettleJob.java\n"
        "+++ b/src/jobs/SettleJob.java\n"
        "@@ -1,2 +1,6 @@\n"
        " class SettleJob {\n"
        "+    @Scheduled(cron = \"0 0 * * * ?\")\n"
        "+    public void runDaily() {\n"
        "+        return;\n"
        "+    }\n"
    )
    g = build_read_guide(
        _diff(files=["src/jobs/SettleJob.java", "src/web/OrderController.java"], patch=patch),
        _mech(),
    )
    kinds = {e.path: e for e in g.entries}
    assert "src/jobs/SettleJob.java" in kinds
    job = kinds["src/jobs/SettleJob.java"]
    assert job.kind == "job"
    assert job.symbol == "runDaily"
    assert job.type_name == "SettleJob"
    ctrl = [r for r in g.read_order if r.path.endswith("OrderController.java")]
    assert ctrl and ctrl[0].role == "entry"


def test_entry_from_injected_type_outside_diff(tmp_path: Path):
    """Controllers that inject ChatQueryService are entries even with empty blast."""
    repo = tmp_path / "app"
    (repo / "chat" / "logic").mkdir(parents=True)
    (repo / "chat" / "controller").mkdir(parents=True)
    (repo / "chat" / "logic" / "ChatQueryService.java").write_text(
        "public class ChatQueryService {\n  public void query() {}\n}\n",
        encoding="utf-8",
    )
    (repo / "chat" / "controller" / "ChatController.java").write_text(
        "@RestController\n"
        "public class ChatController {\n"
        "  private ChatQueryService chatQueryService;\n"
        "  @GetMapping(\"/q\")\n"
        "  public void ask() { chatQueryService.query(); }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "chat" / "logic" / "Other.java").write_text("class Other {}\n", encoding="utf-8")
    g = build_read_guide(
        DiffSummary(
            repo_path=repo,
            repo_name="app",
            base_ref="HEAD",
            head_ref="HEAD",
            mode="dirty",
            title="t",
            files=["chat/logic/ChatQueryService.java"],
            patch="",
        ),
        _mech(),
    )
    paths = [e.path for e in g.entries]
    assert "chat/controller/ChatController.java" in paths
    row = next(e for e in g.entries if "ChatController" in e.path)
    assert row.kind == "http"
    assert row.in_diff is False
    assert "ChatQueryService" in row.evidence
    assert row.symbol == "ask"


def test_handler_is_method_that_uses_seed_not_first_mapping(tmp_path: Path):
    repo = tmp_path / "app"
    (repo / "knowledge" / "logic").mkdir(parents=True)
    (repo / "knowledge" / "controller").mkdir(parents=True)
    (repo / "knowledge" / "logic" / "CatalogDetailService.java").write_text(
        "public class CatalogDetailService {}\n", encoding="utf-8"
    )
    (repo / "knowledge" / "controller" / "CatalogController.java").write_text(
        "@RestController\n"
        "public class CatalogController {\n"
        "  private CatalogQueryService queryService;\n"
        "  private CatalogDetailService detailService;\n"
        "  @PostMapping(\"/recent\")\n"
        "  public void recent() { queryService.listRecent(); }\n"
        "  @PostMapping(\"/detail\")\n"
        "  public void detail() { detailService.getDetail(); }\n"
        "}\n",
        encoding="utf-8",
    )
    g = build_read_guide(
        DiffSummary(
            repo_path=repo,
            repo_name="app",
            base_ref="HEAD",
            head_ref="HEAD",
            mode="dirty",
            title="t",
            files=["catalog/logic/CatalogDetailService.java"],
            patch="",
        ),
        _mech(),
    )
    rows = [e for e in g.entries if e.path.endswith("CatalogController.java")]
    assert rows
    assert {e.symbol for e in rows} == {"detail"}
    assert "recent" not in {e.symbol for e in rows}


def test_interface_prefix_finds_listener(tmp_path: Path):
    repo = tmp_path / "app"
    (repo / "database" / "impl").mkdir(parents=True)
    (repo / "start" / "listener").mkdir(parents=True)
    (repo / "database" / "impl" / "CatalogItemServiceImpl.java").write_text(
        "public class CatalogItemServiceImpl implements ICatalogItemService {}\n",
        encoding="utf-8",
    )
    (repo / "start" / "listener" / "FeedbackListener.java").write_text(
        "@Component\n"
        "public class FeedbackListener {\n"
        "  private ICatalogItemService catalogItemService;\n"
        "  @EventListener\n"
        "  public void handleFeedbackEvent() { catalogItemService.getById(1); }\n"
        "}\n",
        encoding="utf-8",
    )
    g = build_read_guide(
        DiffSummary(
            repo_path=repo,
            repo_name="app",
            base_ref="HEAD",
            head_ref="HEAD",
            mode="dirty",
            title="t",
            files=["database/impl/CatalogItemServiceImpl.java"],
            patch="",
        ),
        _mech(),
    )
    rows = [e for e in g.entries if "FeedbackListener" in e.path]
    assert rows
    assert rows[0].kind == "message"
    assert rows[0].symbol == "handleFeedbackEvent"


def test_two_hop_via_logic_reaches_job(tmp_path: Path):
    repo = tmp_path / "app"
    (repo / "database" / "impl").mkdir(parents=True)
    (repo / "chat" / "logic").mkdir(parents=True)
    (repo / "chat" / "controller" / "job").mkdir(parents=True)
    (repo / "database" / "impl" / "CatalogItemServiceImpl.java").write_text(
        "public class CatalogItemServiceImpl implements ICatalogItemService {}\n",
        encoding="utf-8",
    )
    (repo / "chat" / "logic" / "NotifyLogic.java").write_text(
        "public class NotifyLogic {\n"
        "  private ICatalogItemService catalogItemService;\n"
        "  public void handleFeedback() { catalogItemService.getById(1); }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "chat" / "controller" / "job" / "NotifyJob.java").write_text(
        "@RestController\n"
        "public class NotifyJob {\n"
        "  private NotifyLogic notifyLogic;\n"
        "  @PostMapping(\"/feedback/handle\")\n"
        "  public void handleFeedback() { notifyLogic::handleFeedback; }\n"
        "}\n",
        encoding="utf-8",
    )
    g = build_read_guide(
        DiffSummary(
            repo_path=repo,
            repo_name="app",
            base_ref="HEAD",
            head_ref="HEAD",
            mode="dirty",
            title="t",
            files=["database/impl/CatalogItemServiceImpl.java"],
            patch="",
        ),
        _mech(),
    )
    rows = [e for e in g.entries if "NotifyJob" in e.path]
    assert rows
    assert rows[0].symbol == "handleFeedback"
    assert rows[0].seed == "ICatalogItemService"
    assert rows[0].via == "NotifyLogic"
    assert rows[0].via_path.endswith("NotifyLogic.java")
    assert not any("NotifyLogic" in e.path for e in g.entries)


def test_empty_files_skipped():
    g = build_read_guide(_diff(files=[]), _mech())
    assert g.skipped
    assert g.reason == "no_files"
    assert not g.read_order
