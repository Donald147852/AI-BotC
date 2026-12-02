import random
import time

import pytest

from botc_automod.assign import deal
from botc_automod.editions.trouble_brewing import DISTRIBUTION, ROLES
from botc_automod.game import Game, GameError
from botc_automod.seating import layout

NAMES = "Ann Ben Cat Dan Eve Fay Gus Hal Ivy Jon Kim Lee Max Ned Oli".split()


def lobby(n: int, seed: int = 1) -> Game:
    g = Game("TEST", seed=seed)
    g.set_room("circle", seats=max(n, 5))
    g.settings["narrator"] = 0   # tests go straight from night to day; see test_narrator.py
    for i in range(n):
        p = g.join(NAMES[i], is_host=(i == 0))
        g.claim_seat(p.id, i)
    return g


def rigged(roles: list[str], shown: dict[int, str] | None = None, seed: int = 1) -> Game:
    """A game with fixed characters, at the start of night 1."""
    g = lobby(len(roles), seed)
    for i, (p, r) in enumerate(zip(g.seated(), roles)):
        p.role = r
        p.shown = (shown or {}).get(i, r)
    good = [p for p in g.seated() if ROLES[p.role].team == "good"]
    g.estate.update({"bluffs": ["mayor", "soldier", "chef"], "red_herring": good[-1].id})
    g.settings["misregister"] = 0.0
    g.settings["mayor_bounce"] = 0.0
    g.begin_night()
    return g


def by(g: Game, role: str):
    return next(p for p in g.seated() if p.role == role)


def finish_nomination_questions(g: Game) -> None:
    """让当前被问到的玩家依次放弃，直到所有提名询问完成。"""
    while g.asked() is not None:
        g.pass_nomination(g.asked())


def nominate_and_finish_questions(g: Game, nominator, target) -> None:
    """通过公开 API 等到指定玩家被询问，再完成整轮提名。"""
    if g.phase == "day":
        g.advance()
    while g.asked() != nominator.id:
        assert g.asked() is not None, "指定玩家今天没有被询问"
        g.pass_nomination(g.asked())
    g.nominate(nominator.id, target.id)
    finish_nomination_questions(g)


def begin_vote(g: Game) -> None:
    """完成当前辩护，进入投票；最后一轮辩护后会自动开始投票。"""
    assert g.phase == "defense"
    g.advance()
    assert g.phase == "vote"


def finish_vote(g: Game, yes: bool = True) -> None:
    """让所有尚有投票机会的人投票，跳过已自动记票的提名者。"""
    for p in g.seated():
        if g.phase != "vote":
            break
        if g.can_vote(p) and p.id not in g.current_nom["votes"]:
            g.vote(p.id, yes)
    assert g.phase != "vote", "最后一名可投票玩家应自动关票"


def finish_night(g: Game, picks: dict[str, list[str]] | None = None) -> None:
    """Answer every task (picks by role id, else random) through both stages."""
    picks = picks or {}
    for _ in range(2):
        assert g.phase == "night"
        for p in g.seated():
            for t in p.tasks:
                if t["kind"] == "choose":
                    want = picks.get(p.shown if t["key"] == p.shown else t["key"])
                    resp = want if want else g.rng.sample(t["candidates"], t["pick"])
                elif t["kind"] == "decoy":
                    resp = t["options"][0]
                else:
                    resp = True
                g.submit_task(p.id, t["id"], resp)
        g.advance()


def test_distribution_table_matches_rulebook():
    for n, (t, o, m, d) in DISTRIBUTION.items():
        assert t + o + m + d == n
    assert DISTRIBUTION[7] == (5, 0, 1, 1)
    assert DISTRIBUTION[15] == (9, 2, 3, 1)


