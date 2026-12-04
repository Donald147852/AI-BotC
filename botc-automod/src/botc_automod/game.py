"""The automated storyteller: game state, phases, timers and votes.

Phase cycle:
    lobby -> [setup] -> night (stage A, stage B) -> day
          -> nominations -> defense -> vote* -> night -> ... -> ended
The day starts with free discussion. The host then starts nominations, asks every
living player in seat order whether they nominate; all nominees share one
discussion/defense round before votes are cast in nomination order. The highest
vote count executes its nominee; a tie for the highest count means no execution.

Character rules live in the edition (editions/). This module never
looks at a character by name.

Two modes, chosen by the host in the lobby:
    auto   the engine is the storyteller; the host is also a player.
    human  the host is the storyteller and does not play. The engine
           still does the work, but the storyteller checks the deal
           (the "setup" phase), sees every night choice, and edits the
           night results ("review" stages) before players get them.
"""

from __future__ import annotations

import math
import random
import secrets
import string
import time
from dataclasses import dataclass, field

from . import seating
from .decoys import decoy_task
from . import helper, keywords, scares, textkit
from .editions import EDITIONS, Edition
from .editions.rules import edition_name

DEFAULT_SETTINGS = {
    # 白天顺序：自由讨论 → 依次收集提名 → 一轮统一讨论/辩护 → 依次投票。
    "discussion": 300,      # s 白天自由讨论时间
    "nom_ask": 300,          # s 每名玩家决定「提名谁」的思考时间
    "defense": 480,          # s 所有被提名者共享的讨论与辩护
    "vote": 270,             # s 每名被提名者的投票
    # 下面两个键仅为兼容旧存档而保留；夜晚已不设计时器，全员完成后立即推进。
    "night_min": 0,
    "night_max": 0,
    "misregister": 0.35,     # chance the Spy/Recluse registers falsely per check
    "mayor_bounce": 0.5,     # chance a night kill on the Mayor hits another player
    "pacifist_save": 0.5,    # chance an executed good player survives with the Pacifist
    "tinker_chance": 0.1,    # chance per night the Tinker dies
    "shabaloth_regurgitate": 0.3,  # chance per night the Shabaloth brings back a victim
    "demon_bluffs": 1,       # 1: the Demon gets 3 safe bluffs even with fewer than 7 players
    "karma": 1,              # 1: karma from night questions tilts the automod's random choices
    "anon_chat": 0,          # 1: players may send chat messages without their name
    "show_votes": 1,         # 1: during a vote every seat shows its vote as it comes in (skull yes, angel no)
    "irl_tasks": 0,          # 1: keyword tasks each day: meet another player in person (keywords.py)
    "scares": 0,             # jump scares: 0 off, 1 low, 2 medium, 3 high (scares.py)
    "pipe": 1,               # 1: one player (default: Tommy) hears a falling pipe once a game (scares.py)
}
TOGGLES = {"demon_bluffs", "karma", "irl_tasks", "anon_chat", "show_votes", "pipe"}
CHANCES = {"misregister", "mayor_bounce", "pacifist_save", "tinker_chance", "shabaloth_regurgitate"}
SCHEMA = 2  # bump when saved games from older versions cannot load

LOBBY_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ"


def _first_word(name: str) -> str:
    word = (name.split() or [""])[0].lower()
    return "".join(c for c in word if c.isalpha())


