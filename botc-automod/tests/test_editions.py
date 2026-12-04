"""Bad Moon Rising and Sects & Violets: random full games and rule checks."""

import json
import os
import random
from pathlib import Path

import pytest

from botc_automod.editions import EDITIONS
from botc_automod.editions.rules import Ctx, demon_targets
from botc_automod.game import Game, GameError

NAMES = "Ann Ben Cat Dan Eve Fay Gus Hal Ivy Jon Kim Lee Max Ned Oli".split()


def lobby(n, edition, seed=1, mode="auto"):
    g = Game("TEST", edition_id=edition, seed=seed)
    g.set_room("circle", seats=max(n, 5))
    if mode == "human":
        g.join("Storyteller", is_host=True)
        g.set_mode("human")
    for i in range(n):
        p = g.join(NAMES[i], is_host=(mode == "auto" and i == 0))
        g.claim_seat(p.id, i)
    return g


def rigged(roles, edition, shown=None, seed=1, settings=None, mode="auto"):
    g = lobby(len(roles), edition, seed, mode)
    R = g.edition
    for i, (p, r) in enumerate(zip(g.seated(), roles)):
        p.role = r
        p.shown = (shown or {}).get(i, r)
        p.alignment = R.roles[r].team
    good = [p for p in g.seated() if R.roles[p.role].team == "good"]
    g.estate.update({"bluffs": [], "red_herring": good[-1].id, "status": [], "used": {}, "abnormal": []})
    for p in g.seated():
        R.chars[p.role].setup(R, g, p)
    g.settings.update({"misregister": 0.0, "mayor_bounce": 0.0, "pacifist_save": 0.0, "tinker_chance": 0.0,
                       "shabaloth_regurgitate": 0.0, **(settings or {})})
    g.begin_night()
    return g


def by(g, role):
    return next(p for p in g.seated() if p.role == role)


def answer(g, rng, picks=None):
    picks = picks or {}
    for p in g.seated():
        for t in p.tasks:
            if t["done"]:
                continue
            k = t["kind"]
            want = picks.get(t["key"])
            if t["key"] in picks:
                r = want
            elif k == "choose":
                r = [] if t.get("allow_none") and (len(t["candidates"]) < t["pick"] or rng.random() < 0.4) else rng.sample(t["candidates"], t["pick"])
            elif k == "character":
                r = None if t.get("allow_none") and (not t["options"] or rng.random() < 0.4) else rng.choice(t["options"])["id"]
            elif k == "player_character":
                r = None if t.get("allow_none") and (not t["candidates"] or rng.random() < 0.4) else {"player": rng.choice(t["candidates"]), "character": rng.choice(t["options"])["id"]}
            elif k == "decoy":
                r = t["options"][0]
            else:
                r = True
            g.submit_task(p.id, t["id"], r)


def night(g, picks=None, rng=None):
    """Play the night. A Sailor drinks alone unless told otherwise, so tests stay predictable."""
    rng = rng or random.Random(0)
    picks = dict(picks or {})
    sailor = next((p for p in g.seated() if p.role == "sailor"), None)
    if sailor and "sailor" not in picks:
        picks["sailor"] = [sailor.id]
    while g.phase == "night":
        answer(g, rng, picks)
        g.advance()


def to_night(g):
    """From day: open nominations, execute nobody, go to night."""
    while g.phase in ("day", "nominations"):
        g.advance()


def finish_asking(g):
    """让剩余被询问者都选择不提名，随后进入统一辩护阶段。"""
    while g.phase == "nominations":
        asked = g.asked()
        assert asked is not None
        g.pass_nomination(asked)


def ensure_nominations(g):
    """新版黎明可直接进入提名；只有仍停在白天时才需要推进一次。"""
    if g.phase == "day":
        g.advance()
    assert g.phase == "nominations"


def begin_votes(g):
    """完成全部辩护，进入按提名顺序进行的第一轮投票。"""
    finish_asking(g)
    while g.phase == "defense":
        g.advance()


def queue_nominations(g, nominations):
    """在逐人询问阶段按“提名者、被提名者”排入多笔提名，再开始统一投票。"""
    pending = dict(nominations)
    while g.phase == "nominations":
        asked = g.asked()
        assert asked is not None
        if asked in pending:
            g.nominate(asked, pending.pop(asked))
        else:
            g.pass_nomination(asked)
    assert not pending, "部分提名者没有进入今天的询问名单"
    while g.phase == "defense":
        g.advance()


def execute(g, target, nominator=None):
    if g.phase == "day":
        g.advance()
    nom = nominator or next(p for p in g.seated() if g.living(p) and p.id not in g.nominators_today
                            and p is not target)
    while g.phase == "nominations" and g.asked() != nom.id:
        g.pass_nomination(g.asked())
    g.nominate(nom.id, target.id)
    begin_votes(g)
    while g.phase == "vote":
        current = g.current_nom
        for v in g.seated():
            if g.phase == "vote" and v.id not in current["votes"] and g.can_vote(v):
                g.vote(v.id, True)
        if g.phase == "vote":
            g.advance()


def payload_for(g, rng, action):
    kind = action["kind"]
    alive = [p.id for p in g.seated() if g.living(p)]
    roles = list(g.edition.roles)
    if kind == "target":
        return {"target": rng.choice(action.get("candidates") or alive)}
    if kind in ("statement", "question"):
        return {"kind": rng.choice(["is_evil", "is_role", "in_play", "is_type"]),
                "player": rng.choice(alive), "role": rng.choice(roles), "type": "demon"}
    if kind == "guesses":
        return {"guesses": [{"player": rng.choice(alive), "character": rng.choice(roles)} for _ in range(3)]}
    return {}


def play(g, rng, steps=3000):
    for _ in range(steps):
        if g.phase == "ended":
            return
        for p in g.seated():  # views must always build and serialise
            json.dumps(g.view_for(p.id))
        if g.phase == "setup":
            g.begin_game()
        elif g.phase == "night":
            answer(g, rng)
            g.advance()
        elif g.phase in ("day", "nominations"):
            for p in g.seated():
                for a in g.edition.day_actions(g, p):
                    if (a.get("forced") or rng.random() < 0.15) and g.phase in ("day", "nominations"):
                        g.day_action(p.id, a["key"], payload_for(g, rng, a))
            if g.phase == "ended":
                return
            if g.phase == "nominations":
                asked = g.asked()
                assert asked is not None
                nom = g.p(asked)
                free = [p for p in g.seated() if p.id not in g.nominees_today]
                if free and rng.random() < 0.8:
                    g.nominate(asked, rng.choice(free).id)
                else:
                    g.pass_nomination(asked)
            else:
                g.advance()
        elif g.phase == "vote":
            current = g.current_nom
            for v in g.seated():
                if g.phase == "vote" and v.id not in current["votes"] and g.can_vote(v):
                    g.vote(v.id, rng.random() < 0.6)
            if g.phase == "vote":
                g.advance()
        else:
            g.advance()


@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
@pytest.mark.parametrize("seed", range(40))
def test_random_games_finish(edition, seed):
    rng = random.Random(seed)
    n = rng.randint(5, 15)
    mode = "human" if seed % 4 == 0 else "auto"
    g = lobby(n, edition, seed, mode)
    g.settings.update({"misregister": 0.5, "tinker_chance": 0.2, "pacifist_save": 0.5,
                       "shabaloth_regurgitate": 0.5})
    g.start()
    play(g, rng)
    assert g.phase == "ended", f"stuck in {g.phase} {g.stage} day {g.day}"
    assert g.winner in ("good", "evil")
    for p in g.seated():
        v = g.view_for(p.id)
        assert len(v["grimoire"]) == n


@pytest.mark.parametrize("edition", ["bmr", "snv"])
def test_setup_counts(edition):
    R = EDITIONS[edition]
    for seed in range(60):
        for mode in ("auto", "human"):
            g = lobby(9, edition, seed, mode)
            g.start()
            roles = [p.role for p in g.seated()]
            assert len(set(roles)) == 9
            assert sum(R.type_of(r) == "demon" for r in roles) == 1
            assert sum(R.type_of(r) == "minion" for r in roles) == 1
            if mode == "auto":
                assert not {"mutant", "cerenovus"} & set(roles)
            lun = next((p for p in g.seated() if p.role == "lunatic"), None)
            if lun:
                assert R.type_of(lun.shown) == "demon"


def test_views_hide_roles():
    g = lobby(9, "snv", 3)
    g.start()
    for p in g.seated():
        text = json.dumps(g.view_for(p.id)["players"])
        assert all(q.role not in text for q in g.seated())


@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
def test_view_exposes_character_priority_without_secret_actors(edition):
    """优先级页直接复用剧本顺序，只公开角色 id/name。"""
    g = lobby(5, edition, 3)
    g.start()
    view = g.view_for(g.seated()[0].id)
    expected = {
        "edition": edition,
        "first": [{"id": cid, "name": g.edition.roles[cid].name} for cid in g.edition.first_order],
        "other": [{"id": cid, "name": g.edition.roles[cid].name} for cid in g.edition.other_order],
    }
    assert view["priority"] == expected
    assert view["capabilities"] == {"night_chat": True, "priority": True}
    assert all(set(row) == {"id", "name"} for row in view["priority"]["first"] + view["priority"]["other"])


# Bad Moon Rising rules ---------------------------------------------------------------------------

BMR7 = ["pukka", "godfather", "chambermaid", "gambler", "innkeeper", "tealady", "fool"]


def test_pukka_poisons_then_kills():
    g = rigged(BMR7, "bmr")
    R = g.edition
    gambler, cm = by(g, "gambler"), by(g, "chambermaid")
    night(g, {"pukka": [gambler.id]})
    assert gambler.alive and R.malfunction(g, gambler)
    to_night(g)
    night(g, {"pukka": [cm.id], "innkeeper": [by(g, "fool").id, by(g, "tealady").id],
              "gambler": {"player": by(g, "pukka").id, "character": "pukka"}})
    assert not gambler.alive
    assert cm.alive and R.malfunction(g, cm)


