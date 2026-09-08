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


def test_empty_files_skipped():
    g = build_read_guide(_diff(files=[]), _mech())
    assert g.skipped
    assert g.reason == "no_files"
    assert not g.read_order
