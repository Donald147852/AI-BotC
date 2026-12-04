import pytest

from botc_automod import player_ai
from botc_automod.game import Game


@pytest.fixture()
def table():
    g = Game("TEST", edition_id="tb", seed=1)
    g.set_room("circle", seats=5)
    asker = g.join("Asker", is_host=True)
    g.claim_seat(asker.id, 0)
    target = g.join("Target")
    g.claim_seat(target.id, 1)
    other = g.join("Other")
    g.claim_seat(other.id, 2)
    asker.role = asker.shown = "chef"
    target.role = target.shown = "imp"
    other.role = other.shown = "washerwoman"
    g.phase = "night"
    g.night = 1
    return g, asker, target, other


def test_task_prompt_lists_legal_candidates_without_hidden_roles(table):
    g, asker, target, _ = table
    task = {
        "kind": "choose",
        "key": "chef",
        "title": "选择玩家",
        "text": "选择一名玩家。",
        "pick": 1,
        "candidates": [p.id for p in g.seated()],
        "allow_none": False,
    }

    system, user = player_ai.task_prompt(g, asker, task)

    assert "只返回 JSON" in system
    assert asker.name in user and target.name in user
    assert target.id in user
    assert g.edition.roles["imp"].name not in user


def test_day_prompt_describes_target_and_guesses_shapes(table):
    g, asker, _, _ = table
    g.phase = "day"
    g.day = 1
    target_action = {"kind": "target", "key": "slayer", "label": "猎手开枪"}
    guesses_action = {"kind": "guesses", "key": "juggler", "label": "发表杂耍艺人猜测"}

    system, user = player_ai.day_prompt(g, asker, target_action)
    assert "只返回 JSON" in system
    assert '{"target":"玩家ID"}' in user

    system, user = player_ai.day_prompt(g, asker, guesses_action)
    assert "只返回 JSON" in system
    assert '{"guesses":[' in user


CHOOSE_TASK = {
    "kind": "choose",
    "pick": 1,
    "candidates": ["p2"],
    "allow_none": False,
}
CHARACTER_TASK = {
    "kind": "character",
    "options": [{"id": "chef", "name": "厨师", "type": "townsfolk"}],
    "allow_none": True,
}
PLAYER_CHARACTER_TASK = {
    "kind": "player_character",
    "candidates": ["p2"],
    "options": [{"id": "chef", "name": "厨师", "type": "townsfolk"}],
    "allow_none": True,
}
DECOY_TASK = {"kind": "decoy", "options": ["是", "否"]}
BOOLEAN_TASK = {"kind": "boolean"}


@pytest.mark.parametrize("task,data,expected", [
    (CHOOSE_TASK, {"picks": ["p2"]}, (True, ["p2"])),
    (CHOOSE_TASK, {"picks": ["p2", "p2"]}, (False, None)),
    (CHOOSE_TASK, {"picks": ["outsider"]}, (False, None)),
    (CHOOSE_TASK, {"picks": []}, (False, None)),
    (CHARACTER_TASK, {"character": "chef"}, (True, "chef")),
    (CHARACTER_TASK, {"character": None}, (True, None)),
    (CHARACTER_TASK, {"character": "not-a-role"}, (False, None)),
    (PLAYER_CHARACTER_TASK, {"player": "p2", "character": "chef"},
     (True, {"player": "p2", "character": "chef"})),
    (PLAYER_CHARACTER_TASK, {"player": None, "character": None}, (True, None)),
    (PLAYER_CHARACTER_TASK, {"player": None, "character": "chef"}, (False, None)),
    (PLAYER_CHARACTER_TASK, {"player": "p2", "character": None}, (False, None)),
    (PLAYER_CHARACTER_TASK, {"player": "outsider", "character": "chef"}, (False, None)),
    (PLAYER_CHARACTER_TASK, {"player": "p2", "character": "not-a-role"}, (False, None)),
    (DECOY_TASK, {"answer": "是"}, (True, "是")),
    (DECOY_TASK, {"answer": "也许"}, (False, None)),
    (BOOLEAN_TASK, {"answer": True}, (True, True)),
    (BOOLEAN_TASK, {"answer": "true"}, (False, None)),
])
def test_validate_task(task, data, expected):
    assert player_ai.validate_task(task, data) == expected


def test_validate_task_allows_none_only_when_the_task_does():
    task = dict(CHOOSE_TASK, allow_none=True)
    assert player_ai.validate_task(task, {"picks": []}) == (True, [])
    task = dict(CHARACTER_TASK, allow_none=False)
    assert player_ai.validate_task(task, {"character": None}) == (False, None)
    task = dict(PLAYER_CHARACTER_TASK, allow_none=False)
    assert player_ai.validate_task(task, {"player": None, "character": None}) == (False, None)


def test_player_character_prompt_describes_the_none_shape(table):
    g, asker, target, _ = table
    task = dict(PLAYER_CHARACTER_TASK, candidates=[target.id], allow_none=True)

    _, user = player_ai.task_prompt(g, asker, task)

    assert '{"player":null,"character":null}' in user
    assert "允许不选择" in user


def test_validate_task_rejects_wrong_pick_count_and_non_objects():
    task = dict(CHOOSE_TASK, pick=2, candidates=["p2", "p3"])
    assert player_ai.validate_task(task, {"picks": ["p2"]}) == (False, None)
    assert player_ai.validate_task(CHOOSE_TASK, ["p2"]) == (False, None)


def test_parse_choice_accepts_json_and_rejects_other_shapes():
    assert player_ai.parse_choice('```json\n{"picks":["p2"]}\n```') == {"picks": ["p2"]}
    assert player_ai.parse_choice("not json") is None
    assert player_ai.parse_choice("[1, 2]") is None


def test_optional_day_target_prompt_and_validation_allow_none(table):
    g, asker, _, other = table
    g.phase = "day"
    action = {"kind": "target", "key": "moonchild", "candidates": [other.id], "allow_none": True}

    _, user = player_ai.day_prompt(g, asker, action)

    assert '{"target":null}' in user
    assert player_ai.validate_day(g, action, {"target": None}) == (True, {"target": None})
    assert player_ai.validate_day(g, dict(action, allow_none=False), {"target": None})[0] is False


def test_validate_day_accepts_legal_target_and_three_guesses(table):
    g, _, target, _ = table
    target_action = {"kind": "target", "key": "slayer"}
    guesses_action = {"kind": "guesses", "key": "juggler"}
    assert player_ai.validate_day(g, target_action, {"target": target.id}) == (True, {"target": target.id})
    data = {"guesses": [{"player": target.id, "character": "chef"}] * 3}
    assert player_ai.validate_day(g, guesses_action, data) == (True, data)


def test_validate_day_rejects_unknown_player_role_and_wrong_count(table):
    g, _, target, _ = table
    target_action = {"kind": "target", "key": "slayer"}
    guesses_action = {"kind": "guesses", "key": "juggler"}
    assert player_ai.validate_day(g, target_action, {"target": "outsider"})[0] is False
    assert player_ai.validate_day(g, guesses_action, {"guesses": []})[0] is False
    bad = {"guesses": [{"player": target.id, "character": "not-a-role"}] * 3}
    assert player_ai.validate_day(g, guesses_action, bad)[0] is False


def test_validate_day_respects_explicit_target_candidates(table):
    g, _, _, other = table
    action = {"kind": "target", "key": "moonchild", "candidates": [other.id]}
    assert player_ai.validate_day(g, action, {"target": "outsider"})[0] is False
    assert player_ai.validate_day(g, action, {"target": other.id}) == (True, {"target": other.id})
