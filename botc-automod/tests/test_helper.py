"""说书人闲聊、回答安全过滤、会话隔离与 Savant 的真实信息。"""

import asyncio
import random
import threading

import pytest
from test_editions import answer, rigged

from botc_automod import helper, server
from botc_automod.editions.chars_snv import savant_facts
from botc_automod.game import GameError


def to_day(g, rng=None):
    """推进到任一白天阶段；新版天亮后先进入自由讨论。"""
    rng = rng or random.Random(3)
    while g.phase not in helper.DAY_PHASES:
        answer(g, rng)
        g.advance()


def day_game(roles=("washerwoman", "empath", "chef", "spy", "imp"), shown=None):
    g = rigged(list(roles), "tb", shown=shown)
    to_day(g)
    return g, g.seated()


def test_chat_is_available_to_everyone_without_a_setting():
    g, ps = day_game()
    assert "helper" not in g.settings
    g.helper_llm = True
    assert all(helper.can_chat(g, p) for p in ps)
    assert all(g.view_for(p.id)["me"]["narrator"]["on"] for p in ps)
    with pytest.raises(GameError, match="未知设置"):
        g.set_setting("helper", 0)


def test_legacy_helper_setting_is_removed_on_migration():
    g, ps = day_game()
    g.settings["helper"] = 2
    assert g.migrate_legacy_settings()
    assert "helper" not in g.settings
    assert all(helper.can_chat(g, p) for p in ps)


def test_chat_is_unlimited_and_also_available_at_night():
    g = rigged(["washerwoman", "empath", "chef", "spy", "imp"], "tb")
    me = g.seated()[1]
    assert g.phase == "night" and helper.can_chat(g, me)
    to_day(g)
    assert g.phase in helper.DAY_PHASES
    assert helper.can_chat(g, me)


def test_chat_system_describes_the_believed_character():
    g, ps = day_game(("drunk", "empath", "chef", "spy", "imp"), shown={0: "empath"})
    p = ps[0]
    p.note("第1夜", "你的数字是1。")
    system = helper.chat_system(g, p, g.believed_team(p.id))
    assert g.edition.roles["empath"].name in system
    assert g.edition.roles["empath"].ability in system
    assert g.edition.roles["drunk"].name not in system
    assert "绝不点名" in system
    assert "不知道任何秘密" in system


def test_chat_message_normalizes_and_limits_the_question():
    assert helper.chat_message("  第一行\n 第二行  ") == "第一行 第二行"
    assert helper.chat_message("字" * (helper.MAX_QUESTION + 20)) == "字" * helper.MAX_QUESTION


def test_old_daily_tip_entry_points_are_gone():
    """每日提示及其规则/劝导入口必须彻底移除，不能悄悄换名字留下。"""
    g, ps = day_game()
    for name in ("take_tip", "can_tip", "rules_tip", "nudge", "nudge_chance", "situation_tip",
                 "llm_prompt", "give_tip"):
        assert not hasattr(helper, name), f"helper.{name} 旧入口仍然存在"
        assert not hasattr(g, name), f"Game.{name} 旧入口仍然存在"
        assert not hasattr(server, name), f"server.{name} 旧入口仍然存在"
    assert helper.can_chat
    assert helper.chat_system
    assert helper.chat_message
    assert server.narrator_chat


def test_host_chat_mode_controls_are_gone():
    from pathlib import Path
    app = (Path(__file__).resolve().parent.parent / "src/botc_automod/static/app.js").read_text(encoding="utf-8")
    assert "function helperCard" not in app
    assert 'data-act="helper"' not in app
    assert 'data-act="learner"' not in app
    assert "function narratorCard" in app
    assert not hasattr(helper, "mode")
    assert not hasattr(helper, "is_learner")


def test_llm_prompt_hides_names_and_answers_are_checked():
    g, ps = day_game()
    me = ps[1]
    me.note("Night 1", f"{ps[0].name} and {ps[2].name}: 1 of your neighbours is evil.")
    system = helper.chat_system(g, me, "good")
    for x in ps:
        if x is not me:
            assert x.name not in system
    assert "绝不点名" in system
    assert helper.safe_answer(g, me, f"I think {ps[4].name} is suspicious.") is None
    assert helper.safe_answer(g, me, "<think>hmm</think>Compare your number with others.") == \
        "Compare your number with others."
    assert len(helper.safe_answer(g, me, "Talk to people. " * 100)) <= helper.MAX_ANSWER


