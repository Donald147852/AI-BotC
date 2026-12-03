"""服务端真实链路的对抗性测试。

这一层此前只有 27% 覆盖：99 局仿真直接驱动 Game 对象、绕开 uvicorn/WS，
真人要走的恰恰是被绕开的这一层。这里专打真人会碰到的失败面：
模型挂死、非预期异常、越权、断线重连、人类说书人判夜果。
"""
import asyncio
import hashlib
import json
import os
import threading
import time

import pytest
from starlette.testclient import TestClient

from botc_automod import server
from botc_automod.game import Game


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """隔离数据目录的服务端，不带任何 LLM。"""
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "ARTIST", None)
    monkeypatch.setattr(server, "CHAT", None)
    server.games.clear()
    server.sockets.clear()
    server.previews.clear()
    with TestClient(server.app) as c:
        yield c
    server.games.clear()
    server.sockets.clear()
    server.previews.clear()


def new_room(client, edition="snv", name="Host"):
    r = client.post("/api/games", json={"name": name, "edition": edition})
    assert r.status_code == 200, r.text
    return r.json()


def test_index_and_static_cache_headers_use_content_hashes(client):
    """首页不缓存，静态资源回源校验，且 URL 哈希对应当前文件内容。"""
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    for name in ("app.js", "style.css"):
        digest = hashlib.sha256((server.STATIC / name).read_bytes()).hexdigest()[:12]
        assert f"/static/{name}?v={digest}" in page.text
    asset = client.get("/static/style.css")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "no-cache"


def test_narrator_history_endpoint_is_authenticated_and_paginated(client):
    room = new_room(client)
    g = server.games[room["code"]]
    pid = room["player"]
    for i in range(20):
        g.narrator_turn(pid, f"问题{i}", f"回答{i}")
    with client.websocket_connect(f"/ws/{room['code']}?token={room['token']}") as ws:
        narrator = ws.receive_json()["state"]["me"]["narrator"]
    assert narrator["total"] == 40
    assert len(narrator["log"]) == 24 and narrator["has_more"] is True

    url = f"/api/games/{room['code']}/narrator"
    earlier = client.get(url, params={"token": room["token"], "offset": 0, "limit": 24})
    assert earlier.status_code == 200
    data = earlier.json()
    assert data["total"] == 40 and data["offset"] == 0 and data["has_more"] is False
    assert [m["content"] for m in data["log"][:2]] == ["问题0", "回答0"]
    assert client.get(url, params={"token": "wrong"}).status_code == 403
    assert client.get(url, params={"token": room["token"], "offset": -1}).status_code == 400


def test_non_slayer_direct_websocket_action_is_rejected(client):
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = g.host
    g.set_room("circle", seats=5)
    g.claim_seat(host.id, 0)
    g.fill_with_agents()
    g.phase, g.day = "day", 1
    host.role = host.shown = "chef"
    target = next(p for p in g.seated() if p.id != host.id)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "day_action", "key": "slayer", "payload": {"target": target.id}})
        msg = ws.receive_json()
        assert msg["type"] == "error" and "现在不能这么做" in msg["message"]


def test_unknown_room_code_is_a_clean_error_not_a_crash(client):
    r = client.post("/api/games/NOPE/join", json={"name": "X"})
    assert r.status_code == 404
    assert "一" <= r.json()["detail"][0] <= "鿿" or any("一" <= c <= "鿿" for c in r.json()["detail"])


def test_bad_token_gets_gone_not_a_hang(client):
    room = new_room(client)
    with client.websocket_connect(f"/ws/{room['code']}?token=wrong") as ws:
        assert ws.receive_json()["type"] == "gone"


def test_non_host_cannot_use_host_only_actions(client):
    """真人越权：第二名玩家调 start/fill_agents/send_pending 必须被拦住。"""
    room = new_room(client)
    other = client.post(f"/api/games/{room['code']}/join", json={"name": "Guest"}).json()
    with client.websocket_connect(f"/ws/{room['code']}?token={other['token']}") as ws:
        ws.receive_json()                                   # 首帧 state
        for action in ({"type": "start"}, {"type": "fill_agents"}, {"type": "send_pending"},
                       {"type": "st_win", "team": "evil"}, {"type": "mode", "mode": "human"}):
            ws.send_json(action)
            msg = ws.receive_json()
            assert msg["type"] == "error", f"{action} 没被拦下：{msg}"
            assert "只有房主" in msg["message"]


