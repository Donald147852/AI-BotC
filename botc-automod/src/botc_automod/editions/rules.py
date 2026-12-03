"""The shared rules engine for character-based editions.

Every character is a `Char` subclass with hooks. `ScriptEdition` runs any
list of characters: the setup, the two-stage night in official night
order, deaths and their triggers, day actions and win checks. Trouble
Brewing, Bad Moon Rising and Sects & Violets are three such lists.

Terms used in this file:
    role       the true character of a player (p.role)
    shown      the character a player believes they are (p.shown). It
               differs for the Drunk and the Lunatic.
    acting     a player "acts as" X if X is their shown character or an
               ability they gained (Philosopher). Tasks come from this.
    works      the player truly has the ability, is alive (or the ability
               works while dead), and is not drunk or poisoned.
    status     a timed effect on a player: poisoned, drunk, safe, cursed,
               mad. It ends at a dusk or a dawn, or never.
    abnormal   an ability that worked abnormally because of another
               character. The Mathematician counts these.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from .base import Edition, Role

if TYPE_CHECKING:
    from ..game import Game, Player

DATA = Path(__file__).parent / "data"

# players: (townsfolk, outsiders, minions, demons)
DISTRIBUTION = {
    5: (3, 0, 1, 1), 6: (3, 1, 1, 1), 7: (5, 0, 1, 1), 8: (5, 1, 1, 1),
    9: (5, 2, 1, 1), 10: (7, 0, 2, 1), 11: (7, 1, 2, 1), 12: (7, 2, 2, 1),
    13: (9, 0, 3, 1), 14: (9, 1, 3, 1), 15: (9, 2, 3, 1),
}

INFO_KEYS = ("minion_info", "demon_info", "storyteller", "new_character")

# 状态/阵营等内部枚举的中文显示名（原始值不变，仅用于展示）。
# 只收角色真正会产出的 kind：poisoned/drunk 在 player_notes 里被折叠成"醉酒或中毒"，
# 不单独走这张表；"safe" 无任何角色产出，勿添。
STATUS_ZH = {
    "safe_demon": "恶魔保护", "safe_all": "完全保护",
    "safe_exec": "处决保护",
    "poisoned": "中毒", "drunk": "醉酒", "cursed": "被诅咒", "mad": "被洗脑",
}
ALIGN_ZH = {"good": "善良", "evil": "邪恶"}
KIND_ZH = {"townsfolk": "镇民", "outsider": "外来者", "minion": "爪牙", "demon": "恶魔"}
EDITION_ZH = {"tb": "暗流涌动", "bmr": "黯月初升", "snv": "梦殒春宵"}


def edition_name(ed) -> str:
    """剧本的显示名：三个剧本都有官方中文译名，未知剧本回退原名。"""
    return EDITION_ZH.get(ed.id, ed.name)


def load_wiki(name: str) -> dict:
    f = DATA / f"{name}.json"
    return json.loads(f.read_text(encoding="utf-8"))["characters"] if f.exists() else {}


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

def choose(key: str, title: str, text: str, pick: int, candidates: list[str],
           allow_none: bool = False) -> dict:
    return {"kind": "choose", "key": key, "title": title, "text": text, "pick": pick,
            "candidates": candidates, "allow_none": allow_none}


def choose_character(key: str, title: str, text: str, options: list[Role],
                     allow_none: bool = False) -> dict:
    return {"kind": "character", "key": key, "title": title, "text": text,
            "options": [{"id": r.id, "name": r.name, "type": r.type} for r in options],
            "allow_none": allow_none}


def choose_player_character(key: str, title: str, text: str, candidates: list[str],
                            options: list[Role]) -> dict:
    return {"kind": "player_character", "key": key, "title": title, "text": text,
            "candidates": candidates,
            "options": [{"id": r.id, "name": r.name, "type": r.type} for r in options]}


def info(key: str, title: str, lines: list[str]) -> dict:
    return {"kind": "info", "key": key, "title": title, "lines": lines}


def _registration_snapshot(estate: dict, label: str, asker_id: str, ability: str) -> dict:
    """取出本次能力询问实际使用的登记结果，供信息审计独立复核。"""
    cache = estate.get("reg", {})
    prefix = f"{label}|{asker_id}|{ability}|"
    out = {k[len(prefix):]: v for k, v in cache.items() if k.startswith(prefix)}
    # 兼容旧版 label:pid 缓存与旧审计档案。
    for k, v in cache.items():
        if k.startswith(label + ":"):
            out.setdefault(k.split(":", 1)[1], v)
    return out


# ---------------------------------------------------------------------------
# Characters
# ---------------------------------------------------------------------------

class Char:
    """One character. Subclasses override only the hooks they need."""

    id = ""
    name = ""
    type = ""            # townsfolk | outsider | minion | demon
    style = "chill"      # chill | think (for the preference deal)
    tip = ""
    first_night = False  # wakes on the first night
    other_nights = False  # wakes on other nights
    works_dead = False   # the ability still works while dead
    auto_ok = True       # False: needs a human storyteller (madness)
    outsider_mod: tuple[int, ...] = ()  # setup change to the Outsider count, one is picked

    def available(self, game: Game) -> bool:
        """May the deal include this character in this game?"""
        return self.auto_ok or game.mode == "human"

    def role(self, ability: str) -> Role:
        return Role(self.id, self.name, self.type, ability, self.style, self.tip)

    # Setup -------------------------------------------------------------
    def setup(self, R: ScriptEdition, game: Game, p: Player) -> None:
        """After the deal, for the player who truly has this character."""

    def retire(self, R: ScriptEdition, game: Game, p: Player) -> None:
        """This player no longer has this character: drop what its setup put in the estate.

        官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
        换角色之后，旧角色在开局时定下的东西不能留着：镜像双子被换掉，estate["twins"]
        还指着他，twins_block 就会让一个已经不是镜像双子的玩家挡住善良获胜。
        """

    # Night -------------------------------------------------------------
    def task(self, R: ScriptEdition, game: Game, p: Player, first: bool) -> dict | None:
        """Stage A task for a player acting as this character."""
        return None

    def before_step(self, R: ScriptEdition, game: Game, first: bool) -> None:
        """轮到该角色前的准备动作；默认什么都不做。"""

    def step(self, R: ScriptEdition, ctx: Ctx) -> None:
        """This character's place in the night order."""
        for p in R.acting(ctx.game, self.id):
            self.resolve(R, ctx, p, ctx.answer(p, self.id))
            if self.first_night:
                ctx.resolved.add((p.id, self.id))

    def resolve(self, R: ScriptEdition, ctx: Ctx, p: Player, ans) -> None:
        pass

    def resolve_b(self, R: ScriptEdition, ctx: Ctx, p: Player, ans) -> None:
        """A stage B answer with this character's key (Ravenkeeper, Barber...)."""
        self.resolve(R, ctx, p, ans)

    # Deaths --------------------------------------------------------------
    def on_death(self, R: ScriptEdition, game: Game, p: Player, cause: str, ctx: Ctx | None,
                 source: Player | None = None) -> None:
        """p truly had this character and just died."""

    # Day -------------------------------------------------------------------
    def day_action(self, R: ScriptEdition, game: Game, p: Player) -> dict | None:
        """A day action a player acting as this character may take now."""
        return None

    def public_action(self, R: ScriptEdition, game: Game, p: Player | None = None) -> dict | None:
        """A public day action any living player may claim (Slayer, Gossip, Juggler)."""
        return None

    def do_action(self, R: ScriptEdition, game: Game, p: Player, payload: dict) -> None:
        pass


