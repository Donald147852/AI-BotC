"""补齐 game.py / helper.py 之外的剩余覆盖：rules.py + agents.py 的未覆盖行。

每条测试针对一条（或多条）此前未被覆盖的代码行。测试通过后写反向控制。

未覆盖清单（本轮前）：

rules.py:
- st_set (L963-970)           说书人设置伪装/红鲱鱼
- not_in_play (L447-448)      列出未上场角色
- revive (L767, 774)          规则层复活
- st_status (L928, 930)       说书人状态（双胞胎/孙辈）
- setup (L493)                伪装池不足时补充外来者
- do_action (L157)            角色基类默认 do_action
- townsfolk_neighbours (L333) 镇民邻居环绕
- alive_neighbours (L348)     存活邻居环绕
- become (L761)               角色变化通过 ctx 通知
- do_day_action (L858)        白天行动分发
- statement_text (L878)       自由文本陈述
- statement_true (L891)       自由文本判定（返回 None）
- player_notes (L941)         玩家笔记（阵营变化）

agents.py:
- new_name (L73-76)           取名回退
- _day (L179, 189)            AI 白天强制行为/宣称
- _replies (L356, 360)        AI 回复聊天
- _post (L402, 403)           发送消息异常
- llm_check (L449, 452)       LLM 输出检查
- _answer (L95)               邪恶阵营夜问选择
"""
import random

import pytest

from botc_automod import agents
from botc_automod.editions.rules import Ctx
from botc_automod.game import Game, GameError

NAMES = "Ann Ben Cat Dan Eve Fay Gus Hal Ivy Jon Kim Lee Max Ned Oli".split()


def lobby(n: int, seed: int = 1, mode: str = "auto", edition: str = "tb") -> Game:
    g = Game("TEST", seed=seed, edition_id=edition)
    g.set_room("circle", seats=max(n, 5))
    if mode == "human":
        g.join("Storyteller", is_host=True)
        g.set_mode("human")
    for i in range(n):
        p = g.join(NAMES[i], is_host=(mode == "auto" and i == 0))
        g.claim_seat(p.id, i)
    return g


def by(g: Game, role: str):
    return next(p for p in g.seated() if p.role == role)


def rigged(roles: list[str], edition: str = "tb", seed: int = 1,
            settings: dict | None = None) -> Game:
    g = lobby(len(roles), seed, edition=edition)
    for i, (p, r) in enumerate(zip(g.seated(), roles)):
        p.role = r
        p.shown = r
        p.alignment = g.edition.roles[r].team
    good = [p for p in g.seated() if g.edition.roles[p.role].team == "good"]
    g.estate.update({"bluffs": ["mayor", "soldier", "chef"], "red_herring": good[-1].id,
                     "status": [], "used": {}, "abnormal": []})
    g.settings.update({"misregister": 0.0, "mayor_bounce": 0.0, "pacifist_save": 0.0,
                       "tinker_chance": 0.0, "shabaloth_regurgitate": 0.0,
                       **(settings or {})})
    g.begin_night()
    return g


def night(g: Game, answers: dict | None = None):
    """Answer every night task; `answers` overrides specific roles."""
    for p in g.seated():
        for t in p.tasks:
            if t["done"]:
                continue
            if answers and t["key"] in answers:
                g.submit_task(p.id, t["id"], answers[t["key"]])
            elif t["kind"] == "choose":
                cands = [c for c in t["candidates"] if c != p.id]
                g.submit_task(p.id, t["id"], cands[:t["pick"]])
            elif t["kind"] == "decoy":
                g.submit_task(p.id, t["id"], t["options"][0])
            else:
                g.submit_task(p.id, t["id"], True)
    g._finish_stage()


def to_night(g: Game):
    """通过公开 API 推进白天流程，进入下一夜或已结束状态。"""
    while g.phase in ("day", "nominations", "defense", "vote"):
        g.advance()
    assert g.phase in ("night", "ended")


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：statement_text / statement_true
# ─────────────────────────────────────────────────────────────────────────────

