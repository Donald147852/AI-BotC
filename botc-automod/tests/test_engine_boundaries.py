"""game.py 的边界覆盖 B/C/D/E 四类：把此前一条测试都没走到的守卫逐个钉住。

A 类（规则相关边界，submit_task/day_action/st_execute）已在 test_editions.py 完成。
这里处理剩下的四类：

- B 类  说书人模式操作（st_answer / st_revive / st_win / st_kill / st_message /
        _storyteller_view）——人类说书人靠这些功能主持，坏了玩家直接卡住。
- C 类  大厅与房间管理（set_room / set_edition / set_mode / set_prefs / claim_seat /
        join / add_agent / kick / start / begin_game）——建房与入座的非法输入。
- D 类  夜晚结果编辑与游戏控制（edit_pending / add_pending / send_pending /
        set_setting / add_time / pause / resume / force_end / answer_rejoin）。
- E 类  防御性守卫与杂项边界（p / _near / _need_seat / kill / remaining / rejoin /
        set_character / _fits / slayer_claim / advance）。

每条测试都配一条反向控制（见 negative_control_engine_boundaries.py）：
把对应守卫拆掉，测试必须变红，否则说明这条测试没有判别力。
"""
import random
import time

import pytest

from botc_automod.editions.trouble_brewing import ROLES
from botc_automod.game import DEFAULT_SETTINGS, Game, GameError

NAMES = "Ann Ben Cat Dan Eve Fay Gus Hal Ivy Jon Kim Lee Max Ned Oli".split()


def lobby(n: int, seed: int = 1, mode: str = "auto") -> Game:
    g = Game("TEST", seed=seed)
    g.set_room("circle", seats=max(n, 5))
    if mode == "human":
        g.join("Storyteller", is_host=True)
        g.set_mode("human")
    for i in range(n):
        p = g.join(NAMES[i], is_host=(mode == "auto" and i == 0))
        g.claim_seat(p.id, i)
    return g


def rigged(roles: list[str], seed: int = 1, settings: dict | None = None) -> Game:
    """A TB game with fixed characters, at the start of night 1."""
    g = lobby(len(roles), seed)
    for i, (p, r) in enumerate(zip(g.seated(), roles)):
        p.role = r
        p.shown = r
        p.alignment = ROLES[r].team
    good = [p for p in g.seated() if ROLES[p.role].team == "good"]
    g.estate.update({"bluffs": ["mayor", "soldier", "chef"], "red_herring": good[-1].id,
                     "status": [], "used": {}, "abnormal": []})
    g.settings.update({"misregister": 0.0, "mayor_bounce": 0.0, "pacifist_save": 0.0,
                       "tinker_chance": 0.0, "shabaloth_regurgitate": 0.0, **(settings or {})})
    g.begin_night()
    return g


def by(g: Game, role: str):
    return next(p for p in g.seated() if p.role == role)


def answer_all(g: Game) -> None:
    for p in g.seated():
        for t in p.tasks:
            if t["done"]:
                continue
            if t["kind"] == "choose":
                resp = g.rng.sample(t["candidates"], t["pick"])
            elif t["kind"] == "decoy":
                resp = t["options"][0]
            else:
                resp = True
            g.submit_task(p.id, t["id"], resp)


def human_setup(roles: list[str]) -> Game:
    """A human-mode TB game past setup, at the start of night 1."""
    g = lobby(len(roles), mode="human")
    for i, (p, r) in enumerate(zip(g.seated(), roles)):
        p.role = r
        p.shown = r
        p.alignment = ROLES[r].team
    good = [p for p in g.seated() if ROLES[p.role].team == "good"]
    g.estate.update({"bluffs": ["mayor", "soldier", "chef"], "red_herring": good[-1].id,
                     "status": [], "used": {}, "abnormal": []})
    g.settings.update({"misregister": 0.0, "mayor_bounce": 0.0, "pacifist_save": 0.0,
                       "tinker_chance": 0.0, "shabaloth_regurgitate": 0.0})
    g.start()
    assert g.phase == "setup", "人类说书人模式下 start() 停在 setup 等魔典确认"
    g.begin_game()
    return g


# ─────────────────────────────────────────────────────────────────────────────
# B 类 · 说书人模式操作
# ─────────────────────────────────────────────────────────────────────────────

