"""Prompts and validation for model-driven player decisions.

This module is deliberately provider-agnostic. It only turns the current
player-visible state into a strict JSON request and checks the answer against
the same candidates the rules engine exposes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .artist.translate import extract_json

if TYPE_CHECKING:
    from .game import Game, Player

SYSTEM = """你在决定血染钟楼中一名 AI 玩家接下来要执行的技能行动。
只返回 JSON，不要输出解释、Markdown 或额外文字。只能使用给定列表中的玩家 ID 和角色 ID。"""


def _players(game: Game) -> list[Player]:
    return [p for p in game.seated() if game.living(p)]


def _context(game: Game, p: Player) -> list[str]:
    players = "、".join(f"{x.name}={x.id}" for x in _players(game)) or "无"
    notes = [f"{e.get('label', '')}：{e['text']}" for e in p.log[-6:]] or ["无"]
    public = [f"{e.get('label', '')}：{e['text']}" for e in game.public_log[-8:]] or ["无"]
    return [
        f"当前阶段：{game.phase}，第{game.night}夜，第{game.day}天。",
        f"存活玩家：{players}。",
        "你私下得知的信息：",
        *notes,
        "最近的公开事件：",
        *public,
    ]


def _task_shape(task: dict) -> str:
    kind = task["kind"]
    if kind == "choose":
        return '{"picks":["玩家ID"]}'
    if kind == "character":
        return '{"character":"角色ID"}' + (' 或 {"character":null}' if task.get("allow_none") else "")
    if kind == "player_character":
        return '{"player":"玩家ID","character":"角色ID"}' + (
            ' 或 {"player":null,"character":null}' if task.get("allow_none") else "")
    if kind == "decoy":
        return '{"answer":"选项中的值"}'
    return '{"answer":true}'


def task_prompt(game: Game, p: Player, task: dict) -> tuple[str, str]:
    lines = _context(game, p)
    lines.extend([
        f"技能：{task.get('title', task.get('key', ''))}",
        f"说明：{task.get('text', '')}",
    ])
    if task["kind"] == "choose":
        candidates = "、".join(f"{game.p(pid).name}={pid}" for pid in task["candidates"])
        lines.append(f"合法候选：{candidates}。必须选择恰好 {task['pick']} 名，不可重复。")
        if task.get("allow_none"):
            lines.append('允许不选择，返回 {"picks":[]}。')
    elif task["kind"] in ("character", "player_character"):
        options = "、".join(f"{o['name']}={o['id']}" for o in task["options"])
        lines.append(f"合法角色：{options}。")
        if task.get("allow_none"):
            lines.append('允许不选择，返回 {"character":null}。'
                         if task["kind"] == "character"
                         else '允许不选择，返回 {"player":null,"character":null}。')
        if task["kind"] == "player_character":
            candidates = "、".join(f"{game.p(pid).name}={pid}" for pid in task["candidates"])
            lines.append(f"合法玩家：{candidates}。")
    elif task["kind"] == "decoy":
        lines.append(f"合法选项：{task['options']}。answer 必须原样等于其中一个值。")
    lines.append(f"只返回这个 JSON 形状：{_task_shape(task)}")
    return SYSTEM, "\n".join(lines)


def _day_candidates(game: Game, action: dict) -> list[str]:
    if "candidates" in action:
        return list(action["candidates"])
    return [x.id for x in _players(game)]


def day_prompt(game: Game, p: Player, action: dict) -> tuple[str, str]:
    lines = _context(game, p)
    lines.extend([
        f"技能：{action.get('label', action.get('key', ''))}",
        f"说明：{action.get('help', '')}",
    ])
    if action["kind"] == "target":
        candidates = "、".join(f"{game.p(pid).name}={pid}" for pid in _day_candidates(game, action))
        lines.append(f"合法目标：{candidates}。")
        if action.get("allow_none"):
            lines.append('允许放弃，返回 {"target":null}。')
        lines.append('只返回 {"target":"玩家ID"}')
    elif action["kind"] == "guesses":
        candidates = "、".join(f"{x.name}={x.id}" for x in _players(game))
        roles = "、".join(f"{r.name}={rid}" for rid, r in game.edition.roles.items())
        lines.append(f"合法玩家：{candidates}。")
        lines.append(f"合法角色：{roles}。")
        lines.append('只返回恰好 3 条：{"guesses":[{"player":"玩家ID","character":"角色ID"}]}')
    return SYSTEM, "\n".join(lines)


def parse_choice(text: str) -> dict | None:
    data = extract_json(text)
    return data if isinstance(data, dict) else None


def validate_task(task: dict, data: object) -> tuple[bool, object]:
    if not isinstance(data, dict):
        return False, None
    kind = task["kind"]
    if kind == "choose":
        picks = data.get("picks")
        if not isinstance(picks, list) or any(not isinstance(x, str) for x in picks):
            return False, None
        if not picks and task.get("allow_none"):
            return True, []
        if len(picks) != task["pick"] or len(set(picks)) != len(picks):
            return False, None
        if any(x not in task["candidates"] for x in picks):
            return False, None
        return True, picks
    if kind == "character":
        character = data.get("character")
        if character is None and task.get("allow_none"):
            return True, None
        if character not in [o["id"] for o in task["options"]]:
            return False, None
        return True, character
    if kind == "player_character":
        player = data.get("player")
        character = data.get("character")
        if player is None and character is None and task.get("allow_none"):
            return True, None
        if player not in task["candidates"]:
            return False, None
        if character not in [o["id"] for o in task["options"]]:
            return False, None
        return True, {"player": player, "character": character}
    if kind == "decoy":
        answer = data.get("answer")
        if answer not in task["options"]:
            return False, None
        return True, answer
    return (True, True) if data.get("answer") is True else (False, None)


def validate_day(game: Game, action: dict, data: object) -> tuple[bool, dict]:
    if not isinstance(data, dict):
        return False, None
    if action["kind"] == "target":
        target = data.get("target")
        if target is None and action.get("allow_none"):
            return True, {"target": None}
        if target not in _day_candidates(game, action):
            return False, None
        return True, {"target": target}
    if action["kind"] == "guesses":
        guesses = data.get("guesses")
        if not isinstance(guesses, list) or len(guesses) != 3:
            return False, None
        candidates = set(_day_candidates(game, action))
        roles = set(game.edition.roles)
        clean = []
        for guess in guesses:
            if not isinstance(guess, dict):
                return False, None
            player = guess.get("player")
            character = guess.get("character")
            if player not in candidates or character not in roles:
                return False, None
            clean.append({"player": player, "character": character})
        return True, {"guesses": clean}
    return False, None
