"""HTTP + WebSocket server (Starlette: pure Python, so it also runs on Android).

Each player's browser holds a token. The server sends every player a
personal view after each change, so no client ever receives another
player's secrets. Games are saved to disk after each change and reload
when the server restarts.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
import io
import json
import logging
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import segno
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketDisconnected

from . import agents, arcade, archive, helper, keywords, player_ai, scares
from .editions import EDITIONS
from .game import Game, GameError, NameTaken, Player, new_code

log = logging.getLogger("botc")
STATIC = Path(__file__).parent / "static"
DATA = Path(os.environ.get("BOTC_DATA", Path.home() / ".local/share/botc-automod"))
DEBUG = os.environ.get("BOTC_DEBUG") == "1"
ARTIST_TIMEOUT = 45          # 提问模型的限时；测试里改小以免真等 45 秒
DECISION_TIMEOUT = 12.0      # 单次主动技能决策的总限时（含排队）
DECISION_CONCURRENCY = 2     # 同时最多几次模型决策，避免夜晚瞬间打满服务

games: dict[str, Game] = {}
ARTIST = None                 # the Artist's question translator, set by main() (see artist/)
CHAT = None                   # the model that writes agent talk and tips (can_chat), set by main(); None: fixed lines
previews: dict[tuple[str, str], dict] = {}   # (game code, player id) -> the last translated question
karma: dict[str, int] = {}    # player name (lower case) -> karma, kept across games
sockets: dict[str, dict[str, set[WebSocket]]] = {}   # code -> player id -> sockets
completed: dict[str, Path] = {}   # code -> file in completed/, for games that ended while the server ran
# 没人管的房间多久收掉。大厅里没有任何值得保留的状态，删掉只损失一个房间码；
# 对局中掉线可能是进电梯、锁屏、换 Wi-Fi，所以给 30 分钟宽限；宽限后按用户要求
# 直接删除，不再转暂停。测试里用环境变量把这两个数字缩小，否则浏览器检查得真等 30 分钟。
IDLE_LOBBY = float(os.environ.get("BOTC_IDLE_LOBBY", 60))       # s，大厅/设置中：一个玩家都不在
IDLE_PLAYING = float(os.environ.get("BOTC_IDLE_PLAYING", 1800))  # s，对局中：全员掉线
_idle_since: dict[str, float] = {}   # 房间码 -> 从什么时候起一个人都不在；重启时从存档 mtime 恢复


ARCADE: arcade.Arcade | None = None   # the karma arcade, set when the server starts


def running_path(code: str) -> Path:
    return archive.folder(DATA, "running") / f"{code}.md"


# 存档文件名有两种形状：running/ 里是「房间码.md」，paused/ 和 completed/ 里是
# 「开局日期-房间码.md」，重名时 free_path 再加 -2、-3。三种都要认下来——
# 少认一种的后果不是难看而是漏防：只认带横杠的那种时，running/ 的码一个都取不到，
# 于是「这局自己的码不算撞号」的 keep_file 形同虚设。
_CODE_IN_NAME = re.compile(r"^(?:\d{4}-\d{2}-\d{2}-)?([A-Z]{4})(?:-\d+)?$")


def used_codes(keep_file: Path | None = None) -> set[str]:
    """所有已经被人用过的房间码：在打的，加上档案里的（running / paused / completed）。

    结束一局就收房（release）之后，它的码从 `games` 里空出来了。只拿 `set(games)`
    去问 `new_code`，这个码会被重新发出去——于是拿着旧码来的人悄无声息进到别人的
    新房里，而不是看到「这局已经结束了」；档案里也会出现两行同一个码。

    `keep_file` 是「这局自己的存档文件」。load_all() 是一个一个 adopt 的，而那时候
    所有 running/ 文件都还在盘上；不把自己摘掉，每局都会认定自己的码被人占了，
    于是每次重启服务器都全员换码——等重连的玩家拿着旧码找不到房。
    """
    taken = set(games)
    for name in ("running", "paused", "completed"):
        for f in archive.folder(DATA, name).glob("*.md"):
            if keep_file is not None and f == keep_file:
                continue
            m = _CODE_IN_NAME.search(f.stem)
            if m:
                taken.add(m.group(1))
    return taken


def save(game: Game) -> None:
    """Write the game's file. A game that ends moves from running/ to completed/."""
    if game.phase != "ended":
        archive.write(running_path(game.code), game)
        return
    path = completed.get(game.code)
    if path is None:
        path = completed[game.code] = archive.free_path(archive.folder(DATA, "completed"), archive.file_name(game))
    archive.move(DATA, running_path(game.code), path, game)


def adopt(g: Game, keep_file: Path | None = None) -> None:
    """Make a loaded game live on this server. Its timer waits for the host."""
    # 自己的存档文件不算撞号（见 used_codes）；只有真的被别人占了才换码。
    if g.code in used_codes(keep_file):
        g.code = new_code(used_codes(keep_file))
    for p in g.players.values():
        p.connected = False
    g.artist_ready = ARTIST is not None
    g.helper_llm = CHAT is not None
    g.pause()
    games[g.code] = g


def load_all() -> None:
    """Reload the running games, for example after a crash or a restart."""
    if not DATA.exists():
        return
    archive.recover_moves(DATA)
    # Saves from before the Markdown files: move them into running/.
    for f in DATA.glob("*.pkl"):
        try:
            archive.write(running_path(f.stem), archive.unpickle(f.read_bytes()))
            f.unlink()
        except (archive.ArchiveError, OSError) as e:
            log.warning("skipping %s: %s", f.name, e)
    for f in sorted(archive.folder(DATA, "running").glob("*.md")):
        try:
            saved_at = f.stat().st_mtime
            g = archive.from_markdown(f.read_text(encoding="utf-8"))
        except (archive.ArchiveError, OSError, UnicodeDecodeError) as e:
            log.warning("skipping %s: %s", f.name, e)
            continue
        if g.phase == "ended":   # it ended just before a crash
            dest = archive.free_path(archive.folder(DATA, "completed"), archive.file_name(g))
            archive.move(DATA, f, dest, g)
            continue
        adopt(g, f)
        # 重启不应该让旧房间重新获得完整的闲置宽限期。真人断线时 finally 会
        # 广播并存档，所以文件 mtime 就是重启前最后一次有人活动的时间。
        _idle_since[g.code] = saved_at
        if f != running_path(g.code):   # a file copied in under another name, or its code is in use
            archive.move(DATA, f, running_path(g.code), g)
        else:
            save(g)