def test_storyteller_answer_resolves_request_and_rejects_repeats():
    """st_answer 把夜间请求回答掉并写进玩家笔记；再答一次 → 拒绝（game.py:717-725）。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    g.edition.request(g, by(g, "empath"), "共情者", "想知道邻座的阵营。")
    reqs = g.estate["requests"]
    assert len(reqs) == 1
    rid = reqs[0]["id"]
    empath = by(g, "empath")

    g.st_answer(rid, "你的邻座是邪恶。")
    assert g.estate["requests"] == [], "回答后请求应被移除"
    assert any("共情者" in n["text"] and "邪恶" in n["text"] for n in empath.log), \
        "回答内容要写进玩家的私密笔记"
    with pytest.raises(GameError, match="已经回答过了"):
        g.st_answer(rid, "再答一次")


def test_storyteller_view_reports_night_answers_and_messages():
    """_storyteller_view 在夜里给出每个玩家的真实夜问与答案（game.py:1231-1255）。
    这是说书人核对「谁答了没」的唯一入口，缺了它会漏判。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    assert g.phase == "night"
    st = next(p for p in g.players.values() if p.is_host)
    # 投毒者有「邪恶团队」+「投毒」两条夜问：全答掉 done 才是 True，
    # 只答一条的话 done 仍是 False（done 是按玩家全部夜问算的）。
    poisoner = by(g, "poisoner")
    ptask = next(t for t in poisoner.tasks if t["kind"] == "choose")
    victim = next(p for p in g.seated() if p.id != poisoner.id)
    for t in poisoner.tasks:
        if not t["done"]:
            resp = [victim.id] if t["kind"] == "choose" else True
            g.submit_task(poisoner.id, t["id"], resp)
    # 小恶魔一条没答，用来当「未答」那一半
    imp = by(g, "imp")
    assert imp.tasks and imp.id != poisoner.id

    # 阶段 A 的 view：夜问清单 + 已答/未答 + choose 答案渲染成玩家名（game.py:1231-1245）
    view = g.view_for(st.id)["st"]
    by_id = {c["pid"]: c for c in view["choices"]}
    assert by_id[poisoner.id]["done"] is True
    answers = {t["title"]: t["answer"] for t in by_id[poisoner.id]["tasks"]}
    assert answers[ptask["title"]] == victim.name, \
        "choose 类答案要渲染成玩家名（game.py:1234-1235）"
    assert by_id[imp.id]["done"] is False
    assert by_id[imp.id]["tasks"][0]["answer"] is None, "没答的夜问答案是 None"
    # 只有假任务的玩家要标成 decoy，这里恰好是共情者（game.py:1232-1233）
    assert by_id[by(g, "empath").id]["decoy"] is True
    assert all(c["decoy"] is False for c in view["choices"] if c["pid"] in (poisoner.id, imp.id))

    # review 阶段：夜问清单收起，说书人附加消息出现在 pending（game.py:1250-1252）
    g.stage = "review"
    g.pending = {"tasks": {}, "messages": {}}
    g.add_pending(victim.id, "你闻到一阵苦味。")
    view_review = g.view_for(st.id)["st"]
    assert view_review["choices"] == [], "review 阶段不再列出夜问"
    assert any(p["pid"] == victim.id and p["kind"] == "info"
               and p["lines"] == ["你闻到一阵苦味。"]
               for p in view_review["pending"]), "说书人附加的夜结果要出现在 pending"

    # review_b 分支：消息走 pending["messages"]（game.py:1253-1255）
    g.stage = "review_b"
    g.pending = {"messages": {victim.id: ["第一条", "第二条"]}}
    view_b = g.view_for(st.id)["st"]
    assert view_b["choices"] == [], "review_b 阶段不再列出夜问"
    assert [p for p in view_b["pending"] if p["pid"] == victim.id] == [
        {"pid": victim.id, "name": victim.name, "index": 0, "kind": "info",
         "title": "消息", "lines": ["第一条", "第二条"], "text": ""}]


def test_st_revive_rejects_living_player_and_clears_tonight_death():
    """st_revive：对活人拒绝；复活夜里死掉的人要把他从 tonight_deaths 摘掉，
    否则天亮公告会把他算作死亡（game.py:700-704）。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    victim = by(g, "empath")
    with pytest.raises(GameError, match="还活着"):
        g.st_revive(victim.id)

    g.kill(victim.id, "demon")
    assert victim.id in g.tonight_deaths
    g.st_revive(victim.id)
    assert victim.alive and victim.ghost_vote
    assert victim.id not in g.tonight_deaths, "复活后不能再算今晚死亡"
    # 白天复活走公告分支：st_revive 现在统一委托 rules.revive，白天那一支当场公告
    # （夜里那一支进天亮公告，见 test_professor_resurrects_townsfolk）
    g.phase = "day"
    victim.alive = False
    g.st_revive(victim.id)
    assert victim.alive
    assert g.public_log[-1]["text"] == f"{victim.name}复活了。"


def test_st_win_rejects_bad_team_and_finished_game():
    """st_win：阵营非法 / 没有进行中的对局 → 拒绝（game.py:744-746）。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    with pytest.raises(GameError, match="胜者是善良或邪恶"):
        g.st_win("traveller")
    g.st_win("evil", "说书人裁决")
    assert g.phase == "ended" and g.winner == "evil"
    with pytest.raises(GameError, match="没有正在进行的对局"):
        g.st_win("good")


