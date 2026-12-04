"""Agents: computer players in empty seats."""

import random

import pytest

from botc_automod import agents
from botc_automod.game import Game, GameError


def table(n_seats=8, edition="tb", mode="auto"):
    g = Game("TEST", edition_id=edition, seed=1)
    g.set_room("circle", seats=n_seats)
    host = g.join("Hana", is_host=True)
    if mode == "human":
        g.set_mode("human")
    else:
        g.claim_seat(host.id, 0)
    g.fill_with_agents()
    return g, host


class ZeroRandom:
    @staticmethod
    def random():
        return 0.0

    @staticmethod
    def choice(values):
        return values[0]


def test_night_decision_hook_defers_submission(monkeypatch):
    g, _ = table()
    p = agents.agents(g)[0]
    task = {"id": "t1", "kind": "choose", "candidates": [x.id for x in g.seated()], "pick": 1}
    p.tasks = [task | {"done": False}]
    g.phase = "night"
    calls = []
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)

    assert agents._night(g, 1, random.Random(1), lambda *args: calls.append(args) or True) is False
    assert calls and calls[0][2:] == ("task", p.tasks[0])
    assert not p.tasks[0]["done"]


def test_night_decision_hook_false_uses_existing_answer(monkeypatch):
    g, _ = table()
    p = agents.agents(g)[0]
    task = {"id": "t1", "kind": "choose", "candidates": [x.id for x in g.seated()], "pick": 1}
    p.tasks = [task | {"done": False}]
    g.phase = "night"
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)

    assert agents._night(g, 1, random.Random(1), lambda *args: False) is True
    assert p.tasks[0]["done"]
    assert p.tasks[0]["response"][0] in task["candidates"]


def test_agent_recovers_when_nomination_was_saved_before_its_memory_marker(monkeypatch):
    """旧存档可能已记下提名、却还没写下 Agent 记忆；不能因此每 tick 重复提名。"""
    g, _ = table()
    g.start()
    while g.phase != "nominations":
        g.advance()
    first = g.p(g.asked())
    while not first.agent:
        g.pass_nomination(first.id)
        first = g.p(g.asked())
    g.nominators_today.add(first.id)
    monkeypatch.setattr(agents, "NOMINATE_CHANCE", 1)

    assert agents._nominate(g, 1, random.Random(1), lambda *args: None)
    assert g.asked() != first.id


def test_agents_defend_every_nominee_in_the_shared_defense_round(monkeypatch):
    """统一辩护轮里，每名被提名 Agent 都必须有机会发言一次。"""
    g, _ = table()
    g.start()
    while g.phase != "nominations":
        g.advance()
    bots = agents.agents(g)
    planned = {bots[0].id: bots[3].id, bots[1].id: bots[4].id, bots[2].id: bots[5].id}
    while g.asked() is not None:
        pid = g.asked()
        if pid in planned:
            g.nominate(pid, planned[pid])
        else:
            g.pass_nomination(pid)
    assert g.phase == "defense"

    spoken = []
    monkeypatch.setattr(agents, "_talk", lambda game, p, *args, **kwargs: spoken.append(p.id) or True)
    assert agents._defend_and_vote(g, 1000, random.Random(1), lambda *args: None)
    assert sorted(spoken) == sorted([bots[3].id, bots[4].id, bots[5].id])


def test_agents_do_not_defend_a_nominee_who_died_during_shared_defense(monkeypatch):
    """统一辩护期间被提名者死亡后，不再以存活被提名者身份发言。"""
    g, _ = table()
    g.start()
    while g.phase != "nominations":
        g.advance()
    bots = agents.agents(g)
    planned = {bots[0].id: bots[3].id, bots[1].id: bots[4].id, bots[2].id: bots[5].id}
    while g.asked() is not None:
        pid = g.asked()
        if pid in planned:
            g.nominate(pid, planned[pid])
        else:
            g.pass_nomination(pid)
    assert g.phase == "defense"
    g.kill(bots[3].id, "slayer")

    spoken = []
    monkeypatch.setattr(agents, "_talk", lambda game, p, *args, **kwargs: spoken.append(p.id) or True)
    assert agents._defend_and_vote(g, 1000, random.Random(1), lambda *args: None)
    assert sorted(spoken) == sorted([bots[4].id, bots[5].id])


