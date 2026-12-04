"""Agents: computer players that the host seats in empty seats.

They let a few people play a bigger game, fill a room with fewer than 5
players, or let one person test everything alone. An agent is a normal
Player with agent=True. Once per server tick, `act` lets each agent do
what a player would do, after a short, random, human-like delay:

    night   answer its tasks. An evil agent never kills or poisons its
            own team; others choose at random.
    day     use a forced ability (Klutz, Moonchild...), visit the
            Storyteller as a Savant, and sometimes shoot as a Slayer.
            Talk: claim a character (a good one tells the truth, an evil
            one claims a Demon bluff), defend itself when nominated,
            give a reason when it nominates.
    noms    answer when the round asks them: nominate, or say no and let
            the next player be asked.
    vote    evil agents protect their team and vote out good players;
            good agents vote yes about half the time. The nominator's own
            yes vote is recorded by the engine (game.start_vote), so an
            agent never votes for the nomination it made.
    dawn    an agent narrator posts the story into the chat, then starts
            the day.
    chat    answer players: a private message to an agent, a group
            message that names it, or a question to the town (one or two
            agents answer). The answer comes 2 to 6 s later.

Talk goes through `speak(pid, reason, fallback, to)`. By default it sends the
fallback text; the server passes a function that asks a language model
first (see server.agent_speak). Agents take no part in keyword tasks, the
helpful narrator or karma.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Callable

from .textkit import name_re

if TYPE_CHECKING:
    from .game import Game, Player

NAMES = ["Ada", "Basil", "Clover", "Dorian", "Edda", "Felix", "Greta", "Hugo", "Iris", "Jasper", "Kit",
         "Luna", "Milo", "Nell", "Otto", "Pip", "Quinn", "Rosa", "Silas", "Tess"]
DAY_PHASES = ("day", "nominations", "defense", "vote")
ACT_CHANCE = 0.25        # per tick (0.5 s) that a waiting agent acts: about 2 s on average
NOMINATE_CHANCE = 0.9    # 被问到「要不要提名」时愿意提名的概率（其余的说「不提名」）
TALK_GAP = 20.0          # s between messages from one agent
REPLY_DELAY = (2.0, 6.0) # s before an agent answers a chat message
REPLY_GAP = 4.0          # s between two answers from one agent
CHIME = 0.15             # chance an agent comments on a group message that asks nothing
ANSWER = "回复他们。"          # 聊天回复 reason 的结尾（urgent() 靠它认优先级）
DEFEND = "你被提名处决，为自己辩护。"
# Good agents cannot reason about the talk like people do. Instead they get a hunch: a
# small lean toward the truth when they nominate and vote. Tuned so that games with
# only agents are won about as often by each team (see tests/test_agents.py).
HUNCH = 0.25

Speak = Callable[..., None]   # speak(pid, reason, fallback, to=None)
RequestDecision = Callable[["Game", "Player", str, dict], bool]


def is_agent(p: Player) -> bool:
    return bool(getattr(p, "agent", False))


def agents(game: Game) -> list[Player]:
    return [p for p in game.seated() if is_agent(p)]


def new_name(game: Game) -> str:
    taken = {p.name.lower() for p in game.players.values()}
    for n in NAMES:
        if n.lower() not in taken:
            return n
    i = 2
    while f"agent {i}" in taken:
        i += 1
    return f"Agent {i}"


def _mem(game: Game, p: Player) -> dict:
    return game.estate.setdefault("agent_mem", {}).setdefault(p.id, {})


def _evil(game: Game, p: Player) -> bool:
    return game.edition.alignment(p) == "evil"


# Night ---------------------------------------------------------------------------------
def _answer(game: Game, p: Player, t: dict, rng: random.Random):
    kind = t["kind"]
    R = game.edition
    role = R.roles.get(t.get("key"))
    if kind == "choose":
        cands = list(t["candidates"])
        if t.get("allow_none") and (len(cands) < t["pick"] or rng.random() < 0.15):
            return []
        # 普通主动技能已经只给存活玩家；教授的复活例外仍可能带死者。
        # Agent 优先选择活人，活人不够时才考虑教授提供的死者目标。
        alive = [c for c in cands if game.living(game.p(c))]
        if len(alive) >= t["pick"]:
            cands = alive
        if role is not None and role.team == "evil" and _evil(game, p):
            good = [c for c in cands if not _evil(game, game.p(c)) and c != p.id]
            if len(good) >= t["pick"]:
                cands = good
        elif len([c for c in cands if c != p.id]) >= t["pick"]:
            cands = [c for c in cands if c != p.id]
        return rng.sample(cands, t["pick"])
    if kind == "character":
        if t.get("allow_none") and (not t["options"] or rng.random() < 0.3):
            return None
        return rng.choice(t["options"])["id"]
    if kind == "player_character":
        cands = list(t["candidates"])
        if t.get("allow_none") and (not cands or rng.random() < 0.3):
            return None
        return {"player": rng.choice(cands), "character": rng.choice(t["options"])["id"]}
    if kind == "decoy":
        return rng.choice(t["options"])
    return True


def _night(game: Game, now: float, rng: random.Random,
           request_decision: RequestDecision | None = None) -> bool:
    changed = False
    for p in agents(game):
        task = next((t for t in p.tasks if not t["done"]), None)
        if task and rng.random() < ACT_CHANCE:
            if request_decision is None or not request_decision(game, p, "task", task):
                game.submit_task(p.id, task["id"], _answer(game, p, task, rng))
                changed = True
    return changed


# Day -----------------------------------------------------------------------------------
def _claim(game: Game, p: Player, rng: random.Random) -> str:
    """The character this agent says it is."""
    mem = _mem(game, p)
    if "claim" not in mem:
        R = game.edition
        if _evil(game, p):
            bluffs = R.bluffs_for(game, p) or []
            taken = {m.get("claim") for m in game.estate.get("agent_mem", {}).values()}
            good = [r.name for r in R.roles.values() if r.type == "townsfolk" and r.name not in taken]
            # 声明不要求唯一；全部镇民都被别人声明过时允许重复，不能对空列表取样。
            mem["claim"] = rng.choice(
                [b for b in bluffs if b not in taken] or good
                or [r.name for r in R.roles.values() if r.type == "townsfolk"]
            )
        else:
            mem["claim"] = R.roles[p.shown].name
    return mem["claim"]


def _info_line(p: Player) -> str | None:
    """The latest thing this agent learned in private, to share (good agents only)."""
    for e in reversed(p.log):
        text = e["text"]
        if not text.startswith(("你是", "You are the", "关键词", "Keyword", "旁白", "Narrator",
                                "时间到", "Time ran out")):
            return text
    return None


def _talk(game: Game, p: Player, now: float, reason: str, fallback: str, speak: Speak,
          force: bool = False) -> bool:
    mem = _mem(game, p)
    if game.phase == "night" or (not force and now - mem.get("talked", 0) < TALK_GAP):
        return False
    mem["talked"] = now
    speak(p.id, reason, fallback)
    return True


def _payload(game: Game, p: Player, a: dict, rng: random.Random) -> dict:
    alive = [x.id for x in game.seated() if game.living(x) and x is not p]
    roles = list(game.edition.roles)
    if a["kind"] == "target":
        cands = a["candidates"] if "candidates" in a else alive
        if _evil(game, p):
            cands = [c for c in cands if not _evil(game, game.p(c))] or cands
        if a.get("allow_none") and (not cands or rng.random() < 0.15):
            return {"target": None}
        return {"target": rng.choice(cands)}
    if a["kind"] == "guesses":
        return {"guesses": [{"player": rng.choice(alive), "character": rng.choice(roles)} for _ in range(3)]}
    return {}


def _day(game: Game, now: float, rng: random.Random, speak: Speak,
         request_decision: RequestDecision | None = None) -> bool:
    changed = False
    for p in agents(game):
        if rng.random() >= ACT_CHANCE:
            continue
        mem = _mem(game, p)
        for a in game.edition.day_actions(game, p):
            if game.phase not in DAY_PHASES:
                break
            kind, key = a["kind"], a["key"]
            if not a.get("forced"):
                if key == "savant" or (kind == "guesses" and game.day == 1):
                    pass
                elif (key == "slayer" and game.day > 1 and rng.random() < 0.05):
                    # day_actions 已保证只有真实且能力正常的猎手会拿到这个动作；
                    # Agent 不再额外依赖「声称自己是猎手」，避免角色变化后误判。
                    pass
                else:
                    continue
            if kind in ("statement", "question"):
                continue   # Gossip and Artist need words: agents do not use them
            if kind in ("target", "guesses") and request_decision is not None \
                    and request_decision(game, p, "day", a):
                continue
            game.day_action(p.id, key, _payload(game, p, a, rng))
            changed = True
        # Say who we are, once a day.
        if mem.get("claimed_day") != game.day and game.phase in ("day", "nominations"):
            claim = _claim(game, p, rng)
            info = None if _evil(game, p) else _info_line(p)
            text = f"我是{claim}。" + (f" 我得知：{info}" if info and rng.random() < 0.7 else "")
            if _talk(game, p, now, f"告诉大家你的角色是{claim}。", text, speak):
                mem["claimed_day"] = game.day
                changed = True
    return changed


def _nominate(game: Game, now: float, rng: random.Random, speak: Speak) -> bool:
    """回答「要不要提名」：提名是一个个问过去的，只有被问到的人才答。"""
    asked = game.asked()
    if asked is None:
        return False
    p = game.p(asked)
    if not is_agent(p):
        return False
    if p.id in game.nominators_today:
        # 提名已写进对局，但 Agent 记忆可能没赶上（例如在两次保存之间重启）。
        # 权威状态说这位已经答过题，直接过掉，不能每 tick 再提名一次。
        game.pass_nomination(p.id)
        return True
    if not game.living(p):
        # 提问途中被猎手打死之类：死人不能再提名，替他把这轮过掉，别让 ticker 抛异常。
        game.pass_nomination(p.id)
        return True
    mem = _mem(game, p)
    key = f"{game.day}:{asked}"
    if mem.get("asked") == key:
        return False
    free = [x for x in game.seated()
            if x is not p and x.id not in game.nominees_today and game.living(x)]
    if _evil(game, p):
        free = [x for x in free if not _evil(game, x)] or free
    elif game.day > 1 and rng.random() < HUNCH:
        # 第 1 天没有信息，善良 AI 不主动挑恶魔提名（真实玩家也如此）。
        free = [x for x in free if _evil(game, x)] or free
    # 被问到的 agent 不一定每次都想提名：真人也常常「我这轮不提」。
    if free and rng.random() < NOMINATE_CHANCE:
        target = rng.choice(free)
        game.nominate(p.id, target.id)
        _talk(game, p, now, f"你提名了{target.name}。说说你为什么怀疑他。",
              rng.choice([f"我觉得{target.name}的说法对不上。",
                          f"我信不过{target.name}，先听听他怎么说。",
                          f"我觉得{target.name}今天有点不对劲。"]), speak)
    else:
        game.pass_nomination(p.id)
    mem["asked"] = key
    return True


def _defend_and_vote(game: Game, now: float, rng: random.Random, speak: Speak) -> bool:
    changed = False
    nom = game.current_nom
    if not nom:
        return False
    nominees = ([game.p(n["nominee"]) for n in game.nom_queue]
                if game.phase == "defense" else [game.p(nom["nominee"])])
    for p in agents(game):
        mem = _mem(game, p)
        if game.phase == "defense":
            for nominee in nominees:
                key = f"{game.day}:{nominee.id}"
                if p is nominee and game.living(p) and mem.get("defended") != key:
                    mem["defended"] = key
                    claim = _claim(game, p, rng)
                    _talk(game, p, now, DEFEND,
                          rng.choice([f"我是{claim}，真的。处决我只会帮恶魔。",
                                      f"不是我！我是{claim}，去看看别人吧。",
                                      f"我是善良的{claim}，别把今天的处决浪费在我身上。"]), speak, force=True)
                    changed = True
        if game.phase != "vote" or p.id in nom["votes"] or not game.can_vote(p) or rng.random() >= ACT_CHANCE:
            continue
        nominee = game.p(nom["nominee"])
        if _evil(game, p):
            yes = not _evil(game, nominee)
        elif p is nominee:
            yes = False
        else:
            # 第 1 天没有信息，善良 AI 纯随机投票（lean=0）；第 2 天起 HUNCH 加成。
            lean = (HUNCH if game.day > 1 else 0) if _evil(game, nominee) else -(HUNCH if game.day > 1 else 0)
            yes = rng.random() < (0.5 if game.living(p) else 0.25) + lean
        game.vote(p.id, yes)
        changed = True
    return changed


# Chat replies ----------------------------------------------------------------------------
_ASK_ROLE = ("who are you", "what are you", "your role", "your character", "claim", "what's your", "whats your",
             "你是谁", "你是什么", "你的角色", "你的身份", "你是啥", "什么角色")
_ASK_INFO = ("learn", "info", "know", "see", "saw", "what did you", "find out", "found",
             "你得知", "你知道", "查到", "看到", "有什么信息", "信息", "线索")
_ASK_SUS = ("who", "suspect", "sus", "demon", "evil", "minion", "trust", "think", "vote", "nominate",
            "怀疑", "嫌疑", "谁是", "投票", "提名", "相信", "觉得", "邪恶")
_BLAME = ("you're evil", "you are evil", "youre evil", "you're the demon", "you are the demon", "lying", "liar",
          "don't trust you", "dont trust you", "you're sus", "you are sus", "youre sus",
          "你是恶魔", "你是爪牙", "你在撒谎", "你撒谎", "不可信", "不信你", "你有嫌疑", "在撒谎")
_HELLO = ("hi", "hey", "hello", "morning", "yo")
_HELLO_ZH = ("你好", "大家好", "哈喽", "早上好")


def _names_in(game: Game, text: str) -> list[Player]:
    return [p for p in agents(game) if name_re(p.name).search(text)]


def _heard(game: Game, now: float, rng: random.Random) -> None:
    """Queue answers to new chat messages from people."""
    chat = game.estate.get("chat", [])
    seen = game.estate.get("agent_chat_seen", 0)
    game.estate["agent_chat_seen"] = chat[-1]["id"] if chat else 0
    queue = game.estate.setdefault("agent_replies", [])
    for m in chat:
        if m["id"] <= seen or is_agent(game.p(m["from"])):
            continue
        low = m["text"].lower()
        if m["to"] is not None:
            who = [game.p(m["to"])] if is_agent(game.p(m["to"])) else []
        else:
            who = _names_in(game, m["text"])
            if not who:
                chance = 1.0 if "?" in low else CHIME
                pool = [p for p in agents(game) if rng.random() < chance]
                who = rng.sample(pool, min(len(pool), 2 if "?" in low else 1))
        for p in who:
            queue.append({"pid": p.id, "msg": m["id"], "at": now + rng.uniform(*REPLY_DELAY)})
    del queue[:-40]


def _reply_text(game: Game, p: Player, m: dict, rng: random.Random) -> str:
    """An answer without a language model: pick lines by the words in the message."""
    low = m["text"].lower()
    words = set(re.findall(r"[a-z']+", low))
    claim = _claim(game, p, rng)
    named = bool(name_re(p.name).search(m["text"])) or m["to"] == p.id
    if named and any(b in low for b in _BLAME):
        return rng.choice([f"我真的是{claim}，看看别人吧。",
                           f"为什么是我？我是{claim}。", f"我懂，但我确实是{claim}。"])
    if any(k in low for k in _ASK_ROLE):
        return f"我是{claim}。"
    if any(k in low for k in _ASK_INFO):
        info = None if _evil(game, p) else _info_line(p)
        return f"我得知：{info}" if info else rng.choice(["还没有有用的信息。", "还没有能分享的信息，抱歉。"])
    if any(k in words for k in _ASK_SUS) or any(k in low for k in _ASK_SUS[1:]):
        others = [x for x in game.seated() if x is not p and game.living(x)]
        if _evil(game, p):
            others = [x for x in others if not _evil(game, x)] or others
        elif rng.random() < HUNCH:
            others = [x for x in others if _evil(game, x)] or others
        if others:
            x = rng.choice(others)
            return rng.choice([f"我会怀疑{x.name}。", f"{x.name}让我有点担心。",
                               f"还不确定，也许是{x.name}？"])
    if words & set(_HELLO) or any(k in low for k in _HELLO_ZH):
        return rng.choice(["你好！", "大家好。", "哈喽！"])
    return rng.choice(["嗯，还不确定。", "有道理。", "先多聊聊再提名吧。",
                       "我在听。", "也许吧，大家怎么看？"])


def _replies(game: Game, now: float, rng: random.Random, speak: Speak) -> bool:
    queue = game.estate.get("agent_replies", [])
    changed = False
    for r in list(queue):
        if now < r["at"]:
            continue
        p, mem = game.p(r["pid"]), _mem(game, game.p(r["pid"]))
        if now - mem.get("replied", 0) < REPLY_GAP:
            continue
        queue.remove(r)
        m = next((x for x in game.estate.get("chat", []) if x["id"] == r["msg"]), None)
        if m is None:
            continue
        sender = "某人（匿名）" if m.get("anon") else game.p(m["from"]).name
        to = m["from"] if m["to"] == p.id else None
        where = "私聊你" if to else "在群里说"
        mem["replied"] = mem["talked"] = now
        speak(p.id, f'{sender}{where}：“{m["text"]}”。{ANSWER}', _reply_text(game, p, m, rng), to)
        changed = True
    return changed


def urgent(reason: str) -> bool:
    """A reply to a person or a defense: a language model writes these before other talk."""
    return reason.endswith(ANSWER) or reason == DEFEND


def act(game: Game, now: float, rng: random.Random | None = None, speak: Speak | None = None,
        request_decision: RequestDecision | None = None) -> bool:
    """Let every agent act once if it wants to. Returns True when the game changed."""
    if not agents(game) or game.phase in ("lobby", "setup", "ended"):
        return False
    rng = rng or random.SystemRandom()
    speak = speak or (lambda pid, reason, text, to=None: _post(game, pid, text, now, to))
    _heard(game, now, rng)
    if game.phase == "night":
        game.estate["agent_replies"] = []   # the town is asleep
        return _night(game, now, rng, request_decision)
    changed = _replies(game, now, rng, speak)
    changed |= _day(game, now, rng, speak, request_decision)
    changed |= _nominate(game, now, rng, speak)
    changed |= _defend_and_vote(game, now, rng, speak)
    return changed


def _post(game: Game, pid: str, text: str, now: float, to: str | None = None) -> None:
    """Send an agent's message (to one player, or to everyone). Agents skip the one-message-a-second limit."""
    from .game import GameError

    game.estate.setdefault("chat_last", {}).pop(pid, None)
    try:
        game.send_chat(pid, text, to=to, now=now)
    except GameError:
        pass