def test_missing_fields_do_not_kill_the_connection(client):
    """真人/坏客户端发缺字段的消息：报错，但连接必须活着。"""
    room = new_room(client)
    with client.websocket_connect(f"/ws/{room['code']}?token={room['token']}") as ws:
        ws.receive_json()
        for bad in ({"type": "nominate"}, {"type": "slayer"}, {"type": "day_action"},
                    {"type": "kick"}, {"type": "setting", "key": "discussion"},
                    {"type": "room"}, {"type": "totally_unknown"}):
            ws.send_json(bad)
            assert ws.receive_json()["type"] == "error", bad
        ws.send_json({"type": "chat", "text": "还活着"})
        assert ws.receive_json()["type"] == "state"


def test_non_dict_and_non_json_frames_do_not_kill_the_connection(client):
    """真实 uvicorn 实测（房间 TNRM）：非 JSON 帧与"是 JSON 但不是对象"的帧
    都让服务端抛异常冒泡，真人连接无关闭帧断开、没有任何提示。
    网络抖动、代理注入、客户端 bug 都能造成这种帧，真人不该因此被踢。
    """
    room = new_room(client)
    with client.websocket_connect(f"/ws/{room['code']}?token={room['token']}") as ws:
        ws.receive_json()
        for bad in ("this is not json", "[1,2,3]", "42", '"hello"', "null"):
            ws.send_text(bad)
            msg = ws.receive_json()
            assert msg["type"] == "error", f"{bad!r} 没有收到错误回执：{msg}"
        ws.send_json({"type": "chat", "text": "还活着"})
        assert ws.receive_json()["type"] == "state", "坏帧之后连接已经不能用了"


def test_second_human_player_can_act_over_ws(client):
    """两个真人各自一条 WS：客人能入座、发言，房主能开局。"""
    room = new_room(client, edition="tb")
    guest = client.post(f"/api/games/{room['code']}/join", json={"name": "Guest"}).json()
    with client.websocket_connect(f"/ws/{room['code']}?token={room['token']}") as host, \
            client.websocket_connect(f"/ws/{room['code']}?token={guest['token']}") as gw:
        host.receive_json()
        gw.receive_json()
        gw.send_json({"type": "seat", "seat": 1})
        host.receive_json()                                 # 入座后的广播
        host.send_json({"type": "room", "shape": "circle", "seats": 5})
        host.send_json({"type": "seat", "seat": 0})
        gw.send_json({"type": "chat", "text": "大家好"})
        seen = [gw.receive_json() for _ in range(4)]
        assert any(m["type"] == "state" and any(c.get("text") == "大家好"
                   for c in (m["state"].get("chat") or [])) for m in seen), seen


def _raise_unexpected(pid, target):
    """模块级：archive.save() 会 pickle 整个 game，局部函数挂上去会先炸在
    序列化上（实测如此），那样测的是夹具而不是 WS 兜底。"""
    raise AttributeError("引擎里某个字段是 None")


def test_unexpected_engine_error_reports_instead_of_dropping_the_player(client):
    """引擎抛出没预料到的异常（不是 GameError/KeyError/TypeError/ValueError）时，
    真人该看到"操作失败"，而不是掉线。反向控制：把兜底 except Exception 换成
    except AssertionError，这条必须红——没有它，兜底分支等于没人守。
    """
    room = new_room(client)
    g = server.games[room["code"]]

    g.nominate = _raise_unexpected
    with client.websocket_connect(f"/ws/{room['code']}?token={room['token']}") as ws:
        ws.receive_json()
        ws.send_json({"type": "nominate", "target": "anybody"})
        msg = ws.receive_json()
        assert msg["type"] == "error", msg
        assert "没有成功" in msg["message"], msg
        ws.send_json({"type": "chat", "text": "还活着"})
        assert ws.receive_json()["type"] == "state", "未预期异常把真人踢下线了"


class _HangingArtist:
    """模型挂死：translate 永不返回。真人这边表现为提问框一直转圈，
    而且因为 WS 收消息循环卡在 await 上，这名玩家连聊天都发不出去。"""

    def translate(self, world, asker, question):
        time.sleep(5)
        return None, ""


