"""Standing repo-rule extraction."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.repo_rules import load_repo_rules


def _diff(repo: Path, files: list[str]) -> DiffSummary:
    return DiffSummary(
        repo_path=repo,
        repo_name=repo.name,
        base_ref="main",
        head_ref="HEAD",
        mode="branch",
        title="t",
        files=files,
        patch="",
        commit_subject="x",
    )


def test_path_hit_clause_from_agents(tmp_path: Path) -> None:
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "AGENTS.md").write_text(
        "# 约定\n\n"
        "- login.py 不得把密钥写进日志。\n"
        "- 未点名的一条普通说明文字而已。\n",
        encoding="utf-8",
    )
    rules = load_repo_rules(_diff(repo, ["src/auth/login.py"]))
    assert any(s["path"] == "AGENTS.md" for s in rules.sources)
    assert any("密钥" in (c["text"] or "") for c in rules.clauses)
    assert any(c["why"] == "path_hit" for c in rules.clauses)
    judges = rules.judge_items()
    assert judges
    assert "AGENTS.md" in rules.prompt_block()


def test_no_rule_files_notes_absence(tmp_path: Path) -> None:
    repo = tmp_path / "empty"
    repo.mkdir()
    rules = load_repo_rules(_diff(repo, ["src/foo.py"]))
    assert rules.clauses == []
    assert any("未发现" in n for n in rules.notes)


def test_extra_path_outside_repo_ignored(tmp_path: Path) -> None:
    repo = tmp_path / "app"
    repo.mkdir()
    outside = tmp_path / "secret.md"
    outside.write_text("- must leak\n", encoding="utf-8")
    rules = load_repo_rules(
        _diff(repo, ["src/foo.py"]), extra_paths=[str(outside)]
    )
    assert not any("secret.md" in (s.get("path") or "") for s in rules.sources)


def test_extra_paths_marked_tool_layer(tmp_path: Path) -> None:
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "AGENTS.md").write_text(
        "# 约定\n\n- login.py 不得把密钥写进日志。\n",
        encoding="utf-8",
    )
    docs = repo / "docs"
    docs.mkdir()
    (docs / "org-rules.md").write_text(
        "# Org\n\n- login.py 必须经过双人复核。\n",
        encoding="utf-8",
    )
    rules = load_repo_rules(
        _diff(repo, ["src/auth/login.py"]),
        extra_paths=["docs/org-rules.md"],
    )
    layers = {c["source"]: c.get("layer") for c in rules.clauses}
    assert layers.get("AGENTS.md") == "repo"
    assert layers.get("docs/org-rules.md") == "tool"
    block = rules.prompt_block()
    assert "工具/组织规则" in block
    assert "仓库规则" in block