def karma_file() -> Path:
    return DATA / "karma.json"


def load_karma() -> None:
    try:
        karma.update(json.loads(karma_file().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def sync_karma(game: Game) -> None:
    changed = False
    for p in game.players.values():
        if karma.get(p.name.lower()) != p.karma:
            karma[p.name.lower()] = p.karma
            changed = True
    if changed:
        write_karma()


def write_karma() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    karma_file().write_text(json.dumps(karma, indent=1), encoding="utf-8")


def add_karma(name: str, delta: int) -> int:
    """Karma from outside a game (the arcade). A seat in a live game gets it too,
    or the next sync_karma would write the old value back."""
    key = name.lower()
    karma[key] = karma.get(key, 0) + delta
    for g in games.values():
        for p in g.players.values():
            if p.name.lower() == key:
                p.karma += delta
    write_karma()
    return karma[key]


async def broadcast(game: Game) -> None:
    game.version += 1
    save(game)
    sync_karma(game)
    for pid, conns in list(sockets.get(game.code, {}).items()):
        if pid not in game.players:
            for ws in list(conns):
                await ws.close(code=4001)
            continue
        msg = {"type": "state", "state": game.view_for(pid)}
        for ws in list(conns):
            try:
                await ws.send_json(msg)
            except Exception:
                conns.discard(ws)
    if game.phase == "ended":
        # 最后一帧（带完整魔典）已经出去了，这时候收房间才不会有人错过结局。
        await release(game)


async def release(game: Game) -> None:
    """一局结束就不是房间了：从名单里摘掉，把还连着的人送回家。

    结束对局原来只把 phase 改成 "ended" 就完了——对局对象、WebSocket 全留在
    `games` 里，服务器跑多久就留多久。每台手机也还挂在这个死房间上：session 没清，
    重开App回到的还是这间房，屏幕上唯一能点的只有「离开」。暂停对局早就这么收场了
    （games.pop + close_game），结束对局没理由例外。
    """
    if games.get(game.code) is not game:
        return
    games.pop(game.code, None)
    _idle_since.pop(game.code, None)
    await close_game(game.code, {"type": "ended"}, 4006)


async def sweep_idle() -> None:
    """收掉没人管的房间：空大厅删掉，全员掉线的对局在宽限后删掉。

    不收的后果真人天天遇到：加入列表里堆着一排昨天建的大厅；还有一堆卡在清晨
    等真人操作的对局，没有计时器，tick() 直接 return，永远等不到人。有机器人的
    对局更糟：agents.act 不看有没有真人连线，会自己往下打，白烧模型调用，打出一局
    没人看的对局。
    """
    now = time.time()
    for g in list(games.values()):
        if any(p.connected for p in g.players.values()):
            _idle_since.pop(g.code, None)
            continue
        idle = now - _idle_since.setdefault(g.code, now)
        try:
            if g.phase in ("lobby", "setup"):
                if idle >= IDLE_LOBBY:
                    log.info("大厅 %s 已经 %.0f 秒没有人，删掉它", g.code, idle)
                    await drop_game(g)
            elif g.phase != "ended" and idle >= IDLE_PLAYING:
                log.info("对局 %s 已经 %.0f 秒没有人，删掉它", g.code, idle)
                await drop_game(g)
        except Exception:
            log.exception("清理闲置房间 %s 失败", g.code)
    for code in [c for c in _idle_since if c not in games]:
        del _idle_since[code]


async def ticker() -> None:
    while True:
        await asyncio.sleep(0.5)
        for g in list(games.values()):
            try:
                changed = g.tick()
                changed |= agents.act(
                    g, time.time(),
                    speak=lambda pid, reason, text, to=None, g=g: agent_speak(g, pid, reason, text, to),
                    request_decision=request_decision,
                )
                if changed:
                    await broadcast(g)
            except Exception:
                log.exception("tick failed for %s", g.code)
        try:
            await sweep_idle()
        except Exception:
            log.exception("sweeping idle games failed")


# Agent talk with a model goes through one queue: a local model writes one message at a
# time. Replies to people and defenses go first. Other talk that waited too long (all the
# agents claim at dawn) uses its fixed line, so the chat never falls far behind the game.
TALK_STALE = 25.0   # s
_talk = {"loop": None, "queue": None, "n": 0}


def agent_speak(g: Game, pid: str, reason: str, fallback: str, to: str | None = None) -> None:
    """An agent says something: in its own words with a language model, else the fallback."""
    if not (reason and g.helper_llm):
        agents._post(g, pid, fallback, time.time(), to)
        return
    loop = asyncio.get_running_loop()
    if _talk["loop"] is not loop:
        _talk.update(loop=loop, queue=asyncio.PriorityQueue())
        loop.create_task(_talk_worker(_talk["queue"]))
    _talk["n"] += 1
    prio = 0 if agents.urgent(reason) else 1
    _talk["queue"].put_nowait((prio, _talk["n"], time.time(), (g, pid, reason, fallback, to)))


async def _talk_worker(queue: asyncio.PriorityQueue) -> None:
    while True:
        prio, _, since, job = await queue.get()
        try:
            await _agent_llm(*job, stale=prio > 0 and time.time() - since > TALK_STALE)
        except Exception:
            log.exception("agent talk failed")


async def _agent_llm(g: Game, pid: str, reason: str, fallback: str, to: str | None = None,
                     stale: bool = False) -> None:
    p = g.players.get(pid)
    if p is None:
        return
    text = None
    try:
        if not stale:
            system, user = agents.llm_prompt(g, p, reason)
            turns = agents.thread_history(g, p, to)
            raw = await asyncio.wait_for(asyncio.to_thread(CHAT.chat, system, user, turns), timeout=45)
            text = agents.llm_check(g, p, raw)
    except Exception:
        log.exception("agent talk failed")
    if games.get(g.code) is not g or g.phase == "night":
        return
    agents._post(g, pid, text or fallback, time.time(), to)
    await broadcast(g)


# Structured active abilities use the same configured model as agent talk. Each
# request is independent so a slow model never blocks the game ticker.
_decisions = {"loop": None, "sem": None, "executor": None, "tasks": {}}


def _decision_key(g: Game, p: Player, kind: str, item: dict) -> tuple:
    return g.code, kind, p.id, item.get("id") or item.get("key")


def _decision_current(g: Game, p: Player, kind: str, item: dict) -> bool:
    if games.get(g.code) is not g or g.players.get(p.id) is not p:
        return False
    if kind == "task":
        return g.phase == "night" and any(
            t["id"] == item.get("id") and not t["done"] for t in p.tasks
        )
    return g.phase in agents.DAY_PHASES and any(
        a["key"] == item.get("key") for a in g.edition.day_actions(g, p)
    )


def request_decision(g: Game, p: Player, kind: str, item: dict) -> bool:
    """Ask the configured model for a structured choice; False means use fallback now."""
    if CHAT is None or not _decision_current(g, p, kind, item):
        return False
    key = _decision_key(g, p, kind, item)
    loop = asyncio.get_running_loop()
    if _decisions["loop"] is not loop:
        _decisions.update(
            loop=loop,
            sem=asyncio.Semaphore(DECISION_CONCURRENCY),
            executor=ThreadPoolExecutor(
                max_workers=DECISION_CONCURRENCY,
                thread_name_prefix="botc-decision",
            ),
            tasks={},
        )
    tasks = _decisions["tasks"]
    if key in tasks:
        return True
    task = loop.create_task(_run_decision(g, p, kind, item, key, CHAT, time.time()))
    tasks[key] = task
    task.add_done_callback(lambda done, tasks=tasks, key=key:
                           tasks.pop(key, None) if tasks.get(key) is done else None)
    return True


def _fallback_decision(g: Game, p: Player, kind: str, item: dict):
    rng = random.SystemRandom()
    return agents._answer(g, p, item, rng) if kind == "task" else agents._payload(g, p, item, rng)


async def _run_decision(g: Game, p: Player, kind: str, item: dict, key: tuple,
                        model, since: float) -> None:
    try:
        payload = None
        valid = False
        try:
            system, user = (player_ai.task_prompt(g, p, item) if kind == "task"
                            else player_ai.day_prompt(g, p, item))

            async def call_model():
                sem = _decisions["sem"]
                await sem.acquire()
                loop = asyncio.get_running_loop()
                try:
                    future = _decisions["executor"].submit(model.chat, system, user)
                except BaseException:
                    sem.release()
                    raise

                def release(_):
                    try:
                        loop.call_soon_threadsafe(sem.release)
                    except RuntimeError:
                        pass

                future.add_done_callback(release)
                return await asyncio.wrap_future(future)

            raw = await asyncio.wait_for(call_model(), timeout=DECISION_TIMEOUT)
            data = player_ai.parse_choice(raw)
            if data is not None:
                valid, payload = (player_ai.validate_task(item, data) if kind == "task"
                                  else player_ai.validate_day(g, item, data))
                if not valid:
                    payload = None
        except TimeoutError:
            log.warning("agent decision timed out for %s/%s after %.1fs", g.code, p.id, time.time() - since)
        except Exception:
            log.exception("agent decision failed for %s/%s", g.code, p.id)

        if not valid:
            if not _decision_current(g, p, kind, item):
                return
            payload = _fallback_decision(g, p, kind, item)

        try:
            applied = _apply_decision(g, p, kind, item, payload)
        except Exception:
            log.exception("agent decision submit failed for %s/%s", g.code, p.id)
            if not _decision_current(g, p, kind, item):
                return
            try:
                applied = _apply_decision(g, p, kind, item, _fallback_decision(g, p, kind, item))
            except Exception:
                log.exception("agent decision fallback failed for %s/%s", g.code, p.id)
                return
        if applied:
            try:
                await broadcast(g)
            except Exception:
                log.exception("agent decision broadcast failed for %s/%s", g.code, p.id)
    finally:
        tasks = _decisions["tasks"]
        if tasks.get(key) is asyncio.current_task():
            tasks.pop(key, None)


def _apply_decision(g: Game, p: Player, kind: str, item: dict, data: object) -> bool:
    if not _decision_current(g, p, kind, item):
        return False
    if kind == "task":
        task = next(t for t in p.tasks if t["id"] == item["id"] and not t["done"])
        g.submit_task(p.id, task["id"], data)
        return True
    action = next(a for a in g.edition.day_actions(g, p) if a["key"] == item["key"])
    g.day_action(p.id, action["key"], data)
    return True


async def heartbeat() -> None:
    """Push the timer to everyone once a second."""
    while True:
        await asyncio.sleep(1)
        for g in list(games.values()):
            if g.phase in ("lobby", "ended") or not sockets.get(g.code):
                continue
            r = g.remaining()
            msg = {"type": "timer", "timer": None if r is None else round(r), "paused": g.paused_left is not None}
            for conns in sockets[g.code].values():
                for ws in list(conns):
                    try:
                        await ws.send_json(msg)
                    except Exception:
                        conns.discard(ws)


@asynccontextmanager
async def lifespan(app: Starlette):
    global ARCADE
    load_all()
    load_karma()
    ARCADE = arcade.Arcade(DATA / "arcade.json")
    tasks = [asyncio.create_task(ticker()), asyncio.create_task(heartbeat())]
    yield
    for t in tasks:
        t.cancel()


async def body_name(request: Request) -> tuple[str, str]:
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(400, "请求格式有误。") from None
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise HTTPException(400, "请输入名字。")
    return data["name"], str(data.get("edition", "tb"))


def _finished_code(code: str) -> bool:
    """这个房间码是不是一局已经打完、收进了 completed/ 的对局。

    房间一结束就从 `games` 里摘掉了（release），事后再敲这个房间码只会看到
    「没有这个代码的对局」——玩家明明刚在这房里打完一局。告诉他结局在哪，
    比让他以为房间码敲错了有用。

    房间码只可能是 LOBBY_CODE_CHARS 里的 4 个字母，但它是从 URL 上来的：
    不带方括号、星号这些 glob 元字符去拼 Pattern，否则敲个带 "[" 的码会让
    glob 匹配到一堆文件，把从没存在过的房间也说成「已结束」。
    """
    code = code.upper()
    if not re.fullmatch(r"[A-Z0-9]{1,8}", code):
        return False
    return bool(list(archive.folder(DATA, "completed").glob(f"*-{code}.md")))


def _game(code: str) -> Game:
    g = games.get(code.upper())
    if not g:
        if _finished_code(code):
            raise HTTPException(400, "这局已经结束了。对局记录在「档案 · 已结束」里。")
        raise HTTPException(404, "没有这个代码的对局。")
    return g


async def index(request: Request) -> Response:
    """首页不回缓存；静态资源 URL 在响应时按文件内容生成哈希。"""
    text = (STATIC / "index.html").read_text(encoding="utf-8")

    def versioned(match: re.Match) -> str:
        path = match.group(1)
        try:
            digest = hashlib.sha256((STATIC / path.removeprefix("/static/")).read_bytes()).hexdigest()[:12]
        except OSError:
            digest = "0" * 12
        return f"{path}?v={digest}"

    text = re.sub(r"""(/static/[^"'?\s]+)\?v=[^"'\s]+""", versioned, text)
    return Response(text, media_type="text/html", headers={"Cache-Control": "no-store"})


async def info(request: Request) -> JSONResponse:
    """The address other devices should open (the host may be on localhost)."""
    from . import public_url
    from .artist.config import describe, load

    return JSONResponse({"join_url": public_url(request.url.port or 80),
                         "artist": describe(load()) if ARTIST is not None else "no model"})


async def list_games(request: Request) -> JSONResponse:
    """Open lobbies, then games in play (players can come back to those)."""
    live = [g for g in games.values() if g.phase != "ended"]
    live.sort(key=lambda g: (g.phase != "lobby", -g.created))
    return JSONResponse([{"code": g.code, "edition": g.edition.name, "players": len(g.players),
                          "host": g.host.name if g.host else "", "phase": g.phase, "where": g.label()}
                         for g in live])


async def body(request: Request, limit: int = 100_000) -> dict:
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(413, "提交的内容太大了。")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "请求格式有误。") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "请求格式有误。")
    return data