def test_st_kill_rejects_dead_player():
    """st_kill 对已死玩家拒绝（game.py:691），避免说书人重复点杀人。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    victim = by(g, "empath")
    g.kill(victim.id, "demon")
    with pytest.raises(GameError, match="已经死了"):
        g.st_kill(victim.id)


def test_st_message_rejects_empty_text():
    """st_message 拒绝空白消息（game.py:712），防止说书人误发空笔记。"""
    g = human_setup(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    with pytest.raises(GameError, match="消息为空"):
        g.st_message(by(g, "empath").id, "   ")


# ─────────────────────────────────────────────────────────────────────────────
# C 类 · 大厅与房间管理
# ─────────────────────────────────────────────────────────────────────────────

def test_set_room_validates_phase_shape_and_grid():
    """set_room 的非法输入（game.py:325-345）：非大厅、未知形状、网格越界、
    重复格子、座位数不足、已入座玩家被踢出座位。"""
    g = lobby(5)
    g.start()  # 离开大厅
    with pytest.raises(GameError, match="房间只能在大厅里修改"):
        g.set_room("grid", rows=3, cols=3)

    g2 = lobby(5)
    with pytest.raises(GameError, match="未知的房间形状"):
        g2.set_room("spiral")

    g3 = lobby(5)
    with pytest.raises(GameError, match="网格必须是 1 到 12 行和列"):
        g3.set_room("grid", rows=13, cols=3)

    g4 = lobby(5)
    with pytest.raises(GameError, match="一个网格格被选中了两次"):
        g4.set_room("grid", rows=3, cols=3, cells=[[0, 0], [0, 0]])

    g5 = lobby(5)
    with pytest.raises(GameError, match="选中的格子在网格之外"):
        g5.set_room("grid", rows=2, cols=2, cells=[[0, 0], [5, 5]])

    # 网格座位数低于剧本下限 → 拒绝，且不动现有座位
    g6 = lobby(5)
    with pytest.raises(GameError, match="房间需要"):
        g6.set_room("grid", rows=1, cols=1, cells=[[0, 0]])

    # 座位数同样不能超过剧本上限，避免摆出永远无法开局的房间。
    with pytest.raises(GameError, match="房间需要5到15个座位"):
        g6.set_room("circle", seats=16)
    with pytest.raises(GameError, match="房间需要5到15个座位"):
        g6.set_room("grid", rows=4, cols=4,
                    cells=[[r, c] for r in range(4) for c in range(4)])

    # 座位数合法但把已入座的人挤出去 → 该玩家 seat 变 None
    g7 = lobby(7)
    g7.set_room("circle", seats=7)
    crowded = g7.seated()[-1]
    assert crowded.seat is not None
    g7.set_room("circle", seats=6)
    assert crowded.seat is None, "座位数缩小时，超出的玩家应被移出座位"


def test_set_prefs_validates_phase_and_values():
    """set_prefs：非大厅 / 未知偏好 → 拒绝（game.py:388-394）。"""
    g = lobby(5)
    g.start()
    p = g.seated()[0]
    with pytest.raises(GameError, match="角色已经发过了"):
        g.set_prefs(p.id, "good", "chill")

    g2 = lobby(5)
    p2 = g2.seated()[0]
    with pytest.raises(GameError, match="未知的偏好"):
        g2.set_prefs(p2.id, "neutral", "chill")
    with pytest.raises(GameError, match="未知的偏好"):
        g2.set_prefs(p2.id, "good", "spicy")
    g2.set_prefs(p2.id, "evil", "think")
    assert p2.prefs == {"team": "evil", "style": "think"} and p2.ready


def test_set_edition_locked_after_start():
    """set_edition：开局后固定、未知剧本 → 拒绝（game.py:348-352）。"""
    g = lobby(5)
    g.start()
    with pytest.raises(GameError, match="对局开始后剧本就固定了"):
        g.set_edition("bmr")

    g2 = lobby(5)
    with pytest.raises(GameError, match="未知剧本"):
        g2.set_edition("atlantis")
    g2.set_edition("snv")
    assert g2.edition_id == "snv"


def test_new_code_avoids_taken_codes():
    """new_code 不与已占用的房间号碰撞（game.py:94-97）。"""
    from botc_automod.game import new_code
    taken = {"AAAA", "BBBB"}
    for _ in range(50):
        code = new_code(taken)
        assert code not in taken
        assert len(code) == 4


def test_claim_seat_validates_phase_and_bounds():
    """claim_seat：开局后固定、越界座位号、离座（game.py:373-382）。"""
    g = lobby(5)
    g.start()                     # 5 人全部入座 → 开局成功
    assert g.phase != "lobby"
    with pytest.raises(GameError, match="对局开始后座位就固定了"):
        g.claim_seat(g.seated()[0].id, 1)

    g2 = lobby(5)
    with pytest.raises(GameError, match="没有这个座位"):
        g2.claim_seat(g2.seated()[0].id, 99)

    # 传 None = 离座
    seated = g2.seated()[0]
    assert seated.seat is not None
    g2.claim_seat(seated.id, None)
    assert seated.seat is None


def test_join_rejects_empty_name_started_and_full():
    """join：空名字 / 已开始 / 已满员 → 拒绝（game.py:257-263）。"""
    g = lobby(5)
    with pytest.raises(GameError, match="请输入名字"):
        g.join("   ")

    g2 = lobby(5)
    g2.start()
    with pytest.raises(GameError, match="对局已经开始"):
        g2.join("Latecomer")

    # 自动模式最多 15 名玩家，第 16 人不能加入。
    g3 = lobby(5)
    g3.set_room("circle", seats=15)
    for i in range(5, 15):
        g3.join(NAMES[i])
    assert len(g3.players) == 15
    with pytest.raises(GameError, match="对局已满员"):
        g3.join("OneTooMany")

    # 人类说书人不占玩家名额，因此可以是「房主 + 15 名玩家」。
    g4 = lobby(5, mode="human")
    g4.set_room("circle", seats=15)
    for i in range(5, 15):
        g4.join(NAMES[i])
    assert len(g4.players) == 16
    with pytest.raises(GameError, match="对局已满员"):
        g4.join("OneTooMany")
    with pytest.raises(GameError, match="自动模式下最多15名玩家"):
        g4.set_mode("auto")


def test_add_agent_validates_phase_and_seat():
    """add_agent：非大厅 / 座位被占 → 拒绝（game.py:401-409）。"""
    g = lobby(5)
    g.start()
    with pytest.raises(GameError, match="Agent 只能在大厅加入"):
        g.add_agent()

    g2 = lobby(5)
    g2.set_room("circle", seats=8)  # 腾出空座位，让 add_agent 有地方坐
    with pytest.raises(GameError, match="那个座位有人了"):
        g2.add_agent(seat=0)
    taken = {p.seat for p in g2.players.values() if p.seat is not None}
    free = next(s for s in range(len(g2.layout)) if s not in taken)
    assert free == 5, "前 5 个座位被占，空座位从 5 开始"
    agent = g2.add_agent(seat=free)
    assert agent.agent and agent.seat == free


def test_agent_fill_stops_at_the_edition_player_limit():
    """Agent 填充不能绕过剧本的 15 人上限。"""
    g = lobby(5)
    g.set_room("circle", seats=15)
    assert g.fill_with_agents() == 10
    assert len(g.seated()) == 15
    with pytest.raises(GameError, match="没有空座位"):
        g.add_agent()


def test_set_mode_validates_phase_and_name():
    """set_mode：开局后固定、未知模式 → 拒绝（game.py:363-365）。"""
    g = lobby(5)
    g.start()
    with pytest.raises(GameError, match="对局开始后说书人模式就固定了"):
        g.set_mode("human")

    g2 = lobby(5)
    with pytest.raises(GameError, match="未知的说书人模式"):
        g2.set_mode("telepathy")
    g2.set_mode("human")
    assert g2.mode == "human"


def test_kick_validates_phase_and_host():
    """kick：非大厅 / 房主不能踢自己 → 拒绝（game.py:426-429）。"""
    g = lobby(5)
    g.start()
    with pytest.raises(GameError, match="玩家只能在大厅移除"):
        g.kick(g.seated()[1].id)

    g2 = lobby(5)
    host = next(p for p in g2.players.values() if p.is_host)
    with pytest.raises(GameError, match="房主不能移除自己"):
        g2.kick(host.id)
    victim = g2.seated()[1]
    g2.kick(victim.id)
    assert victim.id not in g2.players, "被踢的玩家要移出 players"


def test_start_rejects_second_call():
    """start 对已开始的对局拒绝（game.py:434）。"""
    g = lobby(5)
    g.start()
    with pytest.raises(GameError, match="对局已经开始"):
        g.start()


def test_begin_game_requires_setup():
    """begin_game 只在人类说书人确认魔典的 setup 阶段可用（game.py:452）。"""
    g = lobby(5, mode="human")
    assert g.phase == "lobby"
    with pytest.raises(GameError, match="对局没有在等待说书人"):
        g.begin_game()
    g.start()
    assert g.phase == "setup"
    g.begin_game()
    assert g.phase == "night"


# ─────────────────────────────────────────────────────────────────────────────
# D 类 · 夜晚结果编辑与游戏控制
# ─────────────────────────────────────────────────────────────────────────────

def test_edit_pending_validates_stage_index_and_empty():
    """edit_pending：非 review 阶段 / 越界索引 / 清空即删除（game.py:624-635）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    assert g.phase == "night"
    target = g.seated()[0]

    # 非 review / review_b 阶段 → 拒绝
    with pytest.raises(GameError, match="现在没有可编辑的夜晚结果"):
        g.edit_pending(target.id, 0, ["改一句"])

    # review 阶段：说书人先加一条，再改它
    g.stage = "review"
    g.pending = {"tasks": {}, "messages": {}}
    g.add_pending(target.id, "原始内容")
    tasks = g.pending["tasks"][target.id]
    assert len(tasks) == 1
    with pytest.raises(GameError, match="没有这条消息"):
        g.edit_pending(target.id, 5, ["越界"])
    g.edit_pending(target.id, 0, ["改过的内容"])
    assert tasks[0]["lines"] == ["改过的内容"]
    # 传空 = 删掉这条
    g.edit_pending(target.id, 0, [])
    assert g.pending["tasks"][target.id] == []

    # review_b 阶段：编辑走 messages 分支
    g.stage = "review_b"
    g.pending = {"messages": {target.id: ["旧消息"]}}
    g.edit_pending(target.id, 0, ["新消息"])
    assert g.pending["messages"][target.id] == ["新消息"]
    g.edit_pending(target.id, 0, [])
    assert target.id not in g.pending["messages"], "清空即从 messages 移除"


