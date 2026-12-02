"""Every piece of night info in simulated automod games is accurate, complete and delivered."""

import random

import pytest

from botc_automod.audit import check_game, check_record
from botc_automod.editions import EDITIONS
from test_editions import lobby, play, rigged


@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
def test_info_audit(edition):
    problems = []
    for seed in range(60):
        rng = random.Random(1000 + seed)
        g = lobby(rng.randint(5, 15), edition, 1000 + seed, "auto")
        g.settings["misregister"] = 0.5
        g.estate["audit"] = []
        g.start()
        play(g, rng)
        problems += [f"seed {1000 + seed}: {b}" for b in check_game(g)]
    assert not problems, "\n".join(problems[:20])


def test_small_game_demon_gets_bluffs():
    g = lobby(5, "tb", 3)
    g.start()
    demon = next(p for p in g.seated() if g.edition.type_of(p.role) == "demon")
    assert any(t["key"] == "demon_info" for t in demon.tasks)
    assert len(g.view_for(demon.id)["me"]["bluffs"]) == 3


def test_small_game_bluffs_can_be_turned_off():
    """demon_bluffs 只关伪装，不关邪恶团队互相认人。"""
    g = lobby(5, "tb", 3)
    g.set_setting("demon_bluffs", 0)
    g.start()
    demon = next(p for p in g.seated() if g.edition.type_of(p.role) == "demon")
    info = next(t for t in demon.tasks if t["key"] == "demon_info")
    assert any("你的爪牙" in line for line in info["lines"])
    assert not any("可安全伪装" in line for line in info["lines"])
    assert g.view_for(demon.id)["me"]["bluffs"] == []


def test_small_game_lunatic_info_matches_hidden_bluffs():
    """关闭小局伪装时，疯子不得收到文本伪装，但假爪牙信息仍保留。"""
    g = rigged(["lunatic", "zombuul", "assassin", "chambermaid", "exorcist"], "bmr",
               settings={"demon_bluffs": 0})
    lun = next(p for p in g.seated() if p.role == "lunatic")
    infos = [t for t in lun.tasks if t["key"] == "demon_info"]
    assert len(infos) == 1
    assert any("你的爪牙" in line for line in infos[0]["lines"])
    assert not any("可安全伪装" in line for line in infos[0]["lines"])
    assert g.view_for(lun.id)["me"]["bluffs"] == []


@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
@pytest.mark.parametrize("n", [5, 6, 7])
def test_first_night_evil_team_always_recognises_each_other(edition, n):
    """首夜邪恶互认不再受 7 人门槛限制。"""
    g = lobby(n, edition, 3)
    g.start()
    R = g.edition
    demons = [p for p in g.seated() if R.type_of(p.role) == "demon"]
    minions = [p for p in g.seated() if R.type_of(p.role) == "minion"]
    assert demons and minions
    for demon in demons:
        info = next(t for t in demon.tasks if t["key"] == "demon_info")
        assert all(any(m.name in line for line in info["lines"]) for m in minions)
    for minion in minions:
        info = next(t for t in minion.tasks if t["key"] == "minion_info")
        assert all(any(d.name in line for line in info["lines"]) for d in demons)


def test_first_night_demons_recognise_other_demons():
    """多恶魔局里，每名恶魔也必须知道其他恶魔。"""
    g = rigged(["fanggu", "nodashii", "witch", "pithag", "dreamer", "oracle", "sage"], "snv")
    R = g.edition
    demons = [p for p in g.seated() if R.type_of(p.role) == "demon"]
    assert len(demons) == 2
    for demon in demons:
        info = next(t for t in demon.tasks if t["key"] == "demon_info")
        other = next(x for x in demons if x is not demon)
        assert any("你的恶魔同伴" in line and other.name in line for line in info["lines"])


def test_audit_checks_demon_peers():
    roles = EDITIONS["snv"].roles
    players = [
        {"id": "p1", "name": "Ada", "role": "fanggu", "shown": "fanggu",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p2", "name": "Basil", "role": "nodashii", "shown": "nodashii",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p3", "name": "Cat", "role": "witch", "shown": "witch",
         "align": "evil", "alive": True, "fake_dead": False},
    ]
    assert check_record(_rec("demon_info", ["你的爪牙：Cat。", "你的恶魔同伴：Basil。"],
                             players, "p1"), roles) == []
    bad = check_record(_rec("demon_info", ["你的爪牙：Cat。", "你的恶魔同伴：Cat。"],
                            players, "p1"), roles)
    assert any("wrong Demons" in b for b in bad), bad


