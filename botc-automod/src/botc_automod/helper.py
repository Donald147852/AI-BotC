"""The helpful narrator: small talk with a player who is learning.

The host turns it on for everyone or only for the players they mark as
learning (setting "helper": 0 off, 1 learners, 2 everyone). There is one
way to talk to the narrator and it is unlimited: a plain conversation,
remembered per player. It knows no secret and never names anyone, so
nothing here can hand a player information the town does not have.

There used to be a second, once-a-day "tip" card next to the chat. It
carried the same rules advice the chat already gives, plus a nudge
toward another player - which is exactly the "ask the Storyteller a
question" button the town found redundant. It is gone: one card, one way
to talk (see static/app.js narratorCard).
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING

from .editions.rules import edition_name
from .textkit import name_re

if TYPE_CHECKING:
    from .game import Game, Player

OFF, LEARNERS, EVERYONE = 0, 1, 2
DAY_PHASES = ("day", "nominations", "defense", "vote")
MAX_QUESTION = 200
MAX_ANSWER = 500
_rng = random.SystemRandom()   # never the game's rng: nothing here may change the game


def mode(game: Game) -> int:
    return int(game.settings.get("helper", OFF))


def is_learner(game: Game, pid: str) -> bool:
    return pid in game.estate.get("learners", [])


def can_chat(game: Game, p: Player) -> bool:
    """Small talk with the narrator: never counted, and the only way in.

    No phase restriction beyond "the game is running" - a conversation is
    as welcome at night as by day, unlike the old daily tip.
    """
    m = mode(game)
    if m == OFF or (m == LEARNERS and not is_learner(game, p.id)):
        return False
    return (p.seat is not None and bool(p.shown) and p.shown in game.edition.roles
            and game.phase not in ("lobby", "setup", "ended"))


# The language model ---------------------------------------------------------------


def _hide_names(text: str, names: list[str]) -> str:
    for n in sorted(names, key=len, reverse=True):
        text = name_re(n).sub("另一名玩家", text)
    return text


def _context(game: Game, p: Player, team: str) -> list[str]:
    """What this player may be told about the game right now. Player names are hidden later."""
    ed = game.edition
    role = ed.roles[p.shown]
    notes = [f"{e['label']}: {e['text']}" for e in p.log[-10:]]
    public = [f"{e['label']}: {e['text']}" for e in game.public_log[-12:]]
    alive = sum(1 for x in game.seated() if game.living(x))
    team_zh = {"good": "善良", "evil": "邪恶"}.get(team, team)
    return [
        f"剧本：{edition_name(ed)}。第{game.day}天。{len(game.seated())}名玩家中{alive}人存活。",
        f"该玩家的角色：{role.name}。技能：{role.ability}",
        f"该玩家认为自己属于{team_zh}阵营。他{'存活' if game.living(p) else '已死亡'}。",
        "他私下得知的信息：", *(notes or ["暂无"]),
        "公开事件：", *(public or ["暂无"]),
    ]


# Small talk with the narrator -------------------------------------------------------
# 聊天是唯一入口（「提示说书人」那张卡去掉了），所以不计数、不限次数。局势放进系统提示，
# 历史记录保持纯对话——如果每一轮都把整个局势重复一遍，几个回合之后提示词会炸开，
# 模型还会看到好几天前的事实陈述。
CHAT_SYSTEM = (
    "你是血染钟楼对局的说书人，正在和一名玩家闲聊。下面是这名玩家现在知道的局势，"
    "你只知道这些，不知道任何秘密。\n"
    "{context}\n"
    "规则：\n"
    "- 用简体中文，口语化，每次最多3个短句。可以聊规则、角色能力、怎么玩、刚才发生了什么。\n"
    "- 记得你们前面聊过什么，能接住追问（“那另一个呢”“为什么”）。\n"
    "- 绝不点名任何玩家，绝不猜测谁是邪恶、恶魔、爪牙、醉酒或中毒。\n"
    "- 绝不回答是或否，绝不说某玩家是或不是什么。\n"
    "- 绝不编造本局的事实。\n"
    "- 若玩家索要秘密或要你替他做决定，温和地说明说书人无法透露，然后聊点别的。"
)

CHAT_KEEP_TURNS = 12      # messages, i.e. six exchanges; older turns are dropped


def chat_system(game: Game, p: Player, team: str) -> str:
    return hide_names(game, p, CHAT_SYSTEM.format(context="\n".join(_context(game, p, team))))


def hide_names(game: Game, p: Player, text: str) -> str:
    """Every other player's name replaced. Anything sent to the model goes through this."""
    return _hide_names(text, [x.name for x in game.players.values() if x is not p])