def known_player(g: Game, tokens) -> Player | None:
    """The player whose token this browser still holds, for example from before a pause."""
    if not isinstance(tokens, list):
        return None
    held = {t for t in tokens[:50] if isinstance(t, str)}
    return next((p for p in g.players.values() if p.token in held), None)


async def close_game(code: str, msg: dict, ws_code: int) -> None:
    """Tell every open page that the game went away, and close the sockets."""
    for conns in sockets.pop(code, {}).values():
        for ws in list(conns):
            try:
                await ws.send_json(msg)
                await ws.close(code=ws_code)
            except Exception:
                pass
    for key in [k for k in previews if k[0] == code]:
        del previews[key]


async def drop_game(g: Game) -> None:
    """删掉一个不再保留的对局：从名单上摘掉、删掉 running/ 的文件、送还连着的人。

    房主在首页上点的「删除」和闲置清理走的是同一条路——两处各写一遍，迟早有一处
    忘了清 `_idle_since`，于是同一个房间码会被认定「刚从闲置里出来」。
    """
    del games[g.code]
    _idle_since.pop(g.code, None)
    running_path(g.code).unlink(missing_ok=True)
    await close_game(g.code, {"type": "gone"}, 4001)


async def delete_game(request: Request) -> JSONResponse:
    """Remove a game from the join list. Only a game that has not started."""
    g = _game(request.path_params["code"])
    if g.phase != "lobby":
        raise HTTPException(400, "这局已经开始，房主可以暂停它或结束它。")
    await drop_game(g)
    return JSONResponse({"ok": True})


