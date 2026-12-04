import asyncio
import json
import threading

import pytest

from botc_automod import agents, server
from botc_automod.game import Game


async def noop_async(*args, **kwargs):
    pass


class FakeChat:
    def __init__(self, text):
        self.text = text
        self.calls = 0

    def chat(self, system, user, history=None):
        self.calls += 1
        return self.text


@pytest.fixture()
def decision_env(monkeypatch):
    monkeypatch.setattr(server, "games", {})
    monkeypatch.setattr(server, "_decisions", {"loop": None, "sem": None, "tasks": {}}, raising=False)
    monkeypatch.setattr(server, "broadcast", noop_async)
    monkeypatch.setattr(server, "CHAT", None)
    return monkeypatch


def make_game(n=5):
    g = Game("TEST", edition_id="tb", seed=1)
    g.set_room("circle", seats=n)
    players = []
    for i in range(n):
        p = g.join(f"P{i}", is_host=i == 0)
        g.claim_seat(p.id, i)
        p.role = p.shown = "chef"
        p.alignment = "good"
        players.append(p)
    g.phase = "night"
    g.night = 1
    return g, players


def night_case():
    g, players = make_game()
    p, target = players[0], players[1]
    task = {
        "id": "t1",
        "kind": "choose",
        "key": "chef",
        "title": "选择玩家",
        "text": "选择一名玩家。",
        "pick": 1,
        "candidates": [x.id for x in players],
        "allow_none": False,
        "done": False,
        "response": None,
    }
    p.tasks = [task]
    server.games[g.code] = g
    return g, p, target, task


async def wait_for_decisions():
    for _ in range(2000):
        if not server._decisions["tasks"]:
            return
        await asyncio.sleep(0.001)
    raise AssertionError("model decisions did not finish")


def run_request(g, p, kind, item):
    async def scenario():
        assert server.request_decision(g, p, kind, item) is True
        await wait_for_decisions()

    asyncio.run(scenario())


def test_request_without_chat_uses_fallback(decision_env):
    g, p, _, task = night_case()
    assert server.request_decision(g, p, "task", task) is False
    assert not task["done"]


def test_valid_model_choice_submits_night_task(decision_env):
    g, p, target, task = night_case()
    decision_env.setattr(server, "CHAT", FakeChat(json.dumps({"picks": [target.id]})))

    run_request(g, p, "task", task)

    assert task["done"] and task["response"] == [target.id]
    assert server.CHAT.calls == 1


def test_valid_model_none_character_is_not_treated_as_failure(decision_env, monkeypatch):
    g, p, _, _ = night_case()
    task = {
        "id": "t2",
        "kind": "character",
        "key": "fortuneteller",
        "title": "选择角色",
        "text": "选择一名角色。",
        "options": [{"id": "chef", "name": "厨师", "type": "townsfolk"}],
        "allow_none": True,
        "done": False,
        "response": None,
    }
    p.tasks = [task]
    decision_env.setattr(server, "CHAT", FakeChat('{"character":null}'))
    monkeypatch.setattr(agents, "_answer", lambda *args: "chef")

    run_request(g, p, "task", task)

    assert task["done"]
    assert task["response"] is None


def test_valid_model_none_player_character_submits_none(decision_env, monkeypatch):
    g, p, _, _ = night_case()
    task = {
        "id": "t3",
        "kind": "player_character",
        "key": "gambler",
        "title": "选择玩家和角色",
        "text": "选择一名玩家并猜测角色。",
        "candidates": [x.id for x in g.seated()],
        "options": [{"id": "chef", "name": "厨师", "type": "townsfolk"}],
        "allow_none": True,
        "done": False,
        "response": None,
    }
    p.tasks = [task]
    decision_env.setattr(server, "CHAT", FakeChat('{"player":null,"character":null}'))
    monkeypatch.setattr(agents, "_answer", lambda *args: (_ for _ in ()).throw(AssertionError("不应回退")))

    run_request(g, p, "task", task)

    assert task["done"]
    assert task["response"] is None
    assert server.CHAT.calls == 1