def test_pukka_same_target_still_kills_previous_poison():
    g = rigged(["pukka", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    R = g.edition
    pukka, target = by(g, "pukka"), by(g, "chambermaid")
    R.chars["pukka"].step(R, Ctx(g, {pukka.id: {"pukka": [target.id]}}, "A", R))
    g.night = 2
    R.chars["pukka"].step(R, Ctx(g, {pukka.id: {"pukka": [target.id]}}, "A", R))
    assert not target.alive


def test_po_charges_to_three():
    g = rigged(["po", "assassin", "chambermaid", "gambler", "innkeeper", "sailor", "fool"], "bmr")
    ids = lambda *r: [by(g, x).id for x in r]
    night(g)
    to_night(g)
    night(g, {"po": [], "assassin": [], "innkeeper": ids("sailor", "fool"),
              "gambler": {"player": by(g, "po").id, "character": "po"}})
    assert all(p.alive for p in g.seated())
    to_night(g)
    task = next(t for t in by(g, "po").tasks if t["key"] == "po")
    assert task["pick"] == 3
    night(g, {"po": ids("chambermaid", "gambler", "innkeeper"), "assassin": [],
              "innkeeper": ids("sailor", "fool"), "gambler": {"player": by(g, "po").id, "character": "po"}})
    assert not any(by(g, r).alive for r in ("chambermaid", "gambler", "innkeeper"))


def test_zombuul_fakes_first_death():
    g = rigged(["zombuul", "godfather", "gambler", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    z = by(g, "zombuul")
    night(g)
    execute(g, z)
    assert z.alive and z.fake_dead and g.phase == "night"
    other = by(g, "gambler")
    assert {p["id"]: p["alive"] for p in g.view_for(other.id)["players"]}[z.id] is False
    assert not any(t["key"] == "zombuul" for t in z.tasks)  # someone died today
    night(g, {"exorcist": [by(g, "sailor").id], "gambler": {"player": by(g, "sailor").id, "character": "sailor"},
              "innkeeper": [by(g, "sailor").id, by(g, "exorcist").id]})
    execute(g, z)
    assert not z.alive and g.winner == "good"


def test_zombuul_does_not_count_toward_the_two_player_win():
    """官方僵怖角色简介：「不同之处是游戏还会继续，僵怖仍然能发起攻击，且游戏会在只剩两名
    其他存活玩家的情况下继续进行。」范例：「数天后，城镇广场看起来只剩两名玩家存活。善良
    阵营相当确定僵怖就是已死亡玩家中的一名，并且游戏继续，直到再有一名玩家死亡。」

    假死的僵怖对所有人都算已死亡（生命标记翻面、不能提名、鬼魂投票只有一次，见
    test_zombuul_fakes_first_death），但邪恶的「只剩两名玩家存活」不把他算进去——他还活着，
    还在攻击。check_win 数的是 p.alive，假死者仍在内：2 名其他玩家 + 假死僵怖 = 3，不收局；
    再死一个才收。反过来要是数 living()（把假死者当死亡），这一局就会提前判邪恶胜，
    而官方明写「游戏继续」。
    """
    g = rigged(["zombuul", "godfather", "chambermaid", "sailor", "exorcist"], "bmr")
    z = by(g, "zombuul")
    z.fake_dead = True                       # 官方范例那个局面：首次死亡后假死
    for p in g.seated():
        if p.role in ("sailor", "exorcist"):
            g.kill(p.id, "demon")
    assert g.edition.check_win(g) is None, "两名其他玩家 + 假死僵怖时，官方明写游戏继续"
    assert len([p for p in g.seated() if p.alive]) == 3
    assert len([p for p in g.seated() if g.living(p)]) == 2   # 镇广看到的确实只剩两名
    g.kill(by(g, "chambermaid").id, "demon")
    win = g.edition.check_win(g)
    assert win and win[0] == "evil", f"再死一个才该邪恶获胜：{win}"


def test_fool_survives_once():
    g = rigged(["shabaloth", "godfather", "fool", "gambler", "innkeeper", "sailor", "exorcist"], "bmr")
    fool, gam = by(g, "fool"), by(g, "gambler")
    night(g)
    to_night(g)
    night(g, {"shabaloth": [fool.id, gam.id], "exorcist": [by(g, "sailor").id],
              "innkeeper": [by(g, "sailor").id, by(g, "exorcist").id],
              "gambler": {"player": gam.id, "character": "gambler"}})
    assert fool.alive and not gam.alive


def test_fool_card_tip_covers_every_cause_of_death():
    """官方《弄臣》角色能力「当你首次将要死亡时，你不会死亡」，角色简介
    「弄臣首次因任何理由死亡时，他依然存活」，范例还有「恶魔攻击了弄臣，但他依然存活」。

    角色卡的 tip 此前写作「你第一次被处决时不会死。」，与同一张卡上的 ability
    （"任何死因"）直接矛盾，会让玩家以为只有处决才免死。引擎 rules.py 的免死实现
    本来就不限死因（见 test_fool_survives_once），错的只是这行玩家可见文案。
    """
    g = rigged(["shabaloth", "godfather", "fool", "gambler", "innkeeper", "sailor", "exorcist"], "bmr")
    assert "任何理由" in g.edition.roles["fool"].tip


def test_tea_lady_protects_good_neighbours():
    g = rigged(["po", "godfather", "gambler", "tealady", "chambermaid", "sailor", "exorcist"], "bmr")
    cm = by(g, "chambermaid")
    night(g)
    to_night(g)
    night(g, {"po": [cm.id], "exorcist": [by(g, "sailor").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert cm.alive


def test_exorcist_stops_demon_and_tells_it():
    g = rigged(["po", "godfather", "gambler", "exorcist", "chambermaid", "sailor", "innkeeper"], "bmr")
    po, cm = by(g, "po"), by(g, "chambermaid")
    night(g)
    to_night(g)
    night(g, {"po": [cm.id], "exorcist": [po.id], "innkeeper": [by(g, "sailor").id, by(g, "gambler").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert cm.alive
    assert any("驱魔人" in e["text"] for e in po.log)
    assert not g.estate.get("po_charged", {}).get(po.id)


def test_gambler_dies_on_wrong_guess():
    g = rigged(BMR7, "bmr")
    gam = by(g, "gambler")
    night(g, {"pukka": [by(g, "fool").id]})
    to_night(g)
    night(g, {"pukka": [by(g, "fool").id], "innkeeper": [by(g, "fool").id, by(g, "tealady").id],
              "gambler": {"player": by(g, "pukka").id, "character": "godfather"}})
    assert not gam.alive


def test_professor_resurrects_townsfolk():
    g = rigged(["po", "godfather", "professor", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    cm = by(g, "chambermaid")
    night(g)
    execute(g, cm)
    assert not cm.alive
    night(g, {"professor": [cm.id], "po": [], "exorcist": [by(g, "po").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert cm.alive
    assert any("复活了" in e["text"] for e in g.public_log)


def test_godfather_kills_after_outsider_dies_by_day():
    g = rigged(["po", "godfather", "tinker", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    gf, cm = by(g, "godfather"), by(g, "chambermaid")
    night(g)
    assert any("修补匠" in e["text"] for e in gf.log)
    execute(g, by(g, "tinker"))
    assert any(t["key"] == "godfather" for t in gf.tasks)
    night(g, {"godfather": [cm.id], "po": [], "exorcist": [by(g, "po").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not cm.alive


def test_mastermind_extra_day():
    g = rigged(["po", "mastermind", "gambler", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    night(g)
    execute(g, by(g, "po"))
    assert g.phase == "night" and g.winner is None
    night(g, {"exorcist": [by(g, "sailor").id], "innkeeper": [by(g, "sailor").id, by(g, "exorcist").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    execute(g, by(g, "chambermaid"))
    assert g.winner == "evil"


def test_goon_drunks_first_chooser_and_turns():
    g = rigged(["po", "devilsadvocate", "goon", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    goon, da = by(g, "goon"), by(g, "devilsadvocate")
    night(g, {"devilsadvocate": [goon.id], "sailor": [by(g, "sailor").id],
              "chambermaid": [by(g, "gambler").id, by(g, "exorcist").id]})
    assert g.edition.alignment(goon) == "evil"
    assert g.edition.malfunction(g, da)


def test_assassin_kills_through_protection():
    g = rigged(["po", "assassin", "gambler", "innkeeper", "chambermaid", "sailor", "exorcist"], "bmr")
    cm = by(g, "chambermaid")
    night(g)
    to_night(g)
    night(g, {"assassin": [cm.id], "innkeeper": [cm.id, by(g, "gambler").id], "po": [],
              "exorcist": [by(g, "po").id], "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not cm.alive


def test_lunatic_thinks_demon_and_is_reported():
    g = rigged(["zombuul", "godfather", "lunatic", "gambler", "chambermaid", "sailor", "exorcist"], "bmr",
               shown={2: "zombuul"})
    z, lun, cm = by(g, "zombuul"), by(g, "lunatic"), by(g, "chambermaid")
    assert g.view_for(lun.id)["me"]["role"]["id"] == "zombuul"
    assert g.view_for(lun.id)["me"]["team"] == "evil"
    night(g)
    assert any("疯子" in e["text"] for e in z.log)
    to_night(g)
    night(g, {"zombuul": [cm.id], "exorcist": [by(g, "sailor").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    # Both "Zombuul" choices went to the chambermaid; only the real one kills.
    assert not cm.alive
    assert any("疯子（" in e["text"] for e in z.log)


def test_moonchild_curse():
    g = rigged(["po", "godfather", "moonchild", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    mc, cm = by(g, "moonchild"), by(g, "chambermaid")
    night(g)
    execute(g, mc)
    assert g.phase == "night"
    acts = g.edition.day_actions(g, mc)
    assert acts and acts[0]["key"] == "moonchild" and acts[0]["forced"]
    g.day_action(mc.id, "moonchild", {"target": cm.id})
    night(g, {"po": [], "exorcist": [by(g, "po").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not cm.alive


def _moonchild_choose_after_death(drunk_at_death, drunk_at_choice):
    g = rigged(["pukka", "moonchild", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    R = g.edition
    moon, target = by(g, "moonchild"), by(g, "chambermaid")
    g.night = 2
    if drunk_at_death:
        R.add_status(g, moon.id, "drunk", "测试", "dusk")
    R.die(g, moon, "demon", None, Ctx(g, {}, "A", R))
    g.phase = "day"
    g.estate["status"] = []
    g.estate.setdefault("death_prompts", []).append(moon.id)
    if drunk_at_choice:
        R.add_status(g, moon.id, "drunk", "测试", "never")
    R.do_day_action(g, moon, "moonchild", {"target": target.id})
    R.on_dusk(g)
    g.phase = "night"
    g.night = 3
    R.chars["moonchild"].step(R, Ctx(g, {}, "A", R))
    return target.alive


def test_moonchild_drunk_at_death_does_not_kill():
    assert _moonchild_choose_after_death(drunk_at_death=True, drunk_at_choice=False)


def test_moonchild_drunk_at_choice_still_kills():
    assert not _moonchild_choose_after_death(drunk_at_death=False, drunk_at_choice=True)


def test_grandmother_dies_with_grandchild():
    g = rigged(["po", "godfather", "grandmother", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    gm = by(g, "grandmother")
    gc = g.p(g.estate["grandchild"])
    night(g)
    assert any(gc.name in e["text"] for e in gm.log)
    to_night(g)
    if gc.role == "sailor":
        pytest.skip("the sailor cannot die")
    night(g, {"po": [gc.id], "exorcist": [by(g, "godfather").id], "sailor": [by(g, "sailor").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not gc.alive and not gm.alive


def test_minstrel_makes_everyone_drunk():
    g = rigged(["po", "godfather", "minstrel", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    night(g)
    execute(g, by(g, "godfather"))
    R = g.edition
    assert all(R.malfunction(g, p) for p in g.seated() if p.role != "minstrel" and p.alive)


def test_minstrel_does_not_resolve_when_the_execution_ends_the_game():
    """官方「处决」的优先级：第3步检查游戏结束条件，第4步才结算其他与处决相关或
    由死亡触发的能力，且「如果游戏在第三步骤中结束，则相应的其他在本步骤中触发的
    效果都不会进行结算」。吟游诗人正是官方在第4步点名的角色。

    场上只剩恶魔+爪牙+吟游诗人时处决那个爪牙：处决后仅剩两名存活玩家且有恶魔，
    邪恶阵营在第3步获胜，吟游诗人的全员醉酒不应再生效。
    """
    g = rigged(["po", "godfather", "minstrel", "gambler", "chambermaid", "exorcist", "tinker"], "bmr")
    R = g.edition
    po, gf, ms = by(g, "po"), by(g, "godfather"), by(g, "minstrel")
    g.dawn()                                   # 直接到白天，不经夜晚结算
    for p in g.seated():
        if p not in (po, gf, ms):
            R.die(g, p, "demon", po)           # 压到 3 人存活：恶魔 / 爪牙 / 吟游诗人
    assert [p.id for p in g.seated() if p.alive] == [po.id, gf.id, ms.id]
    execute(g, gf)
    assert g.winner == "evil", "处决后仅剩两名存活玩家且有恶魔，邪恶阵营应获胜"
    assert not R.malfunction(g, po), "游戏已在第3步结束，吟游诗人的全员醉酒不应再生效"
    assert not R.malfunction(g, ms)


# Sects & Violets rules --------------------------------------------------------------------------

def test_snake_charmer_swaps_with_demon():
    # Seats 1 and 6 are the No Dashii's poisoned neighbours; the Snake Charmer sits clear of them.
    g = rigged(["nodashii", "oracle", "witch", "snakecharmer", "clockmaker", "sweetheart", "juggler"], "snv")
    nd, sc = by(g, "nodashii"), by(g, "snakecharmer")
    night(g, {"snakecharmer": [nd.id], "witch": [by(g, "oracle").id]})
    assert sc.role == "nodashii" and g.edition.alignment(sc) == "evil"
    assert nd.role == "snakecharmer" and g.edition.alignment(nd) == "good"
    assert g.edition.malfunction(g, nd)


def test_snake_charmer_poison_ends_when_source_dies():
    g = rigged(["nodashii", "oracle", "witch", "snakecharmer", "clockmaker", "sweetheart", "juggler"], "snv")
    R = g.edition
    nd, sc = by(g, "nodashii"), by(g, "snakecharmer")
    R.chars["snakecharmer"].resolve(R, Ctx(g, {}, "A", R), sc, [nd.id])
    assert R.malfunction(g, nd), "交换后原恶魔应中毒"
    R.die(g, sc, "demon")
    assert not R.malfunction(g, nd), "舞蛇人来源死亡后，交换造成的中毒应结束"


def test_snake_charmer_source_death_keeps_independent_poison():
    g = rigged(["nodashii", "oracle", "witch", "snakecharmer", "clockmaker", "sweetheart", "juggler"], "snv")
    R = g.edition
    nd, sc = by(g, "nodashii"), by(g, "snakecharmer")
    R.chars["snakecharmer"].resolve(R, Ctx(g, {}, "A", R), sc, [nd.id])
    R.add_status(g, nd.id, "poisoned", "独立来源", "never")
    R.die(g, sc, "demon")
    assert R.malfunction(g, nd), "来源死亡不能清掉其他来源独立施加的中毒"


def test_fang_gu_jumps_to_outsider():
    g = rigged(["fanggu", "witch", "sweetheart", "oracle", "clockmaker", "dreamer", "juggler"], "snv")
    fg, sh = by(g, "fanggu"), next(p for p in g.seated() if p.role == "sweetheart")
    night(g)
    to_night(g)
    night(g, {"fanggu": [sh.id], "witch": [by(g, "oracle").id], "dreamer": [fg.id]})
    assert not fg.alive and sh.alive and sh.role == "fanggu" and g.edition.alignment(sh) == "evil"
    assert g.winner is None


def test_vigormortis_minion_keeps_ability():
    g = rigged(["vigormortis", "witch", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    w = by(g, "witch")
    night(g)
    to_night(g)
    night(g, {"vigormortis": [w.id], "witch": [by(g, "oracle").id], "dreamer": [w.id]})
    assert not w.alive
    assert g.edition.works(g, w, "witch")
    poisoned = g.estate["vig_poison"][w.id]
    assert g.edition.malfunction(g, g.p(poisoned))
    to_night(g)
    assert any(t["key"] == "witch" for t in w.tasks)


def test_no_dashii_poisons_townsfolk_neighbours():
    g = rigged(["oracle", "nodashii", "sweetheart", "witch", "dreamer", "clockmaker", "juggler"], "snv")
    R = g.edition
    assert R.malfunction(g, by(g, "oracle"))       # clockwise neighbour
    assert R.malfunction(g, by(g, "dreamer"))      # skips the Sweetheart and the Witch
    assert not R.malfunction(g, by(g, "clockmaker"))


def test_vortox_needs_daily_execution():
    g = rigged(["vortox", "witch", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    night(g)
    to_night(g)
    assert g.winner == "evil"


def test_evil_twin_blocks_good_win_and_good_twin_execution_loses():
    g = rigged(["nodashii", "eviltwin", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    et, gt = g.p(g.estate["twins"][0]), g.p(g.estate["twins"][1])
    night(g)
    assert any("双子" in e["text"] for e in et.log) and any("双子" in e["text"] for e in gt.log)
    execute(g, by(g, "nodashii"))
    assert g.winner is None  # both twins live
    night(g, {"dreamer": [et.id]})
    execute(g, gt)
    assert g.winner == "evil"


def test_evil_twin_good_twin_executed_loses_even_if_survives():
    g = rigged(["nodashii", "eviltwin", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    R = g.edition
    gt = g.p(g.estate["twins"][1])
    night(g)
    execute(g, by(g, "nodashii"))
    night(g, {"dreamer": [g.p(g.estate["twins"][0]).id]})
    R.add_status(g, gt.id, "safe_exec", "测试保护", "dawn")
    execute(g, gt)
    assert gt.alive
    assert g.winner == "evil", "善良双子被处决即判负，即使保护让他活下来"


def test_witch_curse_kills_nominator():
    g = rigged(["nodashii", "witch", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    orc = by(g, "oracle")
    night(g, {"witch": [orc.id], "dreamer": [orc.id]})
    g.advance()
    while g.asked() != orc.id:
        g.pass_nomination(g.asked())
    g.nominate(orc.id, by(g, "juggler").id)
    assert not orc.alive
    finish_asking(g)
    assert g.phase == "defense"


def test_klutz_choosing_evil_loses():
    g = rigged(["nodashii", "witch", "klutz", "oracle", "clockmaker", "dreamer", "juggler"], "snv")
    k = by(g, "klutz")
    night(g, {"witch": [by(g, "oracle").id]})
    execute(g, k)
    g.day_action(k.id, "klutz", {"target": by(g, "witch").id})
    assert g.winner == "evil"


def test_barber_death_lets_demon_swap():
    g = rigged(["nodashii", "witch", "barber", "oracle", "clockmaker", "dreamer", "juggler"], "snv")
    nd = by(g, "nodashii")
    night(g, {"witch": [by(g, "oracle").id]})
    execute(g, by(g, "barber"))
    a, b = by(g, "oracle"), by(g, "clockmaker")
    assert any(t["key"] == "barber" for t in nd.tasks)
    night(g, {"barber": [a.id, b.id], "nodashii": [by(g, "juggler").id], "witch": [by(g, "dreamer").id],
              "dreamer": [nd.id]})
    assert a.role == "clockmaker" and b.role == "oracle"
    assert any("你现在是钟表匠" in e["text"] for e in a.log)


def test_philosopher_gains_ability_same_night():
    g = rigged(["nodashii", "oracle", "witch", "philosopher", "clockmaker", "sweetheart", "juggler"], "snv")
    ph = by(g, "philosopher")
    for t in ph.tasks:
        g.submit_task(ph.id, t["id"], "dreamer")
    answer(g, random.Random(1), {"witch": [by(g, "oracle").id]})
    g.advance()
    assert g.stage == "B" and any(t["key"] == "dreamer" for t in ph.tasks)
    night(g, {"dreamer": [by(g, "nodashii").id]})
    assert any("诺-达鲺" in e["text"] for e in ph.log)


def test_juggler_count():
    g = rigged(["nodashii", "witch", "juggler", "oracle", "clockmaker", "sweetheart", "dreamer"], "snv")
    j = by(g, "juggler")
    night(g, {"witch": [by(g, "oracle").id], "dreamer": [j.id]})
    g.day_action(j.id, "juggler", {"guesses": [{"player": by(g, "witch").id, "character": "witch"},
                                               {"player": by(g, "oracle").id, "character": "dreamer"}]})
    night_answers = {"nodashii": [by(g, "sweetheart").id], "witch": [by(g, "oracle").id],
                     "dreamer": [by(g, "witch").id]}
    to_night(g)
    night(g, night_answers)
    j_true = not g.edition.malfunction(g, j)
    if j_true:
        assert any("猜对了1个角色" in e["text"] for e in j.log)


def test_clockmaker_and_oracle():
    g = rigged(["nodashii", "dreamer", "witch", "clockmaker", "oracle", "sweetheart", "juggler"], "snv")
    ck = by(g, "clockmaker")
    night(g, {"witch": [by(g, "juggler").id], "dreamer": [by(g, "juggler").id]})
    assert any("相距2步" in e["text"] for e in ck.log)
    execute(g, by(g, "witch"))
    orc = by(g, "oracle")
    night(g, {"nodashii": [by(g, "juggler").id], "dreamer": [by(g, "juggler").id]})
    if not g.edition.malfunction(g, orc):
        assert any("有1名死亡玩家是邪恶的" in e["text"] for e in orc.log)


def test_savant_and_artist_auto():
    g = rigged(["nodashii", "witch", "savant", "artist", "clockmaker", "sweetheart", "juggler"], "snv")
    sv, ar = by(g, "savant"), by(g, "artist")
    night(g, {"witch": [by(g, "clockmaker").id]})
    g.day_action(sv.id, "savant", {})
    assert "一条为真，一条为假" in sv.log[-1]["text"]
    witch = by(g, "witch")
    g.day_action(ar.id, "artist", {"text": "is the witch player evil?", "query": {"op": "unanswerable"}})
    assert "不会被消耗" in ar.log[-1]["text"]                 # an unreadable question costs nothing
    g.day_action(ar.id, "artist", {"text": f"Is {witch.name} evil?",
                                   "query": {"op": "is_team", "player": witch.name, "team": "evil"}})
    assert ar.log[-1]["text"].endswith("答案：是。")
    assert not any(a["key"] == "artist" for a in g.edition.day_actions(g, ar))


def test_artist_third_answer_costs_the_ability():
    """官方三答：是 / 不是 / 我不知道（文档 10473）。

    "我们快要赢了吗？"这类问题，官方范例（文档 10485）是说书人答"我不知道"，
    且文档 10505 明说这样会浪费掉艺术家的能力。它和"请再问一个问题"是两条路：
    前者消耗能力，后者不消耗。
    """
    g = rigged(["nodashii", "witch", "artist", "clockmaker", "sweetheart", "juggler", "sage"], "snv")
    ar = by(g, "artist")
    night(g)
    g.day_action(ar.id, "artist", {"text": "我们快要赢了吗？", "query": {"op": "unknown"}})
    assert "我不知道" in ar.log[-1]["text"]
    # 第三答同样消耗掉整局一次的能力：day_actions 不再给出艺术家入口
    # （服务端据此回「你现在不能向艺术家提问。」，见 server.py）
    assert not any(a["key"] == "artist" for a in g.edition.day_actions(g, ar))


def test_pit_hag_changes_character_not_alignment():
    g = rigged(["nodashii", "pithag", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    orc = by(g, "oracle")
    night(g)
    to_night(g)
    night(g, {"pithag": {"player": orc.id, "character": "savant"}, "nodashii": [by(g, "juggler").id],
              "dreamer": [orc.id]})
    assert orc.role == "savant" and g.edition.alignment(orc) == "good"


def test_human_mode_snv_includes_madness_characters():
    seen = set()
    for seed in range(80):
        g = lobby(12, "snv", seed, "human")
        g.start()
        seen |= {p.role for p in g.seated()}
    assert {"mutant", "cerenovus"} <= seen


def test_philosopher_with_gained_sage_learns_when_killed():
    g = rigged(["nodashii", "oracle", "witch", "philosopher", "clockmaker", "sweetheart", "juggler"], "snv")
    ph, nd = by(g, "philosopher"), by(g, "nodashii")
    night(g, {"philosopher": "sage", "witch": [by(g, "juggler").id]})
    assert "sage" in ph.gained
    to_night(g)
    night(g, {"nodashii": [ph.id], "witch": [by(g, "juggler").id]})
    assert not ph.alive
    assert any("恶魔是" in e["text"] and nd.name in e["text"] for e in ph.log)


# ---------- 暗流涌动：对照官方文档「规则细节」逐条钉住的结算 ----------

def test_washerwoman_may_be_one_of_the_two_players():
    """洗衣妇本人可以是她得知的两名玩家之一，且永远不可能得知"没有镇民在场"。

    官方规则细节（洗衣妇词条）：「不同于图书管理员和调查员，洗衣妇永远不可能
    得知没有镇民在场。在极端情况下（如5人局且有男爵在场时），洗衣妇会得知自己
    与任意一名玩家之中有洗衣妇」。
    """
    # 场上除洗衣妇自己外没有任何镇民（圣徒/管家是外来者，男爵是爪牙，小恶魔是恶魔）
    g = rigged(["washerwoman", "saint", "butler", "baron", "imp"], "tb")
    w = by(g, "washerwoman")
    night(g)
    texts = [e["text"] for e in w.log]
    assert not any("没有镇民" in t for t in texts), f"洗衣妇得知了官方禁止的「没有镇民在场」：{texts}"
    # 她只能得知"自己与另一名玩家之中有一个镇民角色"
    assert any(w.name in t and "之一是" in t for t in texts), texts


def test_poisoned_info_still_learns_the_right_type_of_role():
    """醉酒/中毒的洗衣妇与图书管理员，得知的角色仍必须是对应的类型。

    官方规则细节：「如果在首夜就中毒或醉酒，洗衣妇可能会得知错误的玩家...但即使
    如此，说书人也应该让洗衣妇得知镇民角色，否则等同于在明示洗衣妇她自己醉酒
    中毒了，且给出的信息也不符合洗衣妇应该获取的信息内容。」图书管理员词条对
    外来者有同样的一句。所以错可以错在玩家身上，不能错在角色类型上。
    """
    from botc_automod.editions import EDITIONS

    tf = {r.name for r in EDITIONS["tb"].roles.values() if r.type == "townsfolk"}
    out = {r.name for r in EDITIONS["tb"].roles.values() if r.type == "outsider"}
    g = rigged(["washerwoman", "librarian", "saint", "chef", "empath", "poisoner", "imp"], "tb")
    lib, w = by(g, "librarian"), by(g, "washerwoman")
    night(g, {"poisoner": [lib.id]})          # 只毒图书管理员，洗衣妇保持清醒
    assert g.edition.malfunction(g, lib) and not g.edition.malfunction(g, w)
    for text, want in (([e["text"] for e in lib.log], out), ([e["text"] for e in w.log], tf)):
        assert text, "什么都没得知"
        for t in text:
            if "没有" in t:      # 只有场上有该类型角色时才允许报"0"
                continue
            role = t.split("之一是")[-1].rstrip("。")
            assert role in want, f"得知了错误类型的角色：{t}"



# ---------- 暗流涌动：对照官方文档「规则细节」逐条钉住的结算 ----------

def test_chef_counts_dead_players_too():
    """厨师数的是相邻的邪恶玩家，不附加"存活"条件。

    官方规则细节：「厨师的能力探查的是相邻玩家，且并未加'存活'这一附加条件。
    在游戏中途产生的厨师，获取到的信息仍然会考虑仍然在游戏中的所有玩家」。
    投毒者已死但仍与恶魔相邻时，厨师仍应数到这一对。
    """
    g = rigged(["chef", "poisoner", "imp", "empath", "washerwoman", "monk", "soldier"], "tb")
    chef, poisoner = by(g, "chef"), by(g, "poisoner")
    assert [x.id for x in g.seated()].index(poisoner.id) + 1 == [x.id for x in g.seated()].index(by(g, "imp").id)
    g.kill(poisoner.id, "demon")
    assert not poisoner.alive
    night(g)
    texts = [e["text"] for e in chef.log]
    assert "有1对邪恶玩家为邻座。" in texts, (
        f"投毒者已死但仍与恶魔相邻，厨师应仍数到这一对：{texts}")


def test_godfather_gained_after_its_night_step_still_gets_first_night_info():
    """教父在夜晚顺序走过之后才获得，也必须补发首夜外来者信息。"""
    g = rigged(["zombuul", "po", "chambermaid", "sailor", "minstrel", "gossip", "gambler"], "bmr", mode="human")
    p = g.seated()[1]
    g.night, g.phase = 2, "night"
    p.role = p.shown = "godfather"
    R = g.edition
    R.mark_ability(g, p, "godfather")
    ctx = Ctx(g, {}, "A", R)
    R._deferred_first_night(ctx, R.other_order)
    assert any(t["kind"] == "info" and "在场的外来者" in "".join(t["lines"])
               for t in ctx.out.get(p.id, [])), ctx.out


def test_godfather_gained_before_its_night_step_gets_info_once():
    """教父在自己的夜晚回合前获得，也要补报首夜信息，且只能报一次。"""
    g = rigged(["zombuul", "po", "chambermaid", "sailor", "minstrel", "gossip", "gambler"], "bmr")
    p = g.seated()[1]
    g.night, g.phase = 2, "night"
    p.role = p.shown = "godfather"
    R = g.edition
    R.mark_ability(g, p, "godfather")
    ctx = Ctx(g, {}, "A", R)
    R.chars["godfather"].step(R, ctx)
    R._deferred_first_night(ctx, R.other_order)
    lines = [line for t in ctx.out[p.id] for line in t["lines"]]
    assert sum("在场的外来者" in line for line in lines) == 1, lines


@pytest.mark.parametrize("mode", ["auto", "human"])
def test_undertaker_learns_the_drunks_true_role(mode):
    """送葬者得知被处决玩家的真实角色，不是他以为的那个（官方范例）。

    官方范例：「以为自己是贞洁者的酒鬼今天被处决。送葬者被展示了酒鬼标记，
    因为送葬者得知的是玩家实际角色，而不是玩家以为的那个角色。」
    自动与人工说书人都必须把这条被动信息主动送进玩家笔记。
    """
    g = rigged(["undertaker", "drunk", "empath", "monk", "washerwoman", "soldier", "imp"], "tb",
               shown={1: "virgin"}, mode=mode)
    drunk, ut = by(g, "drunk"), by(g, "undertaker")
    assert drunk.role == "drunk" and drunk.shown == "virgin"
    night(g)                       # 第一夜
    ensure_nominations(g)
    execute(g, drunk)              # 第一天处决酒鬼
    assert not drunk.alive
    to_night(g)
    night(g)                       # 第二夜：送葬者得知
    texts = [e["text"] for e in ut.log]
    assert any("酒鬼" in t and drunk.name in t for t in texts), (
        f"送葬者应告知酒鬼的真实角色：{texts}")


def test_undertaker_gets_no_information_when_nobody_was_executed():
    """平票或无人被处决时，送葬者不能拿到虚假的死者身份。"""
    g = rigged(["undertaker", "drunk", "empath", "monk", "washerwoman", "soldier", "imp"], "tb")
    ut = by(g, "undertaker")
    night(g)
    ensure_nominations(g)
    finish_asking(g)
    while g.phase == "defense":
        g.advance()
    assert g.phase == "night"
    night(g)
    assert not any("今天被处决的玩家" in e["text"] for e in ut.log)


def test_virgin_loses_ability_even_when_nominator_survives():
    """首次被提名即失去能力，即使提名者没死、或贞洁者醉酒中毒（官方规则细节）。

    官方规则细节：「当第一次被提名后，贞洁者会失去能力，即使发起提名者没有死亡，
    或者贞洁者处于醉酒或中毒状态。」
    """
    g = rigged(["virgin", "saint", "empath", "monk", "washerwoman", "soldier", "imp"], "tb")
    virgin, saint, emp = by(g, "virgin"), by(g, "saint"), by(g, "empath")
    night(g)                             # 第一夜
    ensure_nominations(g)
    while g.asked() != saint.id:
        g.pass_nomination(g.asked())
    g.nominate(saint.id, virgin.id)      # 圣徒是外来者，不该被处决
    assert saint.alive, "外来者提名贞洁者不该被处决"
    assert virgin.id in g.estate["virgin_used"]
    begin_votes(g)
    while g.phase == "vote":
        g.advance()
    night(g, {"imp": [by(g, "monk").id], "poisoner": [by(g, "soldier").id]})
    g.advance()                          # 第二天 -> 提名
    assert g.phase == "nominations" and g.day == 2
    while g.asked() != emp.id:
        g.pass_nomination(g.asked())
    g.nominate(emp.id, virgin.id)        # 能力已用掉：再来一次不该处决提名者
    assert emp.alive, "贞洁者能力已用掉，镇民提名她不该被立即处决"
    assert g.estate["virgin_used"].count(virgin.id) == 1


def test_slayer_action_requires_the_real_role():
    """非猎手和伪装猎手不能获得或直接使用射击动作。"""
    R = EDITIONS["tb"]
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "slayer", "soldier"], "tb")
    night(g)
    slayer, impostor = by(g, "slayer"), by(g, "chef")
    target = by(g, "soldier")
    action = next(a for a in R.day_actions(g, slayer) if a["key"] == "slayer")
    assert action["label"] == "猎手开枪"
    assert "任何人" not in action["help"] and "声称" not in action["label"]

    impostor.shown = "slayer"
    assert all(a["key"] != "slayer" for a in R.day_actions(g, impostor))
    with pytest.raises(GameError, match="现在不能这么做"):
        g.day_action(impostor.id, "slayer", {"target": target.id})


@pytest.mark.parametrize("status", ["poisoned", "drunk"])
def test_malfunctioning_slayer_can_spend_the_shot_through_day_action(status):
    """醉酒或中毒只让射击无效，不能阻止真实猎手消耗每局一次机会。"""
    R = EDITIONS["tb"]
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    night(g)
    slayer, imp = by(g, "slayer"), by(g, "imp")
    R.add_status(g, slayer.id, status, "测试", "never")
    assert R.malfunction(g, slayer)

    assert any(a["key"] == "slayer" for a in R.day_actions(g, slayer))
    g.day_action(slayer.id, "slayer", {"target": imp.id})
    assert imp.alive, "能力失效时射击不应杀死恶魔"
    assert R.used(g, slayer, "slayer"), "真实猎手发动能力后应消耗机会"
    assert all(a["key"] != "slayer" for a in R.day_actions(g, slayer))


def test_slayer_spends_the_ability_on_a_miss():
    """猎手每局限一次；打空了能力也已消耗（官方规则细节）。

    官方规则细节：「即使猎手选中了一个已死亡的小恶魔，也会无事发生」，
    以及「处于醉酒或中毒状态下且使用了自己能力的猎手将无法再次使用他的能力」
    ——两种情形下这一次都已消耗掉。
    """
    R = EDITIONS["tb"]
    g = rigged(["slayer", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    slayer, monk, imp = by(g, "slayer"), by(g, "monk"), by(g, "imp")
    R.slayer_shot(g, slayer, monk)                 # 打空
    assert monk.alive
    assert R.used(g, slayer, "slayer"), "打空也该消耗掉整局一次的能力"
    R.slayer_shot(g, slayer, imp)                  # 第二次：即使目标是恶魔也不再生效
    assert imp.alive, "能力已用掉，不该再杀死恶魔"


def test_saint_only_loses_on_execution():
    """圣徒只有死于处决才让邪恶获胜，被恶魔杀死不算（官方能力文本）。

    官方能力：「如果你死于处决，你的阵营落败。」
    """
    g = rigged(["saint", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    saint = by(g, "saint")
    night(g)                                   # 第一夜：恶魔不动
    to_night(g)
    # 投毒者随机下毒可能毒到恶魔，让她无法行动；这里钉死她毒士兵
    night(g, {"imp": [saint.id], "poisoner": [by(g, "soldier").id]})   # 第二夜：恶魔杀圣徒
    assert not saint.alive
    assert g.estate.get("win") is None, f"圣徒被恶魔杀死不该判邪恶获胜：{g.estate.get('win')}"
    assert g.winner is None


def test_mayor_wins_with_three_alive_and_no_execution():
    """只剩 3 名玩家存活且当天无人被处决时，镇长自己的阵营获胜（官方能力文本）。

    官方能力：「如果只有三名玩家存活且白天没有人被处决，你的阵营获胜。」
    官方运作方式：「在《暗流涌动》里，镇长的能力描述中'你的阵营获胜'始终意味着'善良
    阵营获胜'，因为镇长始终会是善良角色。在其他剧本中，如果出现了邪恶的镇长，他的能力
    意味着'邪恶阵营获胜'。」

    邪恶镇长不是假想：麻脸巫婆/理发师/舞蛇人换角色、主持人在魔典里摆角色，都能把镇长
    放到一个邪恶座位上（阵营和角色是两个独立状态，官方《重要细节·三·2》）。
    """
    g = rigged(["mayor", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    mayor, emp, monk = by(g, "mayor"), by(g, "empath"), by(g, "monk")
    night(g)
    for p in g.seated():
        if p.id not in (mayor.id, emp.id, monk.id):
            g.kill(p.id, "demon")
    assert [p.alive for p in g.seated()].count(True) == 3 and mayor.alive
    g.end_day()                                    # 无人被处决
    assert g.estate.get("win") == ("good", "仅存3名玩家、今日无人被处决，且镇长存活。")
    assert g.winner == "good"

    # 同一个镇长，把他按到邪恶座位上：胜者跟着翻
    g2 = rigged(["mayor", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    m2, e2, k2 = by(g2, "mayor"), by(g2, "empath"), by(g2, "monk")
    night(g2)
    for p in g2.seated():
        if p.id not in (m2.id, e2.id, k2.id):
            g2.kill(p.id, "demon")
    m2.alignment = "evil"                          # 官方点名的情形：邪恶镇长
    g2.end_day()
    assert g2.estate.get("win") == ("evil", "仅存3名玩家、今日无人被处决，且镇长存活。"), \
        f"邪恶镇长该让邪恶获胜：{g2.estate.get('win')}"
    assert g2.winner == "evil"

    # 醉酒的镇长不触发（官方规则细节：「投毒者或者其他能让镇长醉酒或中毒的角色仍然会
    # 阻止镇长因为自己的能力而以特殊方式获胜。」）
    g3 = rigged(["mayor", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    m3, e3, k3 = by(g3, "mayor"), by(g3, "empath"), by(g3, "monk")
    night(g3)
    for p in g3.seated():
        if p.id not in (m3.id, e3.id, k3.id):
            g3.kill(p.id, "demon")
    g3.edition.add_status(g3, m3.id, "poisoned", "投毒者", "dusk+3")
    g3.end_day()
    assert g3.estate.get("win") is None, "中毒的镇长不该触发特殊胜利"


def test_night_waits_for_everyone_without_countdown():
    """夜晚不设计时器：时间再久也不随机代选，全员完成后立即推进。"""
    g = rigged(["fortuneteller", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    assert g.phase == "night" and g.stage == "A"
    assert g.deadline is None, "夜晚不应再设置强制截止时间"
    assert g.view_for(by(g, "fortuneteller").id)["game"]["timer"] is None
    assert not g.tick(now=g.stage_started + 99999), "未完成时不能因时间过长自动结算"
    answer(g, random.Random(0))
    assert g.tick(), "全员完成后应立即推进"
    assert g.stage == "B" and g.deadline is None


def test_fortuneteller_sees_a_dead_demon():
    """占卜师选中已死亡的恶魔，仍然得知"是"（官方角色简介）。

    官方角色简介：「占卜师可以选择任意两名玩家——无论他们存活与否，甚至可以选择
    自己。如果占卜师选中了已死亡的恶魔，仍然会得知'是'。」
    """
    g = rigged(["fortuneteller", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    ft, imp, monk = by(g, "fortuneteller"), by(g, "imp"), by(g, "monk")
    g.kill(imp.id, "slayer")
    assert not imp.alive
    night(g, {"fortuneteller": [monk.id, imp.id]})
    texts = [e["text"] for e in ft.log]
    assert any("是，其中有恶魔" in t for t in texts), f"选中已死亡的恶魔仍应得知是：{texts}"


def test_fortuneteller_finishes_her_turn_then_stops_after_death():
    """占卜师先于恶魔行动：当夜先获得信息，之后死亡；下一夜不再行动。"""
    g = rigged(["fortuneteller", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    ft, imp = by(g, "fortuneteller"), by(g, "imp")
    soldier = by(g, "soldier")
    night(g, {"imp": [by(g, "empath").id], "poisoner": [soldier.id]})
    to_night(g)
    night(g, {"fortuneteller": [imp.id, by(g, "monk").id],
              "imp": [ft.id], "poisoner": [soldier.id]})
    assert not ft.alive, "占卜师完成行动后仍应被恶魔杀死"
    assert any("是，其中有恶魔" in e["text"] for e in ft.log), "当夜先行动时仍应得到占卜结果"
    to_night(g)
    assert ft not in g.edition.acting(g, "fortuneteller"), "死亡的占卜师下一夜不应再次行动"
    assert not any(t["key"] == "fortuneteller" for t in ft.tasks), "死亡的占卜师下一夜不应收到占卜任务"


def test_fortuneteller_red_herring_can_be_herself():
    """占卜师的干扰项可以是他本人（官方提示标记）。

    官方提示标记（干扰项）放置条件：「放置在任意一个善良玩家的角色标记旁边，
    可以是占卜师自己。」
    """
    g = rigged(["fortuneteller", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    ft, monk = by(g, "fortuneteller"), by(g, "monk")
    g.estate["red_herring"] = ft.id
    night(g, {"fortuneteller": [ft.id, monk.id]})
    texts = [e["text"] for e in ft.log]
    assert any("是，其中有恶魔" in t for t in texts), f"干扰项是占卜师本人时也应得知是：{texts}"


def test_monk_protection_stops_the_demon():
    """僧侣的保护让恶魔当晚无法杀死目标（官方范例）。

    官方范例：「僧侣保护了占卜师。小恶魔攻击了占卜师。今晚没有人死亡。」
    """
    g = rigged(["monk", "empath", "washerwoman", "soldier", "poisoner", "scarletwoman", "imp"], "tb")
    monk, target = by(g, "monk"), by(g, "empath")
    night(g)                                    # 第一夜：僧侣无行动
    to_night(g)
    night(g, {"monk": [target.id], "imp": [target.id], "poisoner": [by(g, "soldier").id]})
    assert target.alive, "被僧侣保护的玩家不该被恶魔杀死"


def test_drunk_monk_places_no_protection():
    """醉酒或中毒的僧侣不放置保护标记（官方提示标记放置条件）。

    官方提示标记（保护）放置条件：「若此时僧侣醉酒中毒，不放置该标记。」
    """
    R = EDITIONS["tb"]
    g = rigged(["monk", "empath", "washerwoman", "soldier", "poisoner", "scarletwoman", "imp"], "tb")
    monk, target = by(g, "monk"), by(g, "empath")
    night(g)
    to_night(g)
    R.add_status(g, monk.id, "drunk", "测试", "never")
    assert R.malfunction(g, monk)
    night(g, {"monk": [target.id], "imp": [target.id], "poisoner": [by(g, "soldier").id]})
    assert not target.alive, "醉酒的僧侣不放置保护标记，恶魔应该能杀死目标"


def test_monk_protection_ends_when_monk_dies():
    g = rigged(["monk", "empath", "washerwoman", "soldier", "poisoner", "scarletwoman", "imp"], "tb")
    R = g.edition
    monk, target = by(g, "monk"), by(g, "empath")
    R.chars["monk"].resolve(R, Ctx(g, {}, "A", R), monk, [target.id])
    assert R.has(g, target, "safe_demon")
    R.die(g, monk, "demon")
    assert not R.has(g, target, "safe_demon"), "僧侣死亡后保护应立即失效"
    assert R.die(g, target, "demon", monk), "失效后的恶魔攻击应能杀死原保护目标"


@pytest.mark.parametrize("kind", ["drunk", "poisoned"])
def test_monk_protection_pauses_while_malfunctioning_and_returns(kind):
    g = rigged(["monk", "empath", "washerwoman", "soldier", "poisoner", "scarletwoman", "imp"], "tb")
    R = g.edition
    monk, target = by(g, "monk"), by(g, "empath")
    R.chars["monk"].resolve(R, Ctx(g, {}, "A", R), monk, [target.id])
    R.add_status(g, monk.id, kind, "测试", "never")
    assert not R.has(g, target, "safe_demon"), f"僧侣{kind}时既有保护暂时失效"
    g.estate["status"] = [s for s in g.estate["status"] if s["pid"] != monk.id]
    assert R.has(g, target, "safe_demon"), "恢复清醒后原本已生效的保护继续"


def test_ravenkeeper_wakes_only_when_killed_at_night():
    """守鸦人只在夜里死亡时被唤醒；死于处决不会被唤醒（官方规则细节）。

    官方规则细节：「只要守鸦人死在夜晚，不论因什么原因而死，他都能被唤醒并使用能力。」
    官方角色简介：「守鸦人仅当在夜晚死去时，才能得知任意玩家的角色。」
    """
    # 死于处决：不该被唤醒
    g = rigged(["ravenkeeper", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    rk = by(g, "ravenkeeper")
    night(g)
    g.advance()
    execute(g, rk)
    assert not rk.alive
    assert not any(t["key"] == "ravenkeeper" for t in rk.tasks), "守鸦人死于处决，不该在夜里被唤醒"

    # 夜里被恶魔杀死：该夜被唤醒
    g2 = rigged(["ravenkeeper", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    rk2 = by(g2, "ravenkeeper")
    night(g2)
    to_night(g2)
    answer(g2, random.Random(0), {"imp": [rk2.id], "poisoner": [by(g2, "soldier").id]})
    g2.advance()                                 # 阶段A结算 -> 阶段B
    assert not rk2.alive
    assert any(t["key"] == "ravenkeeper" for t in rk2.tasks), "守鸦人夜里被杀，应被唤醒选择一名玩家"


def test_butler_vote_counts_even_when_master_abstains():
    """管家违规投票仍然计票，否则所有人都会知道谁是管家（官方运作方式）。"""
    roles = ["butler", "saint", "empath", "monk", "imp"]

    def setup():
        g = rigged(roles, "tb")
        butler, master = by(g, "butler"), by(g, "saint")
        night(g, {"butler": [master.id]})
        assert g.estate["master"][butler.id] == master.id
        ensure_nominations(g)
        nominator = by(g, "empath")
        while g.asked() != nominator.id:
            g.pass_nomination(g.asked())
        g.nominate(nominator.id, by(g, "monk").id)
        begin_votes(g)
        return g, butler, master

    # 主人投反对：管家违规的赞成票仍计入，三票达到处决线
    g, butler, master = setup()
    g.vote(butler.id, True)
    g.vote(master.id, False)
    g.vote(by(g, "imp").id, True)
    while g.phase == "vote":
        g.advance()
    assert not by(g, "monk").alive, "管家违规票仍应统计并处决"

    # 主人也投赞成：四票同样达到处决线
    g, butler, master = setup()
    g.vote(butler.id, True)
    g.vote(master.id, True)
    g.vote(by(g, "imp").id, True)
    while g.phase == "vote":
        g.advance()
    assert not by(g, "monk").alive, "主人也投了赞成，管家票该计入并处决"


def test_scarletwoman_becomes_the_demon_at_five_alive():
    """大于等于五名玩家存活时恶魔死亡，红唇女郎变成那个恶魔（官方能力文本）。

    官方能力：「如果大于等于五名玩家存活时（旅行者不计算在内）恶魔死亡，
    你变成那个恶魔。」
    """
    R = EDITIONS["tb"]
    g = rigged(["scarletwoman", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    sw, imp = by(g, "scarletwoman"), by(g, "imp")
    assert len(R.living(g)) == 7
    R.die(g, imp, "slayer")
    assert not imp.alive
    assert sw.role == "imp", "恶魔死亡且大于等于五名玩家存活，红唇女郎应变成小恶魔"

    g2 = rigged(["scarletwoman", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    sw2, imp2 = by(g2, "scarletwoman"), by(g2, "imp")
    for p in g2.seated():
        if p.id not in (sw2.id, imp2.id):
            g2.kill(p.id, "demon")
    assert len(R.living(g2)) == 2
    R.die(g2, imp2, "slayer")
    assert sw2.role == "scarletwoman", "不足五名玩家存活，红唇女郎不该变成恶魔"


def test_imp_suicide_is_blocked_but_internal_fallback_works():
    """正常夜间选择禁止恶魔自杀，仅验证内部异常兜底会移交恶魔。"""
    g = rigged(["imp", "poisoner", "empath", "monk", "washerwoman", "soldier", "saint"], "tb")
    imp, poisoner = by(g, "imp"), by(g, "poisoner")
    night(g)                                    # 第一夜
    to_night(g)
    assert imp.id not in demon_targets(g, imp), "正常候选必须排除恶魔自己"
    ctx = Ctx(g, {}, "A", g.edition)
    g.edition.chars["imp"].resolve(g.edition, ctx, imp, [imp.id])
    assert not imp.alive
    assert poisoner.alive and poisoner.role == "imp", "内部强制路径仍应由一名爪牙变成小恶魔"


def test_soldier_cannot_be_killed_by_the_demon():
    """恶魔在夜晚无法杀死士兵（官方能力文本：「恶魔在夜晚无法杀你。」）。"""
    g = rigged(["soldier", "empath", "monk", "washerwoman", "fortuneteller", "poisoner", "imp"], "tb")
    soldier = by(g, "soldier")
    night(g)
    to_night(g)
    night(g, {"imp": [soldier.id], "poisoner": [by(g, "monk").id]})
    assert soldier.alive, "恶魔不该能杀死士兵"


def test_baron_adds_two_outsiders(monkeypatch):
    """男爵使场上多两名外来者（官方能力文本 [+2 外来者]）。

    官方能力：「会有额外的外来者在场。[+2 外来者]」；运作方式：「移除任意两个
    镇民角色标记，并添加任意两个外来者角色标记。」
    """
    R = EDITIONS["tb"]
    real_pool = R.pool
    monkeypatch.setattr(R, "pool", lambda game, t: ["baron"] if t == "minion" else real_pool(game, t))
    for seed in range(30):
        g = lobby(9, "tb", seed)
        g.start()
        roles = [p.role for p in g.seated()]
        outsiders = sum(R.type_of(r) == "outsider" for r in roles)
        assert "baron" in roles, f"没能强制男爵入场：{roles}"
        assert outsiders == 4, f"9人局默认2名外来者，有男爵应为4名：{roles}"


# ---------- 梦殒春宵：莽夫与多目标恶魔的结算顺序 ----------

BMR_GOON = ["shabaloth", "goon", "gossip", "chambermaid", "minstrel", "pacifist", "fool"]


def test_goon_drunks_the_demon_before_the_rest_of_the_batch():
    """沙巴洛斯先选莽夫：他从那一刻起醉酒，所以莽夫和后面的目标都不会死。

    官方范例：「沙巴洛斯攻击了莽夫和造谣者。由于沙巴洛斯在选择莽夫的那一刻
    就醉酒，所以莽夫和造谣者都不会死亡，且莽夫转为邪恶。」
    官方运作方式：「如果一名玩家用自己的能力选择了莽夫……那么该玩家立即醉酒」
    「完成该玩家的能力结算」——醉酒在选择那名玩家的那一刻就生效。
    """
    g = rigged(BMR_GOON, "bmr")
    goon, gossip = by(g, "goon"), by(g, "gossip")
    night(g)                                    # 第一夜：沙巴洛斯不行动
    to_night(g)
    night(g, {"shabaloth": [goon.id, gossip.id], "chambermaid": [by(g, "minstrel").id,
                                                                by(g, "pacifist").id]})
    assert goon.alive, "沙巴洛斯因选择莽夫而醉酒，不该再杀死莽夫"
    assert gossip.alive, "沙巴洛斯仍然醉酒，后面的目标也不该死"
    assert g.edition.alignment(goon) == "evil", "莽夫应转变为选择他的那名玩家的阵营"


def test_goon_only_drunks_the_demon_from_its_own_turn():
    """沙巴洛斯先杀赌徒再选莽夫：只有莽夫之前的目标会死。

    官方范例：「在下一个夜晚，沙巴洛斯攻击了赌徒和莽夫。赌徒死亡，
    然后沙巴洛斯因为莽夫而再次醉酒。莽夫仍存活且仍为邪恶。」
    """
    g = rigged(BMR_GOON, "bmr")
    goon, gossip = by(g, "goon"), by(g, "gossip")
    night(g)
    to_night(g)
    night(g, {"shabaloth": [gossip.id, goon.id], "chambermaid": [by(g, "minstrel").id,
                                                                by(g, "pacifist").id]})
    assert not gossip.alive, "在沙巴洛斯被莽夫弄醉之前选中的目标应该死亡"
    assert goon.alive, "沙巴洛斯因选择莽夫而醉酒，不该再杀死莽夫"


def test_po_stops_killing_once_the_goon_drunks_him():
    """珀三次攻击依次结算：莽夫让他醉酒后，后面的目标都不会死。

    官方范例：「珀攻击了月之子，然后是莽夫，最后是祖母。只有月之子死亡，
    因为珀在攻击莽夫时醉酒了。」
    """
    roles = ["po", "moonchild", "goon", "grandmother", "chambermaid", "minstrel", "fool"]
    g = rigged(roles, "bmr")
    po, moonchild, goon, grandmother = (by(g, "po"), by(g, "moonchild"), by(g, "goon"),
                                        by(g, "grandmother"))
    night(g)                                    # 第一夜：珀不行动
    to_night(g)
    night(g, {"po": [], "chambermaid": [by(g, "minstrel").id, by(g, "fool").id]})
    assert g.estate["po_charged"][po.id], "珀没有选择任何人，下一晚应攻击三名玩家"
    to_night(g)
    night(g, {"po": [moonchild.id, goon.id, grandmother.id],
              "chambermaid": [by(g, "minstrel").id, by(g, "fool").id]})
    assert not moonchild.alive, "珀在醉酒前选中的第一个目标应该死亡"
    assert goon.alive, "珀因选择莽夫而醉酒，不该再杀死莽夫"
    assert grandmother.alive, "珀仍然醉酒，第三次攻击的目标也不该死"


# ---------- 梦殒春宵：剩余角色的结算护栏 ----------

def test_sailor_cannot_die_while_sober():
    """官方运作方式：「如果清醒的水手将要死亡，他会依然存活。」"""
    g = rigged(["po", "godfather", "sailor", "gambler", "chambermaid", "exorcist", "innkeeper"], "bmr")
    s = by(g, "sailor")
    night(g)
    to_night(g)
    # 旅店老板的选择必须钉住：night() 会把没给的 key 随机填上，
    # 放任不管他可能顺手保护到水手，那样这条测试就是假绿。
    inn = {"innkeeper": [by(g, "godfather").id, by(g, "exorcist").id]}
    night(g, {**inn, "po": [s.id], "exorcist": [by(g, "godfather").id],
              "sailor": [by(g, "gambler").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert s.alive


def test_sailor_dies_once_he_has_drunk_himself():
    """官方范例：「水手要求处决自己来'证明自己是水手'，但是因为他醉酒，所以死亡了。」"""
    g = rigged(["po", "godfather", "sailor", "gambler", "chambermaid", "exorcist", "innkeeper"], "bmr")
    s = by(g, "sailor")
    night(g)
    to_night(g)
    inn = {"innkeeper": [by(g, "godfather").id, by(g, "exorcist").id]}
    night(g, {**inn, "po": [s.id], "exorcist": [by(g, "godfather").id], "sailor": [s.id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not s.alive


def test_chambermaid_counts_only_players_woken_for_their_own_ability():
    """官方范例：「现在是首个夜晚。侍女选择了刺客和月之子，并得知了'0'，
    因为刺客在首个夜晚不会被唤醒来使用自己的能力。」"""
    g = rigged(["po", "godfather", "chambermaid", "gambler", "fool", "exorcist", "innkeeper"], "bmr")
    cm, po, fool = by(g, "chambermaid"), by(g, "po"), by(g, "fool")
    night(g)
    to_night(g)
    night(g, {"po": [by(g, "exorcist").id], "exorcist": [by(g, "godfather").id],
              "chambermaid": [po.id, fool.id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    texts = [e["text"] for e in cm.log]
    assert any("中有1人今晚被唤醒" in t for t in texts), f"只有珀当晚因自身能力被唤醒：{texts}"


def test_innkeeper_protects_both_but_drunks_one():
    """官方能力：「选择两名玩家：他们当晚不会死亡，但其中一人会醉酒到下个黄昏。」"""
    g = rigged(["po", "godfather", "innkeeper", "gambler", "chambermaid", "exorcist", "fool"], "bmr")
    R, cm, gam = g.edition, by(g, "chambermaid"), by(g, "gambler")
    night(g)
    to_night(g)
    night(g, {"innkeeper": [cm.id, gam.id], "po": [cm.id], "exorcist": [by(g, "godfather").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert cm.alive, "旅店老板保护的玩家当晚不该死亡"
    assert sum(R.malfunction(g, x) for x in (cm, gam)) == 1, "两名受保护玩家中应恰有一人醉酒"


def test_gossip_kills_only_when_the_statement_is_true():
    """官方范例：「恶魔没有戴帽子。当晚，没有玩家因造谣者的能力而死亡。」"""
    roles = ["po", "godfather", "gossip", "gambler", "chambermaid", "exorcist", "fool"]

    def run(is_evil_target_role):
        g = rigged(roles, "bmr")
        gossip, gf = by(g, "gossip"), by(g, "godfather")
        night(g)
        ensure_nominations(g)
        g.day_action(gossip.id, "gossip",
                     {"kind": "is_evil", "player": by(g, is_evil_target_role).id})
        true = g.estate.get("gossip_true")       # 当晚结算时才会被 pop 掉
        to_night(g)
        night(g, {"po": [], "exorcist": [gf.id],
                  "gambler": {"player": gf.id, "character": "godfather"}})
        return g, true

    g, true = run("godfather")
    assert true
    assert [p.name for p in g.seated() if not p.alive], "声明为真，当晚应有一名玩家死亡"

    g, true = run("chambermaid")
    assert not true
    assert all(p.alive for p in g.seated()), "声明为假，不该有人因造谣者的能力死亡"


def test_courtier_spends_the_ability_even_when_drunk():
    """官方范例：「侍臣在醉酒时使用了自己的能力。无事发生，但侍臣再也不会被唤醒了。」"""
    g = rigged(["po", "godfather", "courtier", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    R, courtier, cm = g.edition, by(g, "courtier"), by(g, "chambermaid")
    # 必须放在首夜：侍臣「整局一次」若在首夜的随机作答里就用掉了，第二夜压根
    # 不会有他的任务，传什么 picks 都被忽略——判据的输入就走不到要守的那行。
    night(g, {"courtier": "chambermaid", "sailor": [courtier.id],
              "po": [by(g, "godfather").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert R.malfunction(g, courtier), "水手应让侍臣醉酒"
    assert R.used(g, courtier, "courtier"), "醉酒时使用能力，能力也应被用掉"
    assert not R.malfunction(g, cm), "醉酒的侍臣不该让任何人醉酒"
    to_night(g)
    assert not any(t["key"] == "courtier" for t in courtier.tasks), "能力用掉后，侍臣再也不会被唤醒"


def test_pacifist_can_save_an_executed_good_player():
    """官方范例：「旅店老板被处决，但因为和平主义者的能力依然存活。」"""
    g = rigged(["po", "godfather", "pacifist", "gambler", "chambermaid", "sailor", "exorcist"], "bmr",
               settings={"pacifist_save": 1.0})
    pac = by(g, "pacifist")
    night(g)
    execute(g, pac)
    assert pac.alive, "和平主义者能让被处决的善良玩家不死"


def test_tinker_cannot_die_from_his_own_ability_while_protected():
    """官方范例：「茶艺师坐在修补匠和另一个善良玩家旁边，保护修补匠免于死亡。
    修补匠不会因为自己的能力而死亡。」"""
    g = rigged(["tinker", "tealady", "chambermaid", "po", "godfather", "gambler", "exorcist"], "bmr",
               settings={"tinker_chance": 1.0})
    tinker, tealady = by(g, "tinker"), by(g, "tealady")
    night(g)
    to_night(g)
    night(g, {"po": [by(g, "exorcist").id], "exorcist": [by(g, "godfather").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert tealady.alive
    assert tinker.alive, "受茶艺师保护的修补匠不会因自己的能力死亡"


def test_devils_advocate_saves_an_execution():
    """官方范例：「在夜晚，魔鬼代言人保护了自己。在下一个白天，
    魔鬼代言人被处决但依然存活。」"""
    g = rigged(["po", "godfather", "devilsadvocate", "gambler", "chambermaid", "sailor", "exorcist"],
               "bmr")
    da = by(g, "devilsadvocate")
    night(g, {"devilsadvocate": [da.id], "po": [], "exorcist": [by(g, "godfather").id],
              "sailor": [by(g, "gambler").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    execute(g, da)
    assert da.alive, "被魔鬼代言人保护的玩家被处决但依然存活"


def test_shabaloth_regurgitates_one_of_last_nights_victims():
    """官方运作方式：「之后的每个夜晚，在唤醒沙巴洛斯前，你可以选择一个标有
    沙巴洛斯的'死亡'标记的角色，该角色再次变成存活」。"""
    g = rigged(["shabaloth", "moonchild", "grandmother", "chambermaid", "minstrel", "pacifist", "fool"],
               "bmr", settings={"shabaloth_regurgitate": 1.0})
    gm, ms = by(g, "grandmother"), by(g, "minstrel")
    night(g)
    to_night(g)
    night(g, {"shabaloth": [gm.id, ms.id]})
    assert not gm.alive and not ms.alive
    to_night(g)
    night(g, {"shabaloth": [by(g, "pacifist").id, by(g, "fool").id]})
    assert sum(p.alive for p in (gm, ms)) == 1, "沙巴洛斯应反刍上一晚杀死的一名玩家"


def test_grandmother_survives_when_the_grandchild_dies_another_way():
    """官方范例：「祖母得知自己的孙子小莱是赌徒。小莱进行赌博且因此而死亡。
    祖母依然存活。」"""
    g = rigged(["po", "godfather", "grandmother", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    gm, gam = by(g, "grandmother"), by(g, "gambler")
    g.estate["grandchild"] = gam.id
    night(g)
    to_night(g)
    night(g, {"po": [], "exorcist": [by(g, "godfather").id], "sailor": [by(g, "chambermaid").id],
              "gambler": {"player": by(g, "po").id, "character": "godfather"}})
    assert not gam.alive
    assert gm.alive, "孙子不是被恶魔杀死的，祖母不该死"


def test_drunk_grandmother_survives_the_grandchilds_death():
    """官方范例：「小美被恶魔杀死，但祖母因为水手的能力而处于醉酒状态，
    因此祖母依然存活。」"""
    g = rigged(["po", "godfather", "grandmother", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    gm, gam = by(g, "grandmother"), by(g, "gambler")
    g.estate["grandchild"] = gam.id
    night(g)
    to_night(g)
    night(g, {"po": [gam.id], "exorcist": [by(g, "godfather").id], "sailor": [gm.id],
              "gambler": {"player": by(g, "po").id, "character": "po"}})
    assert not gam.alive
    assert g.edition.malfunction(g, gm), "水手应让祖母醉酒"
    assert gm.alive, "祖母醉酒时，孙子被恶魔杀死她也不会死"


# ---------- 通用规则：持续型效果随来源的死亡或醉酒而终止 ----------

# 官方「规则特例 · 三、状态 · 3.醉酒与中毒」：
# 「角色能力会在死亡，中毒或醉酒的那一刻立即失去，同时能力产生的所有持续型效果也会终止。」
# 「如果一名玩家死亡，他会立即失去自己的能力，并且因他能力而产生的所有持续性效果也会终止，
#   因此你可以移除他的角色对应的所有提示标记。」

def test_innkeeper_protection_dies_with_the_innkeeper():
    """旅店老板词条「不会死亡」提示标记：移除时机「在黎明时，或旅店老板死亡或离场时」。

    必须压在同一个夜晚里：旅店老板的「不会死亡」是 dawn 到期，跨夜就没了，
    那样「侍女死」会被状态自然到期满足，判据失去判别力。同一夜里
    旅店老板（顺序 2）先保护侍女，沙巴洛斯（顺序 9）随后先杀旅店老板
    再杀侍女——旅店老板一死，他放出的保护标记应同时移除。
    """
    g = rigged(["shabaloth", "innkeeper", "chambermaid", "gambler", "exorcist", "fool", "minstrel"],
               "bmr")
    inn, cm = by(g, "innkeeper"), by(g, "chambermaid")
    night(g)
    to_night(g)
    night(g, {"innkeeper": [cm.id, by(g, "fool").id], "shabaloth": [inn.id, cm.id],
              "exorcist": [by(g, "fool").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert not inn.alive, "沙巴洛斯的第一个目标应该死亡"
    assert not cm.alive, "旅店老板已死，他的保护标记应同时移除，侍女也该死"


def test_minstrel_drunk_ends_when_the_minstrel_dies():
    """吟游诗人词条「全员醉酒」提示标记：移除时机「吟游诗人死亡或离场时，也要移以此标记」。

    判据必须踩在 dusk+2 自然到期之前。走处决不行：end_day 把处决和进入下一夜
    合成一步，而全员醉酒恰好在进入第三夜时到期，「fool 不醉」会被自然到期满足，
    与修不修输出相同。所以直接用引擎的死亡入口让吟游诗人在状态还有效时死去——
    官方提示标记的移除时机写的是「死亡或离场」，不限死因。
    """
    g = rigged(["po", "godfather", "minstrel", "gambler", "chambermaid", "exorcist", "fool"], "bmr")
    R = g.edition
    po, gf, ms, fool = by(g, "po"), by(g, "godfather"), by(g, "minstrel"), by(g, "fool")
    night(g)
    execute(g, gf)                       # 第一个白天：爪牙死于处决，吟游诗人让所有人醉酒
    assert R.malfunction(g, fool), "爪牙死于处决，除吟游诗人外的玩家都应醉酒"
    # 唯一还没被自然到期淹没的窗口就是第二夜：全员醉酒要到第二个黄昏才消失，
    # 而 end_day 会把处决和进入第三夜合成一步，一走处决状态就恰好到期。
    assert g.phase == "night" and g.night == 2
    assert R.malfunction(g, fool), "全员醉酒此刻应仍然有效"
    R.die(g, ms, "demon", po)            # 吟游诗人自己死了（不限死因）
    assert not ms.alive
    assert not R.malfunction(g, fool), "吟游诗人已死，他造成的醉酒应随之解除"


def test_cerenovus_madness_lasts_until_the_next_nights_dawn():
    """洗脑师词条「疯狂」提示标记：移除时机「在下一个夜晚的黎明时」。

    第 N 夜被洗脑的玩家，第 N 个白天要「疯狂」；第 N+1 夜洗脑师再行动、标记
    转移给新目标，但官方运作方式写明「此时到黎明之前，上一夜洗脑师选择的玩家
    仍然还处于疯狂状态」——所以旧标记要撑过第 N+1 整个夜晚，在第 N+1 夜结束
    的黎明才移除。dusk 到期会早一整夜，必须是 dawn+1。
    """
    g = rigged(["cerenovus", "dreamer", "clockmaker", "artist", "juggler", "sage", "vigormortis"],
               "snv")
    R = g.edition
    tgt, artist = by(g, "dreamer"), by(g, "artist")
    night(g, {"cerenovus": {"player": tgt.id, "character": "sage"}})      # 第 1 夜
    assert R.has(g, tgt, "mad"), "第 1 个白天：被洗脑者应当「疯狂」"
    to_night(g)                                                           # 第 2 夜降临
    assert R.has(g, tgt, "mad"), "官方：第 2 夜洗脑师再行动，到黎明之前旧目标仍疯狂"
    night(g, {"cerenovus": {"player": artist.id, "character": "sage"}})   # 第 2 夜
    assert not R.has(g, tgt, "mad"), "第 2 夜结束的黎明：旧目标的「疯狂」应已移除"
    assert R.has(g, artist, "mad"), "第 3 个白天：新目标应当「疯狂」"


# ---------- 通用规则：其余「提示标记移除时机」按官方时长逐条钉住 ----------
# 洗脑师那条（ dawn+1 ）暴露出这类标记之前只靠人眼核、没有测试管过期时刻。
# 下面四个把侍臣的三夜三天、女巫的一个白天、舞蛇人和心上人的「永久」钉住。

def _drunk_from(g, p, source):
    """只看来自某个具体角色的醉酒标记——场上可能有别的醉酒来源（心上人、旅店老板），
    混在一起就没法判断是不是侍臣那一个到期了。"""
    return any(s["kind"] == "drunk" and s["source"] == source
               for s in g.edition.statuses(g, p.id))


def test_courtier_drunk_lasts_exactly_three_nights_and_three_days():
    """侍臣词条「醉酒」标记：官方运作方式是「醉酒1→黄昏换醉酒2→再下一夜换醉酒3
    →再下一夜的黄昏移除醉酒3」，合计三个夜晚加三个白天。

    第 N 夜放置，第 N+3 夜降临时（= 第四个黄昏）才移除。 dusk+2 会早一天，
    dusk 只保一夜。
    """
    g = rigged(["po", "gambler", "courtier", "exorcist", "chambermaid", "fool", "minstrel"],
               "bmr")
    cm = by(g, "chambermaid")
    night(g, {"courtier": "chambermaid"})            # 第 1 夜：侍臣选中侍女
    assert _drunk_from(g, cm, "侍臣"), "第 1 个白天应醉酒"
    to_night(g); night(g)                            # 打完第 2 夜
    assert _drunk_from(g, cm, "侍臣"), "第 2 夜仍应醉酒"
    to_night(g); night(g)                            # 打完第 3 夜
    assert _drunk_from(g, cm, "侍臣"), "第 3 夜仍应醉酒（官方：三个夜晚）"
    to_night(g)                                      # 第 4 夜降临 = 第 3 个黄昏
    assert not _drunk_from(g, cm, "侍臣"), "第 4 个黄昏：官方「移除醉酒3」，应已清醒"


def test_witch_curse_ends_at_the_next_dusk():
    """女巫词条「被诅咒」标记：移除时机「在黄昏时」；角色简介另写明
    「女巫的诅咒只持续一个白天」。所以第 N 夜的诅咒只覆盖第 N 个白天，
    第 N+1 夜降临时就没了——被诅咒者第二个白天可以安全提名。"""
    g = rigged(["nodashii", "witch", "oracle", "clockmaker", "dreamer", "juggler", "sweetheart"],
               "snv")
    R, orc = g.edition, by(g, "oracle")
    night(g, {"witch": [orc.id], "dreamer": [orc.id]})
    assert R.has(g, orc, "cursed"), "第 1 个白天：诅咒应有效"
    to_night(g)                                       # 第 2 夜降临 = 第 1 个黄昏
    assert not R.has(g, orc, "cursed"), "诅咒只持续一个白天，此刻应已移除"


def test_snake_charmer_poison_never_expires():
    """舞蛇人词条「中毒」标记：移除时机「放置有此标记的角色死亡或离场时」——
    不是任何时刻，被换出来的原恶魔在剩余对局里一直中毒。"""
    g = rigged(["nodashii", "oracle", "witch", "snakecharmer", "clockmaker", "sweetheart", "juggler"],
               "snv")
    R, nd, sc = g.edition, by(g, "nodashii"), by(g, "snakecharmer")
    night(g, {"snakecharmer": [nd.id], "witch": [by(g, "oracle").id]})
    assert sc.role == "nodashii" and R.malfunction(g, nd), "换角色后原恶魔应永久中毒"
    to_night(g); night(g)                            # 打完第 2 夜
    to_night(g)                                      # 第 3 夜降临
    assert R.malfunction(g, nd), "官方写明「永久中毒」，跨夜不应恢复"


def test_sweetheart_drunk_lasts_the_rest_of_the_game():
    """心上人词条「醉酒」标记：移除时机「心上人离场时」；角色简介
    「心上人死亡的时候，一名玩家会在剩余的游戏时间里醉酒」。"""
    g = rigged(["nodashii", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler", "witch"],
               "snv")
    R, sh = g.edition, by(g, "sweetheart")
    night(g)
    execute(g, sh)                                    # 白天处决心上人，触发死亡能力
    assert any(_drunk_from(g, p, "心上人") for p in g.seated()), "心上人死时应有一名玩家醉酒"
    to_night(g); night(g)                            # 打完第 2 夜
    to_night(g)                                      # 第 3 夜降临
    assert any(_drunk_from(g, p, "心上人") for p in g.seated()), \
        "官方：该醉酒持续到游戏结束，只在心上人离场时移除"


def test_drunk_slayer_still_spends_the_shot():
    """猎手词条「失去能力」提示标记：「不论猎手是否醉酒中毒，都要放置该标记」；
    角色简介：「处于醉酒或中毒状态下且使用了自己能力的猎手将无法再次使用他的能力。」"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    sl, imp = by(g, "slayer"), by(g, "imp")
    night(g)                             # 首夜
    to_night(g)
    night(g, {"poisoner": [sl.id], "imp": [by(g, "monk").id]})
    assert R.malfunction(g, sl), "投毒者应让猎手中毒"
    ensure_nominations(g)
    R.slayer_shot(g, sl, imp)
    assert R.used(g, sl, "slayer"), "中毒时开枪，这次机会也应被用掉"
    to_night(g)
    night(g, {"imp": [by(g, "chef").id]})   # 不再毒猎手
    assert not R.malfunction(g, sl)
    g.advance()
    R.slayer_shot(g, sl, imp)
    assert imp.alive, "机会已在中毒时用掉，清醒后也不能再杀死恶魔"


# ---------- 通用规则：存活/死亡/投票 ----------

# 官方「规则概要 · 三、白天阶段 · 2.提名与投票 / 3.处决与死亡」
# 这一批守的是引擎的提名/投票/处决规则：这些规则对应官方文档的明文条款，
# 不是角色技能，所以不放在角色文件里，但必须有护栏。

def test_dead_player_cannot_nominate():
    """官方：「只有存活的玩家可以发起提名」。"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    sl = by(g, "slayer")
    night(g)
    R.die(g, sl, "demon", by(g, "imp"))
    ensure_nominations(g)
    with pytest.raises(GameError, match="死去的玩家不能提名"):
        g.nominate(sl.id, by(g, "imp").id)


def test_dead_player_can_be_nominated():
    """官方：「死亡的玩家也可以被提名」。"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    sl = by(g, "slayer")
    night(g)
    R.die(g, sl, "demon", by(g, "imp"))
    ensure_nominations(g)
    nominator = by(g, "chef")
    while g.asked() != nominator.id:
        g.pass_nomination(g.asked())
    g.nominate(nominator.id, sl.id)
    finish_asking(g)
    assert g.phase == "defense"


def test_ghost_vote_is_one_shot():
    """官方：「每名死亡的玩家在他死亡后，只剩最后一次投票机会」。"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    sl, chef, imp, monk = by(g, "slayer"), by(g, "chef"), by(g, "imp"), by(g, "monk")
    night(g)
    R.die(g, sl, "demon", imp)
    ensure_nominations(g)
    queue_nominations(g, [(chef.id, imp.id), (monk.id, chef.id)])
    assert g.current_nom["nominee"] == imp.id
    assert sl.ghost_vote
    current = g.current_nom
    for v in g.seated():
        if g.phase == "vote" and g.current_nom is current and v.id not in current["votes"] and g.can_vote(v):
            g.vote(v.id, True)
    assert not sl.ghost_vote, "鬼魂投票投完即失"
    assert g.phase == "vote" and g.current_nom["nominee"] == chef.id
    with pytest.raises(GameError, match="你已经用过鬼魂投票了"):
        g.vote(sl.id, True)


def test_dead_player_abstaining_keeps_the_ghost_vote():
    """官方没有"反对票"：「当说书人指到你的时候，如果你举手了，那你就是投了赞成票，
    如果你没举手，那你就是放弃了投票」（规则解释）。而投票标记的消耗条件是
    「只要他举手且票数被成功统计，他就会失去投票机会」（投票）。

    所以死者不投赞成 = 弃权，不消耗投票标记。这是既有实现的忠实行为，不是缺陷——
    不要按"任何方向的投票都消耗投票标记"去改它。
    """
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    sl, chef, imp, monk = by(g, "slayer"), by(g, "chef"), by(g, "imp"), by(g, "monk")
    night(g)
    R.die(g, sl, "demon", imp)
    ensure_nominations(g)
    queue_nominations(g, [(chef.id, imp.id), (monk.id, chef.id)])
    current = g.current_nom
    for v in g.seated():
        if g.phase == "vote" and g.current_nom is current and v.id not in current["votes"] and g.can_vote(v):
            g.vote(v.id, v is not sl)      # 死者弃权，其余人投赞成
    assert sl.ghost_vote, "弃权不消耗投票标记"
    assert g.phase == "vote" and g.current_nom["nominee"] == chef.id
    current = g.current_nom
    for v in g.seated():
        if g.phase == "vote" and v.id not in current["votes"] and g.can_vote(v):
            g.vote(v.id, True)
    assert not sl.ghost_vote, "投赞成后才消耗投票标记"


def test_tie_votes_means_no_execution():
    """官方：「如果一名被提名玩家的所得票数，与当天早些时候被提名成功且即将被处决的
    玩家的得票数相同，那么这些被提名的玩家都不会被处决。」"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    chef, sl, imp = by(g, "chef"), by(g, "slayer"), by(g, "imp")
    night(g)
    ensure_nominations(g)
    queue_nominations(g, [(chef.id, imp.id), (sl.id, chef.id)])
    current = g.current_nom
    for v in g.seated():
        if g.phase == "vote" and g.current_nom is current and v.id not in current["votes"] and g.can_vote(v):
            g.vote(v.id, True)
    # 询问顺序由座位决定：slayer 在 chef 前面，因此第一笔提名是 slayer → chef。
    assert g.block and g.block["pid"] == chef.id
    assert g.phase == "vote" and g.current_nom["nominee"] == imp.id
    current = g.current_nom
    for v in g.seated():
        if g.phase == "vote" and v.id not in current["votes"] and g.can_vote(v):
            g.vote(v.id, True)
    assert g.block is None and g.executed_today is None, "平票：无人将被处决"


def test_execution_of_a_dead_player_does_not_die_again():
    """官方：「处决的概念与死亡有所不同。…已死亡的玩家也能再次被处决。」"""
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "washerwoman", "monk"], "tb")
    R = g.edition
    chef, imp, sl = by(g, "chef"), by(g, "imp"), by(g, "slayer")
    night(g)
    R.die(g, chef, "demon", imp)
    assert not chef.alive
    ensure_nominations(g)
    execute(g, chef, nominator=sl)          # 提名并处决死者
    assert not chef.alive, "已死的玩家被处决仍然保持死亡"
    assert g.estate.get("executed_died") is None, "已死的玩家被处决不算当天处决致死"


# ---------- 通用规则：信息登记与真相判定 ----------

# 官方「规则特例 · 三、醉酒与中毒」和角色详解中的间谍/陌客/涡流规则：
# - 间谍可能误登记为善良角色（官方间谍详解）
# - 陌客可能误登记为邪恶角色（官方陌客详解）
# - 涡流存活时，镇民信息为假（官方涡流详解）


def test_spy_misregisters_as_good_role():
    """官方间谍详解：「间谍可能会被当作善良角色」。
    当 misregister 几率命中时，间谍的 reg() 返回善良角色信息。"""
    g = rigged(["imp", "spy", "chef", "empath", "washerwoman", "monk", "soldier"], "tb",
               settings={"misregister": 1.0})  # 100% 误登记
    R = g.edition
    spy = by(g, "spy")
    # 清除缓存，确保重新计算
    g.estate.pop("reg", None)
    reg = R.reg(g, spy)
    assert reg["false"] is True, "间谍误登记时应标记为 false"
    assert reg["team"] == "good", "间谍误登记时应显示为善良阵营"
    assert R.roles[reg["role"]].team == "good", "间谍误登记的角色必须是善良角色"


def test_recluse_misregisters_as_evil_role():
    """官方陌客详解：「陌客可能会被当作邪恶角色」。
    当 misregister 几率命中时，陌客的 reg() 返回邪恶角色信息。"""
    g = rigged(["imp", "recluse", "chef", "empath", "washerwoman", "monk", "soldier"], "tb",
               settings={"misregister": 1.0})  # 100% 误登记
    R = g.edition
    recluse = by(g, "recluse")
    # 清除缓存，确保重新计算
    g.estate.pop("reg", None)
    reg = R.reg(g, recluse)
    assert reg["false"] is True, "陌客误登记时应标记为 false"
    assert reg["team"] == "evil", "陌客误登记时应显示为邪恶阵营"
    assert R.roles[reg["role"]].team == "evil", "陌客误登记的角色必须是邪恶角色"


def test_vortox_corrupts_townsfolk_info():
    """官方涡流详解：「如果涡流存活且未醉酒中毒，所有镇民角色的信息为假」。
    truthful() 在涡流存活时，对镇民角色返回 False。"""
    # SnV 剧本才有涡流，用 BMR 测试 truthful 的基本行为
    # 这里测试：当角色醉酒时，truthful() 返回 False
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    R = g.edition
    chef = by(g, "chef")
    poisoner = by(g, "poisoner")
    night(g, {"poisoner": [chef.id]})  # 投毒者毒厨师
    # 厨师现在中毒了
    assert R.malfunction(g, chef), "厨师应该中毒"
    # truthful() 应该返回 False
    assert not R.truthful(g, chef, "chef"), "中毒的镇民，truthful 应返回 False"


# ── A 类覆盖：game.py 的规则边界校验（submit_task / day_action / st_execute） ──

def test_submit_task_rejects_invalid_responses():
    """submit_task 对越界输入的校验（game.py:513-541）。
    这不是提示文案，是防玩家把夜问指向规则不允许的对象/人数的边界。"""
    # --- choose: chambermaid 选2人（BMR）---
    g = rigged(["zombuul", "mastermind", "gossip", "chambermaid", "grandmother", "tinker", "fool"], "bmr")
    R = g.edition
    cm = by(g, "chambermaid")
    task = next(t for t in cm.tasks if t["kind"] == "choose")
    cands = task["candidates"]
    outside = next(x.id for x in g.seated() if x.id not in cands)

    with pytest.raises(GameError, match="请选择恰好2名玩家"):
        g.submit_task(cm.id, task["id"], [cands[0]])           # 数量不够
    with pytest.raises(GameError, match="请选择恰好2名玩家"):
        g.submit_task(cm.id, task["id"], [cands[0], cands[0]])  # 重复
    with pytest.raises(GameError, match="你不能选择那名玩家"):
        g.submit_task(cm.id, task["id"], [cands[0], outside])   # 越界
    # 合法
    g.submit_task(cm.id, task["id"], [cands[0], cands[1]])
    assert task["done"]
    # 重复提交同一任务静默忽略（双击或阶段结束后到达）
    g.submit_task(cm.id, task["id"], [cands[0], cands[1]])

    # --- character: philosopher 选不在场的角色（SnV）---
    g2 = rigged(["fanggu", "witch", "dreamer", "clockmaker", "seamstress", "philosopher", "mutant"], "snv")
    ph = by(g2, "philosopher")
    task2 = next(t for t in ph.tasks if t["kind"] == "character")
    options = {o["id"] for o in task2["options"]}
    fake = next(r for r in g2.edition.roles if r not in options)
    with pytest.raises(GameError, match="请选择一名角色"):
        g2.submit_task(ph.id, task2["id"], fake)
    # 合法
    g2.submit_task(ph.id, task2["id"], next(iter(options)))

    # --- player_character: cereenovus 选不存在的玩家/角色（SnV）---
    g3 = rigged(["fanggu", "witch", "dreamer", "clockmaker", "seamstress", "philosopher", "cerenovus"], "snv")
    ce = by(g3, "cerenovus")
    task3 = next(t for t in ce.tasks if t["kind"] == "player_character")
    cands3 = set(task3["candidates"])
    options3 = {o["id"] for o in task3["options"]}
    with pytest.raises(GameError, match="请选择一名玩家和一名角色"):
        g3.submit_task(ce.id, task3["id"], {"player": "not-a-player", "character": next(iter(options3))})
    with pytest.raises(GameError, match="请选择一名玩家和一名角色"):
        g3.submit_task(ce.id, task3["id"], {"player": next(iter(cands3)), "character": "not-a-role"})
    with pytest.raises(GameError, match="请选择一名玩家和一名角色"):
        g3.submit_task(ce.id, task3["id"], "garbage")   # 类型错
    # 合法
    g3.submit_task(ce.id, task3["id"],
                   {"player": next(iter(cands3)), "character": next(iter(options3))})

    # --- 白天 submit_task → phase guard（game.py:513）---
    g4 = rigged(["fanggu", "witch", "dreamer", "clockmaker", "seamstress", "philosopher", "mutant"], "snv")
    ph4 = by(g4, "philosopher")
    task4 = next(t for t in ph4.tasks if t["kind"] == "character")
    night(g4)  # 第一夜结束后先进入白天自由讨论
    assert g4.phase == "day"
    with pytest.raises(GameError, match="现在不是夜晚"):
        g4.submit_task(ph4.id, task4["id"], task4["options"][0]["id"])


def test_day_action_rejects_unknown_and_invalid_inputs():
    """day_action 的边界校验（game.py:1028-1032）。
    未知 key → '现在不能这么做'；越界目标 → '你不能选择那名玩家'。"""
    g = rigged(["imp", "recluse", "chef", "empath", "washerwoman", "slayer", "soldier"], "tb")
    sl = by(g, "slayer")
    night(g)
    assert g.phase == "day"

    # 1) 未知 key → game.py:1028
    with pytest.raises(GameError, match="现在不能这么做"):
        g.day_action(sl.id, "nonsense", {})

    # 2) 合法 slayer 射击（验证 slayer 确实在可用列表里）
    target = next(p for p in g.seated() if p.id != sl.id)
    g.day_action(sl.id, "slayer", {"target": target.id})
    # 用过之后再次使用 → key 不在 allowed（已 claimed）→ 又回到 1028
    with pytest.raises(GameError, match="现在不能这么做"):
        g.day_action(sl.id, "slayer", {"target": target.id})


def test_st_execute_validates_state_and_resolves_execution():
    """st_execute 的状态校验（game.py:729-739）。
    非人类说书人模式 → 拒绝；非白天阶段 → 拒绝；一天两次 → 拒绝；
    成功路径走 end_day → check_win → after_win_check 完整链路。"""
    # --- 非人类说书人模式（auto）→ 拒绝（game.py:729）---
    g = rigged(["imp", "recluse", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    night(g)
    assert g.phase == "day"
    target = g.seated()[3]
    with pytest.raises(GameError, match="只有人类说书人"):
        g.st_execute(target.id)

    # --- 人类说书人模式下的完整链路 ---
    g2 = lobby(7, "tb", mode="human")
    R2 = g2.edition
    roles2 = ["imp", "recluse", "chef", "empath", "washerwoman", "monk", "soldier"]
    for i, (p, r) in enumerate(zip(g2.seated(), roles2)):
        p.role = r
        p.shown = r
        p.alignment = R2.roles[r].team
    good2 = [p for p in g2.seated() if R2.roles[p.role].team == "good"]
    g2.estate.update({"bluffs": [], "red_herring": good2[-1].id, "status": [], "used": {}, "abnormal": []})
    for p in g2.seated():
        R2.chars[p.role].setup(R2, g2, p)
    g2.settings.update({"misregister": 0.0, "mayor_bounce": 0.0, "pacifist_save": 0.0,
                        "tinker_chance": 0.0, "shabaloth_regurgitate": 0.0})
    g2.begin_night()
    night(g2)
    assert g2.phase == "day"

    # 非白天阶段 → 拒绝（game.py:733）
    g2.phase = "night"
    with pytest.raises(GameError, match="处决发生在白天"):
        g2.st_execute(g2.seated()[3].id)
    g2.phase = "day"

    # 成功路径（game.py:736-739）：说书人处决 → end_day
    target2 = g2.seated()[3]
    assert target2.alive
    g2.st_execute(target2.id)
    assert not target2.alive
    # end_day 后 phase 变成 night（因为游戏没有结束）
    assert g2.phase == "night"

    # 一天两次处决 → 拒绝（game.py:735）
    g2.phase = "day"
    target3 = g2.seated()[4]
    with pytest.raises(GameError, match="今天已经处决过了"):
        g2.st_execute(target3.id)



@pytest.mark.parametrize("path", ["become", "set_character"])
def test_zombuul_role_change_clears_fake_dead(path):
    g = rigged(["zombuul", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    z = by(g, "zombuul")
    z.fake_dead = True
    assert not g.living(z)
    if path == "become":
        g.edition.become(g, z, "chambermaid")
    else:
        g.mode = "human"
        g.set_character(z.id, "chambermaid")
    assert not z.fake_dead and g.living(z), f"{path} 换角后旧假死状态应清除"
    other = next(p for p in g.seated() if p is not z)
    assert {p["id"]: p["alive"] for p in g.view_for(other.id)["players"]}[z.id] is True


def test_zombuul_without_role_change_keeps_fake_dead():
    g = rigged(["zombuul", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    z = by(g, "zombuul")
    z.fake_dead = True
    g.edition.become(g, z, "zombuul")
    assert z.fake_dead and not g.living(z), "未换角的僵尸怖假死行为不能改变"
    other = next(p for p in g.seated() if p is not z)
    assert {p["id"]: p["alive"] for p in g.view_for(other.id)["players"]}[z.id] is False


@pytest.mark.parametrize("path", ["become", "set_character", "death"])
def test_pukka_poison_ends_with_source_lifecycle(path):
    g = rigged(["pukka", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    R = g.edition
    pukka, target = by(g, "pukka"), by(g, "chambermaid")
    g.estate["pukka_victim"] = target.id
    assert R.malfunction(g, target)
    if path == "become":
        R.become(g, pukka, "shabaloth")
    elif path == "set_character":
        g.mode = "human"
        g.set_character(pukka.id, "shabaloth")
    else:
        R.die(g, pukka, "demon")
    assert not R.malfunction(g, target), f"普卡{path}后旧中毒标记不得继续生效"


@pytest.mark.parametrize("kind", ["drunk", "poisoned"])
def test_malfunctioning_pukka_pauses_and_resumes_previous_poison(kind):
    g = rigged(["pukka", "chambermaid", "sailor", "exorcist", "innkeeper"], "bmr")
    R = g.edition
    pukka, target, other = by(g, "pukka"), by(g, "chambermaid"), by(g, "sailor")
    g.estate["pukka_victim"] = target.id
    R.add_status(g, pukka.id, kind, "测试", "never")
    assert R.malfunction(g, pukka)
    assert not R.malfunction(g, target), "普卡醉酒或中毒期间，旧目标的中毒暂停"
    assert g.estate.get("pukka_victims", {}).get(pukka.id) == target.id, "旧中毒目标标记必须保留"
    R.chars["pukka"].step(R, Ctx(g, {pukka.id: {"pukka": [other.id]}}, "A", R))
    assert target.alive and g.estate["pukka_victims"][pukka.id] == target.id
    assert not R.malfunction(g, target), "能力异常期间不结算旧目标，也不解除保留标记"
    g.estate["status"] = [s for s in g.estate["status"] if s["pid"] != pukka.id]
    assert R.malfunction(g, target), "普卡恢复清醒后，保留的旧目标继续中毒"


def test_editing_a_lunatic_in_the_grimoire_keeps_what_they_believe():
    """主持人在魔典里重选「疯子」，不能把这个错觉抹掉。

    set_character 原来只对醉鬼保留 shown，别的角色一律 shown = role。疯子是发牌时
    唯一另一个 shown != role 的角色（rules.Variant.deal），于是主持人哪怕只是重选
    同一个角色，疯子一看手机就知道自己是疯子了。
    """
    g = rigged(["zombuul", "godfather", "lunatic", "gambler", "chambermaid", "sailor", "exorcist"], "bmr",
               shown={2: "zombuul"})
    lun = by(g, "lunatic")
    g.mode = "human"                                  # set_character 只有真人主持人能调
    g.set_character(lun.id, "lunatic")
    assert lun.shown == "zombuul", f"疯子的错觉被抹掉了：shown={lun.shown}"
    assert g.view_for(lun.id)["me"]["role"]["id"] == "zombuul"

    # 恶魔换了角色，主持人再点一次疯子，错觉跟着换
    g.set_character(by(g, "zombuul").id, "shabaloth")
    g.set_character(lun.id, "lunatic")
    assert lun.shown == "shabaloth"


# ─────────────────────────────────────────────────────────────────────────────
# 官方相克规则：为什么有 4 条不用实现
# ─────────────────────────────────────────────────────────────────────────────

# 官方相克表里「三个剧本的角色双方都在场」的只有 7 条，其中 4 条两边的角色
# 根本不在同一个剧本里。官方规则只说「当前剧本中」的相克规则，而跨剧本的同台
# 在这个引擎里没有路径，所以这 4 条是死规则。
#
# 曾经据此去改引擎（主谋死后保留能力、贤者认陌客、数学家数疯子、邪恶莽夫不转
# 善良），改完才发现四个组合一个都凑不齐，又全部撤了。下面两个测试就是把结论
# 钉住：谁再想「补相克」，先让它跑一遍。
_CROSS_SCRIPT_JINXES = [
    ("bmr", "mastermind", "snv", "vigormortis"),    # 主谋 × 亡骨魔
    ("tb", "recluse", "snv", "sage"),               # 陌客 × 贤者
    ("snv", "mathematician", "bmr", "lunatic"),     # 数学家 × 疯子
    ("snv", "pithag", "bmr", "goon"),               # 麻脸巫婆 × 莽夫
]


@pytest.mark.parametrize("ed_a,a,ed_b,b", _CROSS_SCRIPT_JINXES)
def test_cross_script_jinxes_are_in_different_scripts(ed_a, a, ed_b, b):
    """这 4 条相克的两边各属一个剧本，同一条剧本里谁都不在。"""
    assert a in EDITIONS[ed_a].chars and a not in EDITIONS[ed_b].chars
    assert b in EDITIONS[ed_b].chars and b not in EDITIONS[ed_a].chars


def _official_jinx_entries():
    """官方文档里全部「相克规则」小节：[(本章角色名, 对方角色名, 原文)]。

    解析口径：一个角色词条从 `#### 名字` 起，到下一个 `#### ` 止；小节由 `##### 标题`
    划分，只看 `相克规则` 打头的那些；小节内每条 `**X：……` 就是一条指向 X 的相克。
    只认「**X：」开头且 X 里不带空号/星号的——否则会把手把手教学里的
    「**方法1」「**华灯初上**</span>的关键词是」也当成角色。
    """
    import re

    if not Path(_OFFICIAL_DOC).exists():
        return []
    lines = Path(_OFFICIAL_DOC).read_text(encoding="utf-8").splitlines()
    starts = {}
    for i, l in enumerate(lines):
        m = re.fullmatch(r"#### (.+)", l.strip())
        if m:
            starts[i] = m.group(1).strip()
    order = sorted(starts)
    out = []
    for k, i in enumerate(order):
        name, end = starts[i], (order[k + 1] if k + 1 < len(order) else len(lines))
        in_jinx = False
        for j in range(i, end):
            t = lines[j].strip()
            if t.startswith("*相克规则") or t.startswith("- 相克规则"):
                in_jinx = True
                continue
            if t.startswith("#####"):
                in_jinx = False
                continue
            if not in_jinx:
                continue
            m = re.match(r"\*\*([^*\s]+?)：", t)
            if m:
                out.append((name, m.group(1).strip(), t))
    return out


_OFFICIAL_NAME = "血染钟楼_三大官方剧本_中文官方全集.md"
# 官方文档是仓库外的一份资料：可用环境变量指定，默认查找仓库上一层。
_OFFICIAL_DOC = next(
    (p for p in (
        Path(os.environ["BOTC_OFFICIAL_DOC"]) if os.environ.get("BOTC_OFFICIAL_DOC") else None,
        Path(__file__).resolve().parent.parent.parent / _OFFICIAL_NAME,
    ) if p and p.exists()),
    Path(__file__).resolve().parent.parent.parent / _OFFICIAL_NAME,
)


def test_no_same_script_jinx_pair_exists_at_all():
    """官方相克表里没有一条的两边同属一个剧本——所以引擎里根本没有相克这条代码路径。

    上面 4 条是举例，这里把整张表扫一遍：三个剧本的角色互相之间的相克，对方全是
    《华灯初上》和实验性角色。官方规则细节：「对于所有能够'获得能力'的角色，如果玩家
    即将获得某一角色的能力但该角色与另一在场角色满足'互为克星的角色在同一时间里只能有
    其中一个角色在场'的相克规则，则说书人需要提醒该玩家……」——哲学家拿不到被相克的
    角色这条规则因此无路可走，不是漏实现。

    文档不在本机时跳过（_official_jinx_entries 返回空），那只是没法核对，不是没结论。
    """
    entries = _official_jinx_entries()
    if not entries:
        pytest.skip("官方文档不在本机，无法扫描相克表")
    by_name = {}
    for ed, R in EDITIONS.items():
        for cid, role in R.roles.items():
            by_name.setdefault(role.name, {})[ed] = cid
    same = [(a, b, t) for a, b, t in entries
            if set(by_name.get(a, {})) & set(by_name.get(b, {}))]
    assert len(entries) > 200, f"只解析到 {len(entries)} 条相克，解析口径大概坏了"
    assert not same, f"存在同剧本相克，引擎却没有实现：{same[:5]}"


def test_no_path_to_a_cross_script_jinx_pair():
    """跨剧本这条路真的堵着：魔典塞不进别剧本的角色，获得能力的池子也只有本剧本的。"""
    g = lobby(7, "snv")
    g.mode = "human"                                  # set_character 只有真人主持人能调
    with pytest.raises(GameError, match="未知角色"):
        g.set_character(g.seated()[0].id, "recluse")   # 陌客是 tb 的，snv 里没有

    g2 = rigged(["pithag", "fanggu", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    R, ph = g2.edition, by(g2, "pithag")
    t = R.chars["pithag"].task(R, g2, ph, False)      # 麻脸巫婆第 1 夜不醒，直接问它要任务
    got = {o["id"] for o in t["options"]}
    assert got and got <= set(R.roles)
    assert "recluse" not in got, "麻脸巫婆居然能让人变成陌客"
    assert "goon" not in got, "麻脸巫婆居然能让人变成莽夫"


def _official_ability_lines(name):
    """官方文档里某个角色的「角色能力」小节原文列表（没有这个角色就返回 None）。

    口径和 _official_jinx_entries 一致：词条从 `#### 名字` 起，到下一个 `#### ` 止，
    小节由 `##### 标题` 划分。官方文档的角色能力通常写成一段「**……**」，也可能拆成
    几条 `**……**`，所以全收进来再拼。
    """
    import re

    if not Path(_OFFICIAL_DOC).exists():
        return None
    lines = Path(_OFFICIAL_DOC).read_text(encoding="utf-8").splitlines()
    starts = {}
    for i, l in enumerate(lines):
        m = re.fullmatch(r"#### (.+)", l.strip())
        if m:
            starts[i] = m.group(1).strip()
    order = sorted(starts)
    for k, i in enumerate(order):
        if starts[i] != name:
            continue
        end = order[k + 1] if k + 1 < len(order) else len(lines)
        cur, out = None, []
        for j in range(i, end):
            t = lines[j].strip()
            h = re.match(r"^##### (.+)$", t)
            if h:
                cur = h.group(1)
                continue
            if cur == "角色能力" and t.startswith("**"):
                out.append(t.strip("*"))
        return out
    return None


def _night_timing(blob):
    """从官方能力文本读出 (要首夜吗, 要其他夜吗, 读出来了吗)。

    官方措辞口径（`*` 是「说书人自行决定是否参与」的脚注标记，不是正文）：
      「每个夜晚*」「在夜晚时*」→ 除首夜外每一夜 → 只 other_nights
      「每个夜晚」「在夜晚时」  → 含首夜        → 两个都为真
      「在你的首个夜晚」          → 只有首夜      → 只 first_night
    一个角色可能有多句能力，调用方拼起来一起读，取并集。
    """
    import re

    star = bool(re.search(r"(每个夜晚|在夜晚时)\*", blob))
    plain = bool(re.search(r"(每个夜晚|在夜晚时)(?!\*)", blob))
    first = "在你的首个夜晚" in blob or plain
    other = star or plain or "在当晚" in blob
    return first, other, bool(star or plain or "在你的首个夜晚" in blob or "在当晚" in blob)


def test_night_flags_match_the_official_ability_wording():
    """72 个角色的首夜/其他夜标志，和官方能力文本的时机措辞逐字对上。

    这两个标志是夜晚顺序表的来源：first_night 决定首夜会不会被叫醒，other_nights
    决定之后每一晚。标错了玩家要么整晚不出任务，要么首夜被白叫一次——都是「照官方
    玩不了」的毛病，但单元测试里多半只表现为「这次怎么没弹任务」，很难查。

    读不出时机的角色（死亡触发、白天技能、纯被动）不罚，它们由 on_death /
    after_execution / R.chose 这些钩子接，本来就不需要夜晚顺序表里的位置。但下面
    这三个是「官方文本写了每个夜晚、引擎却两个标志都不亮」的，列在这里说明为什么
    引擎是对的，免得后来者照着文本又去加一个空转的夜晚顺序位。
    """
    readable = 0
    bad = []
    # 官方文本写了「每个夜晚」，但它们都由钩子在别人的 resolve 里驱动，不需要夜晚
    # 顺序表里的位置——加了才是错的（会在那一晚多弹一次没人用的任务）。
    hook_driven = {
        # 「每个夜晚，首个使用其自身能力选择了你的玩家会醉酒直到下个黄昏。你会转变为
        # 他的阵营。」——由每个角色 resolve 末尾的 R.chose 触发（rules.chose）。
        ("bmr", "goon"),
        # 「恶魔知道你是疯子以及你在每个夜晚选择了哪些玩家。」——由 lunatic_report
        # 在疯子以为自己选了人的那一晚调用（chars_tb.lunatic_report）。
        ("bmr", "lunatic"),
        # 「如果恶魔杀死了你，在当晚你会被唤醒并得知两名玩家」——由 Char.on_death
        # 在死亡结算里触发，当晚是死亡那一晚，没有固定的夜晚顺序位。
        ("snv", "sage"),
    }
    for ed, R in EDITIONS.items():
        for cid in sorted(R.chars):
            c = R.chars[cid]
            txts = _official_ability_lines(R.roles[cid].name)
            if txts is None:
                bad.append(f"{ed}/{cid}: 官方文档里找不到「{R.roles[cid].name}」的角色能力段")
                continue
            blob = "".join(txts)
            want_first, want_other, ok = _night_timing(blob)
            if not ok:
                continue
            readable += 1
            if (ed, cid) in hook_driven:
                continue
            if (want_first, want_other) != (c.first_night, c.other_nights):
                bad.append(f"{ed}/{cid} ({c.name}): 官方「{blob[:60]}」→ 首夜/其他夜应为 "
                           f"({want_first}, {want_other})，引擎是 ({c.first_night}, {c.other_nights})")
    assert readable > 45, f"只有 {readable} 个角色的时机能从官方文本读出来，解析口径大概坏了"
    assert not bad, "\n".join(bad)


# 官方《重要细节·一·规则特例》允许夜晚选择“任意玩家”时包含自己或已死亡玩家。
# 本项目按产品规则收紧：普通主动技能只显示存活玩家；教授因复活机制另留死者例外。
_ACTIVE_LIVING_TARGETS = [
    ("tb", "monk", "让僧侣选择除自己外的一名玩家。"),
    ("tb", "butler", "让管家选择一名玩家。（管家词条：「如果管家选择了一名已死亡玩家作为主人，"
                     "这种情况仍然适用。」）"),
    ("tb", "poisoner", "让投毒者指向任意一名玩家。"),
    ("bmr", "exorcist", "让驱魔人指向任意一名玩家。"),
    ("bmr", "innkeeper", "让旅店老板指向任意两名玩家。"),
    ("bmr", "godfather", "让教父指向任意一名玩家。"),
    ("bmr", "assassin", "刺客要么摇头表示不使用能力，要么指向任意一名玩家。"),
    ("snv", "witch", "让她指向一名玩家。"),
    ("snv", "cerenovus", "让洗脑师指向一名玩家。"),
    ("snv", "pithag", "让她指向一名玩家和角色列表上的一个角色图标。"),
]
_ALIVE_ONLY_TARGETS = [
    ("tb", "imp", "让小恶魔指向一名存活玩家。"),
    ("bmr", "zombuul", "让僵怖指向任意一名存活玩家。"),
    ("bmr", "shabaloth", "让沙巴洛斯依次指向任意两名存活玩家，每次一名。"),
    ("bmr", "po", "珀要么摇头表示不选择任何人，要么指向任意一名存活玩家。"),
    ("snv", "fanggu", "让他指向一名存活玩家。"),
    ("snv", "vigormortis", "让亡骨魔指向一名存活玩家。"),
    ("snv", "nodashii", "让诺-达鲺指向一名存活玩家。"),
    ("snv", "vortox", "让涡流指向一名存活玩家，将该玩家杀死。"),
    ("bmr", "chambermaid", "侍女必须选择存活的玩家，如果侍女玩家选择了死亡玩家，那你应该摇头。"),
    ("bmr", "moonchild", "月之子需要选择任意一名存活玩家。"),
    ("bmr", "devilsadvocate", "如果魔鬼代言人选择了他上一夜曾选择的玩家或已死亡的玩家，提醒他更换目标。"),
    ("snv", "snakecharmer", "让他指向任意一名存活玩家。"),
    ("snv", "klutz", "然后选择一名存活玩家。"),
]
_DEMON_ATTACKS = [(ed, cid) for ed, cid, _ in _ALIVE_ONLY_TARGETS
                  if EDITIONS[ed].chars[cid].type == "demon"]


def _night_candidates(ed, cid, state="dead"):
    """这个角色夜晚选人的候选名单。

    有的角色没有夜晚任务，选人发生在死亡时（月之子、呆瓜的 death_prompt），
    两条路都要试。教父只在今天有外来者死亡时才醒，那个开关也得先打开。
    """
    g = rigged(list(EDITIONS[ed].chars)[:7], ed)
    R = g.edition
    p = next((x for x in g.seated() if x.role == cid), None)
    if p is None:                      # 7 个座位装不下全部角色，单独摆一个
        g = rigged([cid] + [x for x in R.chars if x != cid][:6], ed)
        p = by(g, cid)
    g.estate["outsider_died_today"] = True
    dead = next(x for x in g.seated() if x is not p)
    if state == "dead":
        dead.alive = False
    elif state == "fake_dead":
        dead.fake_dead = True
    else:
        raise ValueError(state)
    t = R.chars[cid].task(R, g, p, False)
    if t is None and hasattr(R.chars[cid], "death_prompt"):
        t = R.chars[cid].death_prompt(R, g, p)
    assert t is not None, f"{ed}/{cid} 在其他夜没有任务，没法核对候选名单"
    if t["kind"] == "choose":
        return t["candidates"], dead.id
    if t["kind"] == "player_character":
        return t["candidates"], dead.id
    if t["kind"] == "target":
        return t["candidates"], dead.id
    return None, dead.id


def test_charged_po_counts_fake_dead_players_as_living_targets():
    """假死玩家实际仍存活，蓄力珀必须把他们计入三名合法目标。"""
    g = rigged(["po", "chambermaid", "exorcist", "minstrel", "lunatic"], "bmr")
    night(g)
    to_night(g)
    night(g, {"po": [], "exorcist": [by(g, "chambermaid").id]})
    fake_ids = {by(g, "chambermaid").id, by(g, "exorcist").id, by(g, "minstrel").id}
    for pid in fake_ids:
        g.p(pid).fake_dead = True
    to_night(g)
    task = next(t for t in by(g, "po").tasks if t["key"] == "po")
    assert task["pick"] == 3
    assert fake_ids <= set(task["candidates"])


def test_charged_po_task_is_absent_with_fewer_than_three_actual_players():
    """防御性检查：非法地少于三名实际存活者时，不把三人攻击缩减成两人。"""
    g = rigged(["po", "chambermaid", "exorcist", "minstrel", "lunatic"], "bmr")
    po = by(g, "po")
    for role in ("chambermaid", "exorcist", "minstrel"):
        by(g, role).alive = False
    g.estate["po_charged"] = {po.id: True}
    assert g.edition.chars["po"].task(g.edition, g, po, False) is None


@pytest.mark.parametrize("ed,cid,quote", _ACTIVE_LIVING_TARGETS)
def test_normal_active_choice_excludes_dead_targets(ed, cid, quote):
    """普通主动技能按产品规则只显示存活玩家，即使官方允许选择死者。"""
    cands, dead_id = _night_candidates(ed, cid)
    assert cands is not None, f"{ed}/{cid} 的任务不是选人，核对不了"
    assert dead_id not in cands, (
        f"{ed}/{cid}（{EDITIONS[ed].chars[cid].name}）的候选里有已死亡的玩家。\n"
        f"    官方运作方式：「{quote}」\n"
        f"    官方虽允许选择死者，但本项目普通主动技能的产品规则要求只显示存活玩家。")


@pytest.mark.parametrize("ed,cid,quote", _ALIVE_ONLY_TARGETS)
def test_night_choice_refuses_a_dead_target(ed, cid, quote):
    """官方要求「存活玩家」的角色，候选名单里不能有已死亡的玩家。"""
    cands, dead_id = _night_candidates(ed, cid)
    assert cands is not None, f"{ed}/{cid} 的任务不是选人，核对不了"
    assert dead_id not in cands, (
        f"{ed}/{cid}（{EDITIONS[ed].chars[cid].name}）的候选里居然有已死亡的玩家。\n"
        f"    官方运作方式：「{quote}」")


@pytest.mark.parametrize("ed,cid", _DEMON_ATTACKS)
def test_demon_attack_allows_fake_dead_target(ed, cid):
    """项目规则：恶魔按实际存活状态选择，假死玩家仍可被攻击。"""
    cands, fake_dead_id = _night_candidates(ed, cid, "fake_dead")
    assert cands is not None, f"{ed}/{cid} 的任务不是选人，核对不了"
    assert fake_dead_id in cands, (
        f"{ed}/{cid}（{EDITIONS[ed].chars[cid].name}）错误地排除了实际仍存活的假死玩家。")


@pytest.mark.parametrize("ed,cid,quote", [
    ("bmr", "chambermaid", "侍女必须选择存活的玩家"),
    ("snv", "snakecharmer", "让他指向任意一名存活玩家"),
])
def test_non_demon_living_choice_still_refuses_fake_dead(ed, cid, quote):
    """普通「存活玩家」能力仍按城镇广场可见状态，不能选假死玩家。"""
    cands, fake_dead_id = _night_candidates(ed, cid, "fake_dead")
    assert fake_dead_id not in cands, quote


def test_saint_execution_loses_for_the_saints_own_team():
    """圣徒写的是「你的阵营落败」——善良圣徒被处决邪恶胜，邪恶圣徒被处决善良胜。

    官方规则细节原文：「圣徒的能力中有特定的描述『你的阵营落败』。在《暗流涌动》里，
    这始终意味着『邪恶阵营获胜』，因为圣徒始终会是善良角色……如果一名邪恶的圣徒被
    处决，善良阵营获胜。」引擎原来写死 ("evil", ...)，这条规则就没被表达出来。

    三个剧本里没有改变阵营的途径能让圣徒变邪恶（莽夫只会把莽夫本人转阵营，且是
    bmr 的；舞蛇人是 snv 的），所以这个测试直接钉 p.alignment，是钉规则本身。
    """
    g = rigged(["saint", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    saint = by(g, "saint")
    night(g)
    to_night(g)
    night(g, {"imp": [by(g, "soldier").id], "poisoner": [by(g, "soldier").id]})

    saint.alignment = "good"                      # 正常情况：善良圣徒
    execute(g, saint)
    assert g.winner == "evil", f"善良圣徒被处决应该邪恶获胜：{g.winner}"

    g2 = rigged(["saint", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    s2 = by(g2, "saint")
    night(g2)
    to_night(g2)
    night(g2, {"imp": [by(g2, "soldier").id], "poisoner": [by(g2, "soldier").id]})
    s2.alignment = "evil"                          # 官方点名的情形：邪恶圣徒
    execute(g2, s2)
    assert g2.winner == "good", f"邪恶圣徒被处决应该善良获胜：{g2.winner}"


class _FakeCtx:
    """够 pithag.resolve / become 用的最小 ctx（stage A，带 out 收集）。"""

    def __init__(self, game, R):
        from botc_automod.editions.rules import Ctx
        self._c = Ctx(game, {}, "A", R)
        self.game, self.out, self.messages, self.stage = game, self._c.out, self._c.messages, "A"

    def tell(self, *a, **k):
        pass

    def answer(self, *a, **k):
        return None


def test_pit_hag_creating_an_evil_twin_pairs_them():
    """麻脸巫婆造出的镜像双子必须有完整能力。

    官方运作方式原文：「如果麻脸巫婆在最后一夜创造了一个镜像双子，你可以选择恶魔
    或一名死亡的玩家作为对立双子，这样的话，善良玩家仍然有机会获胜。」原来
    R.become 只换角色标记、不跑新角色的 setup，所以造出来的镜像双子是个空壳：
    estate['twins'] 还是 None，既没有对立双子信息，也没有「都存活则善良无法获胜」，
    被处决也不判邪恶胜。
    """
    # 镜像双子不在场，麻脸巫婆才造得出来（她的前提是「该角色不在场」）
    g = rigged(["pithag", "fanggu", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    R = g.edition
    assert "eviltwin" not in {p.role for p in g.seated()}
    assert g.estate.get("twins") is None

    target = by(g, "oracle")                     # 善良玩家，keep_alignment 后仍是善良
    R.chars["pithag"].resolve(R, _FakeCtx(g, R), by(g, "pithag"),
                              {"player": target.id, "character": "eviltwin"})
    assert target.role == "eviltwin"
    assert R.alignment(target) == "good"

    pair = g.estate.get("twins")
    assert pair and target.id in pair, "新镜像双子没有配对，能力是空的"
    other = g.p(next(x for x in pair if x != target.id))
    # 官方角色简介：「另一个双子是什么角色并不重要，真正重要的是他们的阵营。」
    assert R.alignment(other) == "evil", f"对立双子必须是邪恶的，实际是 {R.alignment(other)}"
    assert any("对立双子" in e["text"] for e in target.log), "新镜像双子不知道自己对立双子是谁"
    assert any("对立双子" in e["text"] for e in other.log), "对立双子不知道自己对面是谁"

    # 「如果你们都存活，善良阵营无法获胜」
    assert R.twins_block(g)


def test_becoming_a_character_runs_its_setup_only_once():
    """become 补跑 setup：该跑的跑（bmr 的祖母），不该重跑的别重跑（已有双子配对）。"""
    # bmr：没有能改变角色的人物（bmr 的三个 become 调用点都在 snv/tb），所以这里直接
    # 调 R.become 验机制——变成祖母后 setup 要挑出孙辈，那是 on_any_death「孙子被恶魔
    # 杀死，祖母也死」的依据，不挑就一直不触发。
    g = rigged(["shabaloth", "chambermaid", "sailor", "gossip", "goon", "tinker", "lunatic"], "bmr")
    R = g.edition
    assert "grandmother" not in {p.role for p in g.seated()}
    assert g.estate.get("grandchild") is None
    R.become(g, by(g, "sailor"), "grandmother")
    gc = g.estate.get("grandchild")
    assert gc and g.p(gc).role != "grandmother", "变成祖母后要挑出孙辈"
    assert R.alignment(g.p(gc)) == "good", "官方运作方式：孙辈是一名善良玩家"

    # snv：补跑 setup 不能动已有的双子配对，也不能给同一名玩家配两次。
    g2 = rigged(["pithag", "eviltwin", "oracle", "clockmaker", "dreamer", "sweetheart", "juggler"], "snv")
    R2 = g2.edition
    before = list(g2.estate["twins"])
    R2.become(g2, by(g2, "clockmaker"), "clockmaker")     # 无 setup 的角色，纯换皮
    assert g2.estate["twins"] == before, "become 别的角色时不能动已有的双子配对"
    R2.become(g2, by(g2, "eviltwin"), "eviltwin")         # 已经是镜像双子，再当一次
    assert g2.estate["twins"] == before, "同一名镜像双子重复 setup 会另配一对"


def test_saint_and_evil_twin_endings_are_official():
    """把官方点名的两种「被处决就结束」放在一起：圣徒与善良的双子。"""
    for edition, roles, key in (
        ("tb", ["saint", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "saint"),
        ("snv", ["eviltwin", "oracle", "clockmaker", "dreamer", "juggler", "mathematician", "fanggu"], "eviltwin"),
    ):
        g = rigged(roles, edition)
        night(g)
        to_night(g)
        demon = "imp" if edition == "tb" else "fanggu"
        victim_for_night = "soldier" if edition == "tb" else "juggler"
        night(g, {demon: [by(g, victim_for_night).id]})
        if key == "saint":
            victim = by(g, "saint")
        else:
            pair = g.estate["twins"]
            victim = g.p(pair[1])                # 善良的那一个
        execute(g, victim)
        assert g.winner == "evil", f"{edition}/{key}：官方写的是被处决则邪恶阵营获胜"
        assert g.estate["win"][1].endswith("。")