@pytest.mark.parametrize("n", range(5, 16))
def test_setup_counts_and_drunk(n):
    for seed in range(20):
        g = lobby(n, seed)
        g.start()
        roles = [p.role for p in g.seated()]
        t, o, m, _ = DISTRIBUTION[n]
        if "baron" in roles:
            t, o = t - 2, o + 2
        types = [ROLES[r].type for r in roles]
        assert types.count("townsfolk") == t
        assert types.count("outsider") == o
        assert types.count("minion") == m
        assert roles.count("imp") == 1
        assert len(set(roles)) == n
        for p in g.seated():
            if p.role == "drunk":
                assert ROLES[p.shown].type == "townsfolk"
                assert p.shown not in roles
            else:
                assert p.shown == p.role
        assert not set(g.estate["bluffs"]) & set(roles)


def test_preferences_are_mostly_honoured():
    rng = random.Random(3)
    prefs = [{"team": "evil", "style": "any"}] * 2 + [{"team": "good", "style": "think"}] * 8
    slots = [("evil", "think"), ("evil", "chill")] + [("good", "think")] * 4 + [("good", "chill")] * 4
    perm = deal(prefs, slots, rng)
    assert all(slots[perm[i]][0] == "evil" for i in range(2))
    thinkers = sum(1 for i in range(2, 10) if slots[perm[i]][1] == "think")
    assert thinkers == 4


def test_layouts():
    for shape in ("circle", "horseshoe", "square"):
        seats = layout(shape, seats=9)
        assert len(seats) == 9
        assert all(0 <= s["x"] <= 1 and 0 <= s["y"] <= 1 for s in seats)
    grid = layout("grid", rows=3, cols=4, cells=[[0, 0], [0, 3], [2, 3], [2, 0], [1, 1]])
    assert [s["index"] for s in grid] == [0, 1, 2, 3, 4]


def test_lobby_rules():
    g = lobby(5)
    with pytest.raises(GameError):
        g.join("ann")  # duplicate name, any case
    p = g.join("Zed")
    with pytest.raises(GameError):
        g.claim_seat(p.id, 0)  # taken
    with pytest.raises(GameError):
        g.start()  # Zed is not seated


@pytest.mark.parametrize("seed", range(40))
def test_random_games_always_finish(seed):
    rng = random.Random(seed)
    n = rng.randint(5, 15)
    g = lobby(n, seed)
    g.settings["misregister"] = 0.5
    g.start()
    for _ in range(200):
        if g.phase == "ended":
            break
        if g.phase == "night":
            finish_night(g)
        elif g.phase == "day":
            shooters = [p for p in g.alive() if not p.slayer_claimed]
            if shooters and rng.random() < 0.2:
                g.slayer_claim(rng.choice(shooters).id, rng.choice(g.seated()).id)
            if g.phase == "day":
                g.advance()
        elif g.phase == "nominations":
            asked = g.asked()
            alive = [p for p in g.alive() if p.id == asked and p.id not in g.nominators_today]
            free = [p for p in g.seated() if p.id not in g.nominees_today]
            if asked is not None and alive and free and rng.random() < 0.8:
                g.nominate(asked, rng.choice(free).id)
            elif asked is not None:
                g.pass_nomination(asked)
            else:
                g.advance()
        elif g.phase == "defense":
            g.advance()
        elif g.phase == "vote":
            for p in g.seated():
                if g.phase != "vote":
                    break
                if g.can_vote(p) and p.id not in g.current_nom["votes"]:
                    g.vote(p.id, rng.random() < 0.6)
            # 模拟投票计时结束；正常投完最后一人会由 vote() 自动关票。
            if g.phase == "vote":
                g.advance()
    assert g.phase == "ended", "game did not finish"
    assert g.winner in ("good", "evil")
    view = g.view_for(g.seated()[0].id)
    assert len(view["grimoire"]) == n


def test_views_hide_secrets():
    g = lobby(8)
    g.start()
    a, b = g.seated()[0], g.seated()[1]
    view = g.view_for(a.id)
    text = repr(view)
    assert "grimoire" not in view
    assert b.role not in text or ROLES[b.role].name in repr(view["me"]) or b.role == a.shown
    assert all("role" not in p for p in view["players"])


