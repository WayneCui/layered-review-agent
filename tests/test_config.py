"""Config discovery and path resolution."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.config import find_default_config, load_config


def test_relative_data_dir_resolves_against_config_file(tmp_path: Path) -> None:
    cfg_file = tmp_path / "agent.yaml"
    cfg_file.write_text("data_dir: data\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.data_dir == (tmp_path / "data").resolve()
    assert cfg.resolved_db_path() == (tmp_path / "data" / "review.db").resolve()


def test_absolute_data_dir_unchanged(tmp_path: Path) -> None:
    store = tmp_path / "store"
    cfg_file = tmp_path / "agent.yaml"
    cfg_file.write_text(f"data_dir: {store}\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.data_dir == store


def test_find_default_config_prefers_lra_config(
    tmp_path: Path, monkeypatch
) -> None:
    cfg_file = tmp_path / "custom.yaml"
    cfg_file.write_text("data_dir: data\n", encoding="utf-8")
    monkeypatch.setenv("LRA_CONFIG", str(cfg_file))
    found = find_default_config()
    assert found == cfg_file.resolve()


def test_load_config_without_file_keeps_cwd_relative_data() -> None:
    cfg = load_config(None)
    assert cfg.data_dir == Path("data")
    assert cfg.default_repo == ""
    assert cfg.repo_rule_paths == []


def test_repo_rule_extra_paths_from_yaml(tmp_path: Path) -> None:
    cfg_file = tmp_path / "agent.yaml"
    cfg_file.write_text(
        "pipeline:\n  repo_rules:\n    extra_paths:\n      - docs/review.md\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.repo_rule_paths == ["docs/review.md"]
