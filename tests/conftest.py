"""Test defaults: no PlantUML JVM, no git GPG pinentry."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _stub_plantuml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "layered_review_agent.pipeline.code_view.render_png",
        lambda puml, dest, timeout=30.0: "plantuml not installed",
    )


@pytest.fixture(autouse=True)
def _git_no_sign(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "commit.gpgsign")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")