def test_add_pending_validates_stage_and_text():
    """add_pending：空消息 / 非 review 阶段 → 拒绝（game.py:642-649）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    target = g.seated()[0]

    with pytest.raises(GameError, match="现在没有可添加的夜晚结果"):
        g.add_pending(target.id, "夜还没结束")

    g.stage = "review"
    g.pending = {"tasks": {}, "messages": {}}
    with pytest.raises(GameError, match="消息为空"):
        g.add_pending(target.id, "  ")
    g.add_pending(target.id, "说书人附言")
    assert g.pending["tasks"][target.id][0]["lines"] == ["说书人附言"]

    g.stage = "review_b"
    g.pending = {"messages": {}}
    g.add_pending(target.id, "第二条")
    assert g.pending["messages"][target.id] == ["第二条"]


def test_send_pending_validates_stage():
    """send_pending 只在 review / review_b 阶段可用（game.py:660）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    assert g.phase == "night"
    with pytest.raises(GameError, match="现在没有可发送的夜晚结果"):
        g.send_pending()


def test_set_setting_validates_key_and_ranges():
    """set_setting：未知设置 / 开关越界 / 概率越界 / 时间越界（game.py:1096-1111）。"""
    g = lobby(5)
    with pytest.raises(GameError, match="未知设置"):
        g.set_setting("nonsense", 1)
    with pytest.raises(GameError, match="这个选项是开"):
        g.set_setting("demon_bluffs", 5)
    with pytest.raises(GameError, match="未知设置"):
        g.set_setting("helper", 2)
    with pytest.raises(GameError, match="惊吓"):
        g.set_setting("scares", 9)
    with pytest.raises(GameError, match="概率在 0 到 1 之间"):
        g.set_setting("mayor_bounce", 1.5)
    with pytest.raises(GameError, match="时间是 5 到 3600 秒"):
        g.set_setting("vote", 1)
    g.set_setting("vote", 90)
    assert g.settings["vote"] == 90
    with pytest.raises(GameError, match="夜晚不设倒计时"):
        g.set_setting("night_max", 90)