def _artist_game(client):
    """造一个 auto 模式、白天、艺术家还没提问的对局，挂进 server.games。"""
    from botc_automod.editions import EDITIONS
    room = new_room(client, edition="snv")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    g.set_room("circle", seats=7)
    g.claim_seat(host.id, 0)
    g.fill_with_agents()
    g.start()
    # 艺术家必须是房主本人：AI 填充的座位会被 ticker 自动发言，
    # 而 send_chat 有 1 秒限流，那样最后一步聊天会被"慢一点"误伤（夹具问题）。
    roles = ["artist", "nodashii", "witch", "clockmaker", "sweetheart", "juggler", "sage"]
    for p, r in zip(g.seated(), roles):
        p.role = p.shown = r
        p.alignment = EDITIONS["snv"].roles[r].team
    g.phase, g.stage, g.day = "day", "", 1
    artist = next(p for p in g.seated() if p.role == "artist")
    assert artist.is_host, "夹具要让房主当艺术家"
    return g, artist


def test_artist_preview_has_a_timeout_so_a_hung_model_does_not_freeze_the_player(client):
    """_agent_llm 和 give_tip 都有 45s 超时，artist_preview 没有。
    模型挂死时，这名真人的 WS 收消息循环会一直 await 下去：提问没回应，
    连聊天、投票都发不出去。必须限时并回一个错误，而不是把玩家冻住。
    """
    g, artist = _artist_game(client)
    assert any(a["key"] == "artist" for a in g.edition.day_actions(g, artist)), "夹具没造成可提问状态"
    server.ARTIST = _HangingArtist()
    server.ARTIST_TIMEOUT = 1                  # 别真等 45 秒；测的是"有限时"这个行为
    server.sockets.setdefault(g.code, {})
    with client.websocket_connect(f"/ws/{g.code}?token={artist.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "artist_preview", "text": "女巫是邪恶的吗？"})
        deadline = time.time() + 20
        msg = None
        while time.time() < deadline:
            msg = ws.receive_json()
            if msg["type"] in ("error", "artist_preview"):
                break
        assert time.time() < deadline, "20 秒没有任何回应：玩家被挂死的模型冻住了"
        assert msg["type"] == "error", msg
        ws.send_json({"type": "chat", "text": "还能说话"})
        assert ws.receive_json()["type"] == "state", "提问卡死之后，聊天也发不出去了"


def test_disconnect_marks_the_player_offline(client):
    room = new_room(client)
    guest = client.post(f"/api/games/{room['code']}/join", json={"name": "Guest"}).json()
    g = server.games[room["code"]]
    with client.websocket_connect(f"/ws/{room['code']}?token={guest['token']}") as ws:
        ws.receive_json()
        pid = next(p.id for p in g.players.values() if p.name == "Guest")
        assert g.players[pid].connected
    deadline = time.time() + 5
    while g.players[pid].connected and time.time() < deadline:
        time.sleep(0.05)
    assert not g.players[pid].connected, "断线后玩家仍被标记为在线"


def _read_until_state(ws, want=None, tries=60):
    """ticker 会插进来 timer 帧；只认 state，且只认满足 want 的那一帧。"""
    for _ in range(tries):
        m = ws.receive_json()
        if m.get("type") == "state" and (want is None or want(m["state"])):
            return m["state"]
    return None


def test_human_storyteller_reviews_edits_and_sends_night_results(client):
    """说书人能看到每个玩家的夜果、能手写追加一条、发放后进入 B 阶段。

    全走生产路径：由主持人手动结束当前夜晚阶段，再通过 WebSocket 广播进入 review。
    """
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        for msg in ({"type": "mode", "mode": "human"},
                    {"type": "room", "shape": "circle", "seats": 7},
                    {"type": "fill_agents"}, {"type": "start"}, {"type": "begin"}):
            ws.send_json(msg)
            ws.receive_json()
        assert g.phase == "night"
        ws.send_json({"type": "advance"})  # 主持人手动结束阶段；服务器负责广播审核状态
        st = _read_until_state(ws, lambda s: s["game"].get("stage") == "review")
        assert st is not None, "夜间结算后说书人没有收到待审核的夜果状态"
        pending = (st.get("st") or {}).get("pending") or []
        assert pending, "说书人看不到任何夜果，无从审核"
        target = pending[0]
        ws.send_json({"type": "add_pending", "player": target["pid"], "text": "说书人手写的一条夜果"})
        assert _read_until_state(ws) is not None
        assert any("说书人手写的一条夜果" in line
                   for t in g.pending["tasks"].get(target["pid"], []) for line in t["lines"]), \
            "手写的夜果没有进入待发放队列"
        ws.send_json({"type": "send_pending"})
        st = _read_until_state(ws, lambda s: s["game"].get("stage") == "B")
        assert st is not None, f"发放后应进入 B 阶段，实际 {g.stage}"
        assert g.pending is None


def test_non_storyteller_cannot_review_or_send_night_results(client):
    """真人玩家试图替说书人发放夜果：必须被拦。"""
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    guest = client.post(f"/api/games/{g.code}/join", json={"name": "Guest"}).json()
    with client.websocket_connect(f"/ws/{g.code}?token={guest['token']}") as ws:
        ws.receive_json()
        ws.send_json({"type": "send_pending"})
        msg = ws.receive_json()
        assert msg["type"] == "error" and "只有房主" in msg["message"], msg


@pytest.mark.parametrize("n", [5, 10, 15])
@pytest.mark.parametrize("edition", ["tb", "bmr", "snv"])
def test_real_room_opens_and_reaches_day_one_at_player_boundaries(client, n, edition):
    """5 人下限、15 人上限、三剧本全部走到第一夜：人数边界真实链路。

    之前只在 10 人测过真实对局；5 人/15 人是官方剧本的上下限，
    必须真跑一次证明引擎和分配器在这些边界上没崩。
    """
    room = new_room(client, edition=edition)
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "room", "shape": "circle", "seats": n})
        ws.receive_json()
        ws.send_json({"type": "seat", "seat": 0})
        ws.receive_json()
        for _ in range(n - 1):
            ws.send_json({"type": "add_agent"})
            ws.receive_json()
        ws.send_json({"type": "start"})
        ws.receive_json()
        assert g.phase == "night", f"{edition} {n}人开局后应进夜晚，实际 {g.phase}"
        assert len(g.seated()) == n
        ws.send_json({"type": "ping"})          # 让服务端再推一次 state
        st = _read_until_state(ws, lambda s: s["game"].get("phase") in ("night", "day"), tries=20)
        assert st is not None, "开局后没收到状态"