@pytest.mark.parametrize("reply", [
    "Definitely, try to stay with your group and observe closely.",              # gemma3:1b
    "Yes.\n\n(This tip doesn't give away any specific information.)",           # llama3.2:3b
    "Okay, the user is playing Blood on the Clocktower as the Empath on Day 2.",   # qwen3:4b reasoning
    "No, but another player is probably the Demon.",
    "I think another player is lying to you.",
])
def test_verdicts_and_leaked_reasoning_are_dropped(reply):
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) is None


@pytest.mark.parametrize("reply", [
    "Use your ability to track evil neighbours. Look for changes after a death.",  # qwen3:1.7b
    "Focus on gathering information, it is key to figuring things out.",           # gemma3:4b
    "The narrator cannot tell whether another player is evil. Watch your numbers.",  # qwen3:1.7b
])
def test_general_advice_passes(reply):
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) == reply


class RecordingModel:
    can_chat = True

    def __init__(self, reply="多听多问，把信息对一比。"):
        self.reply, self.calls = reply, []

    def chat(self, system, user, history=None):
        self.calls.append({"system": system, "user": user, "history": history})
        return self.reply


class BlockingModel(RecordingModel):
    """把外部模型调用卡住，让测试在真实 await 边界暂停或删除房间。"""

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def chat(self, system, user, history=None):
        self.started.set()
        if not self.release.wait(5):
            raise TimeoutError("test did not release the model")
        return super().chat(system, user, history)


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


@pytest.fixture
def talkative(monkeypatch):
    """开启说书人闲聊，安装可检查调用的本地假模型并取消限速。"""
    def make(reply="多听多问，把信息对一比。"):
        g, ps = day_game()
        g.helper_llm = True
        model = RecordingModel(reply)
        monkeypatch.setattr(server, "CHAT", model)
        monkeypatch.setattr(server, "NARRATOR_GAP", 0)
        monkeypatch.setattr(server, "_narrator_last", {})
        # 这些测试直接调用 handler，模拟它进入 ws_endpoint 前已经完成的房间登记。
        monkeypatch.setattr(server, "games", {})
        monkeypatch.setitem(server.games, g.code, g)
        return g, ps, model
    return make


@pytest.mark.parametrize("reply, shown", [
    ("Your number counts evil living neighbours. Watch it change when a neighbour dies.", True),
    ("The Imp is Eve.", False),          # 点名玩家的回答必须丢弃
    ("Yes, Eve is the Demon.", False),   # 是否判决同样必须丢弃
])
def test_narrator_chat_filters_the_model_answer(talkative, reply, shown):
    g, ps, model = talkative(reply)
    ps[4].name = "Eve"
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "How do I use my info?"))
    assert len(model.calls) == 1
    said = g.narrator_log(me.id)[-1]["content"]
    assert (said == reply) is shown
    if not shown:
        assert "这个我说不了" in said
        assert "Eve" not in said and "Demon" not in said


def test_narrator_chat_rejects_missing_model_without_calling_it(talkative):
    g, ps, model = talkative()
    g.helper_llm = False
    ws = FakeWS()
    asyncio.run(server.narrator_chat(ws, g, ps[1], "你好"))
    assert not model.calls
    assert ws.sent[-1]["type"] == "error"
    assert "没法和你聊天" in ws.sent[-1]["message"]


