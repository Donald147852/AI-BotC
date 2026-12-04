"""Game files: one Markdown file per game, in three folders.

    DATA/games/running/    games in play; saved after each change, reloaded after a crash
    DATA/games/paused/     games the host paused; resume them from the Archive
    DATA/games/completed/  games that ended

A file is plain Markdown that people can read. It starts with a short
header, then a summary. At the end is a save block that the server reads
to resume the game. Copy a file to the same folder on another server, or
import it from the Archive page.

The summary of a running or paused game shows only public facts, so an
exported file does not spoil the game. The save block holds everything,
but it is compressed and base64-encoded: not readable at a glance, and
not encrypted. The summary of a completed game shows the whole Grimoire
and every player's notebook.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import pickle
import random
import re
import tempfile
import threading
import time
import uuid
import zlib
from pathlib import Path

from .game import SCHEMA, Game, Player

log = logging.getLogger(__name__)

FOLDERS = ("running", "paused", "completed")
SAVE_START = "```botc-save"
MAX_FILE = 5_000_000   # bytes; a long game is about 30 kB

# 同一进程内可能由多个 WebSocket 同时保存一间房。串行化「生成快照→写临时文件→替换」
# 整段操作，避免后取得的锁拿到旧状态，却最后覆盖掉较新的存档。
_WRITE_LOCK = threading.RLock()


class ArchiveError(Exception):
    """A game file that cannot be read. The message goes to the user."""


# The only classes a save block may contain. A normal unpickler runs any
# code a file asks for; this one refuses everything else.
_ALLOWED = {("botc_automod.game", "Game"): Game, ("botc_automod.game", "Player"): Player,
            ("random", "Random"): random.Random}


class _SafeUnpickler(pickle.Unpickler):
    def find_class(self, module: str, name: str):
        try:
            return _ALLOWED[(module, name)]
        except KeyError:
            raise ArchiveError(f"存档块包含禁止的对象 ({module}.{name}).") from None


def unpickle(data: bytes) -> Game:
    try:
        g = _SafeUnpickler(io.BytesIO(data)).load()
    except ArchiveError:
        raise
    except Exception as e:
        # 不带 {e}：pickle 的异常消息是英文（could not find MARK / truncated /
        # invalid load key ...），而这条消息经 /api/archive/import 直接弹给
        # 上传文件的玩家。想排查就去看服务器日志，那才是给技术人员的面。
        log.warning("unreadable save block: %s", e)
        raise ArchiveError("存档块已损坏。") from None
    if not isinstance(g, Game):
        raise ArchiveError("存档块里没有对局。")
    if getattr(g, "schema", 1) != SCHEMA:
        raise ArchiveError("这个对局由旧版服务器保存。")
    g.migrate_legacy_settings()
    g.migrate_last_day()
    g.migrate_role_counts()
    return g


def folder(data: Path, name: str) -> Path:
    return data / "games" / name


def status(g: Game, paused: bool = False) -> str:
    return "completed" if g.phase == "ended" else "paused" if paused else "running"


def _when(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def file_name(g: Game) -> str:
    """The name of a paused or completed game's file: its start date and code."""
    return f"{time.strftime('%Y-%m-%d', time.localtime(g.created))}-{g.code}.md"


def free_path(d: Path, name: str) -> Path:
    """`name` in folder `d`, with -2, -3 ... added when a file has that name already."""
    p, n = d / name, 2
    while p.exists():
        p = d / f"{Path(name).stem}-{n}.md"
        n += 1
    return p