def test_day_defaults_are_longer_and_night_defaults_have_no_countdown():
    """白天默认时长更充裕；夜晚默认值不再代表实际等待或强制结算时间。"""
    assert DEFAULT_SETTINGS["nom_ask"] == 300
    assert DEFAULT_SETTINGS["defense"] == 480
    assert DEFAULT_SETTINGS["vote"] == 270
    assert DEFAULT_SETTINGS["night_min"] == 0
    assert DEFAULT_SETTINGS["night_max"] == 0


def test_legacy_saved_timers_migrate_without_overwriting_custom_values():
    """旧房间的 60/60/30 秒自动升级；房主自定义时长不被覆盖。"""
    g = lobby(5)
    g.settings.update({"nom_ask": 60, "defense": 60, "vote": 30,
                       "night_min": 20, "night_max": 120})
    g.phase = "defense"
    g.deadline = time.time() + 60
    before = g.deadline
    assert g.migrate_legacy_settings()
    assert (g.settings["nom_ask"], g.settings["defense"], g.settings["vote"]) == (300, 480, 270)
    assert (g.settings["night_min"], g.settings["night_max"]) == (0, 0)
    assert g.deadline == pytest.approx(before + 420, abs=0.01)

    g.settings["defense"] = 600
    assert not g.migrate_legacy_settings()
    assert g.settings["defense"] == 600

    older = lobby(5)
    older.settings.pop("nom_ask")
    older.settings.update({"defense": 60, "vote": 30})
    assert older.migrate_legacy_settings()
    assert (older.settings["nom_ask"], older.settings["defense"], older.settings["vote"]) == (300, 480, 270)


