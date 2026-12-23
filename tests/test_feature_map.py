"""Board feature map stays aligned with the UI and common user phrases."""

from layered_review_agent.web.feature_map import (
    FEATURES,
    find_feature,
    missing_needles,
)


def test_feature_ids_and_aliases_are_unique():
    ids = [item.id for item in FEATURES]
    assert ids == list(dict.fromkeys(ids))
    aliases: list[str] = []
    for item in FEATURES:
        aliases.extend(alias.lower() for alias in (item.name, *item.aliases))
    assert aliases == list(dict.fromkeys(aliases))


def test_feature_needles_exist_in_the_board():
    assert missing_needles() == []


def test_common_phrases_resolve_to_one_feature():
    assert find_feature("定位图").id == "locate_map"
    assert find_feature("重审").id == "rereview"
    assert find_feature("L5").id == "l5"
    assert find_feature("审阅简报").id == "briefing"
    assert find_feature("回滚").id == "release_context"