def test_first_night_evil_info_requires_identity_lines():
    roles = EDITIONS["snv"].roles
    players = [
        {"id": "p1", "name": "Ada", "role": "fanggu", "shown": "fanggu",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p2", "name": "Basil", "role": "nodashii", "shown": "nodashii",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p3", "name": "Cat", "role": "witch", "shown": "witch",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p4", "name": "Dora", "role": "pithag", "shown": "pithag",
         "align": "evil", "alive": True, "fake_dead": False},
    ]
    rec = _rec("demon_info", ["你的爪牙：Cat、Dora。"], players, "p1")
    bad = check_record(rec, roles)
    assert any("missing 你的恶魔同伴" in b for b in bad), bad

    rec = _rec("minion_info", ["恶魔是Ada、Basil。"], players, "p3")
    bad = check_record(rec, roles)
    assert any("missing 你的爪牙同伴" in b for b in bad), bad


def test_first_night_demon_info_requires_minion_identity_line():
    roles = EDITIONS["tb"].roles
    players = [
        {"id": "p1", "name": "Ada", "role": "imp", "shown": "imp",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p2", "name": "Basil", "role": "baron", "shown": "baron",
         "align": "evil", "alive": True, "fake_dead": False},
    ]
    bad = check_record(_rec("demon_info", [], players, "p1"), roles)
    assert any("missing 你的爪牙" in b for b in bad), bad
    bad = check_record(_rec("minion_info", [], players, "p2"), roles)
    assert any("missing 恶魔是" in b for b in bad), bad


def test_first_night_demon_info_requires_safe_bluffs_when_enabled():
    g = lobby(5, "tb", 3)
    g.estate["audit"] = []
    g.start()
    rec = next(r for r in g.estate["audit"] if r["key"] == "demon_info")
    rec["lines"] = [line for line in rec["lines"] if "可安全伪装" not in line]
    assert any("missing safe bluffs" in b for b in check_game(g)), check_game(g)


def test_first_night_demon_info_does_not_require_hidden_bluffs():
    g = lobby(5, "tb", 3)
    g.estate["audit"] = []
    g.set_setting("demon_bluffs", 0)
    g.start()
    assert not any("missing safe bluffs" in b for b in check_game(g)), check_game(g)


# ---------- fresh review Minor 修复 ----------

def _rec(key, lines, players, pid, night=1):
    return {"night": night, "stage": "a", "pid": pid, "key": key, "lines": lines,
            "shown": players[0]["role"], "role": players[0]["role"], "gained": [], "sober": True,
            "players": players, "reg": {}, "red_herring": None, "grandchild": None, "twins": None,
            "executed_died": None, "nominators": [], "voters": [], "bluffs": []}


def test_unknown_player_in_info_line_is_reported_not_raised():
    """M1: 信息句提到不在场的名字时，审计要报告问题，而不是 KeyError 崩掉。"""
    roles = EDITIONS["tb"].roles
    players = [
        {"id": "p1", "name": "Ada", "role": "washerwoman", "shown": "washerwoman",
         "align": "good", "alive": True, "fake_dead": False},
        {"id": "p2", "name": "Basil", "role": "imp", "shown": "imp",
         "align": "evil", "alive": True, "fake_dead": False},
    ]
    bad = check_record(_rec("washerwoman", ["Ghost和Basil之一是镇长。"], players, "p1"), roles)
    assert any("Ghost" in b for b in bad), bad


def test_spy_audit_accepts_fullwidth_grimoire_separator():
    """M2: 魔典表头已是全角冒号，数据行若跟进，spy 审计仍须抓到错项。"""
    roles = EDITIONS["tb"].roles
    players = [
        {"id": "p1", "name": "Ada", "role": "imp", "shown": "imp",
         "align": "evil", "alive": True, "fake_dead": False},
        {"id": "p2", "name": "Basil", "role": "washerwoman", "shown": "washerwoman",
         "align": "good", "alive": True, "fake_dead": False},
    ]
    base = _rec("spy", [], players, "p2", night=2)
    # 半角（现状分隔符）：抓到错项
    assert any("wrong Grimoire" in b for b in check_record({**base, "lines": ["Ada: 洗衣妇"]}, roles))
    # 全角：也必须抓到（改前正则不匹配 → 静默跳过）
    assert any("wrong Grimoire" in b for b in check_record({**base, "lines": ["Ada：洗衣妇"]}, roles))
    # 表头本身不得误报
    assert check_record({**base, "lines": ["魔典："]}, roles) == []