def test_add_time_covers_paused_and_live_timer():
    """add_time：暂停中加到 paused_left，运行中加到 deadline（game.py:1089-1092）。"""
    g = lobby(5)
    g.set_timer(60)
    live = g.deadline
    g.add_time(30)
    assert g.deadline > live, "运行中加时要延长 deadline"

    g.pause()
    paused = g.paused_left
    assert paused is not None
    g.add_time(10)
    assert g.paused_left == pytest.approx(paused + 10, abs=0.01), "暂停中加时要加到 paused_left"


def test_pause_resume_round_trip():
    """pause 冻结剩余时间，resume 接着跑（game.py:1079-1086）。"""
    g = lobby(5)
    g.set_timer(60)
    g.pause()
    assert g.deadline is None and g.paused_left is not None
    frozen = g.paused_left
    time.sleep(0.05)
    assert g.paused_left == frozen, "暂停期间剩余时间不再流逝"
    g.resume()
    assert g.paused_left is None and g.deadline is not None
    assert g.remaining() <= frozen

    # 没有计时器时仍记录暂停状态，但不会虚构 deadline。
    g2 = lobby(5)
    g2.set_timer(None)
    g2.pause()
    assert g2.paused_left == 0.0 and g2.deadline is None
    g2.resume()
    assert g2.paused_left is None and g2.deadline is None


def test_force_end_declares_nobody_wins():
    """force_end 以「无人获胜」收场（game.py:1053-1055）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    g.force_end()
    assert g.phase == "ended" and g.winner == "nobody"
    assert "主持人结束了对局。" == g.win_reason


def test_answer_rejoin_grants_and_denies():
    """answer_rejoin：批准发新 token，拒绝标记 denied，重复回答拒绝（game.py:308-314）。"""
    g = lobby(5)
    g.start()
    leaver = g.seated()[0]
    leaver.connected = False
    kind, rid = g.rejoin(leaver.name)
    assert kind == "pending"

    g.answer_rejoin(rid, allow=False)
    assert g.rejoin_status(rid)["status"] == "denied"

    kind2, rid2 = g.rejoin(g.seated()[1].name)
    old = g.seated()[1].token
    g.answer_rejoin(rid2, allow=True)
    assert g.seated()[1].token != old, "批准重连要换发新 token"
    with pytest.raises(GameError, match="已经回答过了"):
        g.answer_rejoin(rid2, allow=True)


# ─────────────────────────────────────────────────────────────────────────────
# E 类 · 防御性守卫与杂项边界
# ─────────────────────────────────────────────────────────────────────────────

def test_p_rejects_unknown_player():
    """g.p() 对不存在的 pid 给出中文错误而不是 KeyError（game.py:211-212）。"""
    g = lobby(5)
    with pytest.raises(GameError, match="没有这名玩家"):
        g.p("no-such-id")


def test_near_requires_edit_distance_one():
    """_near 只认「差一个字母」的名字；差两个及以上直接否（game.py:73）。"""
    from botc_automod.game import _near
    assert _near("ann", "ana")      # 换一个
    assert _near("ann", "anne")     # 多一个
    assert _near("anne", "ann")     # 少一个
    assert not _near("ann", "annex")  # 差两个 → 长度先否掉


def test_need_seat_rejects_the_storyteller():
    """_need_seat：说书人没有座位，任何要座位的行为都要挡住（game.py:194）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    st = next(p for p in g.players.values() if p.is_host)
    assert st.seat is None
    with pytest.raises(GameError, match="说书人不参与游戏"):
        g.st_kill(st.id)


