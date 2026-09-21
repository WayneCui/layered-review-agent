"""Jev judge filter and rereview Noul — FakeJev only."""

from __future__ import annotations

from pathlib import Path

from layered_review_agent.git_source.diff import DiffSummary
from layered_review_agent.pipeline.jev.client import FakeJev
from layered_review_agent.pipeline.jev.judge_filter import filter_items
from layered_review_agent.pipeline.jev.rereview_eval import refine_reconcile
from layered_review_agent.pipeline.jev.state import build_state
from layered_review_agent.pipeline.judge import item_id, normalize_items
from layered_review_agent.pipeline.rereview import reconcile


def _state() -> dict:
    return build_state(
        DiffSummary(
            repo_path=Path("."),
            repo_name="demo",
            base_ref="main",
            head_ref="HEAD",
            mode="branch",
            title="t",
            files=["src/auth/login.py"],
            patch="+def login():\n+    return True\n",
            commit_subject="x",
        )
    )


def test_filter_drops_nit():
    text = "变量命名不够优雅"
    iid = item_id(text, "llm")
    items = [{"text": text, "severity": "warning", "source": "llm"}]
    client = FakeJev(
        answers={
            f"sev_{iid}": {
                "type": "score",
                "score": 0.0,
                "legend": {"0": "s", "1": "w", "2": "c"},
                "probabilities": {"0": 1, "1": 0, "2": 0},
                "confidence": 0.9,
            },
            f"nit_{iid}": {"type": "noul", "noul": 0.9},
            f"theory_{iid}": {"type": "noul", "noul": 0.1},
        }
    )
    kept, meta = filter_items(items, _state(), client, enabled=True)
    assert kept == []
    assert meta["used"] is True
    assert meta["dropped"][0]["reason"] == "nit"


def test_filter_drops_unchanged_theory():
    text = "未改的旧模块可能有竞态"
    iid = item_id(text, "llm")
    items = [{"text": text, "severity": "critical", "source": "llm"}]
    client = FakeJev(
        answers={
            f"sev_{iid}": {
                "type": "score",
                "score": 2.0,
                "legend": {"0": "s", "1": "w", "2": "c"},
                "probabilities": {"0": 0, "1": 0, "2": 1},
                "confidence": 0.9,
            },
            f"nit_{iid}": {"type": "noul", "noul": 0.1},
            f"theory_{iid}": {"type": "noul", "noul": 0.85},
        }
    )
    kept, meta = filter_items(items, _state(), client, enabled=True)
    assert kept == []
    assert meta["dropped"][0]["reason"] == "unchanged_theory"


def test_filter_keeps_critical_high_confidence():
    text = "鉴权是否可绕过？"
    iid = item_id(text, "llm")
    items = [{"text": text, "severity": "warning", "source": "llm"}]
    client = FakeJev(
        answers={
            f"sev_{iid}": {
                "type": "score",
                "score": 2.0,
                "legend": {"0": "s", "1": "w", "2": "c"},
                "probabilities": {"0": 0, "1": 0, "2": 1},
                "confidence": 0.9,
            },
            f"nit_{iid}": {"type": "noul", "noul": 0.05},
            f"theory_{iid}": {"type": "noul", "noul": 0.05},
        }
    )
    kept, meta = filter_items(items, _state(), client, enabled=True)
    assert len(kept) == 1
    assert kept[0]["severity"] == "critical"
    assert meta["adjusted"]


def test_filter_disabled_passthrough():
    items = [{"text": "x", "severity": "warning"}]
    kept, meta = filter_items(items, _state(), FakeJev(), enabled=False)
    assert len(kept) == 1
    assert meta.get("skip_reason") == "disabled"


def test_rereview_rescues_when_noul_high():
    prev = [{"text": "仍在的鉴权问题", "severity": "critical", "source": "llm"}]
    curr = [{"text": "全新问题", "severity": "warning", "source": "llm"}]
    text = reconcile(prev, curr)
    # text should mark 仍在 as likely_fixed
    assert any(i["resolution"] == "likely_fixed" for i in text)
    iid = normalize_items(prev)[0]["id"]
    client = FakeJev(
        answers={f"still_{iid}": {"type": "noul", "noul": 0.85}}
    )
    out, meta = refine_reconcile(
        text, prev, _state(), client, enabled=True
    )
    assert meta["used"] is True
    assert meta["rescued"]
    open_texts = [
        i["text"] for i in out if i.get("resolution") != "likely_fixed"
    ]
    assert "仍在的鉴权问题" in open_texts


def test_rereview_confirms_fixed_when_noul_low():
    prev = [{"text": "已修好的", "severity": "warning", "source": "llm"}]
    curr = [{"text": "其他", "severity": "warning", "source": "llm"}]
    text = reconcile(prev, curr)
    iid = normalize_items(prev)[0]["id"]
    client = FakeJev(
        answers={f"still_{iid}": {"type": "noul", "noul": 0.1}}
    )
    out, meta = refine_reconcile(
        text, prev, _state(), client, enabled=True
    )
    assert meta["confirmed_fixed"]
    fixed = [i for i in out if i.get("resolution") == "likely_fixed"]
    assert any(i["text"] == "已修好的" for i in fixed)