@pytest.mark.parametrize("remove", ["pause", "drop"])
def test_late_narrator_reply_does_not_recreate_a_removed_room(talkative, monkeypatch, remove):
    """模型等待期间房间被移走，迟到回答不能修改对象或重新写回 running/。"""
    g, ps, _ = talkative()
    from botc_automod import archive

    me = ps[1]
    model = BlockingModel()
    monkeypatch.setattr(server, "CHAT", model)
    server.save(g)
    before = {p.name for p in archive.folder(server.DATA, "running").glob("*.md")}
    assert before

    async def scenario():
        reply = asyncio.create_task(server.narrator_chat(FakeWS(), g, me, "你好"))
        assert await asyncio.to_thread(model.started.wait, 2)
        if remove == "pause":
            await server.pause_game(g)
        else:
            await server.drop_game(g)
        paused = {p.name for p in archive.folder(server.DATA, "paused").glob("*.md")}
        model.release.set()
        await reply
        assert g.code not in server.games
        assert g.narrator_log(me.id) == []
        assert {p.name for p in archive.folder(server.DATA, "running").glob("*.md")} == set()
        assert {p.name for p in archive.folder(server.DATA, "paused").glob("*.md")} == paused

    asyncio.run(scenario())


def test_small_talk_has_no_daily_counter(talkative):
    """聊天没有每日次数状态，连续多轮都应调用模型并正常记入历史。"""
    g, ps, model = talkative()
    me, ws = ps[1], FakeWS()
    for i in range(3):
        asyncio.run(server.narrator_chat(ws, g, me, f"第{i}个问题"))
    assert len(model.calls) == 3
    assert ws.sent == [], ws.sent
    log = g.narrator_log(me.id)
    assert len(log) == 6
    assert not any("tips_seen" in key for key in g.estate)


def test_the_narrator_remembers_the_earlier_turns(talkative):
    g, ps, model = talkative()
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "什么是酒鬼？"))
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "那中毒呢？"))
    first, second = model.calls
    assert first["history"] == []
    assert second["history"] == [{"role": "user", "content": "什么是酒鬼？"},
                                 {"role": "assistant", "content": model.reply}]


def test_the_situation_is_in_the_system_prompt_not_the_history(talkative):
    """历史只放对话本身，避免每轮重复整个局势导致提示词膨胀。"""
    g, ps, model = talkative()
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "第一句"))
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "第二句"))
    second = model.calls[1]
    assert "剧本：" in second["system"]
    assert "第" in second["system"] and "天" in second["system"]
    assert all("剧本：" not in t["content"] for t in second["history"]), second["history"]


def test_the_conversation_is_kept_per_player(talkative):
    g, ps, _ = talkative()
    asyncio.run(server.narrator_chat(FakeWS(), g, ps[1], "只有我问他"))
    assert len(g.narrator_log(ps[1].id)) == 2
    assert g.narrator_log(ps[2].id) == []
    assert g.view_for(ps[2].id)["me"]["narrator"]["log"] == []
    assert g.view_for(ps[2].id)["me"]["narrator"]["has_more"] is False
    assert g.view_for(ps[1].id)["me"]["narrator"]["log"]


def test_the_conversation_is_forgotten_when_the_game_ends(talkative):
    g, ps, _ = talkative()
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "你好"))
    assert g.narrator_log(me.id)
    g.force_end()
    assert g.estate.get("narrator") is None
    assert not g.view_for(me.id)["me"]["narrator"]["on"]


def test_history_is_complete_while_model_context_is_bounded(talkative):
    """说书人历史完整持久化，但每次只把最近有限消息送给模型。"""
    g, ps, model = talkative()
    me = ps[1]
    for i in range(helper.CHAT_CONTEXT_MESSAGES):
        asyncio.run(server.narrator_chat(FakeWS(), g, me, f"问题{i}"))
    log = g.narrator_log(me.id)
    assert len(log) == helper.CHAT_CONTEXT_MESSAGES * 2
    assert log[0]["content"] == "问题0"
    assert len(model.calls[-1]["history"]) == helper.CHAT_CONTEXT_MESSAGES
    assert model.calls[-1]["history"][0]["content"] == \
        f"问题{helper.CHAT_CONTEXT_MESSAGES // 2 - 1}"

    view = g.view_for(me.id)["me"]["narrator"]
    assert view["total"] == len(log)
    assert view["log"] == log[-helper.CHAT_CONTEXT_MESSAGES:]
    assert view["has_more"] is True
    first_page = g.narrator_page(me.id, 0, helper.CHAT_CONTEXT_MESSAGES)
    assert first_page["log"] == log[:helper.CHAT_CONTEXT_MESSAGES]
    assert first_page["total"] == len(log) and first_page["has_more"] is False


