"""The served board page still contains every drawer partial."""

from pathlib import Path

from layered_review_agent.api.app import render_index

STATIC = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "layered_review_agent"
    / "web"
    / "static"
)


def test_render_index_inlines_drawer_partials():
    html = render_index(STATIC)
    assert "<!-- include:" not in html
    assert "审阅简报" in html
    assert "Diff 摘要" in html
    assert "L5 知识确认" in html
    assert 'id="app"' in html