def test_kill_ignores_already_dead_player():
    """kill 对已死玩家是空操作，不会重复记 tonight_deaths（game.py:236）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    victim = by(g, "empath")
    g.kill(victim.id, "demon")
    assert g.tonight_deaths.count(victim.id) == 1
    g.kill(victim.id, "demon")
    assert g.tonight_deaths.count(victim.id) == 1, "重复杀不该再记一次死亡"


def test_remaining_reports_paused_left():
    """remaining 在暂停时返回冻结值（game.py:248）。"""
    g = lobby(5)
    g.set_timer(60)
    g.pause()
    assert g.remaining() == g.paused_left
    g.set_timer(None)
    assert g.remaining() is None


def test_rejoin_rejects_unknown_name():
    """rejoin 对大厅里不存在的名字给出中文错误（game.py:282）。"""
    g = lobby(5)
    with pytest.raises(GameError, match="这里没有这个名字的玩家"):
        g.rejoin("Nobody")


def test_rejoin_status_rejects_unknown_id():
    """rejoin_status 对伪造的请求 id 拒绝（game.py:298）。"""
    g = lobby(5)
    with pytest.raises(GameError, match="未知请求"):
        g.rejoin_status("deadbeef")


def test_set_character_validates_role_and_drunk():
    """set_character：未知角色 / 醉鬼必须相信自己是镇民 / 改角色要通知玩家
    （game.py:669-680）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    target = g.seated()[0]

    with pytest.raises(GameError, match="未知角色"):
        g.set_character(target.id, "atlantean")
    with pytest.raises(GameError, match="醉鬼必须相信自己是镇民"):
        g.set_character(target.id, "drunk", shown="imp")
    # 醉鬼 + 镇民是合法组合
    g.set_character(target.id, "drunk", shown="chef")
    assert target.role == "drunk" and target.shown == "chef"
    # 局中改角色要写一条私密通知
    assert any("你的角色变了" in n["text"] for n in target.log), \
        "局中改角色必须通知玩家（game.py:679-680）"


def test_fits_shrinks_or_drops_starved_choices():
    """_fits 在存活人数不够时缩小选择，没得选就整体丢掉（game.py:505-508）。
    官方规则：可选玩家不足时该选择相应减少或取消。"""
    from botc_automod.game import Game as _Game
    # 剩 1 个候选但要选 2 → pick 缩到 1
    t = {"kind": "choose", "candidates": ["a"], "pick": 2}
    assert _Game._fits(t) is True and t["pick"] == 1
    # 一个候选都没有 + 不允许空 → 丢掉
    assert _Game._fits({"kind": "choose", "candidates": [], "pick": 1}) is False
    # 一个候选都没有 + 允许空 → 保留（玩家可以选「没有人」）
    assert _Game._fits({"kind": "choose", "candidates": [], "pick": 1,
                        "allow_none": True}) is True
    # player_character 没候选 → 丢掉
    assert _Game._fits({"kind": "player_character", "candidates": []}) is False


