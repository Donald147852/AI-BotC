"""主动技能统一放弃与存活候选的规则回归。"""

import random

import pytest
from test_editions import answer, by, night, rigged, to_night
from test_frontend_contract import every_role

from botc_automod.editions import EDITIONS
from botc_automod.editions.rules import choose, choose_character, choose_player_character
from botc_automod.game import Game


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_normal_active_night_choices_exclude_dead_players(edition):
    """普通主动技能不能选择死者；教授的死目标复活例外另测。"""
    R = EDITIONS[edition]
    for rid, roles in every_role(edition):
        g = rigged(roles, edition)
        me = g.seated()[0]
        dead = g.seated()[-1]
        g.kill(dead.id, "demon")
        for first in (True, False):
            for task in R.night_tasks(g, me, first):
                if task["kind"] not in ("choose", "player_character") or task["key"] == "professor":
                    continue
                assert dead.id not in task["candidates"], (
                    f"{edition}/{rid}/{task['key']} 仍允许选择已死亡的 {dead.name}"
                )


def test_professor_can_still_choose_dead_players():
    """教授必须能选择死者，否则复活能力无法生效。"""
    g = rigged(
        ["professor", "zombuul", "sailor", "chambermaid", "gambler", "innkeeper", "exorcist"],
        "bmr",
    )
    professor = by(g, "professor")
    dead = by(g, "sailor")
    g.kill(dead.id, "demon")
    task = next(t for t in g.edition.night_tasks(g, professor, False) if t["key"] == "professor")
    assert dead.id in task["candidates"]


def test_professor_is_not_woken_when_death_is_not_possible():
    """没人死亡，且教授之前没有可能致死的角色时，不应弹出无用任务。"""
    g = rigged(
        ["professor", "sailor", "chambermaid", "exorcist", "innkeeper", "courtier", "devilsadvocate"],
        "bmr",
    )
    professor = by(g, "professor")
    assert all(t["key"] != "professor" for t in g.edition.night_tasks(g, professor, False))


def test_professor_is_woken_for_already_dead_players_without_a_killer():
    """已有死者时，即使场上没有潜在杀手，教授也应获得复活任务。"""
    g = rigged(
        ["professor", "sailor", "chambermaid", "exorcist", "innkeeper", "courtier", "devilsadvocate"],
        "bmr",
    )
    professor = by(g, "professor")
    g.kill(by(g, "sailor").id, "demon")
    assert any(t["key"] == "professor" for t in g.edition.night_tasks(g, professor, False))


def test_professor_is_woken_when_an_earlier_character_may_kill():
    """当晚可能有角色杀人时，教授保留复活当夜死者的机会。"""
    g = rigged(["professor", "po", "sailor", "chambermaid", "exorcist", "innkeeper", "courtier"], "bmr")
    professor = by(g, "professor")
    assert any(t["key"] == "professor" for t in g.edition.night_tasks(g, professor, False))


def test_professor_can_revive_a_player_killed_earlier_the_same_night():
    """教授在恶魔之后行动，应能复活同一夜刚被杀的镇民。"""
    g = rigged(["professor", "po", "sailor", "chambermaid", "exorcist", "innkeeper", "tinker"], "bmr")
    victim = by(g, "chambermaid")
    night(g, {"professor": [victim.id], "po": [victim.id], "exorcist": [],
              "innkeeper": []})
    assert victim.alive


def test_used_professor_is_not_woken_even_when_death_is_possible():
    g = rigged(["professor", "po", "sailor", "chambermaid", "exorcist", "innkeeper", "courtier"], "bmr")
    professor = by(g, "professor")
    g.edition.use(g, professor, "professor")
    assert all(t["key"] != "professor" for t in g.edition.night_tasks(g, professor, False))


def test_active_task_builders_default_to_allow_none():
    role = EDITIONS["tb"].roles["chef"]
    assert choose("chef", "厨师", "选择", 1, ["p1"])["allow_none"] is True
    assert choose_character("courtier", "侍臣", "选择", [role])["allow_none"] is True
    assert choose_player_character("gambler", "赌徒", "选择", ["p1"], [role])["allow_none"] is True


def test_player_character_task_can_be_passed():
    g = rigged(
        ["gambler", "zombuul", "sailor", "chambermaid", "professor", "innkeeper", "exorcist"],
        "bmr",
    )
    gambler = by(g, "gambler")
    task = next(t for t in g.edition.night_tasks(g, gambler, False) if t["kind"] == "player_character")
    task.update({"id": "t1", "done": False, "response": None})
    gambler.tasks = [task]
    g.submit_task(gambler.id, task["id"], None)
    assert task["done"]
    assert task["response"] is None


def test_optional_choice_is_not_shrunk_when_candidates_are_few():
    task = choose("chef", "厨师", "选择两名", 2, ["p1"], allow_none=True)
    assert Game._fits(task)
    assert task["pick"] == 2


def test_ravenkeeper_can_pass_death_ability_without_crashing():
    """守鸦人虽然死亡触发，但也可以放弃；空答案应安全结束。"""
    g = rigged(["ravenkeeper", "empath", "monk", "washerwoman", "soldier", "poisoner", "imp"], "tb")
    ravenkeeper = by(g, "ravenkeeper")
    night(g)
    to_night(g)
    answer(g, random.Random(0), {"imp": [ravenkeeper.id]})
    g.advance()
    task = next(t for t in ravenkeeper.tasks if t["key"] == "ravenkeeper")
    g.submit_task(ravenkeeper.id, task["id"], [])
    g.advance()
    assert not ravenkeeper.alive


@pytest.mark.parametrize("edition,role", [("bmr", "moonchild"), ("snv", "klutz")])
def test_death_target_ability_can_be_passed(edition, role):
    """月之子与呆瓜死亡后仍可放弃目标，不能被迫选人。"""
    roster = ["moonchild", "zombuul", "sailor", "chambermaid", "gambler", "innkeeper", "exorcist"] \
        if edition == "bmr" else ["klutz", "fanggu", "oracle", "clockmaker", "dreamer", "juggler", "witch"]
    g = rigged(roster, edition)
    actor = by(g, role)
    actor.alive = False
    g.phase = "day"
    g.estate["death_prompts"] = [actor.id]
    if role == "moonchild":
        g.estate["moonchild_active"] = {actor.id: True}

    g.day_action(actor.id, role, {"target": None})

    assert actor.id not in g.estate["death_prompts"]
    assert not g.estate.get("moonchild_target")
    assert g.winner is None


def test_optional_player_character_with_no_candidates_is_kept():
    role = EDITIONS["tb"].roles["chef"]
    task = choose_player_character("gambler", "赌徒", "选择", [], [role], allow_none=True)
    assert Game._fits(task)