def test_imp_kills_and_monk_protects():
    g = rigged(["imp", "poisoner", "monk", "empath", "chef", "soldier", "mayor"])
    finish_night(g, {"poisoner": [by(g, "chef").id]})
    assert g.phase in ("day", "nominations") and all(p.alive for p in g.seated())
    finish_nomination_questions(g)
    assert g.phase == "night"
    finish_night(g, {"imp": [by(g, "empath").id], "monk": [by(g, "empath").id],
                     "poisoner": [by(g, "chef").id]})
    assert by(g, "empath").alive
    finish_nomination_questions(g)
    finish_night(g, {"imp": [by(g, "empath").id], "monk": [by(g, "chef").id],
                     "poisoner": [by(g, "chef").id]})
    assert not by(g, "empath").alive


def test_soldier_survives_unless_poisoned():
    g = rigged(["imp", "poisoner", "soldier", "empath", "chef", "monk", "virgin"])
    finish_night(g)
    finish_nomination_questions(g)
    finish_night(g, {"imp": [by(g, "soldier").id], "poisoner": [by(g, "chef").id]})
    assert by(g, "soldier").alive
    finish_nomination_questions(g)
    finish_night(g, {"imp": [by(g, "soldier").id], "poisoner": [by(g, "soldier").id]})
    assert not by(g, "soldier").alive


def test_starpass_to_scarlet_woman():
    g = rigged(["imp", "scarletwoman", "monk", "empath", "chef", "soldier", "virgin"])
    finish_night(g)
    finish_nomination_questions(g)
    imp, sw = by(g, "imp"), by(g, "scarletwoman")
    # 当前夜问候选不含自身；通过规则层死亡结算制造恶魔死亡，再完成夜晚。
    assert g.edition.die(g, imp, "demon")
    soldier = by(g, "soldier")
    finish_night(g, {"imp": [soldier.id], "monk": [soldier.id]})
    assert not imp.alive
    assert sw.role == "imp" and sw.shown == "imp"
    assert g.phase in ("day", "nominations")


def test_executing_imp_with_scarlet_woman_continues():
    g = rigged(["imp", "scarletwoman", "monk", "empath", "chef", "soldier", "virgin"])
    finish_night(g)
    imp, sw = by(g, "imp"), by(g, "scarletwoman")
    nominate_and_finish_questions(g, by(g, "chef"), imp)
    begin_vote(g)
    finish_vote(g)
    assert not imp.alive
    assert sw.role == "imp"
    assert g.phase == "night"


def test_executing_imp_wins_for_good():
    g = rigged(["imp", "poisoner", "monk", "empath", "chef"])
    finish_night(g)
    nominate_and_finish_questions(g, by(g, "chef"), by(g, "imp"))
    begin_vote(g)
    finish_vote(g)
    assert g.phase == "ended" and g.winner == "good"


def test_saint_execution_loses():
    g = rigged(["imp", "poisoner", "saint", "empath", "chef", "monk"])
    finish_night(g, {"poisoner": [by(g, "chef").id]})
    nominate_and_finish_questions(g, by(g, "chef"), by(g, "saint"))
    begin_vote(g)
    finish_vote(g)
    assert g.winner == "evil"


def test_virgin_executes_townsfolk_nominator():
    g = rigged(["imp", "poisoner", "virgin", "empath", "chef", "monk", "butler"])
    finish_night(g, {"poisoner": [by(g, "butler").id]})
    chef = by(g, "chef")
    nominate_and_finish_questions(g, chef, by(g, "virgin"))
    assert not chef.alive
    assert g.phase == "night"
    assert g.executed_today == chef.id


def test_virgin_ignores_outsider_and_is_used_up():
    g = rigged(["imp", "poisoner", "virgin", "empath", "chef", "monk", "butler"])
    finish_night(g, {"poisoner": [by(g, "chef").id]})
    nominate_and_finish_questions(g, by(g, "butler"), by(g, "virgin"))
    assert g.phase == "defense"
    assert by(g, "butler").alive