def test_valid_model_none_death_target_submits_day_action(decision_env, monkeypatch):
    g = Game("TEST", edition_id="bmr", seed=1)
    g.set_room("circle", seats=5)
    players = []
    for index, role in enumerate(("moonchild", "zombuul", "sailor", "chambermaid", "gambler")):
        p = g.join(f"P{index}", is_host=index == 0)
        g.claim_seat(p.id, index)
        p.role = p.shown = role
        p.alignment = g.edition.roles[role].team
        players.append(p)
    actor = players[0]
    actor.alive = False
    g.phase = "day"
    g.estate["death_prompts"] = [actor.id]
    g.estate["moonchild_active"] = {actor.id: True}
    action = next(a for a in g.edition.day_actions(g, actor) if a["key"] == "moonchild")
    server.games[g.code] = g
    decision_env.setattr(server, "CHAT", FakeChat('{"target":null}'))
    monkeypatch.setattr(agents, "_payload", lambda *args: (_ for _ in ()).throw(AssertionError("不应回退")))

    run_request(g, actor, "day", action)

    assert actor.id not in g.estate["death_prompts"]
    assert not g.estate.get("moonchild_target")
    assert server.CHAT.calls == 1


@pytest.mark.parametrize("reply", ["", "not json", json.dumps({"picks": ["outsider"]})])
def test_invalid_model_reply_falls_back(reply, decision_env):
    g, p, _, task = night_case()
    decision_env.setattr(server, "CHAT", FakeChat(reply))

    run_request(g, p, "task", task)

    assert task["done"]
    assert len(task["response"]) == 1
    assert task["response"][0] in task["candidates"]
    assert server.CHAT.calls == 1


def test_model_exception_falls_back(decision_env):
    g, p, _, task = night_case()

    class BrokenChat:
        def chat(self, *args, **kwargs):
            raise RuntimeError("model failed")

    decision_env.setattr(server, "CHAT", BrokenChat())
    run_request(g, p, "task", task)
    assert task["done"]
    assert task["response"][0] in task["candidates"]


def test_hung_model_falls_back_without_blocking(decision_env):
    g, p, target, task = night_case()
    started = threading.Event()
    release = threading.Event()

    class HungChat:
        def chat(self, *args, **kwargs):
            started.set()
            release.wait(1)
            return json.dumps({"picks": [target.id]})

    decision_env.setattr(server, "CHAT", HungChat())
    decision_env.setattr(server, "DECISION_TIMEOUT", 0.01, raising=False)

    async def scenario():
        assert server.request_decision(g, p, "task", task) is True
        for _ in range(1000):
            if task["done"]:
                break
            await asyncio.sleep(0.001)
        assert task["done"]
        assert task["response"][0] in task["candidates"]
        release.set()
        await wait_for_decisions()

    asyncio.run(scenario())
    assert started.is_set()