def test_too_few_or_too_many_players_is_rejected(client):
    """4 人和 16 人都必须被拒：官方上下限是 5/15。"""
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "room", "shape": "circle", "seats": 4})
        ws.receive_json()
        ws.send_json({"type": "seat", "seat": 0})
        ws.receive_json()
        for _ in range(3):
            ws.send_json({"type": "add_agent"})
            ws.receive_json()
        ws.send_json({"type": "start"})
        msg = ws.receive_json()
        assert msg["type"] == "error", f"4 人应该被拒绝：{msg}"

    # 16 人：座位数本身允许（room 不设上限），但 start 会拒
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "room", "shape": "circle", "seats": 16})
        ws.receive_json()
        ws.send_json({"type": "seat", "seat": 0})
        ws.receive_json()
        for _ in range(15):
            ws.send_json({"type": "add_agent"})
            ws.receive_json()
        ws.send_json({"type": "start"})
        msg = ws.receive_json()
        assert msg["type"] == "error", f"16 人应该被拒绝：{msg}"


def _started_room(client, n=5, edition="tb"):
    """一局已经开到夜晚的房间（房主 + n-1 个 Agent），返回 (code, host token)。"""
    room = new_room(client, edition=edition)
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "room", "shape": "circle", "seats": n})
        ws.receive_json()
        ws.send_json({"type": "seat", "seat": 0})
        ws.receive_json()
        for _ in range(n - 1):
            ws.send_json({"type": "add_agent"})
            ws.receive_json()
        ws.send_json({"type": "start"})
        ws.receive_json()
    assert g.phase == "night"
    return g.code, host.token