def _host(g: Game, token) -> Player:
    p = next((p for p in g.players.values() if p.token == token), None)
    if p is None or not p.is_host:
        raise HTTPException(403, "只有房主才能这么做。")
    return p


def md_file(text: str, name: str) -> Response:
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def export_game(request: Request) -> Response:
    """The host downloads the game's file now. It can resume the game on any server."""
    g = _game(request.path_params["code"])
    _host(g, (await body(request)).get("token"))
    return md_file(archive.to_markdown(g), archive.file_name(g))


async def pause_game(g: Game) -> None:
    """Move a game in play to paused/. Everyone goes back to the start page."""
    g.pause()
    for p in g.players.values():
        p.connected = False
    archive.move(DATA, running_path(g.code),
                 archive.free_path(archive.folder(DATA, "paused"), archive.file_name(g)),
                 g, paused=True)
    games.pop(g.code, None)
    await close_game(g.code, {"type": "paused"}, 4005)


def paused_code(code: str) -> bool:
    return any(r["code"] == code.upper() for r in archive.listing(DATA, "paused"))


def _folder(request: Request) -> tuple[str, Path]:
    name = request.path_params["folder"]
    if name not in ("paused", "completed"):
        raise HTTPException(404, "没有这个分类。")
    try:
        f = archive.safe_name(request.path_params["file"])
    except archive.ArchiveError as e:
        raise HTTPException(400, str(e)) from None
    path = archive.folder(DATA, name) / f
    if not path.is_file():
        raise HTTPException(404, "那个对局文件已经不在了。")
    return name, path