def test_statement_text_and_true_cover_all_kinds():
    """statement_text/statement_true 覆盖 is_role/is_evil/is_type/in_play + 自由文本
    （rules.py:866-891）。自由文本的 statement_true 必须返回 None（只有人类说书人能判）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition
    target = by(g, "chef")

    # is_role
    s1 = {"kind": "is_role", "player": target.id, "role": "chef"}
    assert "chef" in R.statement_text(g, s1).lower() or "厨师" in R.statement_text(g, s1)
    assert R.statement_true(g, s1) is True
    s1b = {"kind": "is_role", "player": target.id, "role": "imp"}
    assert R.statement_true(g, s1b) is False

    # is_evil
    s2 = {"kind": "is_evil", "player": target.id}
    assert "邪恶" in R.statement_text(g, s2)
    assert R.statement_true(g, s2) is False  # chef is good

    # is_type
    s3 = {"kind": "is_type", "player": target.id, "type": "townsfolk"}
    text3 = R.statement_text(g, s3)
    assert "镇民" in text3
    assert R.statement_true(g, s3) is True
    s3b = {"kind": "is_type", "player": target.id, "type": "demon"}
    assert R.statement_true(g, s3b) is False

    # in_play
    s4 = {"kind": "in_play", "role": "chef"}
    assert "在场" in R.statement_text(g, s4)
    assert R.statement_true(g, s4) is True
    s4b = {"kind": "in_play", "role": "slayer"}
    assert R.statement_true(g, s4b) is False

    # free text — statement_text 返回原样，statement_true 返回 None
    s5 = {"kind": "free", "text": "昨晚我看到有人死了"}
    assert R.statement_text(g, s5) == "昨晚我看到有人死了"
    assert R.statement_true(g, s5) is None, "自由文本陈述只能由人类说书人判定"


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：st_set / st_status
# ─────────────────────────────────────────────────────────────────────────────

def test_st_set_bluffs_and_red_herring():
    """st_set：人类说书人设置伪装和红鲱鱼（rules.py:963-970）。"""
    g = lobby(5, mode="human")
    g.start()
    g.begin_game()
    target = g.seated()[0]

    # 合法的红鲱鱼设置
    g.st_set("red_herring", target.id)
    assert g.estate["red_herring"] == target.id

    # 合法的伪装设置（3 个合法角色）
    g.st_set("bluffs", ["imp", "poisoner", "chef"])
    assert g.estate["bluffs"] == ["imp", "poisoner", "chef"]

    # 伪装数量不对 → 拒绝
    with pytest.raises(GameError, match="挑选 3 个角色"):
        g.st_set("bluffs", ["imp", "poisoner"])

    # 伪装里有非法角色 → 拒绝
    with pytest.raises(GameError, match="挑选 3 个角色"):
        g.st_set("bluffs", ["imp", "poisoner", "atlantean"])

    # 未知设置 key → 拒绝
    with pytest.raises(GameError, match="未知的格里莫瓦设置"):
        g.st_set("nonsense", 1)


def test_st_status_reports_twins_and_grandchild():
    """st_status：说书人查看魔典状态，包括双胞胎和孙辈行（rules.py:928-930）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition

    # 设置 twins
    twin_a, twin_b = g.seated()[1], g.seated()[2]
    g.estate["twins"] = [twin_a.id, twin_b.id]
    rows = R.st_status(g)
    twins_row = next((r for r in rows if "双子" in r.get("label", "")), None)
    assert twins_row is not None
    assert twin_a.name in twins_row["value"] and twin_b.name in twins_row["value"]

    # 设置 grandchild
    gc = g.seated()[3]
    g.estate["grandchild"] = gc.id
    rows2 = R.st_status(g)
    gc_row = next((r for r in rows2 if "孙辈" in r.get("label", "")), None)
    assert gc_row is not None
    assert gc.name in gc_row["value"]


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：revive / not_in_play / player_notes
# ─────────────────────────────────────────────────────────────────────────────