def test_timed_out_model_keeps_concurrency_slot_until_thread_finishes(decision_env):
    g, p, target, task = night_case()
    started = threading.Event()
    release = threading.Event()
    calls = 0

    class HungChat:
        def chat(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            started.set()
            release.wait(2)
            return json.dumps({"picks": [target.id]})

    decision_env.setattr(server, "CHAT", HungChat())
    decision_env.setattr(server, "DECISION_TIMEOUT", 0.01)
    decision_env.setattr(server, "DECISION_CONCURRENCY", 1)

    async def scenario():
        assert server.request_decision(g, p, "task", task) is True
        await wait_for_decisions()
        assert started.is_set()
        assert task["done"]
        assert calls == 1

        second = {**task, "id": "t2", "done": False, "response": None}
        p.tasks = [second]
        assert server.request_decision(g, p, "task", second) is True
        await wait_for_decisions()
        assert second["done"]
        assert calls == 1

        release.set()
        await asyncio.sleep(0.05)
        third = {**task, "id": "t3", "done": False, "response": None}
        p.tasks = [third]
        assert server.request_decision(g, p, "task", third) is True
        await wait_for_decisions()
        assert calls == 2

    try:
        asyncio.run(scenario())
    finally:
        release.set()


def test_same_task_only_calls_model_once(decision_env):
    g, p, target, task = night_case()
    started = threading.Event()
    release = threading.Event()

    class BlockingChat:
        calls = 0

        def chat(self, *args, **kwargs):
            self.calls += 1
            started.set()
            release.wait(1)
            return json.dumps({"picks": [target.id]})

    chat = BlockingChat()
    decision_env.setattr(server, "CHAT", chat)

    async def scenario():
        assert server.request_decision(g, p, "task", task) is True
        assert server.request_decision(g, p, "task", task) is True
        while not started.is_set():
            await asyncio.sleep(0.001)
        release.set()
        await wait_for_decisions()

    asyncio.run(scenario())
    assert chat.calls == 1
    assert task["response"] == [target.id]


def test_late_response_is_dropped_after_task_completed(decision_env):
    g, p, target, task = night_case()
    started = threading.Event()
    release = threading.Event()

    class BlockingChat:
        def chat(self, *args, **kwargs):
            started.set()
            release.wait(1)
            return json.dumps({"picks": [target.id]})

    decision_env.setattr(server, "CHAT", BlockingChat())

    async def scenario():
        assert server.request_decision(g, p, "task", task) is True
        while not started.is_set():
            await asyncio.sleep(0.001)
        task["done"] = True
        release.set()
        await wait_for_decisions()

    asyncio.run(scenario())
    assert task["response"] is None


def test_late_response_is_dropped_after_phase_changes(decision_env):
    g, p, target, task = night_case()
    started = threading.Event()
    release = threading.Event()

    class BlockingChat:
        def chat(self, *args, **kwargs):
            started.set()
            release.wait(1)
            return json.dumps({"picks": [target.id]})

    decision_env.setattr(server, "CHAT", BlockingChat())

    async def scenario():
        assert server.request_decision(g, p, "task", task) is True
        while not started.is_set():
            await asyncio.sleep(0.001)
        g.phase = "day"
        release.set()
        await wait_for_decisions()

    asyncio.run(scenario())
    assert not task["done"]


def day_case():
    g, players = make_game()
    p, target = players[0], players[1]
    for player, role in zip(players, ["slayer", "chef", "imp", "chef"]):
        player.role = player.shown = role
        player.alignment = g.edition.roles[role].team
    g.phase = "day"
    g.day = 2
    g.estate.update({"status": [], "used": {}, "abnormal": [], "claimed": {}})
    action = next(a for a in g.edition.day_actions(g, p) if a["key"] == "slayer")
    server.games[g.code] = g
    return g, p, target, action


def test_valid_model_target_submits_day_action(decision_env):
    g, p, target, action = day_case()
    decision_env.setattr(server, "CHAT", FakeChat(json.dumps({"target": target.id})))

    run_request(g, p, "day", action)

    assert p.slayer_claimed
    assert "slayer" in g.estate["claimed"][p.id]
    assert server.CHAT.calls == 1


def test_invalid_model_target_falls_back(decision_env):
    g, p, _, action = day_case()
    decision_env.setattr(server, "CHAT", FakeChat(json.dumps({"target": "outsider"})))

    run_request(g, p, "day", action)

    assert p.slayer_claimed
    assert "slayer" in g.estate["claimed"][p.id]


def test_ticker_passes_decision_hook(decision_env, monkeypatch):
    g, _ = make_game()
    server.games[g.code] = g
    seen = []
    monkeypatch.setattr(g, "tick", lambda: False)
    monkeypatch.setattr(server.agents, "act", lambda *args, **kwargs: seen.append(kwargs) or False)
    monkeypatch.setattr(server, "sweep_idle", noop_async)

    class StopTicker(Exception):
        pass

    calls = 0

    async def sleep_once(_):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StopTicker

    monkeypatch.setattr(server.asyncio, "sleep", sleep_once)
    with pytest.raises(StopTicker):
        asyncio.run(server.ticker())
    assert seen and seen[0]["request_decision"] is server.request_decision