def test_fill_and_flag():
    g, host = table()
    ags = [p for p in g.players.values() if p.agent]
    assert len(ags) == 7 and len({p.seat for p in ags}) == 7
    assert all(x["agent"] for x in g.view_for(host.id)["players"] if x["id"] != host.id)
    with pytest.raises(GameError, match="没有空座位"):
        g.add_agent()
    with pytest.raises(GameError, match="Agent"):
        g.rejoin(ags[0].name)                   # nobody can take over an agent
    g.kick(ags[0].id)
    assert g.add_agent().seat == ags[0].seat


def test_agent_only_gets_slayer_action_from_real_working_slayer(monkeypatch):
    """Agent 的射击动作来自服务端过滤后的 day_actions，不靠自称猎手。"""
    g, host = table()
    g.phase, g.day = "day", 2
    g.estate.update({"status": [], "used": {}, "abnormal": [], "claimed": {}})
    host.role = host.shown = "chef"
    host.alignment = g.edition.roles["chef"].team
    bots = agents.agents(g)
    for i, p in enumerate(bots):
        role = "slayer" if i == 0 else "chef"
        p.role = p.shown = role
        p.alignment = g.edition.roles[role].team
    slayer = bots[0]
    calls = []
    original = g.day_action

    def record(pid, key, payload):
        calls.append((pid, key))
        return original(pid, key, payload)

    class ZeroRandom:
        @staticmethod
        def random():
            return 0.0

        @staticmethod
        def choice(values):
            return values[0]

    monkeypatch.setattr(agents, "ACT_CHANCE", 1)
    monkeypatch.setattr(agents, "_talk", lambda *args, **kwargs: False)
    monkeypatch.setattr(g, "day_action", record)
    agents._day(g, 1, ZeroRandom(), lambda *args, **kwargs: None)
    assert calls == [(slayer.id, "slayer")]


def test_day_decision_hook_defers_target_action(monkeypatch):
    g, host = table()
    g.phase, g.day = "day", 2
    g.estate.update({"status": [], "used": {}, "abnormal": [], "claimed": {}})
    host.role = host.shown = "chef"
    host.alignment = g.edition.roles["chef"].team
    bots = agents.agents(g)
    for i, p in enumerate(bots):
        role = "slayer" if i == 0 else "chef"
        p.role = p.shown = role
        p.alignment = g.edition.roles[role].team
    slayer = bots[0]
    action = next(a for a in g.edition.day_actions(g, slayer) if a["key"] == "slayer")
    calls = []
    submitted = []
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)
    monkeypatch.setattr(agents, "_talk", lambda *args, **kwargs: False)
    monkeypatch.setattr(g, "day_action", lambda *args: submitted.append(args))

    assert agents._day(
        g, 1, ZeroRandom(), lambda *args, **kwargs: None,
        lambda game, p, kind, item: calls.append((p.id, kind, item)) or True,
    ) is False
    assert calls == [(slayer.id, "day", action)]
    assert not submitted


def test_day_decision_hook_false_uses_existing_payload(monkeypatch):
    g, host = table()
    g.phase, g.day = "day", 2
    g.estate.update({"status": [], "used": {}, "abnormal": [], "claimed": {}})
    host.role = host.shown = "chef"
    host.alignment = g.edition.roles["chef"].team
    bots = agents.agents(g)
    for i, p in enumerate(bots):
        role = "slayer" if i == 0 else "chef"
        p.role = p.shown = role
        p.alignment = g.edition.roles[role].team
    submitted = []
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)
    monkeypatch.setattr(agents, "_talk", lambda *args, **kwargs: False)
    monkeypatch.setattr(g, "day_action", lambda *args: submitted.append(args))

    assert agents._day(
        g, 1, ZeroRandom(), lambda *args, **kwargs: None,
        lambda *args: False,
    ) is True
    assert submitted and submitted[0][0:2] == (bots[0].id, "slayer")


def test_act_passes_decision_hook_to_night(monkeypatch):
    g, _ = table()
    p = agents.agents(g)[0]
    p.tasks = [{"id": "t1", "kind": "choose", "candidates": [x.id for x in g.seated()],
                "pick": 1, "done": False}]
    g.phase = "night"
    calls = []
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)

    assert agents.act(
        g, 1, random.Random(1),
        request_decision=lambda *args: calls.append(args) or True,
    ) is False
    assert calls and calls[0][1:] == (p, "task", p.tasks[0])
    assert not p.tasks[0]["done"]