def test_slayer_kills_demon_only_for_real_slayer():
    g = rigged(["imp", "poisoner", "slayer", "empath", "chef", "monk"])
    finish_night(g, {"poisoner": [by(g, "chef").id]})
    with pytest.raises(GameError, match="现在不能这么做"):
        g.slayer_claim(by(g, "empath").id, by(g, "imp").id)   # 非猎手不能直接射击
    assert by(g, "imp").alive
    g.slayer_claim(by(g, "slayer").id, by(g, "imp").id)
    assert g.winner == "good"


def test_mayor_win():
    g = rigged(["imp", "poisoner", "mayor", "empath", "chef"])
    finish_night(g, {"poisoner": [by(g, "chef").id]})
    nominate_and_finish_questions(g, by(g, "chef"), by(g, "empath"))
    begin_vote(g)
    finish_vote(g)
    assert g.executed_today == by(g, "empath").id
    finish_night(g, {"imp": [by(g, "chef").id], "poisoner": [by(g, "poisoner").id]})
    assert len(g.alive()) == 3
    finish_nomination_questions(g)  # 无人被提名，结束当天并检查市长胜利
    assert g.winner == "good"


def test_butler_vote_counts_even_when_master_abstains():
    """管家违规举手仍计票，避免投票结果泄露管家身份（官方运作方式）。"""
    g = rigged(["imp", "poisoner", "butler", "empath", "chef", "monk", "virgin"])
    butler, chef = by(g, "butler"), by(g, "chef")
    finish_night(g, {"butler": [chef.id], "poisoner": [by(g, "monk").id]})
    nominate_and_finish_questions(g, by(g, "empath"), by(g, "imp"))
    begin_vote(g)
    assert g.edition.count_votes(g, {butler.id: True, chef.id: False}) == 1
    assert g.edition.count_votes(g, {butler.id: True, chef.id: True}) == 2


def test_empath_and_chef_info():
    # Seats: imp, poisoner next to each other = 1 evil pair.
    g = rigged(["imp", "poisoner", "chef", "empath", "monk", "soldier", "virgin"])
    finish_night(g, {"poisoner": [by(g, "monk").id]})
    chef, empath = by(g, "chef"), by(g, "empath")
    assert any("有1对邪恶玩家" in e["text"] for e in chef.log)
    assert any("有0人是邪恶" in e["text"] for e in empath.log)


def test_drunk_sees_townsfolk_and_gets_false_chef_info():
    g = rigged(["imp", "poisoner", "drunk", "empath", "monk", "soldier", "virgin"], shown={2: "chef"})
    finish_night(g, {"poisoner": [by(g, "monk").id]})
    drunk = by(g, "drunk")
    assert drunk.shown == "chef"
    assert not any("有1对邪恶玩家" in e["text"] for e in drunk.log)
    assert any("对邪恶玩家" in e["text"] for e in drunk.log)


def test_fortune_teller_red_herring():
    g = rigged(["imp", "poisoner", "fortuneteller", "empath", "monk", "soldier", "virgin"])
    herring = g.p(g.estate["red_herring"])
    ft = by(g, "fortuneteller")
    finish_night(g, {"fortuneteller": [herring.id, ft.id], "poisoner": [by(g, "monk").id]})
    assert any("是，其中有恶魔" in e["text"] for e in ft.log)


def test_night_hides_deaths_until_dawn():
    g = rigged(["imp", "poisoner", "monk", "empath", "chef", "soldier", "virgin"])
    finish_night(g)
    finish_nomination_questions(g)
    chef = by(g, "chef")
    # 只提交阶段 A 的任务
    for p in g.seated():
        for t in p.tasks:
            resp = [chef.id] if t["key"] == "imp" else (
                t["candidates"][:t["pick"]] if t["kind"] == "choose" else (
                    t["options"][0] if t["kind"] == "decoy" else True))
            if t["key"] == "monk":
                resp = [by(g, "soldier").id]
            if t["key"] == "poisoner":
                resp = [by(g, "virgin").id]
            g.submit_task(p.id, t["id"], resp)
    g.advance()
    assert g.stage == "B" and not chef.alive
    other = by(g, "virgin")
    seen = {p["id"]: p["alive"] for p in g.view_for(other.id)["players"]}
    assert seen[chef.id] is True