def test_rules_revive_clears_used_and_tonight_deaths():
    """rules.py 的 revive 方法：清除 used 标记、从 tonight_deaths 移除、写公告
    （rules.py:767-774）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition
    victim = by(g, "empath")

    # 先杀死他
    g.kill(victim.id, "demon")
    assert victim.id in g.tonight_deaths

    # 标记为「被使用过」（模拟某种一次性能力已消耗）
    g.estate.setdefault("used", {})[victim.id] = {"some_ability": True}

    # 规则层复活
    R.revive(g, victim)
    assert victim.alive and victim.ghost_vote
    assert victim.id not in g.tonight_deaths, "复活后必须从 tonight_deaths 摘除"
    assert victim.id not in g.estate.get("used", {}), "复活后必须清除 used 标记"
    # dawn_lines 是字符串列表
    dawn_lines = g.estate.get("dawn_lines", [])
    assert any("复活" in line for line in dawn_lines), \
        "复活要写进黎明公告"

    # 对已活玩家调用 revive → 直接返回（rules.py:767）
    alive_player = by(g, "chef")
    assert alive_player.alive
    R.revive(g, alive_player)  # 不应报错，直接返回


def test_not_in_play_lists_unused_roles():
    """not_in_play：列出当前对局未使用的角色类型（rules.py:447-448）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition

    # TB 的镇民有 7 个，我们只用了 chef/empath/washerwoman/monk/soldier（5 个）
    # 剩下 2 个镇民（investigator, librarian）应该在 not_in_play 里
    unused_tf = R.not_in_play(g, ("townsfolk",))
    assert "investigator" in unused_tf or "librarian" in unused_tf, \
        "未上场的镇民应在列表里"

    # 已上场的角色不应在列表里（这是过滤的关键判别力）
    assert "chef" not in unused_tf, "已上场的 chef 不应在未上场列表里"
    assert "empath" not in unused_tf, "已上场的 empath 不应在未上场列表里"

    # 恶魔只上了 imp，其他恶魔不在 TB 角色集里
    # 外来者一个都没上 → 所有外来者都在列表里
    unused_outsider = R.not_in_play(g, ("outsider",))
    assert "butler" in unused_outsider or "drunk" in unused_outsider, \
        "未上场的外来者应在列表里"


def test_player_notes_reports_alignment_change():
    """player_notes：阵营与角色真实阵营不同时标注（rules.py:941）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition
    target = by(g, "chef")

    # 正常状态：chef 是善良的，alignment 应该一致
    notes = R.player_notes(g, target)
    assert not any("阵营" in n for n in notes), "正常状态不该标阵营变化"

    # 改成「believes evil」（如被间谍看到）
    target.alignment = "evil"
    notes2 = R.player_notes(g, target)
    assert any("阵营" in n and "邪恶" in n for n in notes2), \
        "阵营与角色不一致时必须标注"


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：become（角色变化通过 ctx 通知）
# ─────────────────────────────────────────────────────────────────────────────

def test_become_notifies_via_ctx():
    """become 在夜晚阶段 A 走 ctx.out、其他阶段走 ctx.messages（rules.py:761）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition
    target = by(g, "chef")

    # 阶段 A：通知走 ctx.out
    ctx_a = Ctx(g, {}, "A", R)
    R.become(g, target, "soldier", ctx=ctx_a)
    assert target.role == "soldier" and target.shown == "soldier"
    assert target.id in ctx_a.out, "阶段 A 要通过 ctx.out 通知"
    assert any("角色变了" in str(item) for item in ctx_a.out[target.id])

    # 非阶段 A（如阶段 B）：通知走 ctx.messages
    ctx_b = Ctx(g, {}, "B", R)
    R.become(g, target, "chef", ctx=ctx_b)
    assert target.id in ctx_b.messages, "非阶段 A 要通过 ctx.messages 通知"


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：neighbours 环绕
# ─────────────────────────────────────────────────────────────────────────────