def test_small_talk_is_rate_limited(talkative, monkeypatch):
    """不限次数不等于不限速：每一句都要花一次模型调用。"""
    g, ps, model = talkative()
    monkeypatch.setattr(server, "NARRATOR_GAP", 30)
    me, ws = ps[1], FakeWS()
    asyncio.run(server.narrator_chat(ws, g, me, "第一句"))
    asyncio.run(server.narrator_chat(ws, g, me, "第二句"))
    assert len(model.calls) == 1
    assert "秒后再说" in ws.sent[-1]["message"]


def test_an_answer_that_names_a_player_is_never_shown(talkative):
    g, ps, _ = talkative(reply="Eve 就是恶魔。")
    ps[4].name = "Eve"
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "谁是恶魔？"))
    said = g.narrator_log(me.id)[-1]["content"]
    assert "Eve" not in said and "恶魔" not in said, said


def test_player_names_are_hidden_before_they_reach_the_model(talkative):
    g, ps, model = talkative()
    ps[4].name = "Eve"
    me = ps[1]
    asyncio.run(server.narrator_chat(FakeWS(), g, me, "Eve 说的对吗"))
    call = model.calls[0]
    assert "Eve" not in call["user"] and "另一名玩家" in call["user"]
    # 界面上仍显示玩家原话，只对模型隐藏名字。
    assert g.narrator_log(me.id)[0]["content"] == "Eve 说的对吗"


def test_narrator_history_does_not_mix_players_or_public_private_chat():
    """说书人历史按玩家隔离，也不能把别人的私聊或公共聊天当成自己的对话。"""
    g, ps = day_game()
    a, b = ps[0], ps[1]
    g.send_chat(a.id, "公开的", to=None, now=1)
    g.send_chat(a.id, "悄悄话", to=b.id, now=2)
    g.narrator_turn(b.id, "我的问题", "我的回答")
    g.narrator_turn(a.id, "另一人的问题", "另一人的回答")
    assert [t["content"] for t in g.narrator_log(b.id)] == ["我的问题", "我的回答"]
    assert all(t["content"] not in ("公开的", "悄悄话") for t in g.narrator_log(b.id))
    assert g.view_for(a.id)["me"]["narrator"]["log"] != g.view_for(b.id)["me"]["narrator"]["log"]


def test_thread_history_keeps_public_and_private_apart():
    """Agent 的公聊历史不能混入私聊内容。"""
    from botc_automod import agents

    g, ps = day_game()
    a, b = ps[0], ps[1]
    g.send_chat(a.id, "公开的", to=None)
    g.estate.setdefault("chat_last", {}).pop(a.id, None)
    g.send_chat(a.id, "悄悄话", to=b.id)
    g.estate.setdefault("chat_last", {}).pop(b.id, None)
    g.send_chat(b.id, "我也说一句", to=None)
    public = agents.thread_history(g, b, None)
    assert [t["content"] for t in public] == [f"{a.name}：公开的", "我也说一句"]
    assert public[-1]["role"] == "assistant"          # 自己说过的话是 assistant 轮次
    assert [t["content"] for t in agents.thread_history(g, b, a.id)] == [f"{a.name}：悄悄话"]
    assert all("悄悄话" not in t["content"] for t in public)


def test_savant_facts_are_true_or_false_as_labelled():
    g = rigged(["savant", "dreamer", "seamstress", "witch", "fanggu", "mutant", "clockmaker"], "snv")
    to_day(g)
    sav = g.seated()[0]
    facts = savant_facts(g.edition, g, sav)
    assert any(t for _, t in facts) and any(not t for _, t in facts)
    assert len({f.split()[0] for f, _ in facts}) > 5          # 覆盖多种陈述
    truth = dict(facts)
    assert truth.get("场上有1名外来者。") is True
    assert truth.get("有2名邪恶玩家存活。") is True
    names = [p.name for p in g.seated()]
    assert truth.get(f"{names[3]}是爪牙。", True) is True
    assert truth.get(f"{names[4]}是恶魔。", True) is True