# Human storyteller mode -------------------------------------------------------

def human_lobby(n: int, seed: int = 1) -> tuple[Game, str]:
    g = Game("TEST", seed=seed)
    g.set_room("circle", seats=max(n, 5))
    g.settings["narrator"] = 0   # tests go straight from night to day; see test_narrator.py
    st = g.join("Storyteller", is_host=True)
    g.set_mode("human")
    for i in range(n):
        p = g.join(NAMES[i])
        g.claim_seat(p.id, i)
    return g, st.id


def test_human_mode_setup_and_review():
    g, st = human_lobby(7)
    with pytest.raises(GameError):
        g.claim_seat(st, 6)
    g.start()
    assert g.phase == "setup"
    assert g.p(st).role is None and len(g.seated()) == 7
    a = g.seated()[0]
    assert g.view_for(a.id)["me"]["role"] is None       # hidden until the storyteller begins
    assert "st" in g.view_for(st) and "st" not in g.view_for(a.id)
    g.set_character(a.id, "drunk", "chef")
    g.set_character(g.seated()[1].id, "chef")
    assert a.role == "drunk" and a.shown == "chef"
    g.st_set("bluffs", ["mayor", "soldier", "monk"])
    g.begin_game()
    assert g.phase == "night" and g.view_for(a.id)["me"]["role"]["id"] == "chef"
    for p in g.seated():
        for t in p.tasks:
            resp = (t["candidates"][:t["pick"]] if t["kind"] == "choose"
                    else t["options"][0] if t["kind"] == "decoy" else True)
            g.submit_task(p.id, t["id"], resp)
    g.advance()
    assert g.stage == "review" and g.deadline is None
    assert not g.tick(time.time() + 10_000)                # no timer while reviewing
    pend = g.view_for(st)["st"]["pending"]
    chef_msg = next(m for m in pend if m["pid"] == a.id)
    g.edit_pending(a.id, chef_msg["index"], ["There are 3 pairs of evil players."])
    g.add_pending(g.seated()[2].id, "You feel watched.")
    g.send_pending()
    assert g.stage == "B"
    assert any("3 pairs" in e["text"] for e in a.log)
    assert any("watched" in e["text"] for e in g.seated()[2].log)


def test_storyteller_powers():
    g, st = human_lobby(5)
    g.start(); g.begin_game()
    while g.phase == "night":
        for p in g.seated():
            for t in p.tasks:
                resp = (t["candidates"][:t["pick"]] if t["kind"] == "choose"
                        else t["options"][0] if t["kind"] == "decoy" else True)
                g.submit_task(p.id, t["id"], resp)
        g.advance()
    victim = next(p for p in g.seated() if g.edition.type_of(p.role) != "demon")
    g.st_kill(victim.id)
    assert not victim.alive
    g.st_revive(victim.id)
    assert victim.alive
    g.st_message(victim.id, "Hello")
    assert victim.log[-1]["text"] == "Hello"
    with pytest.raises(GameError):
        g.vote(st, True)
    g.st_win("evil", "Test")
    assert g.phase == "ended" and g.winner == "evil"


def test_storyteller_killing_the_demon_checks_win_immediately():
    """说书人手动杀死最后一名恶魔后，对局必须立即以善良获胜结束。"""
    g, st = human_lobby(5)
    g.start()
    roles = ["imp", "poisoner", "chef", "washerwoman", "monk"]
    for p, role in zip(g.seated(), roles):
        g.set_character(p.id, role)
    g.begin_game()
    imp = by(g, "imp")
    g.st_kill(imp.id)
    assert not imp.alive
    assert g.phase == "ended"
    assert g.winner == "good"


def test_auto_mode_rejects_storyteller_actions():
    g = lobby(5)
    g.start()
    with pytest.raises(GameError):
        g.st_kill(g.seated()[1].id)