async def archive_list(request: Request) -> JSONResponse:
    return JSONResponse({"completed": archive.listing(DATA, "completed"),
                         "paused": archive.listing(DATA, "paused"),
                         "path": str(DATA / "games")})


async def archive_file(request: Request) -> Response:
    _, path = _folder(request)
    return md_file(path.read_text(encoding="utf-8"), path.name)


async def archive_resume(request: Request) -> JSONResponse:
    """Bring a paused game back. The browser must hold a player's token, or give the host's name."""
    name, path = _folder(request)
    if name != "paused":
        raise HTTPException(400, "只有已暂停的对局才能恢复。")
    data = await body(request)
    try:
        g = archive.from_markdown(path.read_text(encoding="utf-8"))
    except archive.ArchiveError as e:
        raise HTTPException(400, str(e)) from None
    p = known_player(g, data.get("tokens"))
    if p is None:
        host = g.host
        given = str(data.get("name", "")).strip().lower()
        if host is None or given != host.name.lower():
            who = host.name if host else "房主"
            raise HTTPException(403, f"只有房主才能恢复这局。如果你是{who}，请返回，"
                                     f"用{who}作为你的名字，再试一次。")
        p = host
    adopt(g, path)
    archive.move(DATA, path, running_path(g.code), g)
    return JSONResponse({"code": g.code, "token": p.token})


async def archive_import(request: Request) -> JSONResponse:
    """Add a game file from another server. It goes to paused/, or to completed/ if it ended."""
    text = (await body(request, archive.MAX_FILE)).get("text")
    if not isinstance(text, str):
        raise HTTPException(400, "请选择一个对局文件。")
    try:
        g = archive.from_markdown(text)
    except archive.ArchiveError as e:
        raise HTTPException(400, str(e)) from None
    name = "completed" if g.phase == "ended" else "paused"
    path = archive.free_path(archive.folder(DATA, name), archive.file_name(g))
    archive.write(path, g, paused=name == "paused")
    return JSONResponse({"folder": name, "file": path.name})


async def create_game(request: Request) -> JSONResponse:
    name, edition = await body_name(request)
    if edition not in EDITIONS:
        raise HTTPException(400, "未知剧本。")
    g = Game(new_code(used_codes()), edition)
    g.artist_ready = ARTIST is not None
    g.helper_llm = CHAT is not None
    try:
        p = g.join(name, is_host=True)
    except GameError as e:
        raise HTTPException(400, str(e)) from None
    p.karma = karma.get(p.name.lower(), 0)
    games[g.code] = g
    save(g)
    return JSONResponse({"code": g.code, "token": p.token, "player": p.id})


async def join_game(request: Request) -> JSONResponse:
    g = _game(request.path_params["code"])
    data = await body(request)
    p = known_player(g, data.get("tokens"))
    if p is not None and not p.connected:
        return JSONResponse({"code": g.code, "token": p.token, "rejoined": True})
    if not isinstance(data.get("name"), str):
        raise HTTPException(400, "请输入名字。")
    name = data["name"]
    try:
        p = g.join(name)
    except NameTaken:
        # The name is in the game already: this is someone coming back.
        try:
            kind, value = g.rejoin(name)
        except GameError as e:
            raise HTTPException(400, str(e)) from None
        await broadcast(g)
        if kind == "pending":
            return JSONResponse({"code": g.code, "pending": value})
        return JSONResponse({"code": g.code, "token": value, "rejoined": True})
    except GameError as e:
        raise HTTPException(400, str(e)) from None
    p.karma = karma.get(p.name.lower(), 0)
    await broadcast(g)
    return JSONResponse({"code": g.code, "token": p.token, "player": p.id})


async def narrator_history(request: Request) -> JSONResponse:
    """按玩家鉴权加载更早的说书人对话；offset 是消息索引，不是页号。"""
    g = _game(request.path_params["code"])
    token = request.query_params.get("token", "")
    p = next((p for p in g.players.values() if p.token == token), None)
    if p is None:
        raise HTTPException(403, "登录已失效，请重新加入对局。")
    try:
        offset = int(request.query_params.get("offset", "0"))
        limit = int(request.query_params.get("limit", str(helper.CHAT_CONTEXT_MESSAGES)))
    except ValueError:
        raise HTTPException(400, "历史记录参数格式有误。") from None
    if offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(400, "历史记录参数超出范围。")
    return JSONResponse(g.narrator_page(p.id, offset, limit))


async def rejoin_status(request: Request) -> JSONResponse:
    g = _game(request.path_params["code"])
    try:
        return JSONResponse(g.rejoin_status(request.path_params["rid"]))
    except GameError as e:
        raise HTTPException(404, str(e)) from None


def _arcade() -> arcade.Arcade:
    global ARCADE
    if ARCADE is None:
        ARCADE = arcade.Arcade(DATA / "arcade.json")
    return ARCADE


async def arcade_reply(name: str, r: dict) -> JSONResponse:
    key = arcade.clean(name).lower()
    if r["karma"]:
        add_karma(key, r["karma"])
        for g in list(games.values()):   # a player in a game sees the new karma on the Me tab
            if any(p.name.lower() == key for p in g.players.values()):
                await broadcast(g)
    return JSONResponse({**r, "total": karma.get(key, 0)})


async def arcade_info(request: Request) -> JSONResponse:
    """Boards, and the karma this name has from the arcade today."""
    a = _arcade()
    name = request.query_params.get("name", "")
    return JSONResponse({"games": {g: {"name": v[0], "real_try": v[1], "board": a.boards[g]} for g, v in arcade.GAMES.items()},
                         "total": karma.get(" ".join(name.split())[:24].lower(), 0) if name.strip() else None,
                         **a.summary(name)})