class Ctx:
    """State for resolving one night stage."""

    def __init__(self, game: Game, answers: dict[str, dict], stage: str, R: ScriptEdition | None = None):
        self.game = game
        self.R = R
        self.first = game.night == 1
        self.answers = answers
        self.stage = stage
        self.out: dict[str, list[dict]] = defaultdict(list)   # stage B tasks
        self.messages: dict[str, list[str]] = defaultdict(list)  # stage B results
        self.resolved: set[tuple[str, str]] = set()  # abilities already resolved this night

    def answer(self, p: Player, key: str):
        return self.answers.get(p.id, {}).get(key)

    def tell(self, p: Player, title: str, lines: list[str], key: str = "") -> None:
        if self.R is not None and self.game.estate.get("audit") is not None:
            self.R.audit_record(self.game, p, key, lines)
        if self.stage == "A":
            self.out[p.id].append(info(key or "storyteller", title, lines))
        else:
            self.messages[p.id].extend(lines)


# ---------------------------------------------------------------------------
# The edition
# ---------------------------------------------------------------------------

class ScriptEdition(Edition):
    """An edition defined by a list of characters and two night orders."""

    chars: dict[str, Char] = {}
    first_order: list[str] = []
    other_order: list[str] = []
    wiki_name = ""

    def __init__(self):
        self.wiki = load_wiki(self.wiki_name)
        self.roles = {c.id: c.role(self.wiki.get(c.id, {}).get("ability", "")) for c in self.chars.values()}

    # Basic facts -------------------------------------------------------------
    def of_type(self, t: str) -> list[str]:
        return [c.id for c in self.chars.values() if c.type == t]

    def type_of(self, role: str) -> str:
        return self.roles[role].type

    def alignment(self, p: Player) -> str:
        return p.alignment or self.roles[p.role].team

    def living(self, game: Game) -> list[Player]:
        """Players who count as alive to everyone (a fake-dead Zombuul does not)."""
        return [p for p in game.seated() if p.alive and not p.fake_dead]

    def in_play(self, game: Game, role: str) -> Player | None:
        return next((p for p in game.seated() if p.role == role), None)

    def acting(self, game: Game, cid: str) -> list[Player]:
        c = self.chars[cid]
        out = []
        for p in game.seated():
            if cid != p.shown and cid not in p.gained:
                continue
            if p.alive or c.works_dead or self.keeps_ability_dead(game, p):
                if not p.fake_dead:
                    out.append(p)
        return out

    def ability_since(self, game: Game, p: Player, cid: str) -> int:
        """这名玩家从第几夜起持有 cid 这个能力。没记过就是第 1 夜（发牌带来的）。

        官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色
        变化的当晚产生效果。」《八》：「如果带有『在你的首个夜晚』角色在游戏中途被创造，
        这些角色会尽可能快地进行进场能力的效果结算。」「在你的首个夜晚」说的是这名玩家
        持有这个角色的第一个夜晚，不是全局的第 1 夜——所以麻脸巫婆第 2 夜造出来的钟表匠，
        第 2 夜就得报距离。
        """
        return game.estate.setdefault("ability_since", {}).get(p.id, {}).get(cid, 1)

    def mark_ability(self, game: Game, p: Player, cid: str) -> None:
        """记下 p 从哪一夜开始持有 cid。开局阶段不记，让默认值第 1 夜生效。

        白天换的角色，「当晚」指的是接下来那一夜，不是刚刚过去的那个夜晚——官方
        《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色
        变化的当晚产生效果。」主持人在第 2 天把祖母换上桌，她该在第 2 夜开口，不是第 1 夜。
        """
        if game.phase in ("lobby", "setup"):
            return
        # day / nominations / defense / vote 都是夜晚结算之后的白天阶段，game.night 还是
        # 刚结束的那个夜晚；这一类的「今晚」要 +1。
        when = game.night + 1 if game.phase != "night" else game.night
        game.estate.setdefault("ability_since", {}).setdefault(p.id, {})[cid] = when

    def shown_for(self, game: Game, p: Player, role: str) -> str:
        """这名玩家换了 role 之后，应该以为自己是什么角色。

        官方呆瓜：「你不知道自己是醉鬼，你以为自己是镇民」；疯子：「你以为自己是恶魔」。
        发牌时就是这么设的（Variant.deal），换角色的时候也得一样：麻脸巫婆把一名玩家变成
        呆瓜，他一看手机却写着「醉鬼」，这条能力就等于白设计了。同理方古侵染、红唇女郎
        接棒、舞蛇人交换角色，走的都是 become，都得过这一关。
        """
        if role == "drunk":
            if p.shown and p.shown != "drunk" and self.roles[p.shown].type == "townsfolk":
                return p.shown                       # 保留他原来的认知
            taken = {q.role for q in game.seated()}
            free = [x for x in self.of_type("townsfolk") if x != "drunk" and x not in taken]
            return game.rng.choice(free) if free else self.of_type("townsfolk")[0]
        if role == "lunatic":
            demon = next((x for x in game.seated()
                          if self.type_of(x.role) == "demon" and x is not p), None)
            return demon.role if demon else self.of_type("demon")[0]
        return role

    def keeps_ability_dead(self, game: Game, p: Player,
                           _seen: frozenset = frozenset()) -> bool:
        """Vigormortis: Minions it killed keep their ability while it lives."""
        es = game.estate
        if p.id in es.get("vig_minions", []) and self.type_of(p.role) != "minion":
            # 官方：死亡爪牙变成非爪牙后，不再保留能力，也不会再恢复。
            es["vig_minions"] = [x for x in es.get("vig_minions", []) if x != p.id]
            es.get("vig_poison", {}).pop(p.id, None)
        if p.id not in es.get("vig_minions", []) or self.type_of(p.role) != "minion":
            return False
        vig = self.in_play(game, "vigormortis")
        if not vig or not vig.alive:
            return False
        if vig.id in _seen:
            # 官方范例：亡骨魔杀死的女巫仍能诅咒并杀死提名人。判断女巫是否保留能力时
            # 会检查亡骨魔是否中毒，而女巫的诅咒又可能正是这份中毒的来源；遇到这条环
            # 不能把保留能力判成 False，否则诅咒会自我取消并无限递归。
            return True
        return not self.malfunction(game, vig, _seen | {p.id, vig.id})

    # Statuses -------------------------------------------------------------------
    def add_status(self, game: Game, pid: str, kind: str, source: str, until: str,
                   source_pid: str | None = None, source_role: str | None = None,
                   source_death_only: bool = False) -> None:
        """until: 'dusk' (next dusk), 'dawn' (next dawn), 'dusk+N', 'dawn+N' or 'never'.

        source_pid 把状态绑定到具体来源，source_role 记录来源当时使用的能力。
        官方规则明确：来源死亡、醉酒、中毒或失去角色能力时，其持续型效果立即终止；
        亡骨魔保留能力的死亡爪牙是例外，由 keeps_ability_dead 处理。
        source_death_only 用于交换角色后仍然有效的毒：换角色不取消，来源死亡才结束。

        时刻的口径（begin_night 先把 night 加一，再调 on_dusk；dawn 不动 night）：
        第 N 夜加的状态，'dusk' 在第 N+1 夜降临时过期，也就是撑过第 N 个白天；
        'dawn' 在第 N 夜结束的黎明过期，只保这一夜；'dawn+1' 撑到第 N+1 夜结束的黎明。
        """
        n = game.night if game.phase == "night" else game.night
        if until == "dusk":
            end = ("dusk", n + 1)
        elif until.startswith("dusk+"):
            end = ("dusk", n + int(until[5:]))
        elif until == "dawn":
            end = ("dawn", n)
        elif until.startswith("dawn+"):
            end = ("dawn", n + int(until[5:]))
        else:
            end = ("never", 0)
        game.estate.setdefault("status", []).append(
            {"pid": pid, "kind": kind, "source": source, "end": end, "src": source_pid,
             "src_role": source_role, "source_death_only": source_death_only})

    def expire(self, game: Game, event: str) -> None:
        n = game.night
        game.estate["status"] = [s for s in game.estate.get("status", [])
                                 if not (s["end"][0] == event and s["end"][1] <= n)]

    def statuses(self, game: Game, pid: str, _seen: frozenset = frozenset()) -> list[dict]:
        out = []
        for s in game.estate.get("status", []):
            if s["pid"] != pid:
                continue
            if s.get("prank") and self.type_of(game.p(pid).role) == "demon":
                continue   # see Game.annoy
            src = s.get("src")
            if src:
                sp = game.p(src)
                src_role = s.get("src_role")
                if not src_role:
                    # 旧存档没有记录来源能力：先按显示名反查，查不到再退回当前角色。
                    src_role = next((r.id for r in self.roles.values()
                                     if r.name == s.get("source")), sp.role)
                death_only = s.get("source_death_only", False)
                if not death_only and not self.holds(sp, src_role):
                    continue
                if src != pid:
                    if not sp.alive and not self.keeps_ability_dead(game, sp, _seen | {pid}):
                        continue
                    if not death_only and (src in _seen or self.malfunction(game, sp, _seen | {pid})):
                        continue
                # 自来源状态（投毒者毒自己、侍臣灌醉自己）不能再递归检查来源是否醉酒，
                # 否则 statuses → malfunction → statuses 会把这条状态本身跳过。
            out.append(s)
        return out

    def has(self, game: Game, p: Player, kind: str) -> bool:
        return any(s["kind"] == kind for s in self.statuses(game, p.id))

    def malfunction(self, game: Game, p: Player, _seen: frozenset = frozenset()) -> bool:
        """Drunk or poisoned, by any means."""
        if p.role in ("drunk", "lunatic") and p.shown != p.role:
            return True
        seen = _seen | {p.id}
        if any(s["kind"] in ("poisoned", "drunk") for s in self.statuses(game, p.id, seen)):
            return True
        return p.id in self.dynamic_poison(game, seen) or p.id in self.philosopher_drunk(game, seen)

    def dynamic_poison(self, game: Game, seen: frozenset) -> set[str]:
        """Poison that follows the Grimoire: No Dashii, Vigormortis, Pukka."""
        out: set[str] = set()
        es = game.estate
        for nd in (p for p in game.seated() if p.role == "nodashii" and p.alive):
            if nd.id not in seen and not self._malf_basic(game, nd, seen):
                out |= {x.id for x in self.townsfolk_neighbours(game, nd)}
        for mid, tid in list(es.get("vig_poison", {}).items()):
            if self.type_of(game.p(mid).role) != "minion":
                es["vig_minions"] = [x for x in es.get("vig_minions", []) if x != mid]
                es["vig_poison"].pop(mid, None)
        vig = self.in_play(game, "vigormortis")
        if vig and vig.alive and vig.id not in seen and not self._malf_basic(game, vig, seen):
            for mid in es.get("vig_poison", {}):
                # 亡骨魔的毒跟着「最近镇民」走，不冻结中毒当晚的旧目标；
                # 中间玩家换角色后，要按当前魔典重新找两侧最近的镇民。
                out |= {x.id for x in self.townsfolk_neighbours(game, game.p(mid))}
        victims = es.get("pukka_victims")
        if victims is None:
            # 兼容旧存档：单普卡时代只存了一个目标，没有记录是哪只普卡放的毒。
            legacy = es.get("pukka_victim")
            owner = next((p for p in game.seated() if p.role == "pukka" and p.alive), None)
            victims = {owner.id: legacy} if owner and legacy else {}
            if victims:
                es["pukka_victims"] = victims
                es.pop("pukka_victim", None)
        for pid, tid in list(victims.items()):
            pk = game.p(pid)
            if pk.role != "pukka" or not pk.alive:
                victims.pop(pid, None)
                continue
            if pk.id not in seen and not self._malf_basic(game, pk, seen) and tid:
                out.add(tid)
        return out

    def _malf_basic(self, game: Game, p: Player, seen: frozenset) -> bool:
        return any(s["kind"] in ("poisoned", "drunk") for s in self.statuses(game, p.id, seen | {p.id}))

    def philosopher_drunk(self, game: Game, seen: frozenset) -> set[str]:
        out = set()
        for ph in game.seated():
            if ph.role != "philosopher" or not ph.gained or not ph.alive or ph.id in seen:
                continue
            if self._malf_basic(game, ph, seen):
                continue
            for c in ph.gained:
                for x in game.seated():
                    if x.role == c and x.id != ph.id:
                        out.add(x.id)
        return out

    def works(self, game: Game, p: Player, role: str) -> bool:
        if p.role != role and role not in p.gained:
            return False
        if not (p.alive or self.chars[role].works_dead or self.keeps_ability_dead(game, p)):
            return False
        return not self.malfunction(game, p)

    def townsfolk_neighbours(self, game: Game, p: Player) -> list[Player]:
        """Nearest Townsfolk each way, alive or dead (No Dashii, Vigormortis)."""
        seated = game.seated()
        i, n = seated.index(p), len(seated)
        found: list[Player] = []
        for step in (-1, 1):
            for k in range(1, n):
                x = seated[(i + step * k) % n]
                if x is p:
                    break
                if self.type_of(x.role) == "townsfolk":
                    if x not in found:
                        found.append(x)
                    break
        return found

    def alive_neighbours(self, game: Game, p: Player) -> list[Player]:
        seated = game.seated()
        i, n = seated.index(p), len(seated)
        found: list[Player] = []
        for step in (-1, 1):
            for k in range(1, n):
                x = seated[(i + step * k) % n]
                if x is p:
                    break
                if x.alive and not x.fake_dead:
                    if x not in found:
                        found.append(x)
                    break
        return found

    def abnormal(self, game: Game, p: Player | None) -> None:
        if p is not None and self._prank_only(game, p) and not self.vortox_active(game):
            return   # no character caused it, so the Mathematician must not count it (Game.annoy)
        if p is not None:
            game.estate.setdefault("abnormal", [])
            if p.id not in game.estate["abnormal"]:
                game.estate["abnormal"].append(p.id)

    # Karma ------------------------------------------------------------------------
    def favor(self, game: Game, p: Player) -> float:
        """How strongly chance favours p: 1.0 is neutral. Karma comes from night questions."""
        if not game.settings.get("karma", 1):
            return 1.0
        return max(0.4, min(2.5, 1.0 + 0.15 * p.karma))

    def pick_victim(self, game: Game, players: list[Player]) -> Player:
        """A random pick that hurts the player: high karma makes it less likely."""
        return game.rng.choices(players, weights=[1.0 / self.favor(game, x) for x in players])[0]

    def pick_lucky(self, game: Game, players: list[Player]) -> Player:
        """A random pick that helps the player: high karma makes it more likely."""
        return game.rng.choices(players, weights=[self.favor(game, x) for x in players])[0]

    def lucky(self, game: Game, p: Player, chance: float) -> bool:
        """A chance of something good for p, scaled by karma."""
        return game.rng.random() < min(1.0, chance * self.favor(game, p))

    def unlucky(self, game: Game, p: Player, chance: float) -> bool:
        """A chance of something bad for p, scaled down by karma."""
        return game.rng.random() < chance / self.favor(game, p)

    # Audit (tests and scripts/audit_info.py) --------------------------------------
    def audit_record(self, game: Game, p: Player, key: str, lines: list[str]) -> None:
        es = game.estate
        es["audit"].append({
            "night": game.night, "stage": game.stage, "pid": p.id, "key": key, "lines": list(lines),
            "shown": p.shown, "role": p.role, "gained": list(p.gained),
            "sober": not self.malfunction(game, p) and not (
                self.vortox_active(game) and key in self.chars and self.chars[key].type == "townsfolk"),
            "players": [{"id": x.id, "name": x.name, "role": x.role, "shown": x.shown,
                         "align": self.alignment(x), "alive": x.alive, "fake_dead": x.fake_dead}
                        for x in game.seated()],
            "reg": _registration_snapshot(es, game.label(), p.id, key),
            "red_herring": es.get("red_herring"), "grandchild": es.get("grandchild"),
            "twins": es.get("twins"), "executed_died": es.get("executed_died"),
            "nominators": sorted(game.nominators_today),
            "voters": sorted({x for h in game.nom_history for x in h["yes"]}),
            # 卖花女孩与城镇公告员问的是「今天是否发生过」。审计若拿夜间当前角色
            # 回推，麻脸巫婆、方古中途换角后就会把历史事实改掉，因此这里存下结算时快照。
            "demon_voted_today": bool(es.get("demon_voted_today", False)),
            "minion_nominated_today": bool(es.get("minion_nominated_today", False)),
            "bluffs": list(es.get("bluffs", [])),
        })

    # Registration and truth -------------------------------------------------------
    def reg(self, game: Game, p: Player, asker: Player | None = None,
            ability: str | None = None) -> dict:
        """p 在这次能力询问中如何被登记。

        间谍与陌客在同一天/同一夜的不同能力中可以分别被当作不同身份，所以缓存键必须
        包含「询问者 + 能力 + 目标」，不能只按目标玩家缓存一次。旧存档的 label:pid
        键仍可读取，但新记录不再产生这种全局共享的误登记。
        """
        cache = game.estate.setdefault("reg", {})
        label = game.label()
        legacy_key = f"{label}:{p.id}"
        key = f"{label}|{asker.id if asker else '-'}|{ability or 'rules'}|{p.id}"
        if key in cache:
            out = cache[key]
        elif legacy_key in cache:
            out = cache[legacy_key]
        else:
            role = self.roles[p.role]
            out = {"team": self.alignment(p), "type": role.type, "role": role.id, "false": False}
            chance = game.settings["misregister"]
            if p.role == "spy" and not self.malfunction(game, p) and game.rng.random() < chance:
                fake = game.rng.choice([r for r in self.roles.values() if r.team == "good"])
                out = {"team": "good", "type": fake.type, "role": fake.id, "false": True}
            elif p.role == "recluse" and not self.malfunction(game, p) and game.rng.random() < chance:
                fake = game.rng.choice([r for r in self.roles.values() if r.team == "evil"])
                out = {"team": "evil", "type": fake.type, "role": fake.id, "false": True}
            cache[key] = out
        if out["false"]:
            self.abnormal(game, asker)
        return out

    def truthful(self, game: Game, p: Player, cid: str) -> bool:
        """Should p's info from ability cid be true? Records abnormal results."""
        if self.chars[cid].type == "townsfolk" and self.vortox_active(game):
            self.abnormal(game, p)
            return False
        if self.malfunction(game, p):
            self.abnormal(game, p)
            return False
        return True

    def vortox_active(self, game: Game) -> bool:
        v = self.in_play(game, "vortox")
        return bool(v and v.alive and not self.malfunction(game, v))

    def pick_other(self, game: Game, not_ids: set[str] = frozenset(), alive_only: bool = False) -> Player | None:
        pool = [p for p in game.seated() if p.id not in not_ids and (p.alive or not alive_only)]
        return game.rng.choice(pool) if pool else None

    def not_in_play(self, game: Game, types: tuple[str, ...]) -> list[str]:
        used = {p.role for p in game.seated()} | {p.shown for p in game.seated()}
        return [r.id for r in self.roles.values() if r.type in types and r.id not in used]

    # Setup ----------------------------------------------------------------------
    def pool(self, game: Game, t: str) -> list[str]:
        return [c.id for c in self.chars.values() if c.type == t and c.available(game)]

    def setup(self, game: Game) -> None:
        from ..assign import deal

        rng = game.rng
        players = game.seated()
        n = len(players)
        t, o, m, d = DISTRIBUTION[n]
        demon = rng.choice(self.pool(game, "demon"))
        minions = rng.sample(self.pool(game, "minion"), m)
        outsiders_pool = self.pool(game, "outsider")
        for cid in [demon, *minions]:
            mods = self.chars[cid].outsider_mod
            if mods:
                o += rng.choice(mods)
        o = max(0, min(o, len(outsiders_pool)))
        t = n - o - m - d
        townsfolk = rng.sample(self.pool(game, "townsfolk"), t)
        outsiders = rng.sample(outsiders_pool, o)
        in_play = townsfolk + outsiders + minions + [demon]
        shown = []
        free_tf = [x for x in self.of_type("townsfolk") if x not in townsfolk]
        for r in in_play:
            if r == "drunk":
                s = rng.choice(free_tf)
                free_tf.remove(s)
            elif r == "lunatic":
                s = demon
            else:
                s = r
            shown.append(s)
        slots = [(self.roles[r].team, self.roles[s].style) for r, s in zip(in_play, shown)]
        perm = deal([p.prefs for p in players], slots, rng, weights=[self.favor(game, p) for p in players])
        for p, j in zip(players, perm):
            p.role, p.shown = in_play[j], shown[j]
            p.alignment = self.roles[p.role].team
            p.gained = []
            p.fake_dead = False
        bluff_pool = [x for x in free_tf]
        if len(bluff_pool) < 3:
            bluff_pool += self.not_in_play(game, ("outsider",))
        good = [p for p in players if self.roles[p.role].team == "good"]
        game.estate.update({
            "bluffs": rng.sample(bluff_pool, min(3, len(bluff_pool))),
            "red_herring": rng.choice(good).id if good else None,
            "status": [], "used": {}, "abnormal": [],
            "lunatic_bluffs": [r.id for r in rng.sample([r for r in self.roles.values() if r.team == "good"], 3)],
        })
        for p in players:
            self.chars[p.role].setup(self, game, p)

    # Night --------------------------------------------------------------------------
    def on_dusk(self, game: Game) -> None:
        self.expire(game, "dusk")
        game.estate["reg"] = {}
        game.estate["woke"] = []
        game.estate["exorcised"] = []
        game.estate.pop("ping_markers", None)

    def on_dawn(self, game: Game) -> list[str]:
        self.expire(game, "dawn")
        game.estate["reg"] = {}
        es = game.estate
        es["died_today"] = False
        es["outsider_died_today"] = False
        es["executed_died"] = None
        lines = es.pop("dawn_lines", [])
        for pid in list(es.get("death_prompts_pending", [])):
            es.setdefault("death_prompts", []).append(pid)
        es["death_prompts_pending"] = []
        for claims in es.get("claimed", {}).values():  # the Gossip may speak every day
            while "gossip" in claims:
                claims.remove("gossip")
        return lines

    def request(self, game: Game, p: Player, kind: str, text: str) -> None:
        """A private question for the human storyteller (Artist, Savant)."""
        reqs = game.estate.setdefault("requests", [])
        reqs.append({"id": f"r{len(reqs) + 1}{game.day}", "pid": p.id, "name": p.name, "kind": kind,
                     "text": text, "label": game.label()})
        p.note(game.label(), f"{kind}：你的请求已发送给说书人。")

    def used(self, game: Game, p: Player, key: str) -> bool:
        return key in game.estate.setdefault("used", {}).get(p.id, [])

    def use(self, game: Game, p: Player, key: str) -> None:
        game.estate.setdefault("used", {}).setdefault(p.id, []).append(key)

    def abilities(self, p: Player) -> list[str]:
        return [p.shown, *p.gained]

    def holds(self, p: Player, cid: str) -> bool:
        """p has this ability: their character (true or believed) or one they gained."""
        return cid in (p.role, p.shown) or cid in p.gained

    def night_tasks(self, game: Game, p: Player, first: bool) -> list[dict]:
        """当前角色在阶段 A 应有的任务；换角色时也按同一口径重建。"""
        out = []
        for cid in self.abilities(p):
            c = self.chars.get(cid)
            if not c or p.fake_dead or not (p.alive or c.works_dead or self.keeps_ability_dead(game, p)):
                continue
            if (first and not c.first_night) or (not first and not c.other_nights):
                continue
            t = c.task(self, game, p, first)
            if t:
                out.append(t)
        return out

    def stage_a(self, game: Game) -> dict[str, list[dict]]:
        tasks: dict[str, list[dict]] = defaultdict(list)
        first = game.night == 1
        seated = game.seated()
        game.estate["night_initial_abilities"] = {
            (p.id, cid) for p in seated for cid in self.abilities(p)
        }
        # 首夜邪恶团队互相认人：恶魔知道爪牙是谁，爪牙也知道恶魔是谁。官方恶魔与爪牙的
        # 首夜信息就是干这个的，和场上几个人无关——旧代码在 7 人以下只给恶魔发伪装，
        # 于是小局里爪牙根本不知道谁是自己人，恶魔也不知道该护谁。伪装仍受 demon_bluffs
        # 开关控制（见 _evil_info）。
        if first:
            self._evil_info(game, tasks)
        if game.estate.get("audit") is not None:
            for pid, ts in tasks.items():
                for t in ts:
                    self.audit_record(game, game.p(pid), t["key"], t["lines"])
        woke = []
        for p in seated:
            for t in self.night_tasks(game, p, first):
                tasks[p.id].append(t)
                woke.append(p.id)
        for cid, c in self.chars.items():
            extra = getattr(c, "extra_tasks", None)
            if extra:
                for pid, t in extra(self, game, first).items():
                    tasks[pid].append(t)
                    woke.append(pid)
        game.estate["woke"] = sorted(set(woke))
        game.estate["own_woke"] = []
        return tasks

    def _evil_info_for(self, game: Game, p: Player) -> list[dict]:
        """单名玩家在首夜应获得的邪恶团队信息。"""
        seated = game.seated()
        minions = [x for x in seated if self.type_of(x.role) == "minion"]
        sep, none = "、", "无"
        with_bluffs = len(seated) >= 7 or bool(game.settings.get("demon_bluffs", 1))
        bluffs = sep.join(self.roles[b].name for b in game.estate["bluffs"])
        names = lambda ps: sep.join(x.name for x in ps) or none
        if p.role == "lunatic":
            fake = game.rng.sample([x for x in seated if x is not p], min(len(minions), len(seated) - 1))
            lines = [f"你的爪牙：{names(fake)}。"]
            if with_bluffs:
                fb = sep.join(self.roles[b].name for b in game.estate.get("lunatic_bluffs", []))
                lines.append(f"这些善良角色不在场，可安全伪装：{fb}。")
            return [info("demon_info", "你的邪恶团队", lines)]
        if self.type_of(p.role) == "minion":
            lines = [f"恶魔是{names([x for x in seated if self.type_of(x.role) == 'demon'])}。"]
            others = [x for x in minions if x is not p]
            if others:
                lines.append(f"你的爪牙同伴：{names(others)}。")
            return [info("minion_info", "你的邪恶团队", lines)]
        if self.type_of(p.role) == "demon":
            lines = [f"你的爪牙：{names(minions)}。"]
            other_demons = [x for x in seated if x is not p and self.type_of(x.role) == "demon"]
            if other_demons:
                lines.append(f"你的恶魔同伴：{names(other_demons)}。")
            if with_bluffs:
                lines.append(f"这些善良角色不在场，可安全伪装：{bluffs}。")
            lun = next((x for x in seated if x.role == "lunatic"), None)
            if lun:
                lines.append(f"{lun.name}是疯子：他以为自己是恶魔。")
            return [info("demon_info", "你的邪恶团队", lines)]
        return []

    def _evil_info(self, game: Game, tasks: dict) -> None:
        # 官方恶魔与爪牙的首夜信息不分人数；伪装仍受 demon_bluffs 开关控制。
        for p in game.seated():
            tasks[p.id].extend(self._evil_info_for(game, p))

    def bluffs_for(self, game: Game, p: Player) -> list[str]:
        """The bluffs a player was told (the Demon), or believes they were told (the Lunatic)."""
        if not p.role or game.night < 1 or (len(game.seated()) < 7 and not game.settings.get("demon_bluffs", 1)):
            return []
        if p.role == "lunatic":
            return [self.roles[b].name for b in game.estate.get("lunatic_bluffs", [])]
        if self.type_of(p.role) == "demon" and p.role == p.shown:
            return [self.roles[b].name for b in game.estate.get("bluffs", [])]
        return []

    def resolve_a(self, game: Game, answers: dict[str, dict]) -> dict[str, list[dict]]:
        ctx = Ctx(game, answers, "A", self)
        if game.estate.get("audit") is not None:
            game.estate.setdefault("audit_nights", {})[game.night] = {
                "answers": answers, "deaths": [], "demon_kills": [],
                "executed_died": game.estate.get("executed_died"),
                "juggler": list(game.estate.get("juggler", {})),
                "start": [{"id": x.id, "alive": x.alive, "fake_dead": x.fake_dead, "abilities": self.abilities(x),
                           "role": x.role} for x in game.seated()]}
        game.estate["goon_hit"] = False
        game.estate["own_woke"] = []
        order = self.first_order if ctx.first else self.other_order
        for i, cid in enumerate(order):
            if cid in self.chars:
                self.chars[cid].before_step(self, game, ctx.first)
                # 侍女问的是「实际因自身能力被唤醒」。按夜晚顺序当场记录，
                # 而不是开场把有任务的玩家全算上：死在自身回合前的玩家不会醒来，
                # 被驱魔的恶魔也不会因自身能力醒来。
                for p in self.acting(game, cid):
                    if p.id in game.estate.get("exorcised", []) and self.type_of(p.role) == "demon":
                        continue
                    has_task = cid in answers.get(p.id, {})
                    info_wake = ((cid == "godfather" and ctx.first)
                                 or (cid == "grandmother" and (
                                     ctx.first or self.ability_since(game, p, cid) == game.night)))
                    if has_task or info_wake:
                        game.estate["own_woke"] = sorted(set(game.estate["own_woke"]) | {p.id})
                self.chars[cid].step(self, ctx)
                # 舞蛇人、麻脸巫婆等可能在夜间中途换角色。若新能力的唤醒顺序还在后面，
                # 官方要求立即获得能力，因此当场补任务，到阶段 B 结算。
                self._spawn_new_night_abilities(ctx, order[i + 1:])
        self._deferred_first_night(ctx, order)
        return ctx.out

    def _spawn_new_night_abilities(self, ctx: Ctx, remaining: list[str]) -> None:
        """夜间中途获得、且尚未走过夜晚顺序的新能力，立即补上任务。"""
        game = ctx.game
        initial = set(game.estate.get("night_initial_abilities", ()))
        later = set(remaining)
        for p in game.seated():
            for cid in self.abilities(p):
                if (p.id, cid) in initial or cid not in later or cid not in self.chars:
                    continue
                if self.ability_since(game, p, cid) != game.night:
                    continue
                c = self.chars[cid]
                if not (p.alive or c.works_dead or self.keeps_ability_dead(game, p)):
                    continue
                if any(t.get("key") == cid for t in ctx.out.get(p.id, [])):
                    continue
                task = c.task(self, game, p, ctx.first)
                if task:
                    ctx.out[p.id].append(task)
                    game.estate["woke"] = sorted(set(game.estate.get("woke", [])) | {p.id})
                    game.estate["own_woke"] = sorted(set(game.estate.get("own_woke", [])) | {p.id})

    def _deferred_first_night(self, ctx: Ctx, order: list[str]) -> None:
        """今晚才拿到「在你的首个夜晚」能力的玩家，补一次进场结算。

        官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色
        变化的当晚产生效果。」《八》：「如果带有『在你的首个夜晚』角色在游戏中途被创造，这些
        角色会尽可能快地进行进场能力的效果结算，因为他们的能力不会在夜晚顺序表的『其他夜晚』
        部分出现。但仍需注意，绝大部分获取信息的能力应该在所有会造成死亡的效果之后结算。」

        顺序表里没有这些角色的其他夜晚位置，所以放在整轮走完之后：这一轮的死亡都已经生效，
        信息看到的是最终局面，正合官方那句「在会造成死亡的效果之后结算」。首夜不走这里——
        那时它们在顺序表里，由上面那一轮负责。
        """
        game = ctx.game
        if ctx.first:
            return
        for cid, c in self.chars.items():
            if not c.first_night:
                continue
            for p in self.acting(game, cid):
                if (p.id, cid) in ctx.resolved:
                    continue
                if self.ability_since(game, p, cid) == game.night:
                    c.resolve(self, ctx, p, ctx.answer(p, cid))
                    ctx.resolved.add((p.id, cid))

    def resolve_b(self, game: Game, answers: dict[str, dict],
                  stage_tasks: dict[str, dict[str, dict]] | None = None) -> dict[str, list[str]]:
        ctx = Ctx(game, answers, "B", self)
        for pid, keys in answers.items():
            p = game.p(pid)
            for key, ans in keys.items():
                # 只结算本轮确实发给该玩家的任务。普通能力要求仍持有；理发师这类
                # 由死者把任务交给恶魔的委托任务，则靠任务自己的 delegated 标记放行。
                task = stage_tasks.get(pid, {}).get(key) if stage_tasks is not None else None
                allowed = (task is not None and (task.get("delegated") or self.holds(p, key))) \
                    if stage_tasks is not None else self.holds(p, key)
                if key in self.chars and allowed:
                    self.chars[key].resolve_b(self, ctx, p, ans)
        night = game.estate.get("audit_nights", {}).get(game.night)
        if night is not None:
            night["deaths"] = list(game.tonight_deaths)
            night["b_answers"] = answers
            night["end"] = {x.id: self.abilities(x) for x in game.seated()}
        return dict(ctx.messages)

    def chose(self, game: Game, chooser: Player, targets: list[Player]) -> None:
        """A player chose targets with their ability. Handles the Goon."""
        if game.phase != "night" or game.estate.get("goon_hit"):
            return
        for t in targets:
            if t.role == "goon" and t.alive and not self.malfunction(game, t):
                game.estate["goon_hit"] = True
                game.estate["own_woke"] = sorted(set(game.estate.get("own_woke", [])) | {t.id})
                self.add_status(game, chooser.id, "drunk", "goon", "dusk")
                t.alignment = self.alignment(chooser)
                return

    # Deaths ---------------------------------------------------------------------
    def protected(self, game: Game, t: Player, cause: str) -> bool:
        night = game.phase == "night"
        if night and cause != "execution" and self.has(game, t, "safe_all"):
            return True
        if cause == "demon" and (self.has(game, t, "safe_demon") or self.works(game, t, "soldier")):
            return True
        if self.works(game, t, "sailor"):
            return True
        if cause == "execution" and self.has(game, t, "safe_exec"):
            return True
        for tl in (p for p in game.seated() if p.role == "tealady"):
            if tl.alive and not self.malfunction(game, tl):
                nb = self.alive_neighbours(game, tl)
                if t in nb and len(nb) == 2 and all(self.alignment(x) == "good" for x in nb):
                    return True
        return False

    def die(self, game: Game, t: Player, cause: str, source: Player | None = None,
            ctx: Ctx | None = None, force: bool = False) -> bool:
        """Try to kill t. Return True if t (appears to have) died."""
        if not t.alive:
            return False
        if t.fake_dead:  # a fake-dead Zombuul dies for real
            t.fake_dead = False
            game.kill(t.id, cause)
            self._after_death(game, t, cause, source, ctx, len(self.living(game)) + 1)
            return True
        if not force:
            if self.protected(game, t, cause):
                self.abnormal(game, source)
                return False
            if cause == "execution" and self.alignment(t) == "good" and any(
                    self.works(game, x, "pacifist") for x in game.seated()) \
                    and self.lucky(game, t, game.settings["pacifist_save"]):
                self.abnormal(game, t)
                return False
            if self.works(game, t, "fool") and not self.used(game, t, "fool"):
                self.use(game, t, "fool")
                return False
        if t.role == "zombuul" and not self.used(game, t, "zombuul") and not self.malfunction(game, t):
            self.use(game, t, "zombuul")
            t.fake_dead = True
            if game.phase == "night":
                game.tonight_deaths.append(t.id)
            game.estate["died_today"] = True
            return True
        before = len(self.living(game))
        game.kill(t.id, cause)
        night = game.estate.get("audit_nights", {}).get(game.night)
        if night is not None and game.phase == "night" and cause == "demon":
            night["demon_kills"].append(t.id)
        self._after_death(game, t, cause, source, ctx, before)
        return True

    def _after_death(self, game: Game, t: Player, cause: str, source, ctx, before: int) -> None:
        es = game.estate
        if game.phase != "night":
            es["died_today"] = True
            if self.type_of(t.role) == "outsider":
                es["outsider_died_today"] = True
        for x in game.seated():
            for cid in {x.role, *x.gained}:
                c = self.chars.get(cid)
                watcher = getattr(c, "on_any_death", None) if c else None
                if watcher:
                    watcher(self, game, x, t, cause, ctx)
        for cid in {t.role, *t.gained, t.shown}:
            if cid in self.chars:
                self.chars[cid].on_death(self, game, t, cause, ctx, source)
        if self.type_of(t.role) == "demon":
            self._demon_died(game, t, before)

    def _demon_died(self, game: Game, demon: Player, before: int) -> None:
        sw = next((x for x in game.seated() if x.role == "scarletwoman" and x.alive
                   and not self.malfunction(game, x)), None)
        if sw and before >= 5 and not any(self.type_of(x.role) == "demon" for x in self.living(game)):
            self.become(game, sw, demon.role, tell="恶魔死了。")

    def become(self, game: Game, p: Player, role: str, tell: str = "", keep_alignment: bool = False,
               ctx: Ctx | None = None) -> None:
        # 旧角色是谁必须先记下来：下一行就把 p.role 覆盖成新角色了，之后就查不到
        # 「他原本是不是镜像双子」，estate["twins"] 里那份过期配对也就没人清。
        old = self.chars.get(p.role)
        p.role = p.shown = self.shown_for(game, p, role)
        p.gained = []
        if not keep_alignment:
            p.alignment = self.roles[role].team
        game.estate.setdefault("used", {}).pop(p.id, None)
        # 旧角色开局时定下的东西先作废。官方《重要细节·七》：「他会立即获得这个新角色的
        # 能力，并失去原本的角色能力。」镜像双子被方古侵染成外来者，estate["twins"]
        # 还留着他，twins_block 会让一个已经失去该能力的玩家挡住善良获胜。
        if old is not None and old.id != role:
            old.retire(self, game, p)
        # 换到的角色也有自己的开局设置，得补跑一次。官方镜像双子的运作方式明写
        # 「如果麻脸巫婆在最后一夜创造了一个镜像双子，你可以选择恶魔或一名死亡的
        # 玩家作为对立双子」——不在这里调 setup，麻脸巫婆造出来的镜像双子就是个空壳：
        # 不知道对立双子是谁、不阻挡善良获胜、被处决也不判邪恶胜。祖母同理（孙子是
        # setup 里定的，她死后要由 on_any_death 触发同死）。开局那次仍在 setup() 里。
        char = self.chars.get(role)
        if char is not None and hasattr(char, "setup"):
            char.setup(self, game, p)
        # 「在你的首个夜晚」从今晚算起。不记这一笔，麻脸巫婆第 2 夜造出来的钟表匠
        # 永远等不到首夜——ability_since 默认第 1 夜，而第 1 夜的顺序表早走完了。
        self.mark_ability(game, p, role)
        r = self.roles[role]
        line = f"{tell}你现在是{r.name}。你属于{ALIGN_ZH.get(self.alignment(p), self.alignment(p))}阵营。{r.ability}"
        if ctx is not None and ctx.stage == "A":
            ctx.out[p.id].append(info("new_character", "你的角色变了", [line]))
        elif ctx is not None:
            ctx.messages[p.id].append(line)
        else:
            p.note(game.label(), line)

    def revive(self, game: Game, p: Player) -> None:
        if p.alive and not p.fake_dead:
            return
        p.alive = True
        p.fake_dead = False
        p.ghost_vote = True
        p.slayer_claimed = False
        game.estate.setdefault("used", {}).pop(p.id, None)
        game.estate.setdefault("claimed", {}).pop(p.id, None)
        game.estate["virgin_used"] = [x for x in game.estate.get("virgin_used", []) if x != p.id]
        # 官方术语汇总「复活」：「当复活发生时，玩家会重新获得能力，即使是那些'每局游戏限
        # 一次'且该玩家已使用过的能力也会重新获得。如果该能力是仅在首个夜晚生效的能力，
        # 会在复活的当晚生效。」
        # 所以那些「仅在首个夜晚」的能力要重新记一次当晚：不记的话 ability_since 还是第 1
        # 夜，_deferred_first_night 的 `== game.night` 永远不成立，被教授复活上来的洗衣妇
        # 就再也不开口了（实测过）。白天复活记接下来那一夜，和 mark_ability 的口径一致。
        for cid in {p.shown, *p.gained}:
            if cid in self.chars and self.chars[cid].first_night:
                self.mark_ability(game, p, cid)
        # 夜里复活（教授、反刍）进天亮公告；白天复活（主持人在魔典页点「复活」）得当场
        # 公告——拖到天亮再说，镇广场上他的生命标记已经翻回来了，公告却还没出。
        line = f"{p.name}复活了。"
        if game.phase == "night":
            game.estate.setdefault("dawn_lines", []).append(line)
        else:
            game.public_log.append({"label": game.label(), "text": line})
        if p.id in game.tonight_deaths:
            game.tonight_deaths.remove(p.id)

    # Day ----------------------------------------------------------------------------
    def on_nominate(self, game: Game, nominator: Player, nominee: Player) -> bool:
        for c in self.chars.values():
            hook = getattr(c, "on_nominate", None)
            if hook and hook(self, game, nominator, nominee):
                return True
        return False

    def count_votes(self, game: Game, votes: dict[str, bool]) -> int:
        # 官方管家运作方式明确：管家误投时，「仍然统计管家的票」，否则所有人都会知道
        # 谁是管家，对邪恶阵营不公平。因此这里不替玩家执行管家限制，只统计实际举手。
        return sum(1 for yes in votes.values() if yes)

    def on_execution(self, game: Game, player: Player) -> bool:
        es = game.estate
        was_alive = player.alive  # a fake-dead Zombuul is alive and dies for real now
        # 处决钩子发生在死亡之后，但镜像双子需要知道善良双子在死前是否仍有能力。
        # 先按同一套 works() 口径取快照，避免把“刚刚死亡”误当成“原本就没有能力”。
        working_before = frozenset(
            cid for cid in {player.role, player.shown, *player.gained}
            if cid in self.chars and self.works(game, player, cid)
        )
        if not was_alive:
            game.announce(f"{player.name}已经死了。", read=False)
        died = was_alive and self.die(game, player, "execution")
        if died and not player.fake_dead:
            game.estate["executed_died"] = player.id
        if was_alive and not died and not player.fake_dead:
            game.announce(f"{player.name}没有死。")
        for c in self.chars.values():
            hook = getattr(c, "after_execution", None)
            if hook:
                hook(self, game, player, died, working_before)
        return died

    def after_win_check(self, game: Game, player: Player, died: bool) -> None:
        """官方「处决」第4步：其他与处决相关或由死亡触发的能力（吟游诗人等）。

        与 after_execution（主谋、镜像双子——官方把它们算在第3步的胜负判定里）分开：
        官方规定「如果游戏在第三步骤中结束，则相应的其他在本步骤中触发的效果都不会
        进行结算」，所以这一批钩子只在对局没有因本次处决结束时才调用。
        """
        for c in self.chars.values():
            hook = getattr(c, "after_win_check", None)
            if hook:
                hook(self, game, player, died)

    def on_no_execution(self, game: Game) -> None:
        for c in self.chars.values():
            hook = getattr(c, "after_no_execution", None)
            if hook:
                hook(self, game)

    def day_actions(self, game: Game, p: Player) -> list[dict]:
        out = []
        es = game.estate
        if p.id in es.get("death_prompts", []):
            for cid in self.abilities(p):
                c = self.chars.get(cid)
                if c and getattr(c, "death_prompt", None):
                    out.append(c.death_prompt(self, game, p))
                    break
        if p.alive and not p.fake_dead and game.phase in ("day", "nominations", "defense", "vote"):
            for c in self.chars.values():
                a = c.public_action(self, game, p)
                if a and a["key"] not in es.get("claimed", {}).get(p.id, []):
                    out.append(a)
            for cid in self.abilities(p):
                c = self.chars.get(cid)
                a = c.day_action(self, game, p) if c else None
                if a:
                    out.append(a)
        return out

    def do_day_action(self, game: Game, p: Player, key: str, payload: dict) -> None:
        from ..game import GameError

        allowed = {a["key"] for a in self.day_actions(game, p)}
        if key not in allowed:
            raise GameError("现在不能这么做。")
        cid = key.split(":")[0]
        self.chars[cid].do_action(self, game, p, payload or {})

    def slayer_shot(self, game: Game, shooter: Player, target: Player) -> None:
        self.chars["slayer"].do_action(self, game, shooter, {"target": target.id})

    # Statements (Gossip, Artist) --------------------------------------------------
    def statement_text(self, game: Game, s: dict) -> str:
        pname = game.p(s["player"]).name if s.get("player") in game.players else "?"
        role = self.roles.get(s.get("role", ""))
        kind = s.get("kind")
        if kind == "is_role":
            return f"{pname}是{role.name if role else '？'}"
        if kind == "is_evil":
            return f"{pname}是邪恶的"
        if kind == "is_type":
            return f"{pname}是{KIND_ZH.get(s.get('type'), s.get('type'))}"
        if kind == "in_play":
            return f"{role.name if role else '？'}在场"
        return str(s.get("text", "")).strip()

    def statement_true(self, game: Game, s: dict) -> bool | None:
        kind = s.get("kind")
        p = game.players.get(s.get("player", ""))
        if kind == "is_role" and p:
            return p.role == s.get("role")
        if kind == "is_evil" and p:
            return self.alignment(p) == "evil"
        if kind == "is_type" and p:
            return self.type_of(p.role) == s.get("type")
        if kind == "in_play":
            return any(x.role == s.get("role") for x in game.seated())
        return None  # free text: only a human storyteller can judge

    # Win ------------------------------------------------------------------------------
    def check_win(self, game: Game) -> tuple[str, str] | None:
        es = game.estate
        if es.get("win"):
            return tuple(es["win"])
        if es.get("mastermind_day"):
            return None
        demons = [p for p in game.seated() if p.alive and self.type_of(p.role) == "demon"]
        if not demons:
            twin = self.twins_block(game)
            if not twin:
                return "good", "恶魔已死亡。"
        alive = [p for p in game.seated() if p.alive]
        if len(alive) <= 2 and demons:
            return "evil", "仅剩两名玩家存活。"
        # 所有活着的玩家都是邪恶阵营 → 善良已无翻盘可能，说书人必须判 evil 胜。
        # 不修这条，3 个全邪恶的玩家互相不投票就永远卡住（bmr 13 人 seed1 实测卡到 129 天）。
        if alive and all(self.alignment(p) == "evil" for p in alive) and demons:
            return "evil", "存活玩家全部为邪恶阵营。"
        return None

    def twins_block(self, game: Game) -> bool:
        pair = game.estate.get("twins")
        if not pair:
            return False
        et, gt = game.p(pair[0]), game.p(pair[1])
        return et.alive and gt.alive and not self.malfunction(game, et)

    # Human storyteller -------------------------------------------------------------
    def st_status(self, game: Game) -> list[dict]:
        es = game.estate
        name = lambda pid: game.p(pid).name if pid and pid in game.players else "无"
        rows = []
        if "red_herring" in es and "fortuneteller" in self.chars:
            rows.append({"label": "占卜师干扰项", "value": name(es.get("red_herring")),
                         "key": "red_herring"})
        rows.append({"label": "恶魔伪装", "value": "、".join(self.roles[b].name for b in es.get("bluffs", [])),
                     "key": "bluffs", "ids": es.get("bluffs", [])})
        if es.get("twins"):
            rows.append({"label": "双子（邪恶、善良）", "value": " & ".join(name(x) for x in es["twins"])})
        if es.get("grandchild"):
            rows.append({"label": "孙辈", "value": name(es["grandchild"])})
        return rows

    def player_notes(self, game: Game, p: Player, spy: bool = False) -> list[str]:
        notes = []
        if self.malfunction(game, p) and not (spy and self._prank_only(game, p)):
            notes.append("醉酒或中毒")
        for s in self.statuses(game, p.id):
            if s["kind"] not in ("poisoned", "drunk"):
                notes.append(f"{STATUS_ZH.get(s['kind'], s['kind'])}（{s['source']}）")
        if p.fake_dead:
            notes.append("被当作已死亡")
        if p.gained:
            notes.append("获得：" + "、".join(self.roles[g].name for g in p.gained))
        if self.alignment(p) != self.roles[p.role].team:
            notes.append(f"阵营{ALIGN_ZH.get(self.alignment(p), self.alignment(p))}")
        if spy:
            for rec in game.estate.get("ping_markers", {}).values():
                source = self.roles[rec["source"]].name
                if rec["zero"]:
                    if rec["asker"] == p.id:
                        notes.append(f"{source}：得知0")
                    continue
                shown = self.roles[rec["role"]].name
                if rec["target"] == p.id:
                    notes.append(f"{source}：{KIND_ZH.get(rec['kind'], rec['kind'])}标记（{shown}）")
                if rec["wrong"] == p.id:
                    notes.append(f"{source}：错误标记（{shown}）")
        return notes

    def _prank_only(self, game: Game, p: Player) -> bool:
        """Only Emma's hidden poison (Game.annoy) makes p malfunction."""
        every = game.estate.get("status", [])
        if not any(s.get("prank") and s["pid"] == p.id for s in every):
            return False
        game.estate["status"] = [s for s in every if not s.get("prank")]
        try:
            return not self.malfunction(game, p)
        finally:
            game.estate["status"] = every

    def st_set(self, game: Game, key: str, value) -> None:
        from ..game import GameError

        if key == "red_herring":
            game.p(value)
            game.estate["red_herring"] = value
        elif key == "bluffs":
            if not (isinstance(value, list) and len(value) == 3 and all(v in self.roles for v in value)):
                raise GameError("挑选 3 个角色作为伪装。")
            game.estate["bluffs"] = value
        else:
            raise GameError("未知的格里莫瓦设置。")