# Talking with a language model ---------------------------------------------------------
# The model plays one agent. It gets only what that agent knows, like a human player.
_META = ("the user", "as an ai", "language model", "system prompt", "i am an agent", "i'm an agent",
         "作为ai", "作为人工智能", "语言模型", "系统提示")
# Hints that an evil agent is giving itself away, even without a character name.
_TELLS = ("evil team", "real identity", "true identity", "real character", "true character", "working together",
          "not trustworthy", "my team", "my teammate", "you're right", "you are right", "'s right",
          "邪恶阵营", "真实身份", "真实角色", "我的队友", "我的队伍", "你说得对", "你说得没错")
_ME = re.compile(r"\b(i|i'm|im|me|my|we|we're|us|our)\b", re.I)


def thread_history(game: Game, p: Player, to: str | None, limit: int = 12) -> list[dict]:
    """The conversation this agent is replying in, as model turns.

    Built from the chat log rather than kept separately: it is already per thread, so a
    private message can never leak into a public answer, and it is already dropped with
    the game. The agent's own lines become assistant turns, which is what lets it
    follow up on what it said earlier instead of answering every message cold.

    `to` is who the agent is answering: None for the public thread, otherwise the other
    player. A private message names its recipient, so the thread runs both ways.
    """
    def mine(m: dict) -> bool:
        if to is None:
            return m.get("to") is None
        return (m["from"] == to and m.get("to") == p.id) or (m["from"] == p.id and m.get("to") == to)

    out = []
    for m in game.estate.get("chat", []):
        if not mine(m):
            continue
        if m["from"] == p.id:
            out.append({"role": "assistant", "content": m["text"]})
        else:
            who = "有人" if m.get("anon") else game.p(m["from"]).name
            out.append({"role": "user", "content": f"{who}：{m['text']}"})
    return out[-limit:]


