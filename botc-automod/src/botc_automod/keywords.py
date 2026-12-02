"""Keyword tasks: an in-person meeting game played alongside Blood on the Clocktower.

With the host's option "irl_tasks" on, each day starts with a keyword for
every human player (agents take no part). The players form one loop:
each player must meet the next one in person and get their keyword. Each
player learns their own keyword and who needs it.

    right keyword from your target      +2 karma
    3 wrong tries, or the day ends      -1 karma (once)
    another player's keyword, correct   +1 for you; -1 for its owner and
                                        for the player meant to get it
                                        (only after your own task is done)

Three wrong tries end your tries for the day. Keywords never travel
through the chat (Game.hide_keywords). Karma changes apply only with the
karma option on. State lives in game.estate["irl"].
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .game import Game, Player

TRIES = 3
WIN, MISS, SNOOP, LEAK = 2, -1, 1, -1
# 暗号要当面说出口，用常见名词；中文词 .upper()/.lower() 是恒等操作，
# 遮罩走 textkit（中文没有词边界，按子串匹配），见 game.hide_keywords。
WORDS = """
橡实 船锚 苹果 箭矢 獾 班卓琴 木桶 烽火 主教 毛毯 篝火 荆棘 水桶
纽扣 卷心菜 蜡烛 峡谷 胡萝卜 城堡 地窖 樱桃 烟囱 余烬 三叶草 蛛网 彗星
罗盘 黄铜 蟋蟀 王冠 匕首 雏菊 巨龙 火星 猎鹰 羽毛 提琴 森林 化石
花园 幽灵 高脚杯 花岗岩 港口 丰收 榛子 刺猬 头盔 隐士 蜂蜜 沙漏
冰山 象牙 碧玉 水壶 灯笼 柠檬 灯塔 蜥蜴 挂坠 枫树 大理石 草地
手套 月光 研钵 蘑菇 花蜜 肉豆蔻 牡蛎 船桨 欧芹 鹅卵石 胡椒 腌菜
枕头 海盗 李子 口袋 魔药 南瓜 羽毛笔 渡鸦 缎带 谜语 火箭 马鞍 蓝宝石
稻草人 影子 铁锹 白银 麻雀 纺锤 松鼠 茶杯 顶针 蓟草 雷霆
郁金香 芜菁 天鹅绒 核桃 口哨 柳树 窗户 巫师 蓍草 微风
""".split()

_rng = random.SystemRandom()   # never the game's rng: tasks must not change the game


def on(game: Game) -> bool:
    return bool(game.settings.get("irl_tasks", 0))


def humans(game: Game) -> list[Player]:
    return [p for p in game.seated() if not getattr(p, "agent", False)]


def assign(game: Game) -> None:
    """A new loop and new keywords for today."""
    game.estate.pop("irl", None)
    people = humans(game)
    if not on(game) or len(people) < 2:
        return
    _rng.shuffle(people)
    words = _rng.sample(WORDS, len(people))
    st = game.estate["irl"] = {"day": game.day, "words": {}, "target": {}, "done": {}, "wrong": {},
                               "found": {}, "missed": []}
    for i, p in enumerate(people):
        st["words"][p.id] = words[i]
        st["target"][p.id] = people[(i + 1) % len(people)].id
    for p in people:
        receiver = next(x for x, t in st["target"].items() if t == p.id)
        p.note(game.label(), f"暗号任务：你今天的暗号是{st['words'][p.id].upper()}。"
                             f"{game.p(receiver).name}需要它：只能当面告诉ta。"
                             f"你的任务：找到{game.p(st['target'][p.id]).name}，拿到ta的暗号。")


def active(game: Game) -> dict | None:
    st = game.estate.get("irl")
    return st if st and st["day"] == game.day else None


def _karma(game: Game, p: Player, delta: int) -> None:
    if game.settings.get("karma", 1):
        p.karma += delta


def submit(game: Game, pid: str, owner: str, word: str) -> str:
    """Enter `owner`'s keyword. Returns the message for the player."""
    from .game import GameError

    st = active(game)
    if st is None or game.phase not in ("day", "nominations", "defense", "vote") or game.stage == "narration":
        raise GameError("现在没有关键词任务。")
    if pid not in st["words"]:
        raise GameError("你今天没有关键词任务。")
    if owner not in st["words"] or owner == pid:
        raise GameError("选择今天有关键词的另一名玩家。")
    if st["wrong"].get(pid, 0) >= TRIES:
        raise GameError("你今天没有剩余机会了。")
    p, o = game.p(pid), game.p(owner)
    right = " ".join(str(word).split()).lower() == st["words"][owner]
    mine = owner == st["target"][pid]
    if mine and st["done"].get(pid):
        raise GameError(f"你已经有了{o.name}的关键词。")
    if not mine:
        if not st["done"].get(pid):
            raise GameError(f"先拿到{game.p(st['target'][pid]).name}的关键词。")
        if owner in st["found"].get(pid, []):
            raise GameError(f"你已经找到了{o.name}的关键词。")
    if not right:
        st["wrong"][pid] = st["wrong"].get(pid, 0) + 1
        left = TRIES - st["wrong"][pid]
        if left == 0 and not st["done"].get(pid) and pid not in st["missed"]:
            st["missed"].append(pid)
            _karma(game, p, MISS)
            p.note(game.label(), "暗号任务：今天没有次数了，你错过了暗号（善恶值−1）。")
            return "错了。你今天没有次数了（善恶值−1）。"
        return f"错了。今天还剩 {left} 次。"
    if mine:
        st["done"][pid] = True
        _karma(game, p, WIN)
        p.note(game.label(), f"暗号任务：你拿到了{o.name}的暗号（善恶值+{WIN}）。"
                             "现在可以去试别人的暗号了。")
        return f"对！善恶值+{WIN}。现在可以去试别人的暗号了。"
    st["found"].setdefault(pid, []).append(owner)
    receiver = game.p(next(x for x, t in st["target"].items() if t == owner))
    _karma(game, p, SNOOP)
    p.note(game.label(), f"暗号任务：你找到了{o.name}的暗号（善恶值+{SNOOP}）。")
    for x in (o, receiver):
        _karma(game, x, LEAK)
        x.note(game.label(), f"暗号任务：别人找到了{o.name}的暗号（善恶值{LEAK}）。")
    return f"对！那是{o.name}的暗号。善恶值+{SNOOP}。"


def close(game: Game) -> None:
    """The day ends: whoever did not get their keyword misses it."""
    st = game.estate.get("irl")
    if not st or st.get("closed"):
        return
    st["closed"] = True
    for pid in st["words"]:
        if not st["done"].get(pid) and pid not in st["missed"] and pid in game.players:
            st["missed"].append(pid)
            p = game.p(pid)
            _karma(game, p, MISS)
            p.note(game.label(), "暗号任务：白天结束前你没能拿到暗号（善恶值−1）。")


def view(game: Game, pid: str) -> dict | None:
    st = active(game)
    if st is None or pid not in st["words"] or st.get("closed"):
        return None
    receiver = next(x for x, t in st["target"].items() if t == pid)
    return {"word": st["words"][pid], "give_to": receiver, "target": st["target"][pid],
            "done": bool(st["done"].get(pid)), "left": TRIES - st["wrong"].get(pid, 0),
            "found": st["found"].get(pid, []), "players": [x for x in st["words"] if x != pid]}