def test_evil_agent_can_claim_after_all_townsfolk_claims_are_taken():
    """候选耗尽时允许重复镇民声明，不能对空列表取样导致 Agent 行动崩溃。"""
    g, _ = table()
    g.start()
    R = g.edition
    demon = next(p for p in g.seated() if p.role == "imp")
    demon.role = demon.shown = "imp"
    demon.alignment = "evil"
    townsfolk = [r.name for r in R.roles.values() if r.type == "townsfolk"]
    g.estate["bluffs"] = []
    g.estate["agent_mem"] = {
        f"other-{i}": {"claim": name} for i, name in enumerate(townsfolk)
    }

    claim = agents._claim(g, demon, random.Random(0))

    assert claim in townsfolk


def test_evil_agent_never_targets_its_team():
    g, host = table()
    g.start()
    R = g.edition
    demon = next(p for p in g.seated() if R.type_of(p.role) == "demon")
    if not demon.agent:
        pytest.skip("the human drew the Demon")
    task = {"kind": "choose", "key": demon.role, "candidates": [p.id for p in g.seated()], "pick": 1}
    rng = random.Random(1)
    for _ in range(200):
        pick = g.p(agents._answer(g, demon, task, rng)[0])
        assert R.alignment(pick) == "good"


def test_optional_tasks_pass_when_there_are_not_enough_candidates():
    g, p = table()
    p.role = p.shown = "chef"
    choose_task = {"kind": "choose", "candidates": [], "pick": 1, "allow_none": True}
    pc_task = {"kind": "player_character", "candidates": [], "options": [], "allow_none": True}
    assert agents._answer(g, p, choose_task, random.Random(0)) == []
    assert agents._answer(g, p, pc_task, random.Random(0)) is None
    character_task = {"kind": "character", "options": [], "allow_none": True}
    assert agents._answer(g, p, character_task, random.Random(2)) is None
    day_action = {"kind": "target", "candidates": [], "allow_none": True}
    assert agents._payload(g, p, day_action, random.Random(1)) == {"target": None}


class PickFirstRandom:
    @staticmethod
    def random():
        return 1.0

    @staticmethod
    def choice(values):
        return values[0]


def test_optional_day_target_with_explicit_empty_candidates_passes_deterministically():
    g, p = table()
    p.role = p.shown = "washerwoman"
    g.phase = "day"
    day_action = {"kind": "target", "candidates": [], "allow_none": True}
    assert agents._payload(g, p, day_action, PickFirstRandom()) == {"target": None}


def test_day_target_without_candidates_key_still_uses_living_players():
    g, p = table()
    p.role = p.shown = "washerwoman"
    g.phase = "day"
    expected = next(x.id for x in g.seated() if g.living(x) and x is not p)
    assert agents._payload(g, p, {"kind": "target", "allow_none": True}, PickFirstRandom()) == \
        {"target": expected}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def answer_human_night(g, rng):
    """模拟真人完成自己的夜晚任务；夜晚不再超时随机代答。"""
    if g.phase != "night":
        if g.phase == "day":
            g.open_nominations()
        return
    for p in g.seated():
        if p.agent:
            continue
        for t in p.tasks:
            if t["done"]:
                continue
            if t["kind"] == "choose":
                response = [] if t.get("allow_none") and len(t["candidates"]) < t["pick"] else rng.sample(t["candidates"], t["pick"])
            elif t["kind"] == "character":
                response = None if t.get("allow_none") and not t["options"] else rng.choice(t["options"])["id"]
            elif t["kind"] == "player_character":
                response = None if t.get("allow_none") and not t["candidates"] else {"player": rng.choice(t["candidates"]),
                            "character": rng.choice(t["options"])["id"]}
            elif t["kind"] == "decoy":
                response = rng.choice(t["options"])
            else:
                response = True
            g.submit_task(p.id, t["id"], response)


@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("mode", ["auto", "human"])
def test_one_human_and_agents_finish_a_game(monkeypatch, edition, seed, mode):
    clock = Clock(1_000_000.0)
    monkeypatch.setattr("time.time", clock)
    g, host = table(8, edition, mode)
    g.start()
    rng = random.Random(seed)
    said = []
    for _ in range(200_000):                     # 100,000 game seconds at most
        if g.phase == "ended":
            break
        clock.t += 0.5
        if mode == "human":                      # the storyteller only confirms
            if g.phase == "setup":
                g.begin_game()
            elif g.phase == "night" and g.stage in ("review", "review_b"):
                g.send_pending()
        answer_human_night(g, rng)
        g.tick(clock.t)
        agents.act(g, clock.t, rng, speak=lambda pid, reason, text, to=None: (said.append(text), agents._post(g, pid, text, clock.t, to)))
    assert g.phase == "ended", f"stuck in {g.phase}/{g.stage} day {g.day}"
    assert said                                 # the agents talked
    assert g.estate.get("chat")