def llm_prompt(game: Game, p: Player, reason: str) -> tuple[str, str]:
    R = game.edition
    claim = _claim(game, p, random.SystemRandom())
    if _evil(game, p):
        team = [f"{x.name}（{R.roles[x.role].name}）" for x in game.seated() if _evil(game, x) and x is not p]
        side = (f"你秘密属于邪恶阵营：你是{R.roles[p.role].name}。"
                f"绝不能暴露这一点。声称自己是{claim}，表现得像一名善良玩家。"
                f"你的邪恶队友：{'、'.join(team) or '未知'}。绝不能点名或指控他们。"
                f"若有人问起或指控你，冷静否认，并坚持说你是{claim}。")
    elif R.roles[p.shown].team == "evil":
        # 疯子以恶魔身份登场，但真实阵营仍是善良。这里必须按他「以为的身份」写提示，
        # 不能把真实善良阵营或真实邪恶队友塞进他的聊天上下文。
        side = (f"你以为自己是恶魔：你是{R.roles[p.shown].name}。"
                f"坚持声称自己是{claim}，像恶魔一样讨论夜间选择。"
                "你不知道任何玩家的真实阵营，不要谈论真实队友。")
    else:
        side = (f"你属于善良阵营。你是{R.roles[p.shown].name}。"
                "诚实说明你的角色和你得知的信息。你的目标是找出恶魔。")
    system = (f"你是{p.name}，血染钟楼对局中的一名玩家，正在和其他玩家聊天。{side}"
              "用简体中文写一条简短发言：1到2句、不超过40字、口语化、第一人称。"
              "不要引号、不要署名、不要表情符号。"
              "下面是你和对方前面说过的话，接着聊，不要重复自己说过的。")
    notes = [e["text"] for e in p.log[-6:]]
    user = "\n".join([
        f"第{game.day}天。存活：{'、'.join(x.name for x in game.seated() if game.living(x))}。",
        "你私下得知的信息：", *(notes or ["无"]),
        "最近的公开事件：", *[f"{e['label']}：{e['text']}" for e in game.public_log[-8:]],
        f"现在：{reason}",
    ])
    return system, user


def llm_check(game: Game, p: Player, text: str) -> str | None:
    """The model's message, or None when the fallback must be used instead."""
    text = (text or "").strip().strip('"').strip()
    if text.lower().startswith(f"{p.name.lower()}:"):
        text = text[len(p.name) + 1:].strip()
    low = text.lower()
    if not text or any(m in low for m in _META):
        return None
    if _evil(game, p):
        # An evil agent only claims good characters, so any evil character name in its
        # message gives away itself or a teammate (a Spy knows the whole Grimoire).
        evil = [r.name for r in game.edition.roles.values() if r.team == "evil"]
        mates = [x.name for x in game.seated() if x is not p and _evil(game, x)]
        names = evil + mates + [n[:-1] + "ies" for n in evil if n.endswith("y")]   # Spy: spies

        def _leaked(n: str) -> bool:
            return name_re(n, plural=True).search(text) is not None

        if any(_leaked(n) for n in names) \
                or any(t in low.replace("’", "'") for t in _TELLS) \
                or any(("evil" in part or "邪恶" in part) and (_ME.search(part) or "我" in part)
                       for part in re.split(r"[.!?。！？]", low)):
            return None      # it gave itself or its team away
    return text[:300]