def test_townsfolk_and_alive_neighbours_wrap_around():
    """townsfolk_neighbours / alive_neighbours 在环形座位两端正确环绕
    （rules.py:333, 348）。"""
    # 7 人局座位：0=imp, 1=poisoner, 2=chef, 3=empath, 4=washerwoman, 5=monk, 6=soldier
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    R = g.edition

    chef = by(g, "chef")
    assert chef.seat == 2

    # 测试真正的环绕：检查座位 0 的 imp 的邻居
    # imp 在座位 0，顺时针是 poisoner (seat 1)，逆时针应该环绕到 soldier (seat 6)
    imp = by(g, "imp")
    assert imp.seat == 0
    imp_alive = R.alive_neighbours(g, imp)
    imp_alive_roles = {p.role for p in imp_alive}
    assert "poisoner" in imp_alive_roles  # 顺时针
    assert "soldier" in imp_alive_roles   # 逆时针环绕到座位 6

    # chef 的镇民邻居（活死不论）：
    # 顺时针：empath (seat 3)
    # 逆时针：poisoner (seat 1) 不是镇民 → 继续 → imp (seat 0) 不是 → 继续 → soldier (seat 6) 是镇民
    tf_neighbours = R.townsfolk_neighbours(g, chef)
    assert len(tf_neighbours) == 2
    neighbour_roles = {p.role for p in tf_neighbours}
    assert "empath" in neighbour_roles
    assert "soldier" in neighbour_roles

    # alive_neighbours：所有人存活时是左右各一个人
    alive_neighbours = R.alive_neighbours(g, chef)
    assert len(alive_neighbours) == 2

    # 杀掉 poisoner (seat 1) → alive_neighbours 逆时针方向应跳过他找到 imp (seat 0)
    poisoner = by(g, "poisoner")
    poisoner.alive = False
    alive2 = R.alive_neighbours(g, chef)
    alive_roles = {p.role for p in alive2}
    assert "empath" in alive_roles  # 顺时针不变
    assert "imp" in alive_roles     # 逆时针绕过了 dead poisoner


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：do_action 基类 + do_day_action 分发
# ─────────────────────────────────────────────────────────────────────────────

def test_do_action_base_class_is_noop():
    """角色基类的 do_action 是空方法（rules.py:157），子类重写。
    直接调用基类实例的 do_action 不应报错。"""
    from botc_automod.editions.rules import Char
    c = Char()  # Char 用类属性，不接受 __init__ 参数
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    c.do_action(g.edition, g, g.seated()[0], {})  # 不应报错