def test_teams_win_about_equally(monkeypatch):
    clock = Clock(1_000_000.0)
    monkeypatch.setattr("time.time", clock)
    wins = {"good": 0, "evil": 0}
    for seed in range(30):
        g = Game("T", edition_id=("tb", "bmr", "snv")[seed % 3], seed=seed)
        g.set_room("circle", seats=7 + seed % 4)
        h = g.join("Hana", is_host=True)
        g.claim_seat(h.id, 0)
        g.fill_with_agents()
        g.start()
        rng = random.Random(seed)
        for _ in range(200_000):
            if g.phase == "ended":
                break
            clock.t += 0.5
            answer_human_night(g, rng)
            g.tick(clock.t)
            agents.act(g, clock.t, rng)
        wins[g.winner] += 1
    assert 0.25 <= wins["good"] / 30 <= 0.75, wins


# Chat replies ------------------------------------------------------------------------------
def chat_day(monkeypatch):
    clock = Clock(1_000_000.0)
    monkeypatch.setattr("time.time", clock)
    g, host = table()
    g.start()
    rng = random.Random(3)
    # 新版天亮后先进入自由讨论，不能只等停留在 day 的瞬间。
    while g.phase not in agents.DAY_PHASES:
        assert g.phase != "ended", "对局在到达白天前已经结束"
        clock.t += 0.5
        answer_human_night(g, rng)
        g.tick(clock.t)
        agents.act(g, clock.t, rng)
    for p in agents.agents(g):
        agents._mem(g, p)["claimed_day"] = g.day                 # no claims: only replies in the chat below
    return g, host, clock, rng


def run(g, clock, rng, seconds=10):
    for _ in range(int(seconds * 2)):
        clock.t += 0.5
        agents.act(g, clock.t, rng)


def test_named_agent_answers_its_claim(monkeypatch):
    g, host, clock, rng = chat_day(monkeypatch)
    ada = next(p for p in g.seated() if p.agent)
    q = g.send_chat(host.id, f"{ada.name}, what's your character?", now=clock.t)
    run(g, clock, rng)
    out = [m for m in g.estate["chat"] if m["from"] == ada.id and m["id"] > q["id"]]
    assert len(out) == 1 and out[0]["text"] == f"我是{agents._claim(g, ada, rng)}。" and out[0]["to"] is None


def test_private_message_gets_a_private_answer(monkeypatch):
    g, host, clock, rng = chat_day(monkeypatch)
    ag = next(p for p in g.seated() if p.agent)
    q = g.send_chat(host.id, "hey, who do you suspect?", to=ag.id, now=clock.t)
    run(g, clock, rng)
    out = [m for m in g.estate["chat"] if m["from"] == ag.id and m["id"] > q["id"]]
    assert len(out) == 1 and out[0]["to"] == host.id


def test_question_to_the_town_gets_one_or_two_answers(monkeypatch):
    g, host, clock, rng = chat_day(monkeypatch)
    q = g.send_chat(host.id, "Anyone learn anything last night?", now=clock.t)
    after = lambda: [m for m in g.estate["chat"] if m["id"] > q["id"]]
    run(g, clock, rng, 1)
    assert not after()                          # not at once
    run(g, clock, rng)
    assert 1 <= len(after()) <= 2


def test_evil_agent_never_suspects_its_team(monkeypatch):
    g, host, clock, rng = chat_day(monkeypatch)
    evil = next(p for p in g.seated() if p.agent and agents._evil(g, p))
    for i in range(30):
        m = {"text": "who do you suspect?", "to": evil.id, "from": host.id}
        text = agents._reply_text(g, evil, m, rng)
        named = [x for x in g.seated() if x.name in text]
        assert all(not agents._evil(g, x) for x in named), text


def test_no_answers_at_night(monkeypatch):
    g, host, clock, rng = chat_day(monkeypatch)
    ag = next(p for p in g.seated() if p.agent)
    q = g.send_chat(host.id, f"{ag.name}?", now=clock.t)
    agents.act(g, clock.t, rng)
    assert g.estate["agent_replies"]            # queued, not sent yet
    while g.phase != "night":
        g.advance()
    run(g, clock, rng, 10)
    assert not g.estate["agent_replies"]
    assert not [m for m in g.estate["chat"] if m["id"] > q["id"]]