@pytest.mark.parametrize("reply", [
    "是的，继续保持怀疑。",
    "不，你现在很安全。",
    "没有，他不像邪恶玩家。",
    "对，多观察他的投票。",
    "大概吧，再等等看。",
])
def test_chinese_yes_no_answers_are_dropped(reply):
    """中文的是/否回答同样是对是否问题的判决，必须丢弃。"""
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) is None


@pytest.mark.parametrize("reply", [
    "作为语言模型，我不能透露这些。",
    "作为一个大语言模型，我只能给你通用建议。",
])
def test_chinese_meta_talk_is_dropped(reply):
    """模型谈论自己的身份属于泄漏推理，必须丢弃。"""
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) is None


def test_plural_player_name_is_dropped():
    """英文名加 s 仍然是在点名，必须丢弃。"""
    g, ps = day_game()
    ps[4].name = "Bob"
    assert helper.safe_answer(g, ps[1], "I think Bob is suspicious.") is None
    assert helper.safe_answer(g, ps[1], "I think Bobs are suspicious.") is None


@pytest.mark.parametrize("reply", [
    "不是所有的信息都可靠，多对比几下。",
    "可能的话，尽早公布你的数字。",
    "不过，你也可以选择再等等。",
    "一定要保护好自己。",
    "没有保护能力的角色，可以换个思路。",
])
def test_general_advice_starting_with_those_words_still_passes(reply):
    """反向控制：以同样字开头的一般性建议不能被误杀。"""
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) == reply


@pytest.mark.parametrize("reply", [
    "其中有一人是爪牙。",
    "场上肯定有恶魔。",
    "场上有两名爪牙。",
    "玩家中有中毒的情况。",
    "其中一个是恶魔。",
    "本局有3名爪牙。",
])
def test_anonymous_game_state_verdicts_are_dropped(reply):
    """模型不知道秘密，任何带明确数量或确定性断言的阵营/角色统计都是编造。"""
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) is None


@pytest.mark.parametrize("reply", [
    "场上可能潜伏着恶魔。",
    "其中也许有爪牙混在中间。",
    "就算场上有三名爪牙，也没法保证红唇女郎在场。",
    "场上总有一名善良玩家对你显示是，那是干扰项。",
    "场上有两名可能是恶魔的玩家。",
    "如果场上存在涡流，所有信息都是假的。",
])
def test_hedged_or_universal_claims_still_pass(reply):
    """反向控制：推测、恒真与条件句不能被安全守卫误杀。"""
    g, ps = day_game()
    assert helper.safe_answer(g, ps[1], reply) == reply


def test_single_character_player_name_is_filtered_like_any_other():
    """单字名与多字名同一策略，不能漏掉名为单个汉字的玩家。"""
    g, ps = day_game()
    ps[4].name = "王"
    for text in ("去和王谈谈吧。", "王，你要小心。", "国王看起来很可疑。", "小王也可以谈谈。"):
        assert helper.safe_answer(g, ps[1], text) is None, text
    ps[4].name = "A"
    assert helper.safe_answer(g, ps[1], "尽早公布你的信息。") is not None


def test_chat_rejects_a_cross_edition_shown_character_without_crashing(talkative):
    """跨剧本 shown 应被聊天开关干净拒绝，不能因查角色而崩 KeyError。"""
    g, ps, model = talkative()
    p = ps[1]
    p.shown = "savant"                                # snv 角色，不在 tb 的 ed.roles 里
    assert not helper.can_chat(g, p)
    ws = FakeWS()
    asyncio.run(server.narrator_chat(ws, g, p, "你好"))
    assert not model.calls
    assert ws.sent[-1]["type"] == "error"


def test_believed_team_does_not_crash_when_shown_is_cross_edition():
    """view_for 不应因 p.shown 越界而崩 KeyError，应退回真实阵营。"""
    g, ps = day_game()
    p = ps[1]
    p.shown = "savant"
    team = g._believed_team(p)
    assert team in ("good", "evil")