def test_a_finished_game_is_not_a_room_any_more(client):
    """结束一局：最后一帧（带完整魔典）要先送到，然后房间必须被收掉。

    不收的后果真人天天遇到：手机还挂在一间什么都没法做的房里，session 也没清，
    重开 App 回到的还是这间房，屏幕上唯一能点的只有「离开」。暂停对局早就这么收场
    （games.pop + close_game），结束对局没理由例外。
    """
    code, token = _started_room(client)
    with client.websocket_connect(f"/ws/{code}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        last = None
        for _ in range(10):
            m = ws.receive_json()
            if m["type"] == "state":
                last = m["state"]
                if m["state"]["game"]["phase"] == "ended":
                    break
        assert last is not None and last["game"]["phase"] == "ended", "没收到结束状态"
        assert last.get("grimoire"), "结束帧里没有魔典，玩家看不到谁是谁"
        # 关闭帧（4006）必须在 finally 里到达；TestClient 下用上下文退出验证
    assert code not in server.games, "结束的对局还挂在 games 里，房间没收掉"
    assert not server.sockets.get(code), "结束的对局还留着 WebSocket"
    assert client.get("/api/games").json() == [], "结束的对局还出现在加入列表里"


def test_a_finished_room_code_stops_working(client):
    """房间收了之后，房间码就该失效——而不是把人挂在一局不能玩的棋上等批准。"""
    code, _ = _started_room(client)
    g = server.games[code]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    assert code not in server.games
    r = client.post(f"/api/games/{code}/join", json={"name": "Latecomer"})
    assert r.status_code == 400, r.text
    assert "已结束" in r.json()["detail"], r.text
    # 原来的玩家想用同一个名字回去：同样该被明确拒绝，而不是进「等主持人同意」
    r = client.post(f"/api/games/{code}/join",
                    json={"name": "Agent-1", "tokens": []})
    assert r.status_code == 400, r.text
    assert "已结束" in r.json()["detail"], r.text
    # 一个从没存在过的房间码：仍然是无误会404，不能跟已结束的混为一谈
    assert client.post("/api/games/ZZZZ/join", json={"name": "X"}).status_code == 404


def test_the_finished_game_file_is_archived(client, tmp_path):
    """收房间不能把存档弄丢：文件必须在 completed/ 里，running/ 里不能有。"""
    code, token = _started_room(client)
    with client.websocket_connect(f"/ws/{code}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    done = list((server.DATA / "games/completed").glob("*.md"))
    assert len(done) == 1, f"completed/ 里应有 1 个文件：{[f.name for f in done]}"
    assert "status: completed" in done[0].read_text(encoding="utf-8")
    assert not (server.DATA / f"games/running/{code}.md").exists(), "running/ 里还留着已结束的对局"
    listing = client.get("/api/archive").json()
    assert len(listing["completed"]) == 1 and not listing["paused"]



def test_a_rule_win_also_releases_the_room(client):
    """按规则打完也要收房间：夜里恶魔死了，黎明判善良胜——不只是房主点「结束对局」。

    结束的入口有好几个（黎明、处决、白天技能、说书人裁决），收房间挂在唯一的
    broadcast 上，所以每条路都该通。这里不走 st_kill（那是说书人专属、还得等夜果），
    直接在引擎层面杀死恶魔，再用 advance 走到黎明——每次成功的 advance 必定回一帧
    state，所以这个循环不会像干等 ticker 那样把测试挂死。
    """
    room = new_room(client, edition="tb")
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "room", "shape": "circle", "seats": 5})
        ws.receive_json()
        ws.send_json({"type": "seat", "seat": 0})
        ws.receive_json()
        for _ in range(4):
            ws.send_json({"type": "add_agent"})
            ws.receive_json()
        ws.send_json({"type": "start"})
        st = _read_until_state(ws, lambda s: s["game"].get("phase") == "night", tries=10)
        assert st is not None, "没有进入第一夜"
        demon = next(p.id for p in g.seated() if g.edition.type_of(p.role) == "demon")
        g.kill(demon, "test")                       # 引擎层面，不广播
        for _ in range(8):
            if g.phase == "ended":
                break
            ws.send_json({"type": "advance"})
            m = ws.receive_json()
            assert m["type"] == "state", m
            if m["state"]["game"]["phase"] == "ended":
                assert m["state"].get("grimoire"), "结束帧里没有魔典"
                break
        assert g.phase == "ended", f"恶魔死了却没结束对局：{g.phase}/{g.stage}"
        assert g.winner == "good", g.win_reason
    assert g.code not in server.games, "按规则结束的对局没有收房间"
    assert not server.sockets.get(g.code), "按规则结束的对局还留着 WebSocket"
    assert client.get("/api/games").json() == []