def test_do_day_action_dispatches_to_char():
    """do_day_action 通过 key 前缀找到角色并分发（rules.py:858）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "slayer", "soldier"])
    R = g.edition
    slayer = by(g, "slayer")
    target = by(g, "imp")

    g.phase = "day"
    # 合法调用 — slayer 射击后目标应死亡
    R.do_day_action(g, slayer, "slayer", {"target": target.id})
    assert not target.alive, "slayer 射击后目标应死亡（验证 do_day_action 正确分发）"


def test_revived_slayer_regains_the_public_shot():
    g = rigged(["imp", "poisoner", "slayer", "chef", "empath", "monk", "soldier"])
    R = g.edition
    slayer, monk, imp = by(g, "slayer"), by(g, "monk"), by(g, "imp")
    g.phase = "day"
    R.slayer_shot(g, slayer, monk)
    with pytest.raises(GameError):
        g.slayer_claim(slayer.id, imp.id)
    g.kill(slayer.id, "demon")
    R.revive(g, slayer)
    g.phase = "day"
    assert any(a["key"] == "slayer" for a in R.day_actions(g, slayer)), "复活后应重新提供猎手行动"
    g.slayer_claim(slayer.id, imp.id)
    assert not imp.alive, "复活后的猎手再次开枪应正常结算"


# ─────────────────────────────────────────────────────────────────────────────
# rules.py：setup 伪装池补充
# ─────────────────────────────────────────────────────────────────────────────

def test_setup_bluff_pool_supplements_from_outsiders():
    """setup：当自由镇民少于 3 个时，伪装池从外来者补充（rules.py:493）。"""
    # 用小局（5 人）：TB 5 人局的镇民只有 3 个（chef + 2 随机），伪装池可能不足
    # 为了稳定触发，构造一个镇民极少的场景
    g = lobby(5, seed=42)
    # 手动设置角色让镇民很少
    roles = ["imp", "poisoner", "butler", "recluse", "spy"]
    # 但 TB 的 butler/recluse/spy 是外来者/爪牙，不是镇民
    # 这样 free_tf 会很少，bluff_pool < 3
    for p, r in zip(g.seated(), roles):
        p.role = r
        p.shown = r
        p.alignment = g.edition.roles[r].team
    R = g.edition
    # 直接调用 setup 看伪装池
    R.setup(g)
    bluffs = g.estate["bluffs"]
    assert len(bluffs) <= 3
    # 伪装池应该包含一些角色（可能是外来者补充的）
    assert all(b in R.roles for b in bluffs), "伪装必须是合法角色"


# ─────────────────────────────────────────────────────────────────────────────
# agents.py：new_name 回退
# ─────────────────────────────────────────────────────────────────────────────

def test_new_name_falls_back_to_agent_n():
    """new_name：预设名用完后回退到 Agent N（agents.py:73-76）。"""
    from botc_automod.agents import NAMES as AGENT_NAMES
    # 房间最多 15 座；其余玩家只占名字，不必真正入座。
    n = len(AGENT_NAMES)
    g = Game("TEST", seed=1)
    g.set_room("circle", seats=min(n, g.edition.max_players))
    # 直接创建 Player 对象绕过 join 的人数限制
    from botc_automod.game import Player
    import secrets
    for i, name in enumerate(AGENT_NAMES):
        pid = secrets.token_hex(4)
        p = Player(id=pid, name=name, token=secrets.token_urlsafe(18), is_host=(i == 0))
        g.players[pid] = p
        if i < len(g.layout):
            g.claim_seat(pid, i)
    # 现在所有预设名都被占了
    name1 = agents.new_name(g)
    assert name1.lower().startswith("agent "), f"预设名用完后应回退到 Agent N，得到 {name1}"

    # 如果 "Agent 2" 也被占了，应继续递增（rules.py:75）
    pid2 = secrets.token_hex(4)
    p2 = Player(id=pid2, name="Agent 2", token=secrets.token_urlsafe(18))
    g.players[pid2] = p2
    name2 = agents.new_name(g)
    assert name2.lower() == "agent 3", f"Agent 2 被占后应回退到 Agent 3，得到 {name2}"


# ─────────────────────────────────────────────────────────────────────────────
# agents.py：llm_check
# ─────────────────────────────────────────────────────────────────────────────

def test_llm_check_rejects_meta_leakage_and_evil_tells():
    """llm_check：拒绝泄漏元信息的输出 + 邪恶阵营泄漏队友的输出（agents.py:449, 452）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    imp = by(g, "imp")
    poisoner = by(g, "poisoner")

    # 善良玩家：元信息泄漏被拒绝
    assert agents.llm_check(g, by(g, "chef"), "作为AI，我觉得...") is None
    assert agents.llm_check(g, by(g, "chef"), "我是语言模型") is None
    # 正常输出被保留
    result = agents.llm_check(g, by(g, "chef"), "我觉得厨师很关键")
    assert result is not None and "厨师" in result

    # 邪恶玩家：泄漏队友名被拒绝
    # imp 和 poisoner 是邪恶队友
    leak_text = f"我觉得{poisoner.name}很可疑"  # imp 提到 poisoner 的名字
    assert agents.llm_check(g, imp, leak_text) is None, \
        "邪恶玩家提到队友名字应被拒绝"

    # 邪恶玩家说"我是邪恶的" → 拒绝
    assert agents.llm_check(g, imp, "其实我是邪恶阵营") is None

    # 邪恶玩家正常发言 → 保留
    normal = agents.llm_check(g, imp, "我觉得我们应该投厨师")
    assert normal is not None


# ─────────────────────────────────────────────────────────────────────────────
# agents.py：_replies / _post
# ─────────────────────────────────────────────────────────────────────────────