def _cell(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def to_markdown(g: Game, paused: bool = False) -> str:
    st = status(g, paused)
    ed = g.edition
    host = g.host.name if g.host else ""
    seated = g.seated()
    head = [
        "---",
        "botc-automod: 1",
        f"code: {g.code}",
        f"status: {st}",
        f"edition: {ed.name}",
        f"host: {host}",
        f"players: {len(seated) or len(g.players)}",
        f"started: {_when(g.created)}",
        f"saved: {_when(time.time())}",
        f"where: {g.label()}",
    ]
    if g.winner:
        head.append(f"winner: {g.winner}")
    head.append("---")
    # 正文是人读的，用中文；frontmatter 的 status/winner/edition 是 listing() 读回的
    # 机器值（前端另有 edZh / winZh 映射），必须保持原值。
    from .editions.rules import ALIGN_ZH, edition_name
    status_zh = {"running": "进行中", "paused": "已暂停", "completed": "已结束"}
    out = head + ["", f"# {edition_name(ed)}：对局 {g.code}", ""]
    storyteller = "（真人说书人）" if g.mode == "human" else ""
    out.append(f"房主：{host}{storyteller}。开局时间：{_when(g.created)}。")
    if st == "completed":
        who = "无人" if g.winner == "nobody" else ALIGN_ZH.get(g.winner, g.winner or "")
        out += ["", f"**{who}获胜。** {g.win_reason}"]
    else:
        out += ["", f"**{status_zh[st]}**，当前：{g.label()}。"]

    out += ["", "## 玩家", ""]
    if st == "completed":
        out += ["| 座位 | 玩家 | 角色 | 阵营 | 存活 |", "|---|---|---|---|---|"]
        for p in seated:
            role = ed.roles[p.role].name if p.role else ""
            if p.role and p.shown and p.shown != p.role:
                role += f"（以为自己是{ed.roles[p.shown].name}）"
            team = ALIGN_ZH.get(ed.alignment(p), "") if p.role else ""
            out.append(f"| {p.seat + 1} | {_cell(p.name)} | {_cell(role)} | {team} | {'是' if p.alive else '否'} |")
    else:
        out += ["| 座位 | 玩家 | 存活 |", "|---|---|---|"]
        for p in seated:
            out.append(f"| {p.seat + 1} | {_cell(p.name)} | {'是' if g.living(p) else '否'} |")
    unseated = [p.name for p in g.players.values() if p.seat is None]
    if unseated:
        out += ["", "未入座：" + "、".join(unseated)]

    out += ["", "## 城镇日志", ""]
    out += [f"- **{e['label']}**：{e['text']}" for e in g.public_log] or ["还没有记录。"]

    if st == "completed":
        out += ["", "## 玩家笔记", ""]
        for p in seated:
            out += [f"### {p.name}", ""]
            out += [f"- **{e['label']}**：{e['text']}" for e in p.log] or ["空。"]
            out.append("")

    blob = base64.b64encode(zlib.compress(pickle.dumps(g), 9)).decode()
    lines = [blob[i:i + 76] for i in range(0, len(blob), 76)]
    out += ["", "## 存档数据", "",
            "服务器读取这一块来恢复对局。请勿改动。", "",
            f"{SAVE_START} schema={SCHEMA}", *lines, "```", ""]
    return "\n".join(out)


def header(text: str) -> dict:
    """The key: value lines between the first two --- lines."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    return meta


def from_markdown(text: str) -> Game:
    m = re.search(r"^```botc-save[^\n]*\n(.*?)^```", text, re.S | re.M)
    if not m:
        raise ArchiveError("这不是对局文件：没有存档块。")
    try:
        data = zlib.decompress(base64.b64decode("".join(m.group(1).split()), validate=True))
    except Exception:
        raise ArchiveError("存档块已损坏.") from None
    return unpickle(data)


def write(path: Path, g: Game, paused: bool = False) -> None:
    """原子写存档；每次使用独立临时文件，避免并发写在同一文件名上互相覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK:
        text = to_markdown(g, paused)
        tmp_path = None
        try:
            # 临时文件必须和目标在同一目录，replace 才能保持原子性。关闭文件后再替换，
            # 否则 Windows 会因文件仍被当前句柄占用而拒绝替换。
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write(text)
            tmp_path.replace(path)
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)


def _moves_dir(data: Path) -> Path:
    return data / "games" / ".moves"


def _safe_move_path(root: Path, value: str) -> Path:
    """意图日志只允许指向 DATA/games 内部，避免损坏的日志删到目录外。"""
    rel = Path(value)
    path = (root / rel).resolve()
    root = root.resolve()
    if rel.is_absolute() or root not in path.parents:
        raise ArchiveError("存档移动意图的路径不合法。")
    return path


def recover_moves(data: Path) -> None:
    """崩溃恢复「写目标→删来源」的跨目录移动。"""
    root = data / "games"
    moves = _moves_dir(data)
    if not moves.exists():
        return
    for intent in moves.glob("*.json"):
        try:
            req = json.loads(intent.read_text(encoding="utf-8"))
            source = _safe_move_path(root, req["source"])
            dest = _safe_move_path(root, req["destination"])
            if dest.exists():
                # 目标已完整写入；来源即使还在，也只是崩溃在删除之前。
                source.unlink(missing_ok=True)
            elif not source.exists():
                log.warning("存档移动意图两端都不存在：%s", intent.name)
            # 只有来源存在说明目标尚未写完，交给正常加载继续处理。
            intent.unlink(missing_ok=True)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError,
                TypeError, ArchiveError) as e:
            log.warning("无法恢复存档移动 %s: %s", intent.name, e)


def move(data: Path, source: Path, dest: Path, g: Game, paused: bool = False) -> None:
    """带崩溃意图的跨目录移动；重启后 recover_moves 会补齐删源步骤。"""
    root = data / "games"
    moves = _moves_dir(data)
    with _WRITE_LOCK:
        moves.mkdir(parents=True, exist_ok=True)
        intent = moves / f"{uuid.uuid4().hex}.json"
        payload = json.dumps({
            "source": source.resolve().relative_to(root.resolve()).as_posix(),
            "destination": dest.resolve().relative_to(root.resolve()).as_posix(),
        }, ensure_ascii=False)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=moves,
                prefix=f".{intent.name}.", suffix=".tmp", delete=False,
            ) as fh:
                tmp = Path(fh.name)
                fh.write(payload)
            tmp.replace(intent)
            write(dest, g, paused)
            source.unlink(missing_ok=True)
            intent.unlink(missing_ok=True)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def listing(data: Path, name: str) -> list[dict]:
    """The files in one folder, newest first, with their headers."""
    d = folder(data, name)
    if not d.exists():
        return []
    rows = []
    for f in d.glob("*.md"):
        try:
            with f.open(encoding="utf-8") as fh:
                meta = header(fh.read(4096))
        except (OSError, UnicodeDecodeError):
            continue
        if meta.get("botc-automod"):
            rows.append({"file": f.name, **{k: meta.get(k, "") for k in
                         ("code", "edition", "host", "players", "started", "saved", "where", "winner")}})
    return sorted(rows, key=lambda r: r["started"], reverse=True)


def safe_name(name: str) -> str:
    """A file name from a request, with no way out of its folder."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md", name):
        raise ArchiveError("文件名不对。")
    return name