def test_a_finished_room_never_shows_on_the_join_list(client):
    """首页的加入列表里不能出现已经结束的房间——哪怕同时还有别的大厅在等着。

    真人看到的就是这一条：「主页面一直显示已经结束的房间」。列表按
    phase != "ended" 过滤，这里用「一局已结束 + 一局大厅 + 一局进行中」把三种
    状态摆在一起，证明过滤不是碰巧（只有一个对局时列表本来是空的）。
    """
    ended_code, token = _started_room(client)
    with client.websocket_connect(f"/ws/{ended_code}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    assert ended_code not in server.games

    lobby = new_room(client, name="LobbyHost")
    playing_code, token2 = _started_room(client)
    rows = client.get("/api/games").json()
    codes = [r["code"] for r in rows]
    assert ended_code not in codes, "已结束的房间还挂在加入列表上"
    assert lobby["code"] in codes and playing_code in codes, codes
    assert [r["phase"] for r in rows if r["code"] == lobby["code"]] == ["lobby"]
    assert all(r["phase"] != "ended" for r in rows), rows


def test_a_finished_room_code_is_never_handed_out_again(client, monkeypatch):
    """结束一局就把房间码报废，不能发给下一间房。

    收房间（release）之后，旧码从 `games` 里空出来了。`new_code(set(games))` 会把它
    再发一次——于是拿着旧码来的人悄无声息进到别人的新房里，而不是看到「这局已经
    结束了」；档案里也会出现两行同一个码。这里让发码器第一轮就撞上刚结束那个码，
    它必须跳过去。
    """
    import itertools
    import secrets

    from botc_automod import game as game_mod

    code, token = _started_room(client)
    with client.websocket_connect(f"/ws/{code}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    assert code in server.used_codes(), "收掉的房间码没有算进已用过的码里"

    # 第一轮 4 个字符拼出刚结束那个码（撞上去），之后固定发 MNKP。
    picks = itertools.chain(list(code), itertools.cycle("MNKP"))
    monkeypatch.setattr(game_mod.secrets, "choice", lambda alphabet: next(picks))
    r = client.post("/api/games", json={"name": "Hana", "edition": "tb"})
    assert r.status_code == 200, r.text
    fresh = r.json()["code"]
    assert fresh != code, f"刚结束的房间码 {code} 又发给了一间新房"
    assert fresh == "MNKP", f"跳过了旧码，但第二轮发的不是预期的码：{fresh}"
    assert client.post(f"/api/games/{code}/join", json={"name": "Late"}).status_code == 400


def test_used_codes_reads_the_archive_filenames(client, tmp_path):
    """码是从档案文件名里读的：重名时 free_path 加的 -2 不能把真码吃掉。"""
    from botc_automod import archive

    d = archive.folder(server.DATA, "completed")
    d.mkdir(parents=True, exist_ok=True)
    for name in ("2026-11-29-WAXX.md", "2026-11-29-QQQQ-2.md", "not-a-game.md"):
        (d / name).write_text("x", encoding="utf-8")
    # running/ 的文件名没有日期前缀，是「房间码.md」——两种形状都得认。
    r = archive.folder(server.DATA, "running")
    r.mkdir(parents=True, exist_ok=True)
    (r / "RUNR.md").write_text("x", encoding="utf-8")
    assert server.used_codes() >= {"WAXX", "QQQQ", "RUNR"}, server.used_codes()
    assert "not" not in server.used_codes() and "game" not in server.used_codes()


def test_a_paused_game_keeps_its_code_when_it_comes_back(client):
    """暂停再恢复，房间码不能变——等着重连的玩家手里还是旧码。

    used_codes() 把 paused/ 也算进「已用过的码」，而一局暂停着的时候它自己的码就摆在
    paused/ 里。adopt() 因此要 exclude paused，否则每次暂停/恢复都换一个房间码。
    """
    from botc_automod import archive

    code, token = _started_room(client)
    g = server.games[code]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{code}?token={host.token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "pause_game"})      # 房主在主持人页上点的那个
    assert code not in server.games, "暂停之后对局还挂在 games 里"
    assert not server.sockets.get(code), "暂停之后还留着 WebSocket"
    assert server.paused_code(code), "暂停的对局没进 paused/"
    file = next(archive.folder(server.DATA, "paused").glob("*.md"))

    r = client.post(f"/api/archive/paused/{file.name}/resume", json={"name": host.name})
    assert r.status_code == 200, r.text
    assert r.json()["code"] == code, f"恢复之后房间码从 {code} 变成了 {r.json()['code']}"
    assert server.games[code].paused_left is not None, "恢复之后计时器没有等着"
    assert not file.exists(), "恢复之后 paused/ 里还留着旧文件"
    assert (server.DATA / f"games/running/{code}.md").exists(), "恢复之后没有 running/ 文件"


def test_resuming_does_not_share_a_code_with_a_finished_game(client):
    """恢复一局暂停的对局，不能占着一个已经打完的对局的码。

    撞上的话，等这局结束写 completed/ 时会顶掉另一局的档案——两个房间共用一个码，
    档案里也会出现两行同一个码，玩家根本分不清哪行是哪局。
    """
    from botc_automod import archive

    done, token = _started_room(client)
    with client.websocket_connect(f"/ws/{done}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    assert done in server.used_codes(), "已结束的码没算进撞号检查"

    # 在 paused/ 里放一局，房间码跟刚打完那局一样。它不在 games 里——已经收掉了。
    paused, _ = _started_room(client)
    g = archive.from_markdown(
        (server.DATA / f"games/running/{paused}.md").read_text(encoding="utf-8"))
    host = next(p for p in g.players.values() if p.is_host)
    g.code = done
    archive.write(archive.folder(server.DATA, "paused") / f"2026-11-28-{done}.md", g, paused=True)

    r = client.post(f"/api/archive/paused/2026-11-28-{done}.md/resume", json={"name": host.name})
    assert r.status_code == 200, r.text
    fresh = r.json()["code"]
    assert fresh != done, f"恢复的对局占了已结束对局的码 {done}"
    assert done in server.used_codes()


def test_a_restart_does_not_renumber_the_running_games(client, tmp_path):
    """重启服务器不能给在打的房间换码——等重连的玩家手里还是旧码。

    used_codes() 把 running/ 也算进「已用过的码」，而 load_all() 是一个一个 adopt 的，
    那时候所有 running/ 文件都还在盘上。不把自己那个文件摘掉，每局都会认定自己的码
    被人占了：于是每次重启都全员换码，玩家回到 App 看到一间房码变了的房。
    """
    from botc_automod import archive

    code, _ = _started_room(client)
    server.games.clear()
    server.sockets.clear()
    before = {f.name for f in archive.folder(server.DATA, "running").glob("*.md")}
    assert before, "没有 running/ 文件可加载"

    server.load_all()
    assert code in server.games, f"重启之后 {code} 不见了：{list(server.games)}"
    assert code in server.used_codes()
    assert {f.name for f in archive.folder(server.DATA, "running").glob("*.md")} == before, \
        "重启换了房间码，running/ 的文件名跟着变了"


def test_a_restart_still_avoids_a_code_taken_by_a_live_game(client):
    """两个 running/ 文件共用一个码时，后加载的那个必须让位。"""
    from botc_automod import archive

    first, _ = _started_room(client)
    second, _ = _started_room(client)
    server.games.clear()
    server.sockets.clear()
    # 把第二局的存档按第一局的码再存一份，模拟「两局共用一个码」。
    g2 = server.games.get(second) or archive.from_markdown(
        (server.DATA / f"games/running/{second}.md").read_text(encoding="utf-8"))
    g2.code = first
    (archive.folder(server.DATA, "running") / f"2026-11-28-{first}.md").write_text(
        archive.to_markdown(g2), encoding="utf-8")

    server.load_all()
    # 三份存档（第二局那份按第一局的码另存了一份）必须是三个不同的码：
    # 撞码的那份得让位，但不能把原来两局的码改掉。
    assert len(server.games) == 3, list(server.games)
    assert len(set(server.games)) == 3, f"有两局挤在同一个码上：{list(server.games)}"
    assert first in server.games and second in server.games, f"重启把码改没了：{list(server.games)}"


def _make_idle(code: str, seconds: float) -> None:
    """把这间房标记成「已经没人 seconds 秒了」，不用真等。"""
    server._idle_since[code] = time.time() - seconds


def test_an_empty_lobby_is_swept_away_after_a_minute(client):
    """建了房没人进，60 秒后房间该消失，而不是在加入列表里躺一辈子。

    不收的后果：加入列表里堆着一排昨天建的大厅，真人划半天找不到能进的房。
    大厅里没有任何值得保留的状态，删掉只损失一个房间码。
    """
    room = new_room(client)
    code = room["code"]
    assert client.get("/api/games").json()                       # 刚建好在列表里

    _make_idle(code, server.IDLE_LOBBY - 5)
    asyncio.run(server.sweep_idle())
    assert code in server.games, "还没到 60 秒就把大厅删了"
    assert [r["code"] for r in client.get("/api/games").json()] == [code]

    _make_idle(code, server.IDLE_LOBBY + 5)
    asyncio.run(server.sweep_idle())
    assert code not in server.games, "空大厅挂了超过 60 秒还没删"
    assert client.get("/api/games").json() == [], "删了的大厅还留在加入列表里"
    assert not (server.DATA / f"games/running/{code}.md").exists(), "running/ 里还留着空大厅"
    assert server._idle_since.get(code) is None, "删掉之后 _idle_since 没清"
    # 删掉之后这个码就废了，不能当「从没存在过」处理
    assert client.post(f"/api/games/{code}/join", json={"name": "X"}).status_code == 404


def test_a_lobby_with_the_host_still_there_is_never_swept(client):
    """房主还挂着就不能删——他可能正在去客厅吆喝人的路上。"""
    room = new_room(client)
    g = server.games[room["code"]]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{g.code}?token={host.token}"):
        _make_idle(g.code, server.IDLE_LOBBY * 10)
        asyncio.run(server.sweep_idle())
        assert g.code in server.games, "房主还在线，大厅被删了"
    # 房主一走，时钟才重新开始计
    asyncio.run(server.sweep_idle())
    assert g.code in server.games, "房主刚一掉线就删，没给宽限"


def test_a_game_with_everyone_gone_is_deleted_after_the_grace_period(client):
    """对局中全员掉线 30 分钟：直接删除，不再转暂停。

    用户明确要求「没有真人的房间要删除」。对局一旦无人，继续挂在加入列表里
    只会挡住真人找房；暂停归档是另一条手工路径，不该跟自动清理混在一起。
    """
    code, token = _started_room(client)
    g = server.games[code]
    assert g.phase == "night"

    _make_idle(code, server.IDLE_PLAYING - 60)
    asyncio.run(server.sweep_idle())
    assert code in server.games, "还没到 30 分钟就把对局删了"
    assert not list((server.DATA / "games/paused").glob("*.md")), "没到时间就写了 paused/"

    _make_idle(code, server.IDLE_PLAYING + 60)
    asyncio.run(server.sweep_idle())
    assert code not in server.games, "全员掉线超过 30 分钟，对局还挂在 games 里"
    assert client.get("/api/games").json() == [], "掉了线的对局还留在加入列表里"
    assert not list((server.DATA / "games/paused").glob("*.md")), "无真人房间被转进了 paused/"
    assert not (server.DATA / f"games/running/{code}.md").exists(), "running/ 里还留着掉了线的对局"
    assert server._idle_since.get(code) is None, "删掉之后 _idle_since 没清"
    assert client.post(f"/api/games/{code}/join", json={"name": "Late"}).status_code == 404


def test_restart_keeps_the_original_idle_deadline(tmp_path, monkeypatch):
    """重启不能把旧房间的闲置计时清零。

    存档文件的 mtime 是最后一次服务端写入时间；真人断线时 finally 会广播并存档，
    因此它可作为重启前「最后有人」的时间点。旧 running 文件加载后应立即继续计时，
    而不是每次重启都再白赚 30 分钟。
    """
    monkeypatch.setattr(server, "DATA", tmp_path)
    server.games.clear()
    server.sockets.clear()
    server._idle_since.clear()

    g = Game("ABCD", "tb")
    g.join("Host", is_host=True)
    g.phase = "night"
    server.save(g)
    path = server.running_path(g.code)
    old = time.time() - server.IDLE_PLAYING - 60
    os.utime(path, (old, old))

    server.games.clear()
    server._idle_since.clear()
    server.load_all()
    assert g.code in server.games
    assert server._idle_since[g.code] == pytest.approx(old, abs=1), "重启后闲置计时被重置成了现在"

    asyncio.run(server.sweep_idle())
    assert g.code not in server.games, "重启前就已超时的房间没有被立即清掉"
    assert not path.exists()


def test_a_game_where_someone_is_still_connected_is_never_deleted(client):
    """还有一个人挂着就不能删——他在等别人回来。"""
    from botc_automod import archive

    code, token = _started_room(client)
    g = server.games[code]
    host = next(p for p in g.players.values() if p.is_host)
    with client.websocket_connect(f"/ws/{code}?token={host.token}"):
        _make_idle(code, server.IDLE_PLAYING * 4)
        asyncio.run(server.sweep_idle())
        assert code in server.games, "还有人在线，对局被删了"
        assert not list(archive.folder(server.DATA, "paused").glob("*.md"))


def test_an_ended_game_is_left_alone_by_the_sweep(client):
    """已经结束的房间早就收掉了，清理不该再碰它。"""
    code, token = _started_room(client)
    with client.websocket_connect(f"/ws/{code}?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "end"})
        _read_until_state(ws, lambda s: s["game"].get("phase") == "ended", tries=10)
    _make_idle(code, server.IDLE_PLAYING * 10)
    asyncio.run(server.sweep_idle())
    assert code not in server.games
    done = list((server.DATA / "games/completed").glob("*.md"))
    assert len(done) == 1 and code in done[0].name
    assert not list((server.DATA / "games/paused").glob("*.md")), "结束的对局被扫进了 paused/"