def test_llm_check_drops_evil_names_from_evil_agents():
    g, host = table()
    g.start()
    R = g.edition
    evil = next(p for p in g.seated() if p.agent and agents._evil(g, p))
    good = next(p for p in g.seated() if p.agent and not agents._evil(g, p))
    demon = next(p for p in g.seated() if R.type_of(p.role) == "demon")
    leak = f"Basil is a monk, {demon.name} is an {R.roles[demon.role].name.lower()}."
    assert agents.llm_check(g, evil, leak) is None
    assert agents.llm_check(g, evil, "I'm not the Demon, promise.") == "I'm not the Demon, promise."
    mate = next(p for p in g.seated() if agents._evil(g, p) and p is not evil)
    assert agents.llm_check(g, evil, f"I think the evil ones are {mate.name} and me.") is None
    assert agents.llm_check(g, evil, f"Leave {mate.name} alone.") is None
    assert agents.llm_check(g, evil, "I'll stay quiet about my real identity.") is None
    assert agents.llm_check(g, evil, "Hana’s right, I'm not trustworthy.") is None
    assert agents.llm_check(g, good, "I think the Demon is hiding.") is not None


def test_model_reply_to_a_private_message_stays_private(monkeypatch):
    import asyncio

    from botc_automod import server

    class Fake:
        can_chat = True

        def chat(self, system, user, history=None):
            assert 'sent you a private message: "who is evil?"' in user
            return "No idea yet, honestly."

    g, host = table()
    g.start()
    while g.phase not in agents.DAY_PHASES:
        assert g.phase != "ended", "对局在到达白天前已经结束"
        g.advance()
    ag = next(p for p in g.seated() if p.agent and not agents._evil(g, p))
    monkeypatch.setattr(server, "CHAT", Fake())
    monkeypatch.setitem(server.games, g.code, g)
    g.helper_llm = True
    g.send_chat(host.id, "who is evil?", to=ag.id)

    async def go():
        server.agent_speak(g, ag.id, f'{host.name} sent you a private message: "who is evil?". Answer them.',
                           "fallback", host.id)
        for _ in range(100):
            await asyncio.sleep(0.01)
            if any(m["from"] == ag.id for m in g.estate["chat"]):
                return
    asyncio.run(go())
    out = [m for m in g.estate["chat"] if m["from"] == ag.id]
    assert [(m["text"], m["to"]) for m in out] == [("No idea yet, honestly.", host.id)]


def test_model_talk_queue_puts_replies_first_and_skips_stale_talk(monkeypatch):
    import asyncio

    from botc_automod import server

    order = []

    class Slow:
        can_chat = True

        def chat(self, system, user, history=None):
            order.append(user.splitlines()[-1])
            return "Model words."

    g, host = table()
    g.start()
    while g.phase not in agents.DAY_PHASES:
        assert g.phase != "ended", "对局在到达白天前已经结束"
        g.advance()
    ags = agents.agents(g)
    monkeypatch.setattr(server, "CHAT", Slow())
    monkeypatch.setitem(server.games, g.code, g)
    g.helper_llm = True

    async def go():
        server.agent_speak(g, ags[0].id, "Tell the town your character is the Chef.", "claim 0")
        server.agent_speak(g, ags[1].id, "Tell the town your character is the Monk.", "claim 1")
        server.agent_speak(g, ags[2].id, f'Hana said in the group chat: "hi?". {agents.ANSWER}', "reply")
        stale = [i for i, item in enumerate(server._talk["queue"]._queue) if item[3][3] == "claim 1"][0]
        item = server._talk["queue"]._queue[stale]
        server._talk["queue"]._queue[stale] = (item[0], item[1], item[2] - 60, item[3])   # waited a minute
        for _ in range(200):
            await asyncio.sleep(0.01)
            if server._talk["queue"].empty() and len([m for m in g.estate["chat"] if m["from"] in
                                                      {a.id for a in ags[:3]}]) >= 3:
                break
    asyncio.run(go())
    assert order[0].endswith(agents.ANSWER)                 # the reply went first
    said = {m["from"]: m["text"] for m in g.estate["chat"] if m["from"] in {a.id for a in ags[:3]}}
    assert said[ags[2].id] == "Model words." and said[ags[1].id] == "claim 1"