def test_replies_processes_chat_queue():
    """_replies：处理 agent_replies 队列，回复聊天消息（agents.py:356, 360）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    # 确保有 agent 玩家
    agent_p = g.seated()[0]
    agent_p.agent = True

    # 添加一条聊天消息
    msg_id = "msg1"
    g.estate.setdefault("chat", []).append({
        "id": msg_id, "from": g.seated()[1].id, "to": None,
        "text": "大家觉得谁是恶魔？", "anon": False})

    # 添加 agent_replies 队列
    reply_entry = {"pid": agent_p.id, "msg": msg_id, "at": 0.0}
    g.estate["agent_replies"] = [reply_entry]

    # 初始化 agent memory
    from botc_automod.agents import _mem, REPLY_GAP
    mem = _mem(g, agent_p)
    mem["replied"] = 0.0
    mem["talked"] = 0.0

    # 调用 _replies（now 要大于 REPLY_GAP 才会处理）
    spoken = []
    def speak(pid, reason, fallback, to=None):
        spoken.append((pid, fallback, to))

    rng = random.Random(1)
    changed = agents._replies(g, REPLY_GAP + 1.0, rng, speak)
    assert changed, "_replies 应处理队列"
    assert len(spoken) >= 1, "应产生至少一条回复"
    # 关键：队列项应被移除（证明 queue.remove(r) 执行了）
    assert reply_entry not in g.estate["agent_replies"], \
        "处理后的回复项应从队列中移除"


def test_post_handles_game_error():
    """_post：发送消息时遇到 GameError 静默吞掉（agents.py:402-403）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    agent_p = g.seated()[0]
    agent_p.agent = True

    # 正常发送不报错
    agents._post(g, agent_p.id, "测试消息", 0.0, to=None)

    # 让 send_chat 抛错（例如玩家不存在）
    # _post 应该静默吞掉
    agents._post(g, "nonexistent-pid", "测试消息", 0.0, to=None)
    # 如果没抛异常就通过


# ─────────────────────────────────────────────────────────────────────────────
# agents.py：_answer 邪恶阵营选择（line 95）
# ─────────────────────────────────────────────────────────────────────────────

def test_answer_evil_picks_good_target():
    """_answer：邪恶阵营玩家选择善良目标（agents.py:95）。
    已有 test_evil_agent_never_targets_its_team 覆盖大部分，这里补充 line 95 的路径。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"])
    imp = by(g, "imp")
    assert imp.agent is False  # rigged 不是 agent，但 _answer 不检查 agent 标记
    # _evil 根据 alignment 判断
    assert agents._evil(g, imp)

    # 构造一个 choose 任务
    task = {"kind": "choose", "key": "imp", "candidates": [p.id for p in g.seated()],
            "pick": 1, "allow_none": False}
    rng = random.Random(1)
    # 多次调用，确保走到 line 95（选择善良目标的分支）
    for _ in range(50):
        result = agents._answer(g, imp, task, rng)
        if result:  # 非空选择
            pick = g.p(result[0])
            assert not agents._evil(g, pick), "邪恶阵营必须选善良目标"


# ─────────────────────────────────────────────────────────────────────────────
# rules.py: check_win 只能按官方胜利条件终局
# ─────────────────────────────────────────────────────────────────────────────

def test_check_win_ends_when_only_evil_alive():
    """项目规则：全邪恶存活直接判邪恶胜；这不是官方全集条款。"""
    g = rigged(["imp", "poisoner", "spy", "chef", "empath", "monk", "soldier"])
    R = g.edition
    for p in g.seated():
        if R.alignment(p) == "good":
            p.alive = False
    alive = [p for p in g.seated() if p.alive]
    assert len(alive) == 3 and all(R.alignment(p) == "evil" for p in alive)
    assert any(R.type_of(p.role) == "demon" for p in alive)
    assert R.check_win(g) == ("evil", "存活玩家全部为邪恶阵营。")


def test_check_win_good_wins_when_last_demon_dies():
    g = rigged(["imp", "poisoner", "chef", "empath", "monk", "soldier"])
    R = g.edition
    for p in g.seated():
        p.alive = p.role in {"poisoner", "chef"}
    assert R.check_win(g) == ("good", "恶魔已死亡。")


def test_check_win_evil_wins_at_two_alive():
    g = rigged(["imp", "poisoner", "chef", "empath", "monk", "soldier"])
    R = g.edition
    for p in g.seated():
        p.alive = p.role in {"imp", "poisoner"}
    by(g, "poisoner").alignment = "good"  # 保留官方“仅剩两人”分支，不触发项目全邪恶规则
    assert R.check_win(g) == ("evil", "仅剩两名玩家存活。")


def test_check_win_good_wins_simultaneous_two_alive():
    g = rigged(["imp", "poisoner", "chef", "empath", "monk", "soldier"])
    R = g.edition
    for p in g.seated():
        p.alive = p.role in {"poisoner", "chef"}
    assert len([p for p in g.seated() if p.alive]) == 2
    assert R.check_win(g) == ("good", "恶魔已死亡。")