# ---------------------------------------------------------------------------
# Shared helpers for character files
# ---------------------------------------------------------------------------

# others 默认只选存活玩家，everyone 默认谁都能选；这个不一致是故意的，别顺手改齐。
#
# 官方《重要细节·一·规则特例》：「没错，在夜晚选择'任意玩家'，意思就是可以选择自己
# 或是选择已死亡的玩家。」小恶魔的运作方式说得更直白：「如果小恶魔选择在夜晚攻击一名
# 已死亡的玩家，允许他这么做。当一个角色能力描述中提及'选择一名玩家'，意味着任何玩家
# ——无论存活或是死亡——都能被选择。」
#
# 所以默认（alive=False）是「谁都能选」：官方写「指向任意一名玩家」的角色都走这条路
# ——投毒者、小恶魔、驱魔人、旅店老板、教父、刺客、僵怖、普卡、沙巴洛斯、珀、女巫、
# 洗脑师、麻脸巫婆、方古、亡骨魔、诺-达鲺，以及僧侣、管家（管家的主人可以已经死了，
# 官方管家词条明写「如果管家选择了一名已死亡玩家作为主人，这种情况仍然适用」）。
# 选个死者不会有事发生——R.die 第一行就是 `if not t.alive: return False`，状态类能力
# （中毒、被诅咒、被保护）落在死者身上也无害。
#
# 只有官方白纸黑字要求「存活」的才传 alive=True：
#   侍女    「侍女必须选择存活的玩家，如果侍女玩家选择了死亡玩家，那你应该摇头」
#   月之子  「月之子需要选择任意一名存活玩家」
#   舞蛇人  「让他指向任意一名存活玩家」
#   呆瓜    「然后选择一名存活玩家」
#   魔鬼代言人 「如果魔鬼代言人选择了他上一夜曾选择的玩家或已死亡的玩家，提醒他更换目标」
def others(game: Game, p: Player, alive: bool = True) -> list[str]:
    return [x.id for x in game.seated() if x.id != p.id and (not alive or (x.alive and not x.fake_dead))]


def everyone(game: Game, alive: bool = False) -> list[str]:
    return [x.id for x in game.seated() if not alive or (x.alive and not x.fake_dead)]


def demon_targets(game: Game, p: Player) -> list[str]:
    """恶魔夜间行动的候选：除自己以外还活着的人。

    官方《重要细节·一·规则特例》确实写着「在夜晚选择'任意玩家'，意思就是可以选择自己
    或是选择已死亡的玩家」——选个死者不会再有第二次死亡（R.die 第一行就是
    `if not t.alive: return False`），所以那条特例本身无害。但名单里挂着早就被处决的
    名字，桌边的人只会以为杀他还有用；名单里出现恶魔自己更容易被误点成「自杀」。
    所以这里只给「除自己以外还活着的人」：处决过的、已经死了的，一律不进候选。
    """
    return [x.id for x in game.seated() if x.id != p.id and x.alive]


def wrong_number(rng: random.Random, true: int, top: int) -> int:
    choices = [k for k in range(0, max(top, 2) + 1) if k != true]
    return rng.choice(choices)