async def arcade_score(request: Request) -> JSONResponse:
    data = await body(request)
    try:
        return await arcade_reply(data.get("name"), _arcade().submit(data.get("name"), data.get("game"), data.get("score"), data.get("secs")))
    except arcade.ArcadeError as e:
        raise HTTPException(400, str(e)) from None


async def pool_state(request: Request) -> JSONResponse:
    try:
        since = int(request.query_params.get("since", "-1"))
    except ValueError:
        since = -1
    return JSONResponse(_arcade().pool_view(since))


async def pool_shot(request: Request) -> JSONResponse:
    data = await body(request)
    try:
        return await arcade_reply(data.get("name"), _arcade().shoot(data.get("name"), data.get("version"), data.get("angle"), data.get("power")))
    except arcade.ArcadeError as e:
        raise HTTPException(400, str(e)) from None


async def editions(request: Request) -> JSONResponse:
    return JSONResponse([{"id": e.id, "name": e.name} for e in EDITIONS.values()])


async def almanac(request: Request) -> JSONResponse:
    eid = request.path_params["eid"]
    if eid not in EDITIONS:
        raise HTTPException(404, "未知剧本。")
    return JSONResponse(EDITIONS[eid].almanac())


async def qr(request: Request) -> Response:
    buf = io.BytesIO()
    segno.make(request.query_params.get("url", ""), error="m").save(
        buf, kind="svg", scale=6, border=2, dark="#111", light="#fff")
    return Response(buf.getvalue(), media_type="image/svg+xml")


async def debug_role(request: Request) -> JSONResponse:
    """Test hook: give a player a character. Only with BOTC_DEBUG=1."""
    g = _game(request.path_params["code"])
    p = g.by_name(request.query_params["player"])
    role = request.query_params["role"]
    # 走 set_character，别直接拍 p.role：换角色该做的 retire/setup/mark_ability 一条都
    # 不能少，否则镜像双子的对立双子、祖母的孙子这些 setup 产物全是空的（官方《重要
    # 细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」）。
    # set_character 只在真人主持人模式下开放（game._need_storyteller），调试钩子得先
    # 把模式认下来。join 和 set_mode 都只许在房间里做（game.py:260、362 的 phase 守
    # 卫），而 artist_ui_check 是开局之后才换角色的，那时候既加不进人也改不了模式。
    #
    # 已经开局了不能真的把模式改成真人主持人：is_storyteller 一看 mode 就认人
    # （game.py:186），房主会当场变成说书人，夜晚流程整套换掉——他不再是桌上玩家，
    # 他的页面也不再是 .night，那局就永远等不到人说书人推进。artist_ui_check 正是
    # 卡在这儿：Jess 还停在「先看清你是谁」，60 秒的循环却因为房主没有 .night 而
    # 提前退出。所以只在调用期间借一下身份，调用完立刻还回去。
    if g.mode != "human":
        if g.phase == "lobby":
            if not g.host:
                g.join("Debug", is_host=True)
            g.set_mode("human")
            g.set_character(p.id, role)
        else:
            g.mode, was = "human", g.mode
            try:
                g.set_character(p.id, role)
            finally:
                g.mode = was
    else:
        g.set_character(p.id, role)
    await broadcast(g)
    return JSONResponse({"ok": True})