def _near(a: str, b: str) -> bool:
    """One letter added, dropped or changed."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _like(name: str, target: str, also: set[str]) -> bool:
    w = _first_word(name)
    return w in also or (w[:2] == target[:2] and _near(w, target))


def is_emma(name: str) -> bool:
    return _like(name, "emma", {"em", "emmy", "emmie", "emmi", "ems", "emms"})


def is_tommy(name: str) -> bool:
    return _like(name, "tommy", {"tom", "thomas", "tomas", "thom", "tommie", "tommi", "tomm", "tomy"})


def new_code(taken: set[str]) -> str:
    while True:
        code = "".join(secrets.choice(LOBBY_CODE_CHARS) for _ in range(4))
        if code not in taken:
            return code


@dataclass
class Player:
    id: str
    name: str
    token: str
    is_host: bool = False
    seat: int | None = None
    prefs: dict = field(default_factory=lambda: {"team": "any", "style": "any"})
    ready: bool = False
    role: str | None = None       # the true character
    shown: str | None = None      # the character the player believes they are
    alignment: str = ""           # good | evil; "" means the team of the true character
    gained: list = field(default_factory=list)  # abilities gained (Philosopher)
    alive: bool = True
    fake_dead: bool = False       # alive, but registers as dead (Zombuul)
    ghost_vote: bool = True
    connected: bool = False
    slayer_claimed: bool = False
    karma: int = 0                # +1 per right night question, -1 per wrong one
    agent: bool = False           # a computer player (agents.py)
    tasks: list = field(default_factory=list)
    log: list = field(default_factory=list)

    def note(self, label: str, text: str) -> None:
        self.log.append({"label": label, "text": text})


class GameError(Exception):
    """A player action the rules do not allow. The message goes to the player."""


class NameTaken(GameError):
    """The name belongs to a player already in this game."""


class Game:
    mode = "auto"          # class defaults keep older saved games loadable
    artist_ready = False   # the server has a question translator for the Artist
    helper_llm = False     # 服务器是否有能陪玩家闲聊的语言模型（helper.py）
    pending: dict | None = None
    # 白天「依次询问提名」的状态。类级默认值（不可变）让改动之前存下的对局也能读：
    # 旧存档走到 nominations/defense/vote 时，_next_ask()/_start_defense() 靠这些空值
    # 把当天收尾（见 _start_defense），不会 AttributeError。
    ask_order: tuple = ()
    ask_index = 0
    nom_queue: tuple = ()
    defense_index = 0

    def __init__(self, code: str, edition_id: str = "tb", seed: int | None = None):
        self.schema = SCHEMA
        self.code = code
        self.edition_id = edition_id
        self.rng = random.Random(seed)
        self.created = time.time()
        self.players: dict[str, Player] = {}
        self.settings = dict(DEFAULT_SETTINGS)
        self.room = {"shape": "circle", "seats": 8, "rows": 0, "cols": 0, "cells": []}
        self.layout = seating.layout("circle", seats=8)
        self.phase = "lobby"
        self.mode = "auto"
        self.pending = None                  # night results the storyteller is reviewing
        self.stage = ""
        self.night = 0
        self.day = 0
        self.deadline: float | None = None
        self.paused_left: float | None = None
        self.paused_no_timer = False
        self.stage_started = 0.0
        self.estate: dict = {}               # edition-owned state
        self.tonight_deaths: list[str] = []
        self.executed_today: str | None = None
        self.nominators_today: set[str] = set()
        self.nominees_today: set[str] = set()
        self.current_nom: dict | None = None
        self.ask_order: list[str] = []   # 今天要依次询问的玩家（座位顺序）
        self.ask_index = 0               # 现在问到第几个
        self.nom_queue: list[dict] = []  # 今天的提名，按提名顺序：{"nominator", "nominee", "votes"}
        self.defense_index = 0           # 正在辩护/投票的是第几个提名
        self.block: dict | None = None       # {"pid", "votes"} on the chopping block
        self.nom_history: list[dict] = []
        self.public_log: list[dict] = []
        self.script: list[dict] = []
        self.winner: str | None = None
        self.win_reason = ""
        self.version = 0

    # Helpers ---------------------------------------------------------------
    @property
    def edition(self) -> Edition:
        return EDITIONS[self.edition_id]

    @property
    def host(self) -> Player | None:
        return next((p for p in self.players.values() if p.is_host), None)

    def is_storyteller(self, pid: str) -> bool:
        return self.mode == "human" and self.p(pid).is_host

    def _need_storyteller(self) -> None:
        if self.mode != "human":
            raise GameError("只有人类说书人才能这么做。")

    def _need_seat(self, p: Player) -> None:
        if p.seat is None:
            raise GameError("说书人不参与游戏。")

    def seated(self) -> list[Player]:
        """Players in clockwise seat order."""
        return sorted((p for p in self.players.values() if p.seat is not None),
                      key=lambda p: p.seat)

    def role_counts(self) -> dict[str, int]:
        """开局角色构成；存档里已有快照就返回快照，不随中途换角色变化。"""
        counts = {"demon": 0, "minion": 0, "townsfolk": 0, "outsider": 0}
        saved = self.estate.get("role_counts")
        if saved is not None:
            return {kind: int(saved.get(kind, 0)) for kind in counts}
        for player in self.seated():
            role = self.edition.roles.get(player.role)
            if role is not None:
                counts[role.type] += 1
        return counts

    def migrate_role_counts(self) -> bool:
        """为升级前已经发牌的对局补一份开局角色构成。"""
        if "role_counts" in self.estate or self.phase in ("lobby", "setup"):
            return False
        self.estate["role_counts"] = self.role_counts()
        return True

    def alive(self) -> list[Player]:
        return [p for p in self.seated() if p.alive]

    def living(self, p: Player) -> bool:
        """Alive as everyone sees it: a fake-dead Zombuul counts as dead."""
        return p.alive and not p.fake_dead

    def p(self, pid: str) -> Player:
        try:
            return self.players[pid]
        except KeyError:
            raise GameError("没有这名玩家。") from None

    def label(self) -> str:
        if self.phase == "night":
            return f"第{self.night}夜"
        if self.phase in ("day", "nominations", "defense", "vote"):
            return f"第{self.day}天"
        # 这三个阶段没有夜/天序号，给中文显示名。原始 phase 值不变，
        # 只有这个标签方法面向玩家（顶栏、夜晚页标题、日志标签）。
        return {"setup": "设置中", "lobby": "大厅", "ended": "已结束"}.get(self.phase, self.phase)

    def say(self, text: str) -> None:
        """A line for the host to read aloud. The host learns nothing secret from it."""
        self.script.append({"n": len(self.script) + 1, "label": self.label(), "text": text})

    def announce(self, text: str, read: bool = True) -> None:
        """A public event: in the town log, and read aloud by the host."""
        self.public_log.append({"label": self.label(), "text": text})
        if read:
            self.say(text)

    def kill(self, pid: str, cause: str) -> None:
        p = self.p(pid)
        if not p.alive:
            return
        p.alive = False
        if self.phase == "night":
            self.tonight_deaths.append(pid)

    # Timer -------------------------------------------------------------------
    def set_timer(self, seconds: float | None) -> None:
        self.paused_left = None
        self.deadline = None if seconds is None else time.time() + seconds

    def remaining(self) -> float | None:
        if self.paused_left is not None:
            return self.paused_left
        if self.deadline is None:
            return None
        return max(0.0, self.deadline - time.time())

    # Lobby ---------------------------------------------------------------------
    def _at_capacity(self) -> bool:
        """真人对局名额已满；人类说书人不占玩家名额。"""
        playing = sum(not self.is_storyteller(p.id) for p in self.players.values())
        return playing >= self.edition.max_players

    def join(self, name: str, is_host: bool = False) -> Player:
        name = " ".join(name.split())[:24]
        if not name:
            raise GameError("请输入名字。")
        if any(p.name.lower() == name.lower() for p in self.players.values()):
            raise NameTaken("这个名字在本局中已被使用。")
        if self.phase == "ended":
            # 房间已经收了（server.release）。这句是给「结束前最后一刻敲了房间码」的人：
            # 别让他以为还能接着打，直接告诉他结局在哪。
            raise GameError("这局已经结束了。对局记录在「档案 · 已结束」里。")
        if self.phase != "lobby":
            raise GameError("对局已经开始。")
        if self._at_capacity():
            raise GameError("对局已满员。")
        pid = secrets.token_hex(4)
        p = Player(id=pid, name=name, token=secrets.token_urlsafe(18), is_host=is_host)
        self.players[pid] = p
        return p

    def by_name(self, name: str) -> Player | None:
        name = " ".join(name.split()).lower()
        return next((p for p in self.players.values() if p.name.lower() == name), None)

    def rejoin(self, name: str) -> tuple[str, str]:
        """Return to the game as an existing player, for example after losing the page.

        In the lobby this works at once. After the start the host must approve it,
        because the player's private notebook is at stake. Returns ("token", token)
        or ("pending", request id).
        """
        p = self.by_name(name)
        if p is None:
            raise GameError("这里没有这个名字的玩家。")
        if p.agent:
            raise GameError(f"{p.name} 是 Agent。请换一个名字。")
        if p.connected:
            raise GameError(f"{p.name} 在另一台设备上连接着。请先在那里关闭对局。")
        if self.phase == "ended":
            # 打完了就没有私密信息要护了，可也不能让他挂在那句「等主持人放你回来」上
            # 干等——这局已经没人能批准，也没有局可回了。
            raise GameError("这局已经结束了。对局记录在「档案 · 已结束」里。")
        if self.phase == "lobby":
            p.token = secrets.token_urlsafe(18)
            return "token", p.token
        reqs = self.estate.setdefault("rejoins", {})
        rid = secrets.token_hex(4)
        reqs[rid] = {"pid": p.id, "name": p.name, "status": "pending"}
        return "pending", rid

    def rejoin_status(self, rid: str) -> dict:
        req = self.estate.get("rejoins", {}).get(rid)
        if req is None:
            raise GameError("未知请求。")
        if req["status"] == "approved":
            p = self.p(req["pid"])
            del self.estate["rejoins"][rid]
            return {"status": "approved", "token": p.token}
        return {"status": req["status"]}

    def answer_rejoin(self, rid: str, allow: bool) -> None:
        req = self.estate.get("rejoins", {}).get(rid)
        if req is None or req["status"] != "pending":
            raise GameError("这个请求已经回答过了。")
        if allow:
            p = self.p(req["pid"])
            p.token = secrets.token_urlsafe(18)  # the old device's token stops working
            req["status"] = "approved"
        else:
            req["status"] = "denied"

    def leave(self, pid: str) -> None:
        """Leave the lobby, which frees the name and the seat."""
        p = self.p(pid)
        if self.phase == "lobby" and not p.is_host:
            del self.players[pid]

    def set_room(self, shape: str, seats: int = 0, rows: int = 0, cols: int = 0,
                 cells: list | None = None) -> None:
        if self.phase != "lobby":
            raise GameError("房间只能在大厅里修改。")
        if shape not in seating.SHAPES:
            raise GameError("未知的房间形状。")
        if shape == "grid":
            rows, cols = int(rows), int(cols)
            if not (1 <= rows <= 12 and 1 <= cols <= 12):
                raise GameError("网格必须是 1 到 12 行和列。")
            cells = [[int(r), int(c)] for r, c in (cells or [])]
            if len(cells) != len({tuple(c) for c in cells}):
                raise GameError("一个网格格被选中了两次。")
            if any(not (0 <= r < rows and 0 <= c < cols) for r, c in cells):
                raise GameError("选中的格子在网格之外。")
            seats = len(cells)
        seats = int(seats)
        if not (self.edition.min_players <= seats <= self.edition.max_players):
            raise GameError(
                f"房间需要{self.edition.min_players}到{self.edition.max_players}个座位。")
        self.room = {"shape": shape, "seats": seats, "rows": rows, "cols": cols, "cells": cells or []}
        self.layout = seating.layout(shape, seats=seats, rows=rows, cols=cols, cells=cells)
        for p in self.players.values():
            if p.seat is not None and p.seat >= seats:
                p.seat = None

    def set_edition(self, edition_id: str) -> None:
        if self.phase != "lobby":
            raise GameError("对局开始后剧本就固定了。")
        if edition_id not in EDITIONS:
            raise GameError("未知剧本。")
        self.edition_id = edition_id

    def set_mode(self, mode: str) -> None:
        if self.phase != "lobby":
            raise GameError("对局开始后说书人模式就固定了。")
        if mode not in ("auto", "human"):
            raise GameError("未知的说书人模式。")
        if mode == "auto" and len(self.players) > self.edition.max_players:
            raise GameError(f"自动模式下最多{self.edition.max_players}名玩家。")
        self.mode = mode
        if mode == "human" and self.host:
            self.host.seat = None
            self.host.ready = True

    def claim_seat(self, pid: str, seat: int | None) -> None:
        if self.phase != "lobby":
            raise GameError("对局开始后座位就固定了。")
        p = self.p(pid)
        if self.is_storyteller(pid) and seat is not None:
            raise GameError("说书人不坐座位。")
        if seat is None:
            p.seat = None
            return
        seat = int(seat)
        if not 0 <= seat < len(self.layout):
            raise GameError("没有这个座位。")
        if any(o.seat == seat and o.id != pid for o in self.players.values()):
            raise GameError("那个座位已经有人了。")
        p.seat = seat

    def set_prefs(self, pid: str, team: str, style: str) -> None:
        if self.phase != "lobby":
            raise GameError("角色已经发过了。")
        if team not in ("good", "evil", "any") or style not in ("chill", "think", "any"):
            raise GameError("未知的偏好。")
        p = self.p(pid)
        p.prefs = {"team": team, "style": style}
        p.ready = True

    def add_agent(self, seat: int | None = None) -> Player:
        """Seat a computer player (agents.py) in an empty seat."""
        from .agents import new_name

        if self.phase != "lobby":
            raise GameError("Agent 只能在大厅加入。")
        taken = {p.seat for p in self.players.values() if p.seat is not None}
        free = [s for s in range(len(self.layout)) if s not in taken]
        if seat is None:
            if not free:
                raise GameError("没有空座位。")
            seat = free[0]
        elif seat not in free:
            raise GameError("那个座位有人了。")
        p = self.join(new_name(self))
        p.agent = True
        self.claim_seat(p.id, seat)
        return p

    def fill_with_agents(self) -> int:
        n = 0
        while True:
            try:
                self.add_agent()
            except GameError:
                return n
            n += 1

    def kick(self, pid: str) -> None:
        if self.phase != "lobby":
            raise GameError("玩家只能在大厅移除。")
        p = self.p(pid)
        if p.is_host:
            raise GameError("房主不能移除自己。")
        del self.players[pid]

    def start(self) -> None:
        if self.phase != "lobby":
            raise GameError("对局已经开始。")
        unseated = [p.name for p in self.players.values() if p.seat is None and not self.is_storyteller(p.id)]
        if unseated:
            raise GameError("还有人未入座：" + "、".join(unseated))
        n = len(self.seated())
        ed = self.edition
        if not ed.min_players <= n <= ed.max_players:
            raise GameError(f"{edition_name(ed)}需要{ed.min_players}到{ed.max_players}名玩家；现在有{n}名。")
        ed.setup(self)
        if self.mode == "human":
            self.phase = "setup"
            self.say("说书人正在准备魔典，请稍候。")
            return
        self._reveal_and_begin()

    def begin_game(self) -> None:
        """The human storyteller has checked the deal: reveal and start night 1."""
        if self.phase != "setup":
            raise GameError("对局没有在等待说书人。")
        self._reveal_and_begin()

    def _reveal_and_begin(self) -> None:
        ed = self.edition
        for p in self.seated():
            role = ed.roles[p.shown]
            p.note("开局", f"你是{role.name}。{role.ability}")
        self.estate["role_counts"] = self.role_counts()
        self.announce(f"欢迎来到血染钟楼：{edition_name(ed)}。共{len(self.seated())}名玩家。")
        self.say("所有人：私下查看手机以得知你的角色。切勿向任何人展示你的屏幕。")
        self.begin_night()

    # Night -----------------------------------------------------------------------
    def begin_night(self) -> None:
        keywords.close(self)
        scares.clear(self)
        if self.estate.get("gossip_pending"):
            # 声明属于白天；说书人未在入夜前裁决就按不作数处理，不能留到下一夜误杀。
            self.estate["gossip_pending"] = []
            self.say("造谣者的自由文本声明未裁决，按不作数处理。")
        self.phase = "night"
        self.night += 1
        self.tonight_deaths = []
        self.current_nom = None
        self.edition.on_dusk(self)
        self.say(f"第{self.night}夜降临。所有人拿起手机完成你的夜晚任务。"
                 "遮住屏幕，完成后将手机扣下。")
        self._start_stage("A", self.edition.stage_a(self))

    def _start_stage(self, stage: str, tasks: dict[str, list[dict]]) -> None:
        self.stage = stage
        n = 0
        for p in self.seated():
            queue = [t for t in tasks.get(p.id, []) if self._fits(t)]
            if stage == "A":
                queue = queue or [decoy_task(self.rng)]
            else:
                # Everyone ends the night with one scored question: the same karma chance for all.
                queue.append({**decoy_task(self.rng), "scored": True, "title": "夜晚结算"})
            for t in queue:
                n += 1
                t.setdefault("key", t["kind"])
                t["id"] = f"{self.night}{stage}{n}"
                t["done"] = False
                t["response"] = None
                if t["kind"] == "info":
                    for line in t["lines"]:
                        p.note(self.label(), line)
            p.tasks = queue
        self.stage_started = time.time()
        # 夜晚不催促、不随机代选：所有玩家完成当前阶段后立即自动推进。
        # 主持人仍可通过 advance() 手动结束卡住的夜晚。
        self.set_timer(None)

    @staticmethod
    def _fits(t: dict) -> bool:
        """Shrink a choice when too few players remain; drop it when none do."""
        if t["kind"] == "choose" and len(t["candidates"]) < t["pick"] and not t.get("allow_none"):
            if not t["candidates"]:
                return False
            t["pick"] = len(t["candidates"])
        if t["kind"] == "player_character" and not t["candidates"] and not t.get("allow_none"):
            return False
        return True

    def submit_task(self, pid: str, task_id: str, response) -> None:
        if self.phase != "night":
            raise GameError("现在不是夜晚。")
        p = self.p(pid)
        task = next((t for t in p.tasks if t["id"] == task_id), None)
        if task is None or task["done"]:
            return  # a double tap, or an answer that arrived after the stage ended
        if task["kind"] == "choose":
            picks = [] if response is None else response if isinstance(response, list) else [response]
            if not (task.get("allow_none") and not picks):
                if len(picks) != task["pick"] or len(set(picks)) != len(picks):
                    raise GameError(f"请选择恰好{task['pick']}名玩家。")
                if any(x not in task["candidates"] for x in picks):
                    raise GameError("你不能选择那名玩家。")
            task["response"] = picks
        elif task["kind"] == "character":
            ids = [o["id"] for o in task["options"]]
            if response is None and task.get("allow_none"):
                task["response"] = None
            elif response in ids:
                task["response"] = response
            else:
                raise GameError("请选择一名角色。")
        elif task["kind"] == "player_character":
            if response is None and task.get("allow_none"):
                task["response"] = None
            elif not isinstance(response, dict) or response.get("player") not in task["candidates"] \
                    or response.get("character") not in [o["id"] for o in task["options"]]:
                raise GameError("请选择一名玩家和一名角色。")
            else:
                task["response"] = {"player": response["player"], "character": response["character"]}
        elif task["kind"] == "decoy":
            if response not in task["options"]:
                raise GameError("请点选一个答案。")
            task["response"] = response
            if task.get("scored"):
                right = response == task["answer"]
                p.karma += 1 if right else -1
                task["result"] = "right" if right else "wrong"
        else:
            task["response"] = True
        task["done"] = True

    def _stage_done(self) -> bool:
        return all(t["done"] for p in self.seated() for t in p.tasks)

    def _finish_stage(self) -> None:
        answers: dict[str, dict] = {}
        stage_tasks = {p.id: {t["key"]: t for t in p.tasks} for p in self.seated()}
        for p in self.seated():
            for t in p.tasks:
                if not t["done"]:
                    self._auto_answer(p, t)
                t["done"] = True
                if t["kind"] in ("choose", "character", "player_character"):
                    answers.setdefault(p.id, {})[t["key"]] = t["response"]
            p.tasks = []
        if self.stage == "A":
            tasks = self.edition.resolve_a(self, answers)
            if self.mode == "human":
                chosen = [{"name": self.p(pid).name, "key": key, "picks": self._describe(picks)}
                          for pid, keys in answers.items() for key, picks in keys.items()]
                self._review("review", {"tasks": dict(tasks), "choices": chosen})
            else:
                self._start_stage("B", tasks)
        else:
            messages = self.edition.resolve_b(self, answers, stage_tasks) or {}
            if self.mode == "human" and messages:
                self._review("review_b", {"messages": dict(messages)})
            else:
                self._deliver(messages)
                self.dawn()

    def _describe(self, answer) -> list[str]:
        """A night answer in words, for the storyteller."""
        roles = self.edition.roles
        if not answer:
            return ["无人"]
        if isinstance(answer, str):
            return [roles[answer].name if answer in roles else answer]
        if isinstance(answer, dict):
            return [f"{self.p(answer['player']).name}（{roles[answer['character']].name}）"]
        return [self.p(x).name for x in answer]

    def _auto_answer(self, p: Player, t: dict) -> None:
        """Time ran out: optional abilities pass, required ones choose at random."""
        kind, rng = t["kind"], self.rng
        if kind == "choose":
            t["response"] = [] if t.get("allow_none") else rng.sample(t["candidates"], t["pick"])
            text = "、".join(self.p(x).name for x in t["response"]) or "无人"
        elif kind == "character":
            t["response"] = None if t.get("allow_none") else rng.choice(t["options"])["id"]
            text = t["response"] or "无人"
        elif kind == "player_character":
            t["response"] = None if t.get("allow_none") else {
                "player": rng.choice(t["candidates"]), "character": rng.choice(t["options"])["id"]}
            text = self.p(t["response"]["player"]).name if t["response"] else "无人"
        else:
            return
        p.note(self.label(), f"时间到，已为你随机选择：{text}。")

    def _review(self, stage: str, pending: dict) -> None:
        """Hold the night results for the human storyteller. No timer runs."""
        self.stage = stage
        self.pending = pending
        self.set_timer(None)

    def _deliver(self, messages: dict[str, list[str]]) -> None:
        for pid, lines in messages.items():
            for line in lines:
                self.p(pid).note(self.label(), line)

    def edit_pending(self, pid: str, index: int, lines: list[str]) -> None:
        self._need_storyteller()
        lines = [str(x).strip() for x in lines if str(x).strip()]
        if self.stage == "review":
            tasks = self.pending["tasks"].get(pid, [])
            if not 0 <= index < len(tasks) or tasks[index]["kind"] != "info":
                raise GameError("没有这条消息。")
            if lines:
                tasks[index]["lines"] = lines
            else:
                tasks.pop(index)
        elif self.stage == "review_b":
            if lines:
                self.pending["messages"][pid] = lines
            else:
                self.pending["messages"].pop(pid, None)
        else:
            raise GameError("现在没有可编辑的夜晚结果。")

    def add_pending(self, pid: str, text: str) -> None:
        self._need_storyteller()
        self._need_seat(self.p(pid))
        text = str(text).strip()
        if not text:
            raise GameError("消息为空。")
        if self.stage == "review":
            self.pending["tasks"].setdefault(pid, []).append(
                {"kind": "info", "key": "storyteller", "title": "说书人", "lines": [text]})
        elif self.stage == "review_b":
            self.pending["messages"].setdefault(pid, []).append(text)
        else:
            raise GameError("现在没有可添加的夜晚结果。")

    def send_pending(self) -> None:
        self._need_storyteller()
        pending, self.pending = self.pending, None
        if self.stage == "review":
            self._start_stage("B", pending["tasks"])
        elif self.stage == "review_b":
            self._deliver(pending["messages"])
            self.dawn()
        else:
            raise GameError("现在没有可发送的夜晚结果。")

    # Storyteller powers --------------------------------------------------------------
    def set_character(self, pid: str, role: str, shown: str | None = None) -> None:
        self._need_storyteller()
        p = self.p(pid)
        self._need_seat(p)
        roles = self.edition.roles
        if role not in roles:
            raise GameError("未知角色。")
        if role == "drunk":
            shown = shown or p.shown
            if shown not in roles or roles[shown].type != "townsfolk":
                raise GameError("醉鬼必须相信自己是镇民。")
        elif role == "lunatic":
            # 疯子自以为恶魔。发牌时就是这么设的（rules.Variant.deal），所以主持人在魔典里
            # 重选这个角色不能把错觉抹掉——否则疯子一看手机就知道自己是疯子了。
            demon = next((x for x in self.seated()
                          if roles[x.role].type == "demon" and x is not p), None)
            shown = demon.role if demon else role
        else:
            shown = role
        changed = p.shown != shown
        role_changed = p.role != role
        if (changed or role_changed) and self.phase == "night" \
                and self.stage in ("B", "review", "review_b"):
            raise GameError("夜晚结算已经开始，不能改角色；请在白天调整。")
        old_abilities = {p.role, p.shown, *p.gained}
        rebuild_stage_a = (changed or role_changed) and self.phase == "night" and self.stage == "A"
        # 「换之前阵营和角色对得上吗」必须在改 p.role 之前算：改之后就分不清这个 alignment
        # 是发牌带来的，还是麻脸巫婆那种能力特意留住的。
        was_consistent = self.edition.alignment(p) == roles[p.role].team
        # 旧角色开局时定下的派生状态跟着作废。官方《重要细节·七》：「他会立即获得这个
        # 新角色的能力，并失去原本的角色能力。」镜像双子被换掉，estate["twins"] 还指着
        # 他：twins_block 会让一个已经不是镜像双子的玩家挡住善良获胜，after_execution
        # 也会在他被处决时判邪恶胜——两条都是引擎自己发不出来的局。祖母同理（孙子是
        # setup 里定的）。
        if role_changed:
            # 新角色立即获得能力，旧角色与临时获得的能力一起失去。它们开局面定下的
            # 派生状态也要逐个退休，不能只清 p.gained 而留下祖母孙子、双子配对这类残留。
            for cid in {p.role, *p.gained}:
                old = self.edition.chars.get(cid)
                if old is not None and old.id != role:
                    old.retire(self.edition, self, p)
            p.gained = []
            p.slayer_claimed = False
            self.estate.setdefault("used", {}).pop(p.id, None)
            self.estate.setdefault("claimed", {}).pop(p.id, None)
            self.estate["virgin_used"] = [x for x in self.estate.get("virgin_used", []) if x != p.id]
            # 登记缓存按角色与能力询问分别记录；换角色后，旧身份与旧询问者的选择都作废。
            cache = self.estate.setdefault("reg", {})
            for key in list(cache):
                if key == f"{self.label()}:{p.id}" or (
                        key.startswith(self.label() + "|")
                        and (f"|{p.id}|" in key or key.endswith("|" + p.id))):
                    cache.pop(key, None)
        p.role, p.shown = role, shown
        # 「在你的首个夜晚」从今晚算起（官方《重要细节·七》：新能力里原本只在首个夜晚生效
        # 的，会在角色变化的当晚生效）。发牌阶段不记，让 rules.ability_since 的默认值
        # 第 1 夜生效——测试脚手架和开局前的剧本调整全靠这条。
        if role_changed:
            self.edition.mark_ability(self, p, role)
        if role_changed and was_consistent:
            # 官方《重要细节·二·阵营与角色》明写「角色与阵营这两个状态之间是相对独立的……
            # 麻脸巫婆将善良的杂耍艺人变成了女巫，这位女巫仍然属于善良阵营」——换角色本身
            # 不换阵营。那条规则由能力自己落实：rules.become(keep_alignment=True) 就是干这个的
            # （麻脸巫婆造善良恶魔、方古侵染外来者），不走这里。
            #
            # 这里只补「本来对得上」的那种座位：发牌时阵营和角色是一致的，主持人在魔典里
            # 把一个镇民换成小恶魔，那名玩家的 alignment 还是 good——魔典页显示「小恶魔 ·
            # 善良」，而 UI 上没有单独翻阵营的开关，主持人既看不见也改不回来；更要紧的是
            # 这么一换，邪恶阵营少一个人、胜负判定和玩家手机上的阵营全都对不上。
            # 条件里的 was_consistent 就是「本来对得上」：麻脸巫婆造出来的「善良的诺-达鲺」
            # 阵营和角色不一致，主持人再动它的角色时不会被这条抹掉。
            p.alignment = roles[role].team
        # 新角色的开局设置也要补跑，跟 rules.become 换角色走同一套。官方镜像双子的运作
        # 方式明写「如果麻脸巫婆在最后一夜创造了一个镜像双子，你可以选择恶魔或一名死亡
        # 的玩家作为对立双子」——主持人在魔典里摆一个镜像双子上桌，同样得知道对立双子
        # 是谁；祖母的孙子也是 setup 里定的，不补跑她永远等不到那条信息。已有活双子时
        # pair() 自己会早退，不会另配一对。
        if role_changed:
            new = self.edition.chars.get(role)
            if new is not None:
                new.setup(self.edition, self, p)
        # 「你的角色变了」这条提示要看 role_changed 或者 changed，不能只看 shown。
        # 只看 shown 的漏洞：一名醉鬼以为自己是和平主义者（shown 就是 pacifist），主持人
        # 把他改成真正的和平主义者——shown 没变，于是这条提示不发了。可他的角色确实从
        # 醉鬼变成了和平主义者：醉酒状态带来的错误登记从此没了，他本人却什么都没被告知。
        # 官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
        if self.phase not in ("lobby", "setup") and (changed or role_changed):
            p.note("说书人", f"你的角色变了。你现在是{roles[shown].name}。"
                   f"{roles[shown].ability}")
        if rebuild_stage_a:
            self._rebuild_stage_a(p, old_abilities)
        self._fix_bluffs()
        if role_changed and self.phase not in ("lobby", "setup", "ended"):
            # 主持人换掉最后一名恶魔、或把玩家换成恶魔时，胜负可能当场改变。
            self._check_win()

    def _rebuild_stage_a(self, p: Player, old_abilities: set[str]) -> None:
        """阶段 A 尚未结算：删掉旧能力任务，并按新角色立即补上当前任务。"""
        kept = [t for t in p.tasks if t["kind"] != "decoy"
                and t.get("key") not in old_abilities
                and t.get("key") not in ("demon_info", "minion_info")]
        fresh = self.edition.night_tasks(self, p, self.night == 1)
        if self.night == 1:
            fresh += self.edition._evil_info_for(self, p)
        p.tasks = kept
        for t in fresh:
            t.setdefault("key", t["kind"])
            t["id"] = f"{self.night}A{p.id}-{t['key']}-{len(p.tasks)}"
            t["done"] = False
            t["response"] = None
            if t["kind"] == "info":
                for line in t["lines"]:
                    p.note(self.label(), line)
                if self.estate.get("audit") is not None:
                    self.edition.audit_record(self, p, t.get("key", t["kind"]), t["lines"])
            p.tasks.append(t)
        if not p.tasks:
            p.tasks = [decoy_task(self.rng)]
            t = p.tasks[0]
            t.setdefault("key", t["kind"])
            t["id"] = f"{self.night}A{p.id}-decoy"
            t["done"] = False
            t["response"] = None

    def _fix_bluffs(self) -> None:
        """换过角色后，恶魔的伪装里不能有在场角色。

        官方恶魔首夜信息写的是「这些善良角色不在场，可安全伪装」。bluffs 是发牌时按当时
        的牌面自动挑的，说书人随后用 set_character 换角色不会让它自己更新——把一个镇民
        换上桌，而它正好在伪装里，恶魔就会拿到一个全场都看得见的假身份，善良阵营能直接
        反推出恶魔。这不只是测试脚手架的问题：真人主持人在魔典页换角色时走的是同一条路。
        """
        es = self.estate
        bluffs = es.get("bluffs")
        if not bluffs:
            return
        in_play = {p.role for p in self.seated()} | {p.shown for p in self.seated()}
        stale = [b for b in bluffs if b in in_play]
        if not stale:
            return
        keep = [b for b in bluffs if b not in in_play]
        # 优先补镇民（官方范例里的伪装都是镇民），不够再补外来者
        spare = self.edition.not_in_play(self, ("townsfolk", "outsider"))
        spare = [r for r in spare if r not in keep]
        es["bluffs"] = (keep + spare)[:len(bluffs)]

    def st_set(self, key: str, value) -> None:
        self._need_storyteller()
        self.edition.st_set(self, key, value)

    def st_kill(self, pid: str) -> None:
        self._need_storyteller()
        p = self.p(pid)
        self._need_seat(p)
        if not p.alive:
            raise GameError(f"{p.name}已经死了。")
        self.edition.die(self, p, "storyteller", force=True)
        if self.phase != "night":
            self.public_log.append({"label": self.label(), "text": f"{p.name}死亡。"})
        self._check_win()

    def st_revive(self, pid: str) -> None:
        self._need_storyteller()
        p = self.p(pid)
        if p.alive and not p.fake_dead:
            raise GameError(f"{p.name} 还活着。")
        # 和教授、反刍的复活走同一条 rules.revive：清掉他已经用掉的「每局游戏限一次」
        # 能力，并把「仅在首个夜晚」的能力重新记到今晚。官方术语汇总「复活」：「当复活发生
        # 时，玩家会重新获得能力，即使是那些'每局游戏限一次'且该玩家已使用过的能力也会
        # 重新获得。如果该能力是仅在首个夜晚生效的能力，会在复活的当晚生效。」
        # 自己抄一遍的旧写法漏了这两条——主持人在魔典页复活的洗衣妇从此再也不开口。
        self.edition.revive(self, p)

    def st_message(self, pid: str, text: str) -> None:
        self._need_storyteller()
        text = str(text).strip()
        if not text:
            raise GameError("消息为空。")
        self.p(pid).note("说书人", text)

    def st_answer(self, req_id: str, text: str) -> None:
        """Answer a private request (Artist, Savant) and clear it."""
        self._need_storyteller()
        reqs = self.estate.get("requests", [])
        req = next((r for r in reqs if r["id"] == req_id), None)
        if not req:
            raise GameError("这个请求已经回答过了。")
        text = str(text).strip()
        if text:
            self.p(req["pid"]).note("说书人", f"{req['kind']}: {text}")
        reqs.remove(req)

    def st_gossip(self, request_id: str, verdict: str) -> None:
        """裁决造谣者的自由文本声明：正确、错误，或不作数。"""
        self._need_storyteller()
        if verdict not in ("true", "false", "invalid"):
            raise GameError("裁决必须是正确、错误或不作数。")
        reqs = self.estate.setdefault("gossip_pending", [])
        req = next((r for r in reqs if r["id"] == request_id), None)
        if req is None:
            raise GameError("这条声明已经裁决过了。")
        if self.phase not in ("day", "nominations", "defense", "vote"):
            raise GameError("自由文本声明必须在白天裁决。")
        reqs.remove(req)
        p = self.p(req["pid"])
        if verdict == "invalid":
            claims = self.estate.setdefault("claimed", {}).get(p.id, [])
            if "gossip" in claims:
                claims.remove("gossip")
            self.say(f"{p.name}的造谣者声明不作数，可以重新声明。")
            return
        if self.edition.holds(p, "gossip"):
            self.estate["gossip_true"] = verdict == "true"
        label = {"true": "正确", "false": "错误"}[verdict]
        self.say(f"{p.name}的造谣者声明被裁决为{label}。")

    def st_execute(self, pid: str, night: bool = False) -> None:
        """Execute a player now (madness). It is the day's execution, so the day ends."""
        self._need_storyteller()
        p = self.p(pid)
        self._need_seat(p)
        if self.phase == "night" and night:
            # 畸形秀演员（以及夜间疯狂惩罚）可以在夜里被处决。它不打断夜晚，
            # 也不占用明天白天的处决名额；仍走完整处决与胜负优先级。
            self.announce(f"{p.name}在夜晚被处决。")
            self.executed_today = p.id
            died = self.edition.on_execution(self, p)
            if died and not p.fake_dead:
                self.estate["executed_died"] = p.id
            if self._check_win():
                return
            self.edition.after_win_check(self, p, died)
            return
        if self.phase not in ("day", "nominations", "defense", "vote"):
            raise GameError("处决发生在白天。")
        if self.executed_today:
            raise GameError("今天已经处决过了。")
        self.current_nom = None
        self.block = {"pid": pid, "votes": 0}
        self.announce(f"说书人处决{p.name}。", read=False)
        self.end_day()

    def st_win(self, team: str, reason: str = "") -> None:
        self._need_storyteller()
        if team not in ("good", "evil"):
            raise GameError("胜者是善良或邪恶。")
        if self.phase in ("lobby", "ended"):
            raise GameError("没有正在进行的对局。")
        self.winner, self.win_reason = team, reason or "说书人已作出裁决。"
        self._check_win()

    def dawn(self) -> None:
        self.phase = "day"
        self.stage = ""
        self.day = self.night
        self.executed_today = None
        self.nominators_today = set()
        self.nominees_today = set()
        self.current_nom = None
        self.ask_order = []
        self.ask_index = 0
        self.nom_queue = []
        self.defense_index = 0
        self.block = None
        self.nom_history = []
        self.estate["demon_voted_today"] = False
        self.estate["minion_nominated_today"] = False
        deaths = [self.p(x).name for x in self.tonight_deaths]
        self.tonight_deaths = []
        self.say("黎明到来。所有人放下手机，睁开眼睛。")
        facts = []
        if deaths:
            facts.append("、".join(deaths) + "在夜晚死亡。")
        elif self.night > 1:
            facts.append("昨夜无人死亡。")
        facts += self.edition.on_dawn(self)
        for line in facts:
            self.announce(line)
        if self._check_win():
            return
        self._start_day()

    def _start_day(self) -> None:
        self.stage = ""
        self.say(f"第{self.day}天开始。现在先自由讨论；讨论结束后开始提名，"
                 "从第一位玩家依次询问。所有人都问完之后，统一讨论与辩护一轮，"
                 "再按提名顺序投票。最高票者被处决，最高票并列则无人被处决。")
        keywords.assign(self)
        scares.plan(self)
        self.set_timer(self.settings["discussion"])

    # Chat ----------------------------------------------------------------------------
    # Messages live in estate["chat"]. A message has "to": None for everyone, or one
    # player's id. 夜晚也沿用同一套群聊／私聊规则，便于恶魔与爪牙秘密商议。
    CHAT_TEXT = 300
    CHAT_KEEP = 500

    def send_chat(self, pid: str, text: str, to: str | None = None, now: float | None = None,
                  anon: bool = False) -> dict:
        p = self.p(pid)
        if anon and not self.settings.get("anon_chat", 0):
            raise GameError("房主关闭了匿名消息。")
        text = " ".join(str(text).split())[:self.CHAT_TEXT]
        if not text:
            raise GameError("先输入消息。")
        if to is not None and (to == pid or to not in self.players):
            raise GameError("选择其他人发消息。")
        now = now or time.time()
        last = self.estate.setdefault("chat_last", {})
        if now - last.get(pid, 0) < 1.0:
            raise GameError("慢一点。")
        last[pid] = now
        chat = self.estate.setdefault("chat", [])
        msg = {"id": (chat[-1]["id"] + 1) if chat else 1, "from": p.id, "to": to,
               "text": self.hide_keywords(text), "label": self.label(), "anon": bool(anon)}
        chat.append(msg)
        del chat[:-self.CHAT_KEEP]
        return msg

    def hide_keywords(self, text: str) -> str:
        """Today's secret keywords (keyword tasks) never travel through the chat."""
        # 用 textkit 而不是 \b：中文也算 \w，中文暗号嵌在中文句子里 \b 不成立，
        # 遮罩会静默失效（实测：\b苹果\b 匹配不到「我的暗号是苹果」）。
        for w in self.estate.get("irl", {}).get("words", {}).values():
            text = textkit.name_re(w).sub("•••", text)
        return text

    def chat_for(self, pid: str) -> list[dict]:
        """The messages pid may see. An anonymous message loses its sender, except for the sender."""
        out = []
        for m in self.estate.get("chat", []):
            if m["to"] is None or pid in (m["to"], m["from"]):
                out.append({**m, "from": None} if m.get("anon") and m["from"] != pid else m)
        return out[-200:]

    # Small talk with the narrator ------------------------------------------------------
    def narrator_log(self, pid: str) -> list[dict]:
        """This player's conversation with the helpful narrator, oldest first."""
        return self.estate.setdefault("narrator", {}).setdefault(pid, [])

    def narrator_turn(self, pid: str, question: str, answer: str) -> None:
        """完整保存一轮对话；模型上下文窗口由 helper.py 单独限制。"""
        log = self.narrator_log(pid)
        log += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]

    def narrator_page(self, pid: str, offset: int | None = None, limit: int = 24) -> dict:
        """返回指定区间的说书人对话；offset 从 0 开始，省略时取尾部一页。"""
        log = self.estate.get("narrator", {}).get(pid, [])
        total = len(log)
        start = max(0, total - limit) if offset is None else max(0, min(offset, total))
        end = min(total, start + limit)
        return {"log": log[start:end], "total": total, "offset": start,
                "limit": limit, "has_more": start > 0}

    def believed_team(self, pid: str) -> str:
        return self._believed_team(self.p(pid))

    def forget_conversations(self) -> None:
        """The game is over: drop what the narrator remembers saying.

        The agents need nothing here - they remember by re-reading the chat log of the
        thread they are in (agents.thread_history), and that log is part of the game's
        record: the players can still read it on the end screen and in the archive.
        """
        self.estate.pop("narrator", None)

    # Easter egg: Emma can quietly poison Tommy for the rest of the game ----------------
    # The poison is a normal status, so every rule treats Tommy as poisoned. Two
    # exceptions keep it hidden: the Spy's Grimoire does not show it, and it pauses
    # while Tommy is a Demon (a Demon whose kills always fail is easy to notice).
    def can_annoy(self, pid: str) -> bool:
        if self.estate.get("annoyed") or self.phase not in ("day", "nominations", "defense", "vote"):
            return False
        if not hasattr(self.edition, "add_status") or not is_emma(self.p(pid).name):
            return False
        return any(is_tommy(p.name) and p.id != pid for p in self.seated())

    def annoy(self, pid: str) -> None:
        if not self.can_annoy(pid):
            raise GameError("现在不能这么做。")
        for t in self.seated():
            if is_tommy(t.name) and t.id != pid:
                self.edition.add_status(self, t.id, "poisoned", "Emma", "never")
                self.estate["status"][-1]["prank"] = True
        self.estate["annoyed"] = True

    # Day ---------------------------------------------------------------------------
    def open_nominations(self) -> None:
        """开始提名环节：从第一位开始，依次询问每名存活玩家是否提名。

        官方「提名」没有「 Floor 」这种一起挤上来的阶段：说书人依次问每个人想提名谁，
        问完一轮才进入辩护和投票。所以这里不是「开放场地等谁点谁」，而是一个个问过去，
        被问到的人回答「提名谁」或者「不提名」之后就轮到下一位（nominate / pass_nomination）。
        """
        self.phase = "nominations"
        self.stage = "ask"
        self.current_nom = None
        self.ask_order = [p.id for p in self.seated() if self.living(p)]
        self.ask_index = 0
        self.say("提名开始。从第一位玩家开始依次询问是否提名，"
                 f"所有人都被问过之后，先统一讨论与辩护一轮，再按提名顺序投票；处决至少需要{self.votes_needed()}票。")
        self._ask_next()

    def votes_needed(self) -> int:
        return math.ceil(sum(1 for p in self.seated() if self.living(p)) / 2)

    def asked(self) -> str | None:
        """现在被问到「要不要提名」的那名玩家。没在问人时是 None。"""
        if self.phase != "nominations" or self.stage != "ask":
            return None
        # 白天行动可能让正在被询问的玩家死亡；下一次读取时立即跳过，
        # 不把死者继续展示为「现在轮到谁」。
        while self.ask_index < len(self.ask_order) and not self.living(self.p(self.ask_order[self.ask_index])):
            self._ask_next()
            if self.phase != "nominations":
                return None
        return self.ask_order[self.ask_index] if self.ask_index < len(self.ask_order) else None

    def _ask_next(self) -> None:
        """叫到下一位。问完所有人就开始辩护（没人提名就直接结束今天）。"""
        self.current_nom = None
        while self.ask_index < len(self.ask_order) and not self.living(self.p(self.ask_order[self.ask_index])):
            self.ask_index += 1          # 提问途中死去的人不再被问
        if self.ask_index >= len(self.ask_order):
            self._start_defense()
            return
        p = self.p(self.ask_order[self.ask_index])
        self.say(f"请{p.name}决定：提名一名玩家，或者不提名。")
        self.set_timer(self.settings["nom_ask"])

    def _next_ask(self) -> None:
        """这一位回答完了，问下一位。"""
        self.ask_index += 1
        self._ask_next()

    def nominate(self, pid: str, target: str) -> None:
        nominator, nominee = self.p(pid), self.p(target)
        self._need_seat(nominator)
        self._need_seat(nominee)
        if not self.living(nominator):
            raise GameError("死去的玩家不能提名。")
        if pid in self.nominators_today:
            raise GameError("你今天已经提过名了。")
        if target in self.nominees_today:
            raise GameError(f"{nominee.name}今天已经被提过名了。")
        if self.asked() != pid:
            raise GameError("现在没有轮到你提名。")
        self.nominators_today.add(pid)
        self.nominees_today.add(target)
        if self.edition.type_of(nominator.role) == "minion":
            self.estate["minion_nominated_today"] = True
        self.nom_queue.append({"nominator": pid, "nominee": target, "votes": {}, "ghost_voters": []})
        self.announce(f"{nominator.name}提名{nominee.name}。")
        ends_day = self.edition.on_nominate(self, nominator, nominee)
        # 女巫可能让提名人当场死亡；若因此恶魔死亡或只剩两人，必须立刻终局，
        # 不能继续询问后面的玩家。贞洁者这类「直接结束白天」的能力仍走下面的分支。
        if self._check_win():
            return
        if ends_day:
            self.end_day(skip_block=True)
            return
        self._next_ask()

    def pass_nomination(self, pid: str) -> None:
        """被问到的玩家不提名。台词只进房主的「照读」，不进城镇日志——
        十五个人轮流「我不提名」会把日志淹掉，进度看城镇界面的「现在轮到谁」。"""
        if self.asked() != pid:
            raise GameError("现在没有轮到你。")
        self.say(f"{self.p(pid).name}不提名。")
        self._next_ask()

    def _start_defense(self) -> None:
        """提问结束。所有被提名者共享一轮讨论/辩护；没人提名就直接结束今天。"""
        if not self.nom_queue:
            self.say("今天没有人被提名。")
            self.end_day()
            return
        self.phase = "defense"
        self.defense_index = 0
        # 保留当前提名作为第一笔投票的上下文；这一轮里所有被提名者都可以发言。
        self.current_nom = self.nom_queue[0]
        names = "、".join(self.p(n["nominee"]).name for n in self.nom_queue)
        self.say(f"今天的提名表：{names}。现在所有人统一讨论与辩护一轮，之后按提名顺序投票。")
        self.set_timer(self.settings["defense"])

    def start_vote(self) -> None:
        nom = self.current_nom
        # 只允许从「全部辩护结束」或「上一笔投票关闭」进入。兼容旧存档时仍要求
        # 当前提名存在，并防止同一笔投票被重复初始化。
        if nom is None or self.phase not in ("defense", "vote"):
            raise GameError("现在不能开始投票。")
        if nom["nominator"] in nom["votes"]:
            raise GameError("这笔投票已经开始。")
        nominee = self.p(nom["nominee"])
        # 官方「提名 · 运作方式」：「被提名的玩家由提名他的人来提名……提名者必须投票
        # 给他提名的人。」所以提名者的赞成票在这里直接记上：他不需要、也不会再看到
        # 投票按钮（前端靠 nom.auto 判断），这一次投票机会就是花在这一票上。
        nom["votes"][nom["nominator"]] = True
        nominator = self.p(nom["nominator"])
        if not self.living(nominator):
            # 女巫可能在提名当场杀死提名者。此时系统代投仍是一张被统计的票，
            # 必须消耗他刚获得的亡者票，不能因为「这是提名者必须投的这一票」就豁免。
            nom.setdefault("ghost_voters", []).append(nominator.id)
        if self.edition.type_of(nominator.role) == "demon":
            self.estate["demon_voted_today"] = True
        self.phase = "vote"
        self.say(f"对{nominee.name}的投票开始。请在手机上投票，"
                 f"需要{self.votes_needed()}票。")
        self.set_timer(self.settings["vote"])

    def can_vote(self, p: Player) -> bool:
        return self.living(p) or p.ghost_vote

    def vote(self, pid: str, yes: bool) -> None:
        if self.phase != "vote":
            raise GameError("现在没有投票。")
        p = self.p(pid)
        self._need_seat(p)
        if not self.can_vote(p):
            raise GameError("你已经用过鬼魂投票了。")
        if pid in self.current_nom["votes"]:
            raise GameError("你已经投过了。")
        self.current_nom["votes"][pid] = bool(yes)
        if yes:
            if not self.living(p):
                # 记下「举手时」是否已死亡。关票前才死的活人不能因此花掉亡者票；
                # 女巫在提名时杀死的提名者则会在 start_vote 里单独记入。
                self.current_nom.setdefault("ghost_voters", []).append(pid)
            if self.edition.type_of(p.role) == "demon":
                self.estate["demon_voted_today"] = True
        if all(v.id in self.current_nom["votes"] for v in self.seated() if self.can_vote(v)):
            self.close_vote()

    def close_vote(self) -> None:
        nom = self.current_nom
        votes = nom["votes"]
        # 官方没有「反对票」：「当说书人指到你的时候，如果你举手了，那你就是投了赞成票，
        # 如果你没举手，那你就是放弃了投票」（规则解释）。所以这里的 yes=False 是弃权，
        # 不是反对票；官方「投票 · 术语介绍」：「每名死亡的玩家在他死亡后，只剩最后一次
        # 投票机会，只要他举手且票数被成功统计，他就会失去投票机会。」——只有真举了手
        # （投赞成）才花掉那一次。消耗时机按举手时记录，不按关票时是否死亡来判断。
        ghost_voters = nom.get("ghost_voters")
        if ghost_voters is None:  # 兼容没有记录举手时状态的旧存档
            ghost_voters = [pid for pid, yes in votes.items()
                            if yes and not self.living(self.p(pid)) and pid != nom["nominator"]]
        for pid in ghost_voters:
            if votes.get(pid):
                self.p(pid).ghost_vote = False
        count = self.edition.count_votes(self, votes)
        nominee = self.p(nom["nominee"])
        needed = self.votes_needed()
        yes_names = [self.p(x).name for x, v in votes.items() if v]
        record = {"nominator": nom["nominator"], "nominee": nom["nominee"], "votes": count,
                  "yes": [x for x, v in votes.items() if v]}
        self.nom_history.append(record)
        top = self.block["votes"] if self.block else self.estate.get("tie_votes", 0)
        who = "、".join(yes_names) if yes_names else "无人"
        if count >= needed and count > top:
            self.block = {"pid": nominee.id, "votes": count}
            self.estate["tie_votes"] = 0
            self.announce(f"{nominee.name}获得{count}票（{who}）。{nominee.name}暂时领先，等待后续投票。")
        elif count >= needed and count == top:
            self.block = None
            self.estate["tie_votes"] = count
            self.announce(f"{nominee.name}获得{count}票（{who}）。平票：无人将被处决。")
        else:
            self.announce(f"{nominee.name}获得{count}票（{who}）。票数不足。")
        self.current_nom = None
        self.defense_index += 1
        if self.defense_index < len(self.nom_queue):
            # 投票轮：直接从第一名被提名者依次投到最后一名，中间不再插入辩护。
            self.current_nom = self.nom_queue[self.defense_index]
            self.start_vote()
            return
        self.end_day()

    def end_day(self, skip_block: bool = False) -> None:
        nominations = [{"nominator": n["nominator"], "nominee": n["nominee"]}
                       for n in self.nom_queue]
        self.current_nom = None
        self.ask_order = []
        self.ask_index = 0
        self.nom_queue = []
        self.defense_index = 0
        self.estate["tie_votes"] = 0
        if not skip_block:
            if self.block:
                p = self.p(self.block["pid"])
                self.executed_today = p.id
                self.announce(f"{p.name}被处决。")
                died = self.edition.on_execution(self, p)
                self.block = None
                # 官方「处决」优先级：第3步检查游戏结束条件，第4步才结算其他与处决相关或
                # 由死亡触发的能力（吟游诗人等）。游戏已在第3步结束时，第4步不再结算。
                if self._check_win():
                    return
                self.edition.after_win_check(self, p, died)
            else:
                self.announce("今日无人被处决。")
                self.edition.on_no_execution(self)
        self.block = None
        if self._check_win():
            return
        result = next((e["text"] for e in reversed(self.public_log)
                       if e["label"] == self.label()), "")
        self.estate["last_day"] = {
            "day": self.day,
            "nominations": nominations,
            "votes": [dict(record) for record in self.nom_history],
            "executed": self.executed_today,
            "ended_early": skip_block,
            "result": result,
        }
        self.begin_night()

    def slayer_claim(self, pid: str, target: str) -> None:
        p = self.p(pid)
        if p.slayer_claimed:
            raise GameError("你已经声明过猎人射击了。")
        self.day_action(pid, "slayer", {"target": target})

    def day_action(self, pid: str, key: str, payload: dict | None = None) -> None:
        """A day ability: Slayer shot, Gossip statement, Juggler guesses, Klutz choice..."""
        p = self.p(pid)
        self._need_seat(p)
        payload = payload or {}
        for k in ("target", "player"):
            if k in payload and payload[k] is not None:
                self._need_seat(self.p(payload[k]))
        actions = {a["key"]: a for a in self.edition.day_actions(self, p)}
        action = actions.get(key)
        if action is None:
            raise GameError("现在不能这么做。")
        if not action.get("forced") and self.phase not in ("day", "nominations", "defense", "vote"):
            raise GameError("白天技能只能在白天、提名、辩护或投票阶段使用。")
        if "candidates" in action and payload.get("target") not in action["candidates"] \
                and not (payload.get("target") is None and action.get("allow_none")):
            raise GameError("你不能选择那名玩家。")
        self.edition.do_day_action(self, p, key, payload)
        if self.phase not in ("ended", "lobby"):
            self._check_win()

    # Ending --------------------------------------------------------------------------
    def _check_win(self) -> bool:
        if self.winner is None:
            result = self.edition.check_win(self)
            if result is None:
                return False
            self.winner, self.win_reason = result
        self.phase = "ended"
        self.stage = ""
        self.set_timer(None)
        self.forget_conversations()
        winner_zh = {"good": "善良", "evil": "邪恶", "nobody": "无人"}.get(self.winner, self.winner)
        self.announce(f"{winner_zh}阵营获胜！{self.win_reason}")
        self.say("对局结束。所有人现在可以在手机上查看完整魔典。")
        return True

    def force_end(self) -> None:
        self.winner = "nobody"
        self.win_reason = "主持人结束了对局。"
        self._check_win()

    # Host controls ---------------------------------------------------------------------
    def advance(self) -> None:
        """Move on from the current phase (the host button, or the timer)."""
        if self.phase == "setup":
            self.begin_game()
        elif self.phase == "night":
            if self.stage in ("review", "review_b"):
                self.send_pending()
            else:
                self._finish_stage()
        elif self.phase == "day":
            self.open_nominations()
        elif self.phase == "nominations":
            self._next_ask()      # 计时结束：这位不提名，问下一位
        elif self.phase == "defense":
            # 统一讨论/辩护只进行一次；结束后直接从第一笔提名开始投票。
            if not self.nom_queue:
                self.end_day()
                return
            self.defense_index = 0
            self.current_nom = self.nom_queue[0]
            self.start_vote()
        elif self.phase == "vote":
            self.close_vote()

    def pause(self) -> None:
        if self.paused_left is None:
            # 没有计时器的阶段（现在包括夜晚）也要有暂停状态，
            # 用 0 作为标记，并记住恢复时不要虚构计时器。
            self.paused_no_timer = self.deadline is None
            self.paused_left = self.remaining() if self.deadline is not None else 0.0
            self.deadline = None

    def resume(self) -> None:
        if self.paused_left is not None:
            # 夜晚或原本无计时器的阶段，恢复后仍不设计时器。
            no_timer = self.phase == "night" or getattr(self, "paused_no_timer", False)
            self.deadline = None if no_timer else time.time() + self.paused_left
            self.paused_left = None
            self.paused_no_timer = False

    def add_time(self, seconds: float) -> None:
        if self.paused_left is not None:
            self.paused_left = max(0.0, self.paused_left + seconds)
        elif self.deadline is not None:
            self.deadline = max(time.time(), self.deadline + seconds)

    def migrate_legacy_settings(self) -> bool:
        """把旧版默认计时升级到当前默认值，并保留房主自定义的时长。

        旧存档曾把白天默认值存成 60/60/30 秒，之后修改代码默认值不会覆盖这些
        已保存的房间。这里只识别这组明确的旧默认值；如果房主已经改成别的时长，
        就原样保留。夜晚旧字段一并归零，实际结算本来就只认全员完成。
        """
        changed = False
        if "narrator" in self.settings:
            self.settings.pop("narrator", None)
            changed = True
        if "helper" in self.settings:
            self.settings.pop("helper", None)
            self.estate.pop("learners", None)
            changed = True
        if self.stage == "narration":
            # 旧存档可能正卡在已取消的清晨故事页。清掉状态并进入白天自由讨论；
            # 原本暂停的存档迁移后仍保持暂停。
            was_paused = self.paused_left is not None
            self.estate.pop("narration", None)
            self.stage = ""
            self._start_day()
            if was_paused:
                self.pause()
            changed = True
        legacy = (self.settings.get("nom_ask", 60) == 60
                  and self.settings.get("defense") == 60
                  and self.settings.get("vote") == 30)
        if legacy:
            timer_key = {"day": "discussion", "nominations": "nom_ask", "defense": "defense", "vote": "vote"}.get(self.phase)
            added = DEFAULT_SETTINGS[timer_key] - self.settings.get(timer_key, 60) if timer_key else 0
            for key in ("discussion", "nom_ask", "defense", "vote"):
                self.settings[key] = DEFAULT_SETTINGS[key]
                changed = True
            # 正在进行的旧计时也同步拉长，不必等下一次阶段才生效。
            if timer_key and added:
                if self.paused_left is not None:
                    self.paused_left = max(0.0, self.paused_left + added)
                elif self.deadline is not None:
                    self.deadline += added

        for key, value in DEFAULT_SETTINGS.items():
            if key not in self.settings:
                self.settings[key] = value
                changed = True

        if self.settings.get("night_min") or self.settings.get("night_max"):
            self.settings["night_min"] = 0
            self.settings["night_max"] = 0
            changed = True
        return changed

    def migrate_last_day(self) -> bool:
        """为升级前已经进入夜晚的对局补一份上一轮白天摘要。"""
        if "last_day" in self.estate or self.phase != "night" or self.night <= 1 or self.day <= 0:
            return False
        label = f"第{self.day}天"
        nominations = []
        result = ""
        for entry in self.public_log:
            if entry["label"] != label:
                continue
            text = entry["text"]
            for nominator in self.players.values():
                prefix = f"{nominator.name}提名"
                if text.startswith(prefix) and text.endswith("。"):
                    nominee = self.by_name(text[len(prefix):-1])
                    if nominee is not None:
                        nominations.append({"nominator": nominator.id, "nominee": nominee.id})
                    break
            if "处决" in text:
                result = text
        self.estate["last_day"] = {
            "day": self.day,
            "nominations": nominations,
            "votes": [dict(record) for record in self.nom_history],
            "executed": self.executed_today,
            "ended_early": "立即处决" in result,
            "result": result,
        }
        return True

    def set_setting(self, key: str, value) -> None:
        if key not in DEFAULT_SETTINGS:
            raise GameError("未知设置。")
        if key in ("night_min", "night_max"):
            raise GameError("夜晚不设倒计时，所有人完成后会自动推进。")
        value = float(value)
        if key in TOGGLES:
            if value not in (0, 1):
                raise GameError("这个选项是开（1）或关（0）。")
        elif key == "scares":
            if value not in (scares.OFF, scares.LOW, scares.MEDIUM, scares.HIGH):
                raise GameError("惊吓是关（0）、低（1）、中（2）或高（3）。")
        elif key in CHANCES:
            if not 0 <= value <= 1:
                raise GameError("概率在 0 到 1 之间。")
        elif not 5 <= value <= 3600:
            raise GameError("时间是 5 到 3600 秒。")
        self.settings[key] = value

    def tick(self, now: float | None = None) -> bool:
        """Advance on timeouts. Return True when the state changed."""
        now = now or time.time()
        if self.phase == "night":
            if self.stage not in ("A", "B"):
                return False  # the human storyteller is reviewing
            # 兼容旧存档：即使存档里还残留 night_min/night_max 或旧 deadline，
            # 也只认「全员完成」，不再按时间强制结算。
            if self._stage_done():
                self._finish_stage()
                return True
            return False
        if self.phase in ("lobby", "setup", "ended") or self.deadline is None:
            return False
        if now >= self.deadline:
            self.advance()
            return True
        return False

    # Views -----------------------------------------------------------------------------
    def _public_alive(self, p: Player) -> bool:
        return self.living(p) or (self.phase == "night" and p.id in self.tonight_deaths)

    def grimoire(self) -> list[dict]:
        ed = self.edition
        return [{"id": p.id, "name": p.name, "role": ed.roles[p.role].card(),
                 "alignment": ed.alignment(p),
                 "shown": ed.roles[p.shown].name if p.shown != p.role else None,
                 "alive": p.alive} for p in self.seated() if p.role]

    def view_for(self, pid: str) -> dict:
        me = self.p(pid)
        ed = self.edition
        task = next((t for t in me.tasks if not t["done"]), None)
        if task:
            task = {k: v for k, v in task.items() if k not in ("answer", "response")}
        remaining = self.remaining()
        narrator = self.narrator_page(pid, limit=helper.CHAT_CONTEXT_MESSAGES)
        priority = {
            "edition": ed.id,
            "first": [{"id": cid, "name": ed.roles[cid].name} for cid in ed.first_order],
            "other": [{"id": cid, "name": ed.roles[cid].name} for cid in ed.other_order],
        }
        view = {
            "game": {"code": self.code, "edition": {"id": ed.id, "name": ed.name},
                     "anon_chat": bool(self.settings.get("anon_chat", 0)),
                     "mode": self.mode, "phase": self.phase, "artist_ready": self.artist_ready, "stage": self.stage, "label": self.label(),
                     "night": self.night, "day": self.day,
                     "timer": None if remaining is None else round(remaining),
                     "paused": self.paused_left is not None,
                     "winner": self.winner, "win_reason": self.win_reason,
                     "min_players": ed.min_players, "max_players": ed.max_players,
                     "role_counts": self.role_counts()},
            "me": {"id": me.id, "name": me.name, "is_host": me.is_host, "seat": me.seat,
                   "prefs": me.prefs, "ready": me.ready,
                   "alive": self._public_alive(me), "ghost_vote": me.ghost_vote,
                   "role": ed.roles[me.shown].card() if me.shown and self.phase != "setup" else None,
                   "team": self._believed_team(me) if me.shown and self.phase != "setup" else None,
                   "day_actions": ed.day_actions(self, me) if me.seat is not None
                   and self.phase not in ("lobby", "setup", "ended") else [],
                   "storyteller": self.is_storyteller(pid),
                   "log": me.log, "slayer_claimed": me.slayer_claimed,
                   "karma": me.karma if self.settings.get("karma", 1) else None,
                   "last_answer": self._last_answer(me),
                   "bluffs": ed.bluffs_for(self, me) if self.phase not in ("lobby", "setup") else [],
                   "night_done": self.phase == "night" and task is None,
                   "annoy": self.can_annoy(pid),
                   "irl": keywords.view(self, pid),
                   "scares": scares.view(self, pid),
                   # 和说书人聊聊：唯一的入口，不限次数。以前这里还有一张「提示说书人」
                   # 的卡（每天一次、带一条「去跟谁聊」的建议），和聊天框功能重复，去掉了。
                   # Read the log without setdefault: building a view must not dirty the game.
                   "narrator": {"on": self.helper_llm and helper.can_chat(self, me),
                                "log": narrator["log"], "total": narrator["total"],
                                "has_more": narrator["total"] > len(narrator["log"])}},
            "task": task,
            "priority": priority,
            "capabilities": {"night_chat": True, "priority": True},
            "room": self.room, "layout": self.layout,
            "players": [{"id": p.id, "name": p.name, "seat": p.seat, "alive": self._public_alive(p),
                         "ghost_vote": p.ghost_vote, "connected": p.connected,
                         "is_host": p.is_host, "ready": p.ready, "agent": p.agent}
                        for p in sorted(self.players.values(), key=lambda p: (p.seat is None, p.seat or 0))],
            "day": {"nominators": sorted(self.nominators_today), "nominees": sorted(self.nominees_today),
                    "current": self._nom_view(pid), "block": self.block,
                    "asking": self.asked(),
                    "queue": [{"nominator": n["nominator"], "nominee": n["nominee"]} for n in self.nom_queue],
                    "needed": self.votes_needed() if self.phase != "lobby" else 0,
                    "history": self.nom_history},
            "public_log": self.public_log[-60:],
            "last_day": self.estate.get("last_day"),
            "chat": self.chat_for(pid),
        }
        rejoins = [{"id": k, "name": v["name"]} for k, v in self.estate.get("rejoins", {}).items()
                   if v["status"] == "pending" and v["pid"] != pid
                   and (me.is_host or self.p(v["pid"]).is_host)]
        view["rejoins"] = rejoins
        if me.is_host:
            view["host"] = {"script": self.script[-40:], "settings": self.settings,
                            "pipe_target": scares.pipe_target(self)}
        if self.is_storyteller(pid) and self.phase != "lobby":
            view["st"] = self._storyteller_view()
        if self.phase == "ended":
            view["grimoire"] = self.grimoire()
        return view

    @staticmethod
    def _last_answer(p: Player) -> str | None:
        done = [t for t in p.tasks if t.get("scored") and t["done"]]
        return done[-1].get("result") if done else None

    def _believed_team(self, p: Player) -> str:
        """The team the player believes they are on (a Lunatic thinks evil).

        A cross-edition `p.shown` (data corruption) would KeyError here; fall back to
        the true alignment so the helper/teaching feature degrades gracefully."""
        shown_role = self.edition.roles.get(p.shown)
        if shown_role is not None and p.role != p.shown and p.role in ("drunk", "lunatic"):
            return shown_role.team
        return self.edition.alignment(p)

    def _storyteller_view(self) -> dict:
        ed = self.edition
        name = lambda pid: self.p(pid).name if pid in self.players else "?"

        def said(t: dict):
            r = t.get("response")
            if not t["done"]:
                return None
            if t["kind"] == "choose":
                return ", ".join(name(x) for x in r)
            return r if t["kind"] == "decoy" else "read"

        choices = []
        if self.phase == "night" and self.stage in ("A", "B"):
            for p in self.seated():
                real = [t for t in p.tasks if t["kind"] != "decoy"]
                choices.append({"pid": p.id, "name": p.name, "decoy": not real,
                                "done": all(t["done"] for t in p.tasks),
                                "tasks": [{"title": t["title"], "kind": t["kind"], "text": t.get("text", ""),
                                           "lines": t.get("lines", []), "answer": said(t)} for t in real]})
        pending = []
        if self.stage == "review":
            for pid, tasks in self.pending["tasks"].items():
                for i, t in enumerate(tasks):
                    pending.append({"pid": pid, "name": name(pid), "index": i, "kind": t["kind"],
                                    "title": t["title"], "lines": t.get("lines", []), "text": t.get("text", "")})
        elif self.stage == "review_b":
            for pid, lines in self.pending["messages"].items():
                pending.append({"pid": pid, "name": name(pid), "index": 0, "kind": "info",
                                "title": "消息", "lines": lines, "text": ""})
        return {
            "grimoire": [{"id": p.id, "name": p.name, "seat": p.seat, "role": p.role, "shown": p.shown,
                          "team": ed.alignment(p), "alive": p.alive, "ghost_vote": p.ghost_vote,
                          "notes": ed.player_notes(self, p), "karma": p.karma}
                         for p in self.seated()],
            "requests": self.estate.get("requests", []),
            "gossip_pending": self.estate.get("gossip_pending", []),
            "status": ed.st_status(self),
            "choices": choices,
            "pending": pending,
            "tonight_deaths": [name(x) for x in self.tonight_deaths],
            "night_choices": (self.pending or {}).get("choices", []),
        }

    def _nom_view(self, pid: str) -> dict | None:
        if not self.current_nom:
            return None
        nom = self.current_nom
        v = {"nominator": nom["nominator"], "nominee": nom["nominee"],
             "voted": sorted(nom["votes"]), "my_vote": nom["votes"].get(pid),
             # 提名者的票由系统代投，前端不给他投票按钮。
             "auto": nom["nominator"] == pid}
        if self.settings.get("show_votes", 1) and self.phase == "vote":
            v["votes"] = dict(nom["votes"])   # pid -> True (execute) / False
        return v