def test_slayer_claim_rejects_a_second_shot():
    """slayer_claim 一天只允许一次（game.py:1014）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "slayer", "soldier"])
    slayer = by(g, "slayer")
    g.phase = "day"
    target = next(p for p in g.seated() if p.id != slayer.id)
    g.slayer_claim(slayer.id, target.id)
    with pytest.raises(GameError, match="你已经声明过猎人射击了"):
        g.slayer_claim(slayer.id, target.id)


def test_advance_from_setup_begins_the_game():
    """advance 在 setup 阶段等于确认魔典、开局（game.py:1061）。"""
    g = lobby(5, mode="human")
    g.start()
    assert g.phase == "setup"
    g.advance()
    assert g.phase == "night", "setup 阶段 advance 要走 begin_game()"


def test_set_character_keeps_demon_bluffs_out_of_play():
    """换过角色后，恶魔的伪装里不能有在场角色。

    官方恶魔首夜信息写的是「这些善良角色不在场，可安全伪装」。bluffs 是发牌时按当时的
    牌面自动挑的，set_character 换角色不会让它自己更新——把一个镇民换上桌而它正好在
    伪装里，恶魔就拿到一个全场都看得见的假身份，善良阵营能直接反推恶魔。真人主持人在
    魔典页换角色走的是同一条路，所以修在 set_character 里，不是修在测试脚手架里。
    """
    g = lobby(8, mode="human")
    g.start()
    R = g.edition
    demon = next(p for p in g.seated() if R.type_of(p.role) == "demon")
    bluffs = list(g.estate["bluffs"])
    assert bluffs, "发牌应该给恶魔三个伪装"
    # 把伪装里的第一个角色换上桌
    victim = next(p for p in g.seated() if p.role != demon.role)
    g.set_character(victim.id, bluffs[0])
    after = g.estate["bluffs"]
    in_play = {p.role for p in g.seated()} | {p.shown for p in g.seated()}
    assert not (set(after) & in_play), f"伪装里仍有在场角色：{after} vs {in_play}"
    assert len(after) == len(bluffs), "换完之后伪装数量不该变"
    # 本来就是干净的局，不能因为这次修复被动到
    g2 = lobby(8, mode="human")
    g2.start()
    before = list(g2.estate["bluffs"])
    g2.set_character(g2.seated()[0].id, g2.seated()[0].role)     # 换成自己，等于没换
    assert g2.estate["bluffs"] == before


def test_set_character_moves_the_alignment_with_the_role():
    """在魔典里换角色，本来对得上的阵营必须跟着新角色走；能力特意留下的不跟。

    官方《重要细节·二·阵营与角色》：「角色与阵营这两个状态之间是相对独立的……麻脸巫婆将
    善良的杂耍艺人变成了女巫，这位女巫仍然属于善良阵营。」——换角色本身不换阵营，那条由
    rules.become(keep_alignment=True) 落实（麻脸巫婆造善良恶魔、方古侵染外来者）。
    set_character 原来只改 role/shown，alignment 留在原角色上：把一个镇民换成小恶魔，
    就得到一个 alignment=good 的恶魔——魔典页显示「小恶魔 · 善良」，而 UI 上没有单独翻
    阵营的开关，主持人既看不见也改不回来；邪恶阵营也凭空少了一个人。
    """
    g = lobby(9, mode="human")
    g.start()
    R = g.edition
    townsfolk = next(p for p in g.seated() if R.roles[p.role].type == "townsfolk")
    assert R.alignment(townsfolk) == "good"
    g.set_character(townsfolk.id, "imp")
    assert townsfolk.role == "imp"
    assert R.alignment(townsfolk) == "evil", \
        f"换成了小恶魔，阵营却还是 {R.alignment(townsfolk)}"
    # 换回镇民，阵营跟着回来
    g.set_character(townsfolk.id, "washerwoman")
    assert R.alignment(townsfolk) == "good"

    # 反过来：爪牙被换成镇民，也不能留在邪恶阵营
    g2 = lobby(9, mode="human")
    g2.start()
    R2 = g2.edition
    minion = next(p for p in g2.seated() if R2.roles[p.role].type == "minion")
    g2.set_character(minion.id, "chef")
    assert R2.alignment(minion) == "good"

    # 重选同一个角色不能动 alignment：麻脸巫婆造出来的「善良的恶魔」靠这个活着
    # （官方麻脸巫婆：「你可能需要倒置角色标记，表示玩家阵营与该角色原本阵营相反」）
    g3 = lobby(9, mode="human")
    g3.start()
    R3 = g3.edition
    demon = next(p for p in g3.seated() if R3.type_of(p.role) == "demon")
    g3.set_character(demon.id, "poisoner")          # 爪牙位 → 投毒者，仍是邪恶
    assert R3.alignment(demon) == "evil"
    g3.set_character(demon.id, "imp")               # 再换成小恶魔，仍是邪恶
    assert R3.alignment(demon) == "evil"
    g3.edition.become(g3, demon, "imp", keep_alignment=False)   # 官方路径：阵营按新角色
    assert R3.alignment(demon) == "evil"

    # 能力造出来的「阵营和角色不一致」不能被 set_character 抹掉。官方《重要细节·二·阵营与角色》：
    # 「角色与阵营这两个状态之间是相对独立的……麻脸巫婆将善良的杂耍艺人变成了女巫，这位
    # 女巫仍然属于善良阵营。」所以这里不是无条件跟着新角色走，而是「本来对得上才跟着走」：
    # become(keep_alignment=True) 留下的善良恶魔，主持人再动它的角色也还是善良。
    g4 = lobby(9, mode="human")
    g4.start()
    R4 = g4.edition
    seat = next(p for p in g4.seated() if R4.roles[p.role].type == "townsfolk")
    # 官方能力路径：善良镇民被麻脸巫婆变成小恶魔，阵营留住善良（role 和 alignment 自此不一致）
    R4.become(g4, seat, "imp", keep_alignment=True)
    assert seat.role == "imp" and R4.alignment(seat) == "good"
    g4.set_character(seat.id, "poisoner")            # 主持人改角色：阵营不动
    assert seat.role == "poisoner"
    assert R4.alignment(seat) == "good", \
        f"能力留下的善良阵营被 set_character 抹成了 {R4.alignment(seat)}"