def _debug_json(value):
    """把调试魔典里的集合/元组转成 JSON 可序列化的结构。"""
    if isinstance(value, dict):
        return {k: _debug_json(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_debug_json(v) for v in sorted(value, key=repr)]
    if isinstance(value, (list, tuple)):
        return [_debug_json(v) for v in value]
    return value


async def debug(request: Request) -> JSONResponse:
    g = _game(request.path_params["code"])
    estate = {k: _debug_json(v) for k, v in g.estate.items() if k != "reg"}
    return JSONResponse({"grimoire": [{"name": p.name, "role": p.role, "shown": p.shown, "alive": p.alive}
                                      for p in g.seated()],
                         "estate": estate})


# 路由层自己抛的 404/405 用的是框架的英文字符串，代码里没有字面量可扫；
# 而 app.js 的 api() 会把这个 detail 原样弹给玩家（j.detail || "请求失败"）。
_HTTP_ZH = {404: "没有这个东西。", 405: "这个地址不接受这种操作。",
            500: "服务器出了点问题，请再说一次。"}


async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if not isinstance(detail, str) or not any("一" <= c <= "鿿" for c in detail):
        # 已经写明中文的（_game/_host/archive_* 那些）保持原样，只兜底框架默认值
        detail = _HTTP_ZH.get(exc.status_code, "请求没有成功。")
    return JSONResponse({"detail": detail}, status_code=exc.status_code)


def _find(code: str, token: str):
    g = games.get(code.upper())
    if not g:
        return None, None
    p = next((p for p in g.players.values() if p.token == token), None)
    return g, p


HOST_ONLY = {"room", "start", "kick", "add_agent", "fill_agents", "pause", "resume", "add_time", "advance", "setting", "end", "mode",
             "begin", "set_character", "st_set", "edit_pending", "add_pending", "send_pending",
             "st_kill", "st_revive", "st_message", "st_win", "edition", "st_answer", "st_execute"}


def handle(g: Game, pid: str, msg: dict) -> None:
    t = msg.get("type")
    me = g.p(pid)
    if t in HOST_ONLY and not me.is_host:
        raise GameError("只有房主才能这么做。")
    match t:
        case "seat":
            g.claim_seat(pid, msg.get("seat"))
        case "prefs":
            g.set_prefs(pid, msg.get("team", "any"), msg.get("style", "any"))
        case "task":
            g.submit_task(pid, msg["task"], msg.get("response"))
        case "nominate":
            g.nominate(pid, msg["target"])
        case "pass":
            g.pass_nomination(pid)
        case "vote":
            g.vote(pid, bool(msg.get("yes")))
        case "slayer":
            g.slayer_claim(pid, msg["target"])
        case "leave":
            g.leave(pid)
        case "chat":
            to = msg.get("to")
            g.send_chat(pid, msg.get("text", ""), to if isinstance(to, str) else None, anon=bool(msg.get("anon")))
        case "annoy":
            g.annoy(pid)
        case "pipe_target":
            if not me.is_host:
                raise GameError("只有房主才能这么做。")
            scares.set_pipe_target(g, msg.get("player") or None)
        case "rejoin_answer":
            req = g.estate.get("rejoins", {}).get(msg["request"])
            if req is None:
                raise GameError("这个请求已经回答过了。")
            # The host answers for players; anyone else in the game answers for the host.
            if req["pid"] == pid or (not me.is_host and not g.p(req["pid"]).is_host):
                raise GameError("只有房主才能回答那个。")
            g.answer_rejoin(msg["request"], bool(msg.get("allow")))
        case "artist_confirm":
            prev = previews.pop((g.code, pid), None)
            if not prev or prev["id"] != msg.get("preview"):
                raise GameError("先再检查一遍你的问题。")
            g.day_action(pid, "artist", {"text": prev["text"], "query": prev["query"]})
        case "day_action":
            g.day_action(pid, msg["key"], msg.get("payload") or {})
        case "edition":
            g.set_edition(msg["edition"])
        case "st_answer":
            g.st_answer(msg["request"], msg.get("text", ""))
        case "st_gossip":
            g.st_gossip(msg["request"], msg["verdict"])
        case "st_execute":
            g.st_execute(msg["player"], night=bool(msg.get("night")))
        case "room":
            g.set_room(msg["shape"], msg.get("seats", 0), msg.get("rows", 0),
                       msg.get("cols", 0), msg.get("cells"))
        case "start":
            g.start()
        case "add_agent":
            seat = msg.get("seat")
            g.add_agent(int(seat) if seat is not None else None)
        case "fill_agents":
            if not g.fill_with_agents():
                raise GameError("没有空座位。")
        case "kick":
            g.kick(msg["player"])
        case "pause":
            g.pause()
        case "resume":
            g.resume()
        case "add_time":
            g.add_time(float(msg.get("seconds", 30)))
        case "advance":
            g.advance()
        case "setting":
            g.set_setting(msg["key"], msg["value"])
        case "end":
            g.force_end()
        case "mode":
            g.set_mode(msg["mode"])
        case "begin":
            g.begin_game()
        case "set_character":
            g.set_character(msg["player"], msg["role"], msg.get("shown"))
        case "st_set":
            g.st_set(msg["key"], msg["value"])
        case "edit_pending":
            g.edit_pending(msg["player"], int(msg.get("index", 0)), list(msg["lines"]))
        case "add_pending":
            g.add_pending(msg["player"], msg["text"])
        case "send_pending":
            g.send_pending()
        case "st_kill":
            g.st_kill(msg["player"])
        case "st_revive":
            g.st_revive(msg["player"])
        case "st_message":
            g.st_message(msg["player"], msg["text"])
        case "st_win":
            g.st_win(msg["team"], msg.get("reason", ""))
        case _:
            raise GameError("未知动作。")


async def artist_preview(ws: WebSocket, g: Game, p, text: str) -> None:
    """Translate an Artist's question and show them the reading. Nothing is spent yet."""
    from .artist.query import World, render

    if ARTIST is None or g.mode != "auto":
        await ws.send_json({"type": "error", "message": "还没有配置提问模型。"})
        return
    if not any(a["key"] == "artist" for a in g.edition.day_actions(g, p)):
        await ws.send_json({"type": "error", "message": "你现在不能向艺术家提问。"})
        return
    if not text.strip():
        await ws.send_json({"type": "error", "message": "请先输入你的问题。"})
        return
    world = World.from_game(g)
    try:
        query, _ = await asyncio.wait_for(
            asyncio.to_thread(ARTIST.translate, world, p.name, text), timeout=ARTIST_TIMEOUT)
    except TimeoutError:
        # 模型挂死不能冻住这名玩家：WS 收消息循环正 await 在这里，不返回的话
        # 他连聊天、投票都发不出去。和 narrator_chat/_agent_llm 一样限时。
        await ws.send_json({"type": "error", "message": "提问模型没有及时回应，请再试一次。"})
        return
    except Exception:
        log.exception("artist translation failed")
        query = None
    ok = bool(query) and query["op"] != "unanswerable"
    pid = secrets.token_hex(3)
    if ok:
        previews[(g.code, p.id)] = {"id": pid, "text": text, "query": query}
    await ws.send_json({"type": "artist_preview", "id": pid, "text": text, "ok": ok,
                        "reading": render(query, world, p.name) if ok else ""})


NARRATOR_GAP = 4          # seconds between one player's small-talk messages; each costs a model call
_narrator_last: dict[tuple[str, str], float] = {}


async def narrator_chat(ws: WebSocket, g: Game, p: Player, text: str) -> None:
    """和说书人聊聊：唯一的入口（以前还有一张每天一次的「提示说书人」，去掉了）。

    这是一段对话，不限次数、不计入任何限制。前面的几轮按玩家各自保存
    （game.narrator_log），所以「那另一个呢」这类追问接得上——模型自己在两次调用
    之间什么都不记得。
    """
    if not g.helper_llm or not helper.can_chat(g, p):
        await ws.send_json({"type": "error", "message": "说书人现在没法和你聊天。"})
        return
    text = helper.chat_message(text)
    if not text:
        return
    key = (g.code, p.id)
    waited = time.time() - _narrator_last.get(key, 0)
    if waited < NARRATOR_GAP:
        await ws.send_json({"type": "error", "message": f"说书人还在想上一句，{int(NARRATOR_GAP - waited) + 1} 秒后再说。"})
        return
    _narrator_last[key] = time.time()
    turns = [{"role": t["role"], "content": helper.hide_names(g, p, t["content"])}
             for t in g.narrator_log(p.id)[-helper.CHAT_CONTEXT_MESSAGES:]]
    try:
        raw = await asyncio.wait_for(
            asyncio.to_thread(CHAT.chat, helper.chat_system(g, p, g.believed_team(p.id)),
                              helper.hide_names(g, p, text), turns), timeout=45)
        answer = helper.safe_answer(g, p, raw)
    except Exception:
        log.exception("narrator chat failed")
        answer = None
    # 模型调用跨过了 await：期间房间可能已暂停/删除，玩家也可能已离开。
    # 迟到回答必须丢弃，否则 broadcast() 会把旧对象重新写回 running/。
    if (games.get(g.code) is not g or g.players.get(p.id) is not p
            or not helper.can_chat(g, p)):
        return
    # safe_answer throws away anything that names a player or sounds like a verdict;
    # the model knows no secrets, so such an answer would be invented.
    g.narrator_turn(p.id, text, answer or "这个我说不了。换个问法试试？")
    await broadcast(g)


async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    g, p = _find(ws.path_params["code"], ws.query_params.get("token", ""))
    if not p:
        await ws.send_json({"type": "paused" if not g and paused_code(ws.path_params["code"]) else "gone"})
        await ws.close(code=4004)
        return
    conns = sockets.setdefault(g.code, {}).setdefault(p.id, set())
    conns.add(ws)
    p.connected = True
    await broadcast(g)
    try:
        while True:
            try:
                msg = await ws.receive_json()
            except ValueError:
                # 不是合法 JSON。这一帧来自真人：网络抖动、代理注入、客户端 bug
                # 都能造成。让它冒泡会把连接无关闭帧断开，玩家只看到"掉线"，
                # 没有任何提示。报个错继续收下一帧。
                await ws.send_json({"type": "error", "message": "请求格式有误。"})
                continue
            if not isinstance(msg, dict):
                # [1,2,3] / 42 / "hello" / null 都是合法 JSON，但下面要 .get()。
                await ws.send_json({"type": "error", "message": "请求格式有误。"})
                continue
            if msg.get("type") == "ping":
                continue
            if p.id not in g.players:
                break
            if msg.get("type") == "pause_game":
                if not p.is_host:
                    await ws.send_json({"type": "error", "message": "只有房主才能这么做。"})
                    continue
                if g.phase in ("lobby", "ended"):
                    await ws.send_json({"type": "error", "message": "只有进行中的对局才能暂停。"})
                    continue
                await pause_game(g)
                return
            if msg.get("type") == "keyword":
                try:
                    note = keywords.submit(g, p.id, str(msg.get("player", "")), str(msg.get("word", ""))[:40])
                except GameError as e:
                    await ws.send_json({"type": "error", "message": str(e)})
                    continue
                await ws.send_json({"type": "info", "message": note})
                await broadcast(g)
                continue
            if msg.get("type") == "narrator":
                await narrator_chat(ws, g, p, str(msg.get("text", ""))[:helper.MAX_QUESTION])
                continue
            if msg.get("type") == "artist_preview":
                await artist_preview(ws, g, p, str(msg.get("text", ""))[:300])
                continue
            try:
                handle(g, p.id, msg)
            except GameError as e:
                await ws.send_json({"type": "error", "message": str(e)})
                continue
            except (KeyError, TypeError, ValueError):
                await ws.send_json({"type": "error", "message": "请求格式有误。"})
                continue
            except Exception:
                # 一个玩家的一次操作失败，不该踢掉他的连接。真人正在玩，
                # 掉线比看到"操作失败"更糟。异常照记，不静默。
                log.exception("处理玩家消息时出错: %r", msg)
                await ws.send_json({"type": "error", "message": "这个操作没有成功，请再试一次。"})
                continue
            await broadcast(g)
    # 两种断开要分开接：WebSocketDisconnect 是客户端发来的断开帧；
    # WebSocketDisconnected 是服务端自己刚把这条连接关掉（踢人、暂停、收房间），
    # 循环接着 receive 就会抛它。只接前一个，后者会冒泡成 500，日志里一条红。
    except (WebSocketDisconnect, WebSocketDisconnected):
        pass
    finally:
        conns.discard(ws)
        if games.get(g.code) is g and p.id in g.players:   # not after a pause or a delete
            p.connected = bool(conns)
            await broadcast(g)


class NoCacheStaticFiles(StaticFiles):
    """静态文件每次回源校验，配合 index.html 的内容哈希安全更新。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


routes = [
    Route("/", index),
    Route("/api/info", info),
    Route("/api/games", list_games, methods=["GET"]),
    Route("/api/games", create_game, methods=["POST"]),
    Route("/api/games/{code}/join", join_game, methods=["POST"]),
    Route("/api/games/{code}/narrator", narrator_history, methods=["GET"]),
    Route("/api/games/{code}/rejoin/{rid}", rejoin_status),
    Route("/api/games/{code}/delete", delete_game, methods=["POST"]),
    Route("/api/games/{code}/export", export_game, methods=["POST"]),
    Route("/api/archive", archive_list),
    Route("/api/archive/import", archive_import, methods=["POST"]),
    Route("/api/archive/{folder}/{file}", archive_file),
    Route("/api/archive/{folder}/{file}/resume", archive_resume, methods=["POST"]),
    Route("/api/arcade", arcade_info),
    Route("/api/arcade/score", arcade_score, methods=["POST"]),
    Route("/api/arcade/pool", pool_state),
    Route("/api/arcade/pool/shot", pool_shot, methods=["POST"]),
    Route("/api/editions", editions),
    Route("/api/editions/{eid}", almanac),
    Route("/api/qr", qr),
    WebSocketRoute("/ws/{code}", ws_endpoint),
    Mount("/static", NoCacheStaticFiles(directory=STATIC), name="static"),
]
if DEBUG:
    routes[:0] = [Route("/api/debug/{code}/role", debug_role, methods=["POST"]), Route("/api/debug/{code}", debug)]

app = Starlette(routes=routes, lifespan=lifespan, exception_handlers={HTTPException: http_error})
