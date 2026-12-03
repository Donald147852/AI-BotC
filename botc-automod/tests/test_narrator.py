"""清晨说书人已取消：黎明先进入白天自由讨论，旧存档也要迁移到该阶段。"""

import pytest
from test_engine import lobby

from botc_automod.game import DEFAULT_SETTINGS, TOGGLES, GameError


def test_dawn_goes_to_free_discussion_even_with_legacy_setting():
    g = lobby(7)
    g.settings["narrator"] = 1   # 旧存档/旧测试可能仍带这个键
    g.start()
    while g.phase not in ("day", "nominations"):
        g.advance()
    assert g.phase == "day"
    assert "narration" not in g.estate
    assert "narration" not in g.view_for(g.host.id)


def test_morning_narrator_setting_is_gone():
    assert "narrator" not in DEFAULT_SETTINGS
    assert "narrator" not in TOGGLES
    g = lobby(7)
    with pytest.raises(GameError):
        g.set_setting("narrator", 1)


def test_legacy_narration_state_migrates_to_free_discussion():
    g = lobby(7)
    g.start()
    g.phase = "day"
    g.stage = "narration"
    g.settings["narrator"] = 1
    g.estate["narration"] = {"pid": g.host.id, "deaths": [], "facts": [], "story": ["旧故事"]}

    assert g.migrate_legacy_settings()
    assert g.phase == "day"
    assert "narration" not in g.estate
    assert "narrator" not in g.settings


def test_story_theme_option_and_view_are_gone():
    g = lobby(7)
    assert not hasattr(g, "set_theme")
    assert "theme" not in g.view_for(g.host.id)["game"]
