"""Contract surface scan from diff hunks."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.contracts import build_contracts


def _diff(patch: str, files: list[str]) -> DiffSummary:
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


def test_sql_add_column():
    patch = (
        "diff --git a/db/migration/V2.sql b/db/migration/V2.sql\n"
        "--- a/db/migration/V2.sql\n"
        "+++ b/db/migration/V2.sql\n"
        "@@ -1,1 +1,2 @@\n"
        " SELECT 1;\n"
        "+ALTER TABLE orders ADD COLUMN source_channel VARCHAR(32);\n"
    )
    c = build_contracts(_diff(patch, ["db/migration/V2.sql"]))
    assert not c.skipped
    assert c.items
    assert c.items[0].kind == "sql"
    assert "source_channel" in c.items[0].excerpt


def test_dto_field():
    patch = (
        "diff --git a/src/dto/OrderDto.java b/src/dto/OrderDto.java\n"
        "--- a/src/dto/OrderDto.java\n"
        "+++ b/src/dto/OrderDto.java\n"
        "@@ -1,2 +1,3 @@\n"
        " class OrderDto {\n"
        "+  private String sourceChannel;\n"
        " }\n"
    )
    c = build_contracts(_diff(patch, ["src/dto/OrderDto.java"]))
    assert any(i.kind == "dto" for i in c.items)


def test_empty_patch_skipped():
    c = build_contracts(_diff("", []))
    assert c.skipped