def chat_message(text: str) -> str:
    """One thing the player said, tidied. Names are hidden later, per model call."""
    return " ".join(text.split())[:MAX_QUESTION]


# Answers that sound like a verdict. The model knows no secret, so a verdict is made up,
# but a learner would believe "the narrator". Found with scripts/helper_bench.py.
_VERDICT_START = re.compile(r"^\W*(yes|no|nope|yeah|definitely|probably|certainly|likely|correct|true|false)\b", re.I)
# 中文判决开头：模型用"是的/不/没有…"直接回答玩家的是否问题，就构成了判决。
# 英文的 _VERDICT_START 靠 \b 区分 "Nothing" 和 "No"；中文没有词边界，所以要求紧随
# 一个标点（可带一个语气词）——"不是所有的信息都可靠"这类一般性建议因此不会误伤。
_VERDICT_START_ZH = re.compile(
    r"^\s*(是的|对的|对|没错|不对|不是|没有|不|嗯|大概|也许|可能|肯定|一定)[吧呀啊呢了]?[，。！？、,.!?]")
_VERDICT = re.compile(r"(?<!whether )(?<!if )\b(another player|this player|that player|they|he|she)\s+(is|are)\s+(definitely\s+|probably\s+"
                      r"|likely\s+|surely\s+)?(not\s+)?(evil|good|the demon|a demon|a minion|lying|drunk|poisoned)\b", re.I)
# The model talking about the prompt instead of to the player (leaked reasoning).
_META = re.compile(r"\b(the user|as an ai|system prompt|my instructions|the narrator's rules)\b"
                   r"|作为(一个)?(大?语言模型|ai|人工智能)|系统提示|我的指令", re.I)
# 中文判决：模型不知道秘密，任何“某人是恶魔/爪牙/邪恶…”的断言都是编造。
# 主语含人称与指示代词，副词与否定皆可选——“他一定不是恶魔”同样是判决。
_VERDICT_ZH = re.compile(
    r"(他|她|它|该玩家|这名玩家|另一名玩家|此人|这个人|那个人|其)"
    r"\s*(一定|肯定|应该|大概|可能|就|也许|未必)?\s*(不|没|并非|根本不是|并不是)?\s*是\s*"
    r"(恶魔|爪牙|邪恶|善良|酒鬼|醉酒|中毒|骗子|在撒谎)")
# 无主语判决：「其中有一人是爪牙」「场上肯定有恶魔」「玩家中有中毒的情况」——模型
# 不知道秘密，任何带明确数量或确定性断言的阵营/角色统计都是编造的。Hedge（可能/也许/
# 如果/就算）不拦——那是推测或恒真的废话（场上总有恶魔），不是判决；这与英文
# (?<!whether )(?<!if ) 是同一条思路。"场上有两名可能是恶魔的玩家"这类带 hedge
# 的数量句也放行：gap 的字符类排除了 [可也许大或]，hedge 词无法从缝里穿过去。
_VERDICT_ZH_ANON = re.compile(
    r"(?:^|(?<=[。！？；;，,\n\s]))"
    r"(其中|场上|这局|本局|游戏中|玩家中|你们中|存活玩家中|剩余玩家中)"
    r"(?!总|总是|一向|通常|一般而言|可能|也许|大概|或许|若|如果|假如|就算|即使|未必|不一定|似乎|貌似|好像|怀疑|担心)"
    r"(?:"
        r"[，,]?\s*(?:有\s*)?[零一二两三四五六七八九十\d]+\s*(?:名|个|人|位)?\s*人?\s*(?:是\s*)?(?![可许大或])"
        r"|[，,]?\s*(?:肯定|一定|必然|绝对|确实|的确|必定)\s*(?:有|是)\s*(?![可许大或])"
        r"|[，,]?\s*有\s*(?![可许大或])"
    r")"
    r"[^\s。！？\n可也许大或]{0,8}?"
    r"(恶魔|爪牙|邪恶|善良|酒鬼|醉酒|中毒|骗子|在撒谎)")


def safe_answer(game: Game, p: Player, text: str) -> str | None:
    """The model's answer, or None when it must not be shown."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    if not text or _VERDICT_START.search(text) or _VERDICT_START_ZH.search(text) \
            or _VERDICT.search(text) or _VERDICT_ZH.search(text) \
            or _VERDICT_ZH_ANON.search(text) or _META.search(text):
        return None
    for x in game.players.values():
        if x is p:
            continue
        if name_re(x.name, plural=True).search(text):
            return None
    if len(text) > MAX_ANSWER:
        cut = text[:MAX_ANSWER]
        text = cut[:cut.rfind(".") + 1] or cut
    return text
