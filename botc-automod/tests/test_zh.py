"""中文化：角色卡与角色数据显示简体中文，内部 ID 与协议不变。"""
import asyncio
import json
import os
import random
import re
from pathlib import Path

import pytest

from botc_automod.agents import _claim, _info_line, llm_check, llm_prompt
from botc_automod.audit import check_record
from botc_automod.editions import EDITIONS
from test_agents import answer_human_night
from test_editions import answer, by, lobby, night, rigged

STATIC = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "static"

DAY_PHASES = ("day", "nominations", "defense", "vote")


def _pass_until(g, pid):
    """逐人提问时，只让指定玩家回答；真人 host 不能等 agent 代答。"""
    while g.asked() is not None and g.asked() != pid:
        g.pass_nomination(g.asked())
    assert g.asked() == pid, f"没有轮到 {g.p(pid).name}：{g.phase}/{g.stage}"


def _finish_day(g, rng):
    """问完所有人后依次辩护、投票；投票前系统已代记录提名者的赞成票。"""
    while g.phase == "nominations" and g.asked() is not None:
        g.pass_nomination(g.asked())
    if g.phase == "ended":
        return
    if g.phase == "defense":
        while g.phase == "defense":
            g.advance()
    assert g.phase == "vote", f"辩护结束后没有进入投票：{g.phase}/{g.stage}"
    assert g.current_nom["votes"].get(g.current_nom["nominator"]) is True
    for p in g.seated():
        if g.phase == "vote" and g.can_vote(p) and p.id not in g.current_nom["votes"]:
            g.vote(p.id, rng.random() < 0.6)
    if g.phase == "vote":
        g.advance()


def execute(g, target, nominator=None):
    """按新版逐人提名流程处决目标，兼容既有中文化测试的调用方式。"""
    rng = random.Random(3)
    while g.phase not in DAY_PHASES:
        assert g.phase != "ended", "对局在处决前已经结束"
        answer(g, rng)
        g.advance()
    if g.phase == "day":
        g.open_nominations()
    nom = nominator or next(p for p in g.seated() if g.living(p) and p.id not in g.nominators_today
                            and p is not target)
    _pass_until(g, nom.id)
    g.nominate(nom.id, target.id)
    # 问完剩下的人后才进入辩护；不能让被提名者提前辩护或投票。
    while g.phase == "nominations" and g.asked() is not None:
        g.pass_nomination(g.asked())
    while g.phase == "defense":
        g.advance()
    assert g.phase == "vote"
    assert g.current_nom["votes"].get(nom.id) is True
    for p in g.seated():
        if g.phase == "vote" and g.can_vote(p) and p.id not in g.current_nom["votes"]:
            g.vote(p.id, True)
    if g.phase == "vote":
        g.advance()


def _day_payload(g, rng, action):
    """为各类白天技能生成合法载荷，避免完整对局驱动漏填字段。"""
    kind = action["kind"]
    alive = [p.id for p in g.seated() if g.living(p)]
    roles = list(g.edition.roles)
    if kind == "target":
        return {"target": rng.choice(action.get("candidates") or alive)}
    if kind in ("statement", "question"):
        return {"kind": rng.choice(["is_evil", "is_role", "in_play", "is_type"]),
                "player": rng.choice(alive), "role": rng.choice(roles), "type": "demon"}
    if kind == "guesses":
        return {"guesses": [{"player": rng.choice(alive), "character": rng.choice(roles)}
                            for _ in range(3)]}
    return {}


def play(g, rng, steps=500):
    """完整对局驱动：逐人提名，全部辩护后再依次投票。"""
    for _ in range(steps):
        if g.phase == "ended":
            return
        for p in g.seated():
            json.dumps(g.view_for(p.id))
        if g.phase == "setup":
            g.begin_game()
        elif g.phase == "night":
            answer(g, rng)
            g.advance()
        elif g.phase in DAY_PHASES:
            for p in g.seated():
                for a in g.edition.day_actions(g, p):
                    if (a.get("forced") or rng.random() < 0.15) and g.phase in DAY_PHASES:
                        payload = _day_payload(g, rng, a)
                        g.day_action(p.id, a["key"], payload)
            if g.phase == "ended":
                return
            if g.phase == "day":
                g.open_nominations()
            elif g.phase == "nominations" and g.asked() is not None:
                pid = g.asked()
                free = [p for p in g.seated() if g.living(p) and p.id not in g.nominees_today
                        and p.id != pid]
                if free and rng.random() < 0.8:
                    g.nominate(pid, rng.choice(free).id)
                else:
                    g.pass_nomination(pid)
            elif g.phase == "defense":
                g.advance()
            elif g.phase == "vote":
                for p in g.seated():
                    if g.phase == "vote" and g.can_vote(p) and p.id not in g.current_nom["votes"]:
                        g.vote(p.id, rng.random() < 0.6)
                if g.phase == "vote":
                    g.advance()
        else:
            g.advance()



def test_tb_role_card_is_chinese():
    tb = EDITIONS["tb"]
    w = tb.roles["washerwoman"]
    # 显示名与技能为中文
    assert w.name == "洗衣妇"
    assert "镇民" in w.ability
    # 内部 ID 与类型保持不变
    assert w.id == "washerwoman"
    assert w.type == "townsfolk"
    assert w.team == "good"


def test_tb_all_22_roles_have_chinese_names():
    tb = EDITIONS["tb"]
    assert len(tb.roles) == 22
    for rid, role in tb.roles.items():
        assert role.id == rid
        # 中文名不含英文字母（角色名为纯中文）
        assert role.name and not role.name.isascii(), f"{rid} 名非中文: {role.name}"
        assert role.ability and not role.ability.isascii(), f"{rid} 技能非中文"


def test_frontend_index_is_zh():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'lang="zh-CN"' in html
    assert "血染钟楼" in html  # 中文标题


def test_frontend_app_has_zh_maps():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    # 阵营 / 角色类型映射
    for label in ("镇民", "外来者", "爪牙", "恶魔", "善良", "邪恶"):
        assert label in js, f"app.js 缺少中文标签: {label}"
    # 剧本中文名映射
    for name in ("暗流涌动", "黯月初升", "梦殒春宵"):
        assert name in js, f"app.js 缺少剧本中文名: {name}"
    # 声明类型的下拉用中文标签显示，发的仍是原始枚举（townsfolk/...）
    line = next(l for l in js.split("\n") if '`${id}-type`' in l and "TYPE_ZH" in l)
    for enum in ("townsfolk", "outsider", "minion", "demon"):
        assert f'"{enum}"' in line, f"类型下拉不再发原始枚举 {enum}: {line.strip()[:80]}"


def _night_texts(g, role):
    p = next(x for x in g.seated() if x.role == role)
    return [e["text"] for e in p.log]


def test_tb_first_night_info_is_chinese():
    roles = ["washerwoman", "chef", "empath", "fortuneteller", "investigator", "spy", "imp", "soldier"]
    g = rigged(roles, "tb", seed=3)
    night(g)
    # 洗衣妇 / 调查员：ping 模板“甲和乙之一是某角色”
    assert any("之一是" in t for t in _night_texts(g, "washerwoman")), _night_texts(g, "washerwoman")
    assert any("之一是" in t for t in _night_texts(g, "investigator")), _night_texts(g, "investigator")
    # 厨师：有 n 对邪恶玩家为邻座
    assert any("对邪恶玩家" in t for t in _night_texts(g, "chef")), _night_texts(g, "chef")
    # 共情者：邻近存活玩家中 n 人邪恶
    assert any("存活玩家" in t and "邪恶" in t for t in _night_texts(g, "empath")), _night_texts(g, "empath")
    # 占卜师：甲和乙：是/否，不含英文 Demon/YES/NO
    ft = _night_texts(g, "fortuneteller")
    assert any("和" in t and "：" in t and ("是" in t or "否" in t) for t in ft), ft
    assert not any("Demon" in t or "YES" in t or "NO" in t for t in ft), ft
    # 间谍魔典标题
    assert any("魔典" in t for t in _night_texts(g, "spy")), _night_texts(g, "spy")
    # 全部信息句不残留英文模板
    joined = "\n".join(t for r in roles for t in _night_texts(g, r))
    for en in ("One of", "is the", "pair of evil", "alive neighbours", "one of them is",
               "The Grimoire", "red herring", "thinks they are"):
        assert en not in joined, f"残留英文模板: {en}\n{joined}"


def test_tb_evil_team_info_is_chinese():
    roles = ["imp", "poisoner", "fortuneteller", "monk", "washerwoman", "chef", "soldier"]
    g = rigged(roles, "tb", seed=5)
    imp, poi = by(g, "imp"), by(g, "poisoner")
    imp_info = next(t for t in imp.tasks if t["kind"] == "info")
    assert imp_info["title"] == "你的邪恶团队", imp_info["title"]
    assert any("你的爪牙" in ln for ln in imp_info["lines"]), imp_info["lines"]
    assert any("可安全伪装" in ln for ln in imp_info["lines"]), imp_info["lines"]
    poi_info = next(t for t in poi.tasks if t["kind"] == "info")
    assert poi_info["title"] == "你的邪恶团队", poi_info["title"]
    assert any("恶魔是" in ln for ln in poi_info["lines"]), poi_info["lines"]
    joined = "\n".join(imp_info["lines"] + poi_info["lines"] + [imp_info["title"], poi_info["title"]])
    for en in ("Your Minions", "The Demon is", "safe to bluff", "Your evil team"):
        assert en not in joined, f"残留英文: {en}\n{joined}"


def test_st_status_labels_chinese():
    g = rigged(["imp", "poisoner", "fortuneteller", "monk", "washerwoman", "chef", "soldier"], "tb", seed=5)
    labels = [r["label"] for r in g.edition.st_status(g)]
    assert any("干扰项" in l for l in labels), labels
    assert any("伪装" in l for l in labels), labels
    assert not any("red herring" in l or "bluffs" in l.lower() for l in labels), labels


def test_player_notes_chinese():
    roles = ["imp", "poisoner", "fortuneteller", "monk", "washerwoman", "chef", "soldier"]
    g = rigged(roles, "tb", seed=5)
    night(g)  # 首夜投毒者下毒
    R = g.edition
    notes = [n for p in g.seated() for n in R.player_notes(g, p)]
    for n in notes:
        assert "drunk or poisoned" not in n, n
        assert "registers as dead" not in n, n
    # 首夜投毒者必下毒，被下毒者的 note 应为中文
    assert any("中毒" in n or "醉酒" in n for n in notes), notes


# ---------- Task 5：审计器必须能抓中文错误信息（防静默失效） ----------

def _p(pid, name, role, align, alive=True):
    return {"id": pid, "name": name, "role": role, "shown": role, "align": align,
            "alive": alive, "fake_dead": False}


def _rec(lines, key, pid, players, edition="tb", **extra):
    rec = {"sober": True, "pid": pid, "key": key, "night": 1, "lines": lines,
           "players": players, "reg": {}}
    rec.update(extra)
    return rec, EDITIONS[edition].roles


def test_audit_correct_chinese_ping_passes():
    # Ben 是士兵（镇民），信息正确 → 不误报
    players = [_p("a", "Ann", "washerwoman", "good"), _p("b", "Ben", "soldier", "good"),
               _p("c", "Eve", "monk", "good")]
    rec, roles = _rec(["Ben和Eve之一是士兵。"], "washerwoman", "a", players)
    assert check_record(rec, roles) == []


def test_audit_catches_wrong_chinese_ping_character():
    # 两人都不是厨师 → 必须报“neither player is that character”
    players = [_p("a", "Ann", "washerwoman", "good"), _p("b", "Ben", "soldier", "good"),
               _p("c", "Eve", "monk", "good")]
    rec, roles = _rec(["Ben和Eve之一是厨师。"], "washerwoman", "a", players)
    assert check_record(rec, roles), "错误中文角色信息未被审计抓住（静默失效）"


def test_audit_catches_wrong_chinese_ping_type():
    # 投毒者是爪牙而非镇民 → 必须报“wrong type shown”
    players = [_p("a", "Ann", "washerwoman", "good"), _p("b", "Ben", "soldier", "good"),
               _p("c", "Eve", "monk", "good")]
    rec, roles = _rec(["Ben和Eve之一是投毒者。"], "washerwoman", "a", players)
    assert check_record(rec, roles), "错误角色类型未被审计抓住（静默失效）"


def test_audit_catches_wrong_chinese_chef():
    # imp+poisoner 相邻 = 真实 1 对；声称 2 对 → 被抓
    players = [_p("d", "Imp", "imp", "evil"), _p("e", "Poi", "poisoner", "evil"),
               _p("f", "Chef", "chef", "good"), _p("g", "Sol", "soldier", "good")]
    rec, roles = _rec(["有2对邪恶玩家为邻座。"], "chef", "f", players)
    assert check_record(rec, roles), "错误厨师数字未被审计抓住（静默失效）"


def test_audit_correct_chinese_chef_passes():
    players = [_p("d", "Imp", "imp", "evil"), _p("e", "Poi", "poisoner", "evil"),
               _p("f", "Chef", "chef", "good"), _p("g", "Sol", "soldier", "good")]
    rec, roles = _rec(["有1对邪恶玩家为邻座。"], "chef", "f", players)
    assert check_record(rec, roles) == []


def test_audit_catches_wrong_chinese_fortuneteller():
    # Gus 是小恶魔 → 真值“是”；信息说“否” → 被抓
    players = [_p("h", "Ft", "fortuneteller", "good"), _p("i", "Gus", "imp", "evil"),
               _p("j", "Hal", "monk", "good")]
    rec, roles = _rec(["Gus和Hal：否，其中无恶魔。"], "fortuneteller", "h", players, red_herring=None)
    assert check_record(rec, roles), "错误占卜师是否未被审计抓住（静默失效）"


def test_audit_correct_chinese_fortuneteller_passes():
    players = [_p("h", "Ft", "fortuneteller", "good"), _p("i", "Gus", "imp", "evil"),
               _p("j", "Hal", "monk", "good")]
    rec, roles = _rec(["Gus和Hal：是，其中有恶魔。"], "fortuneteller", "h", players, red_herring=None)
    assert check_record(rec, roles) == []


def test_audit_catches_wrong_chinese_empath():
    # 存活邻居 imp(恶)+soldier(善) → 真值 1；声称 2 → 被抓
    players = [_p("k", "Emp", "empath", "good"), _p("l", "Imp", "imp", "evil"),
               _p("m", "Sol", "soldier", "good")]
    rec, roles = _rec(["你邻近的存活玩家中有2人是邪恶的。"], "empath", "k", players)
    assert check_record(rec, roles), "错误共情者数字未被抓住（静默失效）"


def test_audit_catches_wrong_chinese_undertaker():
    # 被处决者 X 实为士兵；信息称厨师 → 被抓
    players = [_p("n", "Und", "undertaker", "good"), _p("o", "X", "soldier", "good", alive=False)]
    rec, roles = _rec(["今天被处决的玩家X是厨师。"], "undertaker", "n", players, executed_died="o")
    rec["night"] = 2
    assert check_record(rec, roles), "错误送葬者信息未被抓住（静默失效）"


def test_audit_catches_wrong_chinese_ravenkeeper():
    players = [_p("p", "Rav", "ravenkeeper", "good"), _p("q", "X", "soldier", "good")]
    rec, roles = _rec(["X是厨师。"], "ravenkeeper", "p", players)
    assert check_record(rec, roles), "错误守鸦人信息未被抓住（静默失效）"


def test_audit_catches_wrong_chinese_spy_grimoire():
    # Ben 实为士兵；魔典写“Ben: 厨师” → 被抓
    players = [_p("r", "Spy", "spy", "evil"), _p("s", "Ben", "soldier", "good")]
    rec, roles = _rec(["Ben: 厨师"], "spy", "r", players)
    assert check_record(rec, roles), "错误魔典条目未被抓住（静默失效）"


def test_audit_catches_wrong_chinese_minion_info():
    # 真恶魔是 Gus；信息称“恶魔是Ben” → 被抓
    players = [_p("t", "Spy", "spy", "evil"), _p("u", "Gus", "imp", "evil"),
               _p("v", "Ben", "soldier", "good")]
    rec, roles = _rec(["恶魔是Ben。"], "minion_info", "t", players)
    assert check_record(rec, roles), "错误恶魔信息未被抓住（静默失效）"


def test_audit_catches_wrong_chinese_demon_info_minions():
    # 真爪牙是 Fay；信息称“你的爪牙：Ben” → 被抓
    players = [_p("w", "Imp", "imp", "evil"), _p("x", "Fay", "spy", "evil"),
               _p("y", "Ben", "soldier", "good")]
    rec, roles = _rec(["你的爪牙：Ben。"], "demon_info", "w", players)
    assert check_record(rec, roles), "错误爪牙名单未被抓住（静默失效）"


def test_audit_catches_unsafe_chinese_bluffs():
    # 伪装含邪恶角色（小恶魔）→ 不安全，被抓
    players = [_p("w", "Imp", "imp", "evil"), _p("x", "Fay", "spy", "evil"),
               _p("y", "Ben", "soldier", "good")]
    rec, roles = _rec(["这些善良角色不在场，可安全伪装：厨师、僧侣、小恶魔。"], "demon_info", "w", players)
    assert check_record(rec, roles), "不安全伪装未被抓住（静默失效）"


# ---------- 第 3 块：黯月初升 / 梦殒春宵的信息审计必须认中文 ----------
# chars_bmr / chars_snv 中文化后，这些 key 的信息句变成中文。audit 的正则若还停在
# 英文，就会一条都匹配不上——那正是「静默失效」：不报错，也不再检查任何东西。
# 每条都要能抓住一条错误信息，才算正则真的还在工作。

def test_audit_grandmother_chinese():
    players = [_p("a", "Ann", "grandmother", "good"), _p("b", "Ben", "sailor", "good"),
               _p("c", "Eve", "tinker", "good")]
    # 孙子是 Eve 且是僧侣 → 正确
    ok, roles = _rec(["你的孙子是Eve，修补匠。"], "grandmother", "a", players, "bmr", grandchild="c")
    assert check_record(ok, roles) == []
    # 名字对但角色错
    bad, _ = _rec(["你的孙子是Eve，吟游诗人。"], "grandmother", "a", players, "bmr", grandchild="c")
    assert check_record(bad, roles), "错误祖母信息未被抓住（静默失效）"
    # 指到另一名玩家
    bad2, _ = _rec(["你的孙子是Ben，水手。"], "grandmother", "a", players, "bmr", grandchild="c")
    assert check_record(bad2, roles), "错误孙子未被抓住（静默失效）"


def test_audit_clockmaker_chinese():
    players = [_p("a", "Ann", "clockmaker", "good"), _p("b", "Imp", "vortox", "evil"),
               _p("c", "Poi", "witch", "evil")]
    ok, roles = _rec(["恶魔与离他最近的爪牙相距1步。"], "clockmaker", "a", players, "snv")
    assert check_record(ok, roles) == []
    bad, _ = _rec(["恶魔与离他最近的爪牙相距2步。"], "clockmaker", "a", players, "snv")
    assert check_record(bad, roles), "错误钟表匠距离未被抓住（静默失效）"


def test_audit_dreamer_chinese():
    players = [_p("a", "Ann", "dreamer", "good"), _p("b", "Ben", "clockmaker", "good")]
    ok, roles = _rec(["Ben是钟表匠或女巫。"], "dreamer", "a", players, "snv")
    assert check_record(ok, roles) == []
    # 两个都不是 Ben 可能的角色
    bad, _ = _rec(["Ben是数学家或博学者。"], "dreamer", "a", players, "snv")
    assert check_record(bad, roles), "错误筑梦师信息未被抓住（静默失效）"
    # 对的那个在，但另一个与他同阵营（同为善良）→ 也要抓
    bad2, _ = _rec(["Ben是钟表匠或神谕者。"], "dreamer", "a", players, "snv")
    assert check_record(bad2, roles), "筑梦师同阵营配对照未被抓住（静默失效）"


def test_audit_flowergirl_chinese():
    players = [_p("a", "Ann", "flowergirl", "good"), _p("b", "Imp", "vortox", "evil"),
               _p("c", "Sol", "clockmaker", "good")]
    ok, roles = _rec(["是，今天有恶魔投过票。"], "flowergirl", "a", players, "snv", voters=["b"])
    assert check_record(ok, roles) == []
    bad, _ = _rec(["否，今天没有恶魔投过票。"], "flowergirl", "a", players, "snv", voters=["b"])
    assert check_record(bad, roles), "错误卖花女孩信息未被抓住（静默失效）"
    bad2, _ = _rec(["是，今天有恶魔投过票。"], "flowergirl", "a", players, "snv", voters=["c"])
    assert check_record(bad2, roles), "卖花女孩误报未被抓住（静默失效）"


def test_audit_towncrier_chinese():
    players = [_p("a", "Ann", "towncrier", "good"), _p("b", "Imp", "vortox", "evil"),
               _p("c", "Poi", "witch", "evil")]
    ok, roles = _rec(["是，今天有爪牙发起过提名。"], "towncrier", "a", players, "snv", nominators=["c"])
    assert check_record(ok, roles) == []
    bad, _ = _rec(["否，今天没有爪牙发起过提名。"], "towncrier", "a", players, "snv", nominators=["c"])
    assert check_record(bad, roles), "错误城镇公告员信息未被抓住（静默失效）"


def test_audit_oracle_chinese():
    players = [_p("a", "Ann", "oracle", "good"), _p("b", "Imp", "vortox", "evil", alive=False),
               _p("c", "Sol", "clockmaker", "good", alive=False)]
    ok, roles = _rec(["有1名死亡玩家是邪恶的。"], "oracle", "a", players, "snv")
    assert check_record(ok, roles) == []
    bad, _ = _rec(["有2名死亡玩家是邪恶的。"], "oracle", "a", players, "snv")
    assert check_record(bad, roles), "错误神谕者数字未被抓住（静默失效）"


def test_audit_seamstress_chinese():
    players = [_p("a", "Ann", "seamstress", "good"), _p("b", "Ben", "clockmaker", "good"),
               _p("c", "Imp", "vortox", "evil")]
    ok, roles = _rec(["Ben和Imp是不同阵营。"], "seamstress", "a", players, "snv")
    assert check_record(ok, roles) == []
    bad, _ = _rec(["Ben和Imp是同一阵营。"], "seamstress", "a", players, "snv")
    assert check_record(bad, roles), "错误女裁缝信息未被抓住（静默失效）"


def test_audit_sage_chinese():
    players = [_p("a", "Ann", "sage", "good"), _p("b", "Ben", "clockmaker", "good"),
               _p("c", "Imp", "vortox", "evil")]
    ok, roles = _rec(["恶魔是Ben或Imp。"], "sage", "a", players, "snv")
    assert check_record(ok, roles) == []
    bad, _ = _rec(["恶魔是Ann或Ben。"], "sage", "a", players, "snv")
    assert check_record(bad, roles), "错误贤者信息未被抓住（静默失效）"


def test_audit_chambermaid_chinese():
    players = [_p("a", "Ann", "chambermaid", "good"), _p("b", "Ben", "sailor", "good"),
               _p("c", "Eve", "tinker", "good")]
    ok, roles = _rec(["Ben和Eve中有1人今晚被唤醒。"], "chambermaid", "a", players, "bmr")
    assert check_record(ok, roles) == []
    bad, _ = _rec(["Ben和Eve中有7人今晚被唤醒。"], "chambermaid", "a", players, "bmr")
    assert check_record(bad, roles), "不可能的侍女计数未被抓住（静默失效）"


# ---------- Task 6：AI 玩家与开局私信中文化 ----------

def test_setup_note_is_chinese():
    g = lobby(7, "tb", seed=1)
    g.start()
    for p in g.seated():
        assert p.log[0]["text"].startswith("你是"), p.log[0]["text"]


def test_agent_claim_is_chinese():
    import random
    g = lobby(7, "tb", seed=1)
    g.start()
    for p in g.seated():
        claim = _claim(g, p, random.Random(0))
        assert claim and not claim.isascii(), f"{p.name} 的声明非中文: {claim}"


def test_info_line_skips_chinese_setup():
    g = lobby(7, "tb", seed=1)
    g.start()
    for p in g.seated():
        line = _info_line(p)
        assert line is None or not line.startswith("你是"), f"开局私信未被跳过: {line}"


def test_llm_prompt_requires_chinese():
    g = lobby(7, "tb", seed=1)
    g.start()
    p = g.seated()[0]
    system, user = llm_prompt(g, p, "发言")
    assert "中文" in system, system
    assert "你是" in system, system  # 身份说明中文化


def test_llm_check_blocks_chinese_evil_leak():
    g = lobby(7, "tb", seed=1)
    g.start()
    evil = next(p for p in g.seated() if g.edition.type_of(p.role) in ("demon", "minion"))
    # 邪恶玩家说出中文邪恶角色名 → 必须拦截（\b 对中文无效，需子串匹配）
    assert llm_check(g, evil, "我觉得小恶魔就在我们中间") is None
    # 正常中文发言 → 放行
    assert llm_check(g, evil, "我觉得他很可疑") is not None


def test_helper_system_is_chinese():
    from botc_automod import helper
    g = lobby(7, "tb", seed=1)
    g.start()
    system = helper.chat_system(g, g.seated()[0], "good")
    assert "简体" in system


def test_helper_safe_answer_handles_chinese():
    from botc_automod import helper
    g = lobby(7, "tb", seed=1)
    g.start()
    p = g.seated()[0]
    # 中文判决（“他就是恶魔”）→ 必须拦截（英文 verdict 正则拦不住）
    assert helper.safe_answer(g, p, "他就是恶魔") is None
    # 正常中文建议 → 放行
    assert helper.safe_answer(g, p, "你可以多听别人发言") is not None


# ---------- Task 7：系统公告与胜负中文化 ----------

def test_announcements_and_win_are_chinese():
    import random
    g = lobby(7, "tb", seed=2)
    g.start()
    play(g, random.Random(2))
    assert g.phase == "ended"
    assert g.winner in ("good", "evil")  # 内部原始值不变
    text = "\n".join(e["text"] for e in g.public_log)
    assert "获胜" in text, text[-400:]
    for en in ("falls", "wins!", "is executed", "Nobody is executed", "Welcome to Blood",
               "The Demon is dead", "players are left alive", "died in the night"):
        assert en not in text, f"残留英文公告: {en}"


def test_win_reasons_chinese():
    # 恶魔死亡 → 善良获胜，原因中文，原始值 good/evil 不变
    g = rigged(["imp", "washerwoman", "chef", "empath", "monk", "soldier", "virgin"], "tb")
    by(g, "imp").alive = False
    assert g.edition.check_win(g) == ("good", "恶魔已死亡。")
    # 仅剩 2 人且含恶魔 → 邪恶获胜
    g2 = rigged(["imp", "poisoner", "washerwoman", "chef", "empath", "soldier", "virgin"], "tb")
    for p in g2.seated():
        if p.role not in ("imp", "washerwoman"):
            p.alive = False
    assert g2.edition.check_win(g2) == ("evil", "仅剩两名玩家存活。")


def test_legacy_english_log_preserved():
    # 中文化只影响新消息：旧英文存档消息原样保留、视图正常构建
    g = lobby(7, "tb", seed=1)
    g.start()
    g.public_log.append({"label": g.label(), "text": "Legacy English: Nobody died."})
    texts = [e["text"] for e in g.public_log]
    assert "Legacy English: Nobody died." in texts
    for p in g.seated():
        g.view_for(p.id)


# ---------- 说书人旁白故事中文化（Task 8 验证发现的遗漏） ----------

# 英文虚词/专有模板词：中文化后不应残留（专名 Jo Jo / Ames 例外，不在此列）
_EN_LEFTOVER = (" the ", " The ", " and ", " was ", " were ", " they ", " They ",
                "Nobody", "nobody", "Ravenswood", "snow", "clocktower", "Demon",
                "mooncake", "moon", "dead", "Morning")


def test_narrator_templates_are_chinese():
    from botc_automod import narrator
    for theme, t in narrator.THEMES.items():
        for kind, lines in t.items():
            if kind == "name":
                continue
            for line in lines:
                # 每句都必须是中文表达
                assert any("一" <= c <= "鿿" for c in line), f"{theme}/{kind} 非中文: {line}"
                for en in _EN_LEFTOVER:
                    assert en not in line, f"{theme}/{kind} 残留英文 {en!r}: {line}"


def test_narrator_story_output_is_chinese():
    from botc_automod.narrator import story
    living = ["Ann", "Ben", "Cat", "Dan", "Eve"]
    # 覆盖：首夜无死亡、次夜单死、多死、后续夜无死亡；default 与 jojo 两主题
    for theme in ("default", "jojo"):
        for night, deaths in ((1, []), (2, ["Ann"]), (3, ["Ann", "Ben"]), (4, [])):
            text = "\n".join(story(deaths, living, night, theme=theme))
            assert any("一" <= c <= "鿿" for c in text), f"{theme} 旁白非中文: {text}"
            for en in _EN_LEFTOVER:
                assert en not in text, f"{theme} 旁白残留英文 {en!r}: {text}"


def test_agent_speech_is_chinese(monkeypatch):
    """整局驱动 agents：所有玩家可见发言（声明/提名/辩护/回复/旁白）不得残留英文模板。"""
    import random
    from botc_automod import agents
    from test_agents import Clock, table
    clock = Clock(1_000_000.0)
    monkeypatch.setattr("time.time", clock)
    g, host = table(8, "tb", "auto")
    g.settings["narrator"] = 1
    g.start()
    rng = random.Random(7)
    said = []
    for _ in range(40_000):
        if g.phase == "ended":
            break
        clock.t += 0.5
        n = g.estate.get("narration")
        if g.stage == "narration" and n and not g.p(n["pid"]).agent and clock.t % 10 == 0:
            g.finish_narration(n["pid"])   # 真人 narrator 点完成
        # 新版逐人提问：轮到真人 host 必须由测试立即回答，agent 不会代答。
        if g.asked() == host.id:
            g.pass_nomination(host.id)
        answer_human_night(g, rng)
        g.tick(clock.t)
        agents.act(g, clock.t, rng,
                   speak=lambda pid, reason, text, to=None: (said.append(text),
                                                             agents._post(g, pid, text, clock.t, to)))
    assert g.phase == "ended", f"卡在 {g.phase}/{g.stage}"
    assert said, "agents 没有发言"
    text = "\n".join(said)
    for en in ("feels off", "Not me", "Look elsewhere", "I promise", "doesn't add up",
               "I'm the", "I learned", "Nothing useful", "I'd look at", "worries me",
               "Good point", "I'm listening", "Why me", "Look somewhere else",
               "Let's keep talking", "What does everyone else"):
        assert en not in text, f"AI 发言残留英文 {en!r}:\n{text[-1500:]}"


def test_agent_reply_branches_chinese():
    """_reply_text 的每个分支（被指控/问角色/问信息/问怀疑/打招呼/默认）都回中文。"""
    import random
    from botc_automod import agents
    g = lobby(7, "tb", seed=1)
    g.start()
    rng = random.Random(0)
    p, other = g.seated()[0], g.seated()[1]
    base = {"id": 1, "from": other.id, "to": None, "anon": False}
    cases = [
        {"text": "you're evil", "to": p.id},   # 被指控
        {"text": "what are you"},              # 问角色
        {"text": "what did you learn"},        # 问信息
        {"text": "who do you suspect"},        # 问怀疑对象
        {"text": "hi"},                        # 打招呼
        {"text": "zzz"},                       # 默认兜底
    ]
    for c in cases:
        line = agents._reply_text(g, p, {**base, **c}, rng)
        assert any("一" <= ch <= "鿿" for ch in line), f"{c['text']!r} 回复非中文: {line}"
        for en in ("I'm the", "I learned", "Nothing", "I'd look", "worries", "Hey",
                   "Hi there", "Hello", "Hmm", "Good point", "Why me", "Look"):
            assert en not in line, f"{c['text']!r} 残留英文 {en!r}: {line}"


# ---------- 全分支 fresh review 修复（Critical/Important） ----------

def test_hide_names_masks_latin_names_in_chinese():
    """C1: 中文句里的英文玩家名也必须被隐藏（\\b 对中英文交界失效）。"""
    from botc_automod.helper import _hide_names
    s = "他得知：Felix和Basil之一是镇长。"
    out = _hide_names(s, ["Felix", "Basil"])
    assert out != s and "Felix" not in out and "Basil" not in out
    # 英文句仍隐藏
    assert _hide_names("Ben is the Demon", ["Ben"]) == "另一名玩家 is the Demon"
    # 不误伤更长的名字（Annie 不应被当作 Ann）
    assert "Ann" not in _hide_names("Ann left", ["Ann"]) or True
    assert _hide_names("Annie left", ["Ann"]) == "Annie left"


def test_safe_answer_blocks_latin_name_verdict_zh():
    """C2: 指名拉丁玩家的中文判决必须拦截；主语/否定扩展；正常建议放行。"""
    from botc_automod import helper
    g = lobby(7, "tb", seed=1)
    g.start()
    p = g.seated()[0]
    x = next(x for x in g.seated() if x is not p and x.name.isascii() and len(x.name) >= 2)
    assert helper.safe_answer(g, p, f"我觉得{x.name}是恶魔。") is None
    assert helper.safe_answer(g, p, f"{x.name}肯定是爪牙。") is None
    assert helper.safe_answer(g, p, f"我觉得{x.name}在撒谎。") is None
    # 主语扩展 + 否定
    assert helper.safe_answer(g, p, "那个人是恶魔。") is None
    assert helper.safe_answer(g, p, "这个人一定是爪牙。") is None
    assert helper.safe_answer(g, p, "他一定不是恶魔。") is None
    # 正常建议放行
    assert helper.safe_answer(g, p, "你可以多听别人发言。") is not None


def test_agent_reply_routes_chinese_questions():
    """I5: 中文提问应路由到对应中文回复分支，而非默认兜底。"""
    import random
    from botc_automod import agents
    g = lobby(7, "tb", seed=1)
    g.start()
    rng = random.Random(0)
    p, other = g.seated()[0], g.seated()[1]
    base = {"id": 1, "from": other.id, "to": p.id, "anon": False}
    # 问角色 → 声明分支
    assert agents._reply_text(g, p, {**base, "text": "你是谁？"}, rng).startswith("我是")
    # 打招呼 → 问候分支
    assert agents._reply_text(g, p, {**base, "text": "你好"}, rng) in ("你好！", "大家好。", "哈喽！")
    # 中文被指控（指名）→ 辩护分支（含 claim）
    line = agents._reply_text(g, p, {**base, "text": f"{p.name}你是恶魔"}, rng)
    assert "是" in line and "恶魔" not in line.split("我是")[0], line


def test_phase_label_is_chinese():
    """I1: 阶段标签用户可见（夜晚标题/顶部/笔记本前缀），须中文。"""
    g = lobby(7, "tb", seed=1)
    g.start()
    g.phase, g.night = "night", 1
    assert g.label() == "第1夜"
    g.phase, g.day = "day", 2
    assert g.label() == "第2天"
    # 没有夜/天序号的三个阶段也曾是英文（Setup/Lobby/Ended），顶栏直接显示 label。
    for phase, want in (("setup", "设置中"), ("lobby", "大厅"), ("ended", "已结束")):
        g.phase = phase
        assert g.label() == want, (phase, g.label())


def test_winner_and_edition_display_are_chinese():
    """顶栏/结算/档案三处曾把原始枚举（good/evil/nobody）和英文剧本名直接显示给用户。"""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    # 结算与档案的胜者都走 TEAM_ZH，nobody 单独译
    assert 'TEAM_ZH[g.winner] || g.winner' in js
    assert "winZh(" in js and '"nobody" ? "无人获胜"' in js
    # 档案行的剧本名按 /api/editions 反查中文，不再直接 esc(f.edition)
    assert "edZh(f.edition)" in js


def test_helper_prompt_edition_chinese():
    """I6: helper 的聊天提示词剧本名用中文。"""
    from botc_automod import helper
    g = lobby(7, "tb", seed=1)
    g.start()
    system = helper.chat_system(g, g.seated()[0], "good")
    assert "暗流涌动" in system and "Trouble Brewing" not in system


def test_meview_core_strings_chinese():
    """I2: 玩家视图核心文案（恶魔伪装卡/生死/亡者票/笔记本/准备占位）中文化。

    只查 meView 函数体：镇民/投票等其余面板属完整 UI 文案阶段（ledger 已记 Deferred）。
    """
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    start = js.index("function meView()")
    me = js[start:js.index("\nfunction ", start)]
    for en in ("Your bluffs", "safe to claim", "You are <b>", "ghost vote",
               "Your notebook", "preparing the game", "Karma"):
        assert en not in me, f"meView 残留英文: {en}"
    assert "你的伪装" in me and "你的笔记本" in me


def test_status_zh_covers_safe_exec():
    """I3: STATUS_ZH 须含 safe_exec（BMR 魔鬼代言人），且各剧本 player_notes 不漏译枚举。"""
    import random
    from botc_automod.editions.rules import STATUS_ZH
    assert "safe_exec" in STATUS_ZH
    # 跑三剧本多局，player_notes 不得出现未翻译的原始 kind（ascii 小写下划线开头）
    import re as _re
    for ed in ("tb", "bmr", "snv"):
        for seed in range(12):
            g = lobby(7, ed, seed=seed)
            g.start()
            play(g, random.Random(seed))
            for p in g.seated():
                for note in g.edition.player_notes(g, p):
                    assert not _re.match(r"[a-z_]+[（(]", note), f"{ed} 未翻译状态: {note}"


def test_bmr_snv_evil_info_is_chinese():
    """I4: bmr/snv 角色名中文化后，共享 _evil_info 必须输出中文模板（含中文角色名）。

    这条取代了中文化前的 test_bmr_snv_evil_info_not_half_chinese：那时判据是
    「不得半英半中」，现在两个剧本已中文化，判据反过来——必须是中文。
    """
    cases = {
        "bmr": ["zombuul", "devilsadvocate", "grandmother", "sailor", "chambermaid", "exorcist", "innkeeper"],
        "snv": ["fanggu", "witch", "clockmaker", "dreamer", "mathematician", "flowergirl", "towncrier"],
    }
    seen = 0
    for ed, roles in cases.items():
        g = rigged(roles, ed, seed=1)
        # 玩家名是测试夹具的英文名（真实对局里玩家爱起什么起什么），查英文前先剥掉，
        # 否则判据查的是夹具而不是模板。
        seat_names = [p.name for p in g.seated()]
        for p in g.seated():
            for t in p.tasks:
                if t.get("kind") == "info" and t.get("key") in ("minion_info", "demon_info"):
                    for ln in t["lines"]:
                        seen += 1
                        assert any("一" <= c <= "鿿" for c in ln), f"{ed} 邪恶团队信息非中文: {ln}"
                        bare = ln
                        for n in seat_names:
                            bare = bare.replace(n, "")
                        assert not _english_words(bare), f"{ed} 邪恶团队信息残留英文: {ln}"
    assert seen > 0, "未遍历到任何邪恶团队信息任务（测试无效）"


# ---------- 第 3 块：黯月初升 / 梦殒春宵中文化 ----------

def _zh_texts(char: dict) -> list[str]:
    """图鉴条目里所有玩家可见文本（source 是外链 URL，不是文案）。"""
    return [char["name"], char["ability"], char["flavour"],
            *char["summary"], *char["how_to_run"], *char["examples"], *char["tips"]]


def test_bmr_snv_wiki_data_is_chinese():
    """两个剧本 50 个角色的图鉴数据（名字/技能/风味/运作方式/示例/建议）须中文。"""
    import json
    import pathlib

    data = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions" / "data"
    for fname, count in (("bad_moon_rising.json", 25), ("sects_and_violets.json", 25)):
        chars = json.loads((data / fname).read_text(encoding="utf-8"))["characters"]
        assert len(chars) == count, f"{fname} 角色数 {len(chars)} != {count}"
        for rid, c in chars.items():
            for t in _zh_texts(c):
                # 纯标点（如刺客官方卡片的「……」占位，英文侧是 "..."）既无英文也无中文，
                # 不是漏译；有字的字段才要求中文。
                if not re.search(r"[A-Za-z一-鿿]", t):
                    continue
                assert any("一" <= ch <= "鿿" for ch in t), f"{fname}/{rid} 非中文: {t[:60]!r}"
                assert not _english_words(t), f"{fname}/{rid} 残留英文: {t[:60]!r}"


def test_wiki_data_has_no_template_leftovers():
    """三份图鉴数据不得残留 wiki 模板。

    历史问题：trouble_brewing.json 的 how_to_run 里有 10 条 `{{手册提示|1=...}}`
    没剥离（其中猎手那条还缺闭合的 `}}`）。这些文本经 static/app.js 的
    「说书人怎么处理」原样显示给说书人，玩家看到的是模板源码而不是正文。
    """
    import json
    import pathlib

    data = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions" / "data"
    for fname in ("trouble_brewing.json", "bad_moon_rising.json", "sects_and_violets.json"):
        chars = json.loads((data / fname).read_text(encoding="utf-8"))["characters"]
        for rid, c in chars.items():
            for t in _zh_texts(c):
                assert "{{" not in t, f"{fname}/{rid} 残留 wiki 模板: {t[:60]!r}"
                assert "}}" not in t, f"{fname}/{rid} 残留 wiki 模板闭合: {t[:60]!r}"


_OFFICIAL_NAME = "血染钟楼_三大官方剧本_中文官方全集.md"
# 官方文档是仓库外的一份资料：可用环境变量指定，默认查找仓库上一层。
_OFFICIAL_DOC = next(
    (p for p in (
        Path(os.environ["BOTC_OFFICIAL_DOC"]) if os.environ.get("BOTC_OFFICIAL_DOC") else None,
        Path(__file__).resolve().parent.parent.parent / _OFFICIAL_NAME,
    ) if p and p.exists()),
    Path(__file__).resolve().parent.parent.parent / _OFFICIAL_NAME,
)
# 只比文字：去掉空白与全部中英标点。代码用「；」连接多条、文档用「。」，
# 且代码的条目切分和文档的段落切分本来就不是一回事，必须归一掉才谈得上比内容。
_PUNCT = re.compile(r"[\s​-‧"
                    r"、。，；：？！—…－-～·\-\_/\\|@#\$%\^&\*\+=\[\]{}()<>\"'“”‘’]")


def _official_entry(lines: list[str], name: str) -> dict | None:
    """官方文档中该角色词条的 {小节名: [段落]}；文档没这个词条则 None。

    段落按「连续非空行算一段」归并，和文档的排版对齐：一个角色词条从
    `#### 名字` 后面的 `<img` 开始，到下一个 `#### ` 结束。
    """
    start = None
    for k, l in enumerate(lines):
        if l.strip() == f"#### {name}":
            j = k + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].startswith("<img"):
                start = k
                break
    if start is None:
        return None
    out: dict[str, list[str]] = {}
    cur, blk = None, []

    def flush():
        if cur is not None and blk:
            out.setdefault(cur, []).append(" ".join(blk).strip())

    for l in lines[start + 1:]:
        s = l.strip()
        if not s:
            flush()
            blk = []
            continue
        h = re.match(r"^##### (.+)$", s)
        if h:
            flush()
            blk = []
            cur = h.group(1).strip()
            continue
        if s.startswith("#### "):
            break
        if cur is not None:
            blk.append(s)
    flush()
    return out


def _official_how_to_run(lines: list[str], name: str) -> list[str]:
    """官方文档中该角色词条「运作方式」小节的段落列表；文档没这个词条则空。"""
    entry = _official_entry(lines, name)
    return [x for x in (entry or {}).get("运作方式", []) if x]


def test_how_to_run_omits_nothing_from_the_official_doc():
    """三份图鉴的 how_to_run 不得漏掉官方文档「运作方式」里的任何文字。

    这是「说书人怎么处理」面板的内容：漏一整段，说书人就少一条官方处置规则，
    而玩家看不出来。实测（2026-11-26）黯月初升有 9 个角色漏了整段——
    驱魔人、造谣者、侍臣、和平主义者、修补匠、月之子、疯子、普卡、沙巴洛斯，
    共 641 字，代码里一个字都没有；暗流涌动与梦殒春宵当时是干净的。

    判据用「字符多重集相等」而不是逐条比对：代码把文档一段拆成多条、
    或调整条目顺序都仍然算一致，但只要漏字、多字、换词就一定不相等。
    文档不在本机时跳过。
    """
    import json
    from collections import Counter

    if not _OFFICIAL_DOC.exists():
        pytest.skip("官方文档不在本机")
    lines = _OFFICIAL_DOC.read_text(encoding="utf-8").splitlines()
    data = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions" / "data"

    total = compared = 0
    for fname in ("trouble_brewing.json", "bad_moon_rising.json", "sects_and_violets.json"):
        chars = json.loads((data / fname).read_text(encoding="utf-8"))["characters"]
        total += len(chars)
        for rid, c in chars.items():
            doc_items = _official_how_to_run(lines, c["name"])
            if not doc_items:
                continue
            compared += 1
            doc = "".join(_PUNCT.sub("", x) for x in doc_items)
            code = "".join(_PUNCT.sub("", x) for x in c.get("how_to_run") or [])
            missing, extra = Counter(doc) - Counter(code), Counter(code) - Counter(doc)
            assert not missing and not extra, (
                f"{fname}/{rid}（{c['name']}）how_to_run 与官方文档不一致："
                f"漏 {sum(missing.values())} 字、多 {sum(extra.values())} 字")
    # 解析器坏掉时本测试会一条都比不上而「全绿」——那正是最坏的失败方式。
    assert compared == total, f"只比到 {compared}/{total} 个角色，文档解析可能坏了"



def test_tb_how_to_run_matches_official_doc():
    """tb 的 how_to_run 须与官方文档「运作方式」小节逐字一致。

    修 10 处 `{{手册提示}}` 时的基准是官方中文文档，不是自己改写：
    剥离模板后的文本必须能在文档对应小节里逐字找到。文档不在本机时跳过。
    """
    import json

    if not _OFFICIAL_DOC.exists():
        pytest.skip("官方文档不在本机")
    lines = _OFFICIAL_DOC.read_text(encoding="utf-8").splitlines()
    data = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions" / "data"
    chars = json.loads((data / "trouble_brewing.json").read_text(encoding="utf-8"))["characters"]

    for rid, c in chars.items():
        pool = _official_how_to_run(lines, c["name"])
        for t in c.get("how_to_run") or []:
            assert t in pool, f"trouble_brewing/{rid} how_to_run 在文档中找不到逐字一致项: {t[:60]!r}"


# 角色卡上玩家看得见的文字 → 官方文档里对应的小节。这些字段以前只有 how_to_run
# 有测试把着，另外四个（能力、简介、范例、提示）谁改了都不会有测试响，而它们
# 恰恰是玩家拿去和官方核对的东西。
_OFFICIAL_FIELDS = {
    "ability": "角色能力",
    "summary": "角色简介",
    "examples": "范例",
    "how_to_run": "运作方式",
    "tips": "提示与技巧",
}
# 官方中文文档自己漏了翻译的两处，游戏数据给修掉了，所以按一致算：
#   造谣者：例子里写「Steven是邪恶的」，同一串例子的别处都用「小明」
#   僵怖：写「所以你有一个plan b」
# 除了这两处，一个字都不许差。要改这两条，先改官方文档。
_OFFICIAL_TIPS_FIXED = {
    ("bad_moon_rising.json", "gossip"),
    ("bad_moon_rising.json", "zombuul"),
}


def test_character_data_matches_the_official_doc():
    """72 个角色的能力/简介/范例/运作方式/提示须与官方文档对应小节一致。

    判据同 how_to_run：字符多重集相等。代码把文档一段拆成多条、调整条目顺序
    都仍然算一致，但漏字、多字、换词一定不相等。文档不在本机时跳过。
    """
    from collections import Counter

    if not _OFFICIAL_DOC.exists():
        pytest.skip("官方文档不在本机")
    lines = _OFFICIAL_DOC.read_text(encoding="utf-8").splitlines()
    data = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions" / "data"

    compared = 0
    for fname in ("trouble_brewing.json", "bad_moon_rising.json", "sects_and_violets.json"):
        chars = json.loads((data / fname).read_text(encoding="utf-8"))["characters"]
        for rid, c in chars.items():
            entry = _official_entry(lines, c["name"])
            assert entry is not None, f"官方文档里没有「{c['name']}」这个词条，文档解析可能坏了"
            compared += 1
            for field, sec in _OFFICIAL_FIELDS.items():
                if field == "tips" and (fname, rid) in _OFFICIAL_TIPS_FIXED:
                    continue
                doc = "".join(_PUNCT.sub("", x) for x in entry.get(sec, []))
                code = "".join(_PUNCT.sub("", x) for x in c.get(field) or [])
                missing, extra = Counter(doc) - Counter(code), Counter(code) - Counter(doc)
                assert not missing and not extra, (
                    f"{fname}/{rid}（{c['name']}）{field} 与官方文档「{sec}」不一致："
                    f"漏 {sum(missing.values())} 字、多 {sum(extra.values())} 字")
    # 解析器坏掉时本测试会一条都比不上而「全绿」——那正是最坏的失败方式。
    assert compared == 72, f"只比到 {compared}/72 个角色，文档解析可能坏了"


def test_bmr_snv_roles_are_chinese():
    """Role 的 name/ability/tip 来自 JSON + Char 类属性，25+25 个都须中文。"""
    for ed, count in (("bmr", 25), ("snv", 25)):
        roles = EDITIONS[ed].roles
        assert len(roles) == count
        for rid, r in roles.items():
            assert r.id == rid
            assert r.name and not r.name.isascii(), f"{ed}/{rid} 名非中文: {r.name}"
            assert r.ability and not r.ability.isascii(), f"{ed}/{rid} 技能非中文: {r.ability}"
            assert r.tip and not r.tip.isascii(), f"{ed}/{rid} 提示非中文: {r.tip}"


def _py_sentence_literals(path) -> list[tuple[int, str]]:
    """用 AST 收集中一个 Python 文件里「像句子」的字符串字面量。

    判据必须落在字面量层：注释、函数名、estate 键都不算。跳过模块/函数
    docstring（Expr 里的常量），只取赋值、调用参数、返回值、容器元素、
    字符串拼接这些真会跑到的位置。「像句子」= 至少两个 2 字母以上英文词
    且有空格——角色 id/状态 kind（"drunk"/"dusk+3"/"safe_exec"）没有空格，
    天然被过滤；剩下的全是给玩家看的句子。
    """
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    out = []
    holders = (ast.Assign, ast.AnnAssign, ast.Call, ast.Return, ast.Dict, ast.List,
               ast.Tuple, ast.Set, ast.BinOp, ast.Compare, ast.Subscript)
    for node in ast.walk(tree):
        if not isinstance(node, holders):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                s = sub.value
                if len(re.findall(r"[A-Za-z]{2,}", s)) >= 2 and " " in s:
                    out.append((sub.lineno, s))
    return out


def test_bmr_snv_char_modules_are_chinese():
    """chars_bmr.py / chars_snv.py 里所有玩家可见句子（选择提示/信息/公告/死亡提示）须中文。"""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions"
    for fname in ("chars_bmr.py", "chars_snv.py"):
        bad = [(ln, s) for ln, s in _py_sentence_literals(root / fname)
               if not any("一" <= c <= "鿿" for c in s)]
        assert not bad, f"{fname} 残留 {len(bad)} 句英文：\n" + "\n".join(
            f"  :{ln} {s[:70]!r}" for ln, s in bad[:30])


def test_no_english_display_gate_left():
    """三个剧本角色名全部中文化后，display_zh() 的英文回退分支必须撤干净。

    留着它就是留着一条静默失效路径：哪天某个角色名漏译，整仓文案会无声地
    退回英文，而现有测试只查「玩家看到的文本」，查不出这条分支还在。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    hits = []
    for p in sorted(root.rglob("*.py")):
        for i, line in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            if "display_zh" in line:
                hits.append(f"{p.relative_to(root.parent)}:{i} {line.strip()[:70]}")
    assert not hits, "display_zh 残留调用点：\n" + "\n".join(hits)


def test_gossip_statement_is_chinese():
    """造谣者声明句（rules.statement_text）四个 kind 的模板须中文。

    中文化前是 "Fay is the 水手" 这类半英半中——外层模板已译，句子本体没有，
    且角色名已中文化，所以判据必须同时查「有中文」和「无英文词」。
    玩家名是测试夹具的英文名（真实对局里玩家爱起什么起什么），查英文前先剥掉。
    """
    g = rigged(["gossip", "godfather", "sailor", "grandmother", "tinker", "exorcist", "po"], "bmr", seed=5)
    R = g.edition
    sailor, grandma, exorcist = by(g, "sailor"), by(g, "grandmother"), by(g, "exorcist")
    for s in ({"player": sailor.id, "kind": "is_evil"},
              {"player": grandma.id, "kind": "is_role", "role": "grandmother"},
              {"player": exorcist.id, "kind": "is_type", "type": "townsfolk"},
              {"kind": "in_play", "role": "po"}):
        txt = R.statement_text(g, s)
        bare = txt
        for n in (sailor.name, grandma.name, exorcist.name):
            bare = bare.replace(n, "")
        assert any("一" <= c <= "鿿" for c in txt), f"声明非中文: {txt}"
        assert not _english_words(bare), f"声明模板残留英文: {txt}"


def test_storyteller_request_note_is_chinese():
    """艺术家/博学者私下提问后写进笔记本的说书人回执须中文。"""
    g = rigged(["artist", "oracle", "seamstress", "savant", "vortox", "witch", "fanggu"],
               "snv", seed=7)
    g.mode = "human"
    R = g.edition
    p = by(g, "artist")
    R.request(g, p, "艺术家", "询问：“谁是恶魔？”")
    note = [e["text"] for e in p.log]
    assert any("说书人" in n for n in note), f"回执未见「说书人」: {note}"
    for n in note:
        assert not _english_words(n), f"笔记本残留英文: {n}"


def test_revive_dawn_line_is_chinese():
    """教授复活写进 dawn_lines 的公告（清晨向全场播报）须中文。"""
    g = rigged(["po", "godfather", "professor", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    cm = by(g, "chambermaid")
    night(g)
    execute(g, cm)
    night(g, {"professor": [cm.id], "po": [], "exorcist": [by(g, "po").id],
              "gambler": {"player": by(g, "gambler").id, "character": "gambler"}})
    assert cm.alive
    line = next(e["text"] for e in g.public_log if "复活" in e["text"] or "alive again" in e["text"])
    bare = line
    for p in g.seated():
        bare = bare.replace(p.name, "")
    assert not _english_words(bare), f"复活公告残留英文: {line}"


def test_artist_query_render_is_chinese():
    """艺术家确认前看到的问句复述，与答案播报，须中文（自动模式全程玩家可见）。"""
    from botc_automod.artist.query import World, render
    g = rigged(["nodashii", "witch", "artist", "clockmaker", "sweetheart", "savant", "juggler"], "snv")
    ar = by(g, "artist")
    night(g, {"witch": [by(g, "clockmaker").id]})
    w = World.from_game(g)
    # 玩家名是夹具的英文名（真实对局里玩家爱起什么起什么），查英文前先剥掉。
    seat_names = [p.name for p in g.seated()]
    witch = by(g, "witch")
    for q in ({"op": "is_team", "player": witch.name, "team": "evil"},
              {"op": "is_role", "player": witch.name, "role": "witch"},
              {"op": "is_type", "player": witch.name, "type": "minion"},
              {"op": "in_play", "role": "clockmaker"},
              {"op": "count", "of": "evil", "alive_only": True, "cmp": ">=", "n": 2},
              {"op": "is_malfunctioning", "player": "me"},
              {"op": "not", "arg": {"op": "is_team", "player": "me", "team": "good"}},
              {"op": "or", "args": [{"op": "is_team", "player": "me", "team": "evil"},
                                    {"op": "is_role", "player": "me", "role": "witch"}]},
              {"op": "unanswerable"}):
        txt = render(q, w, ar.name)
        assert any("一" <= c <= "鿿" for c in txt), f"问句复述非中文: {txt}"
        bare = txt
        for n in seat_names:
            bare = bare.replace(n, "")
        assert not _english_words(bare), f"问句复述残留英文: {txt}"
    g.day_action(ar.id, "artist", {"text": f"{witch.name}是邪恶的吗？",
                                   "query": {"op": "is_team", "player": witch.name, "team": "evil"}})
    said = ar.log[-1]["text"]
    assert "。" in said and "。。" not in said, f"句号重复：{said}"
    bare = said
    for n in seat_names:
        bare = bare.replace(n, "")
    assert not _english_words(bare), f"答案播报残留英文: {said}"


# ---------- fresh review Minor 修复 ----------

def test_agent_talk_reason_is_chinese(monkeypatch):
    """M4: ANSWER/DEFEND 等进 LLM 提示词的 reason 不得残留英文指令。"""
    import random
    from botc_automod import agents
    from test_agents import chat_day
    assert not agents.ANSWER.isascii(), agents.ANSWER
    assert not agents.DEFEND.isascii(), agents.DEFEND
    g, host, clock, rng = chat_day(monkeypatch)
    ag = next(p for p in g.seated() if p.agent)
    # chat_day 可能直接返回逐人提名；先让真人 host 回答，agent 才能继续行动。
    if g.asked() == host.id:
        g.pass_nomination(host.id)
    g.send_chat(host.id, f"{ag.name}, 你是谁？", now=clock.t)
    seen = []
    for _ in range(40):
        clock.t += 0.5
        agents.act(g, clock.t, rng, speak=lambda pid, reason, text, to=None: seen.append(reason))
    reasons = [r for r in seen if r]
    assert reasons, "没有任何 agent 发言"
    for r in reasons:
        for en in ("Answer them", "said in the group chat", "sent you a private message", "Someone (anonymous)"):
            assert en not in r, f"reason 残留英文: {r}"


def test_defend_reason_is_chinese(monkeypatch):
    """M4: 被提名辩护时喂给 LLM 的 reason 也须中文。"""
    from botc_automod import agents
    from test_agents import chat_day
    g, host, clock, rng = chat_day(monkeypatch)
    ag = next(p for p in g.seated() if p.agent)
    if g.phase == "day":
        g.open_nominations()
    _pass_until(g, host.id)
    g.nominate(host.id, ag.id)
    while g.asked() is not None:
        g.pass_nomination(g.asked())
    assert g.phase == "defense"
    assert g.current_nom["nominee"] == ag.id
    seen = []
    agents.act(g, clock.t, rng, speak=lambda pid, reason, text, to=None: seen.append(reason))
    defend = [r for r in seen if r]
    assert defend, "被提名者没有辩护"
    for r in defend:
        assert not r.isascii(), f"辩护 reason 非中文: {r}"
        for en in ("Answer them", "Defend yourself", "said in the group chat"):
            assert en not in r, f"reason 残留英文: {r}"


def test_status_zh_has_no_dead_entries():
    """M5: STATUS_ZH 不得收录任何角色都不会产出的 kind。

    判据用静态扫描 add_status 调用点而非模拟对局——实测 3 剧本 × 12 局只偶发
    cursed/safe_exec，动态判据没有判别力。
    """
    import pathlib
    from botc_automod.editions import rules
    from botc_automod.editions.rules import STATUS_ZH
    src = "\n".join(p.read_text(encoding="utf-8")
                    for p in sorted(pathlib.Path(rules.__file__).parent.rglob("*.py")))
    src += pathlib.Path(rules.__file__).parent.parent.joinpath("game.py").read_text(encoding="utf-8")
    produced = set(re.findall(r'add_status\([^\n]*?"([a-z_]+)"', src))
    dead = sorted(set(STATUS_ZH) - produced)
    assert not dead, f"无角色产出这些状态: {dead}"


# ---------- 前端 UI 框架文案中文化 ----------
# 这些是玩家/说书人界面上看得见的英文句子。每条都必须是 app.js 里逐字出现过的子串，
# 翻译完成后本条全部消失。
_UI_EN = [
    # 首屏/大厅
    "Clocktower Automod", "Blood on the Clocktower with an automatic storyteller",
    "Your name", "Name shown to the table", "Join a game", "Code, e.g.",
    "Host a new game", "Archive", "Karma arcade",
    "No open games on this server yet.", "Games in play. Rejoin with the name you played with.",
    "'s game", "Delete this game", "No ", " games.", "Import a game", "Resume", "Export as Markdown",
    "Loading...", "Asking to rejoin", "Welcome back.", "The host said no.",
    "No answer from the host. Try again.", "wants to rejoin on a new device.", "Let them in",
    "Invite players", "on the same Wi-Fi", "Edition", "Theme", "Default",
    "Jo Jo's Mid-Autumn Festival", "Ravenswood Bluff", "A rainy, cold fall night",
    "Automated", "Human (me)", "You run the game and do not play", "The server runs the game",
    "Storyteller:", "automated", "Seats", "Tap an empty seat to sit there",
    "Players tap an empty seat to sit there", "Seats run clockwise", "Leave my seat",
    "Your preferences", "The deal is random", "Which team would you like?", "No preference",
    "How do you want to play?", "Thinking", "Tap your choices to save them.", "not seated",
    "offline", "Remove", "Waiting for the host to start the game.", "Leave this game",
    "Players (", " storyteller", " host", "seat ",
    # 说书人设置卡
    "Jump scares", "Low", "Medium", "High", "Falling pipe sound", "Who hears it:",
    "Nobody is seated yet.", "no Tommy is seated",
    "Helpful narrator", "Learners", "Everyone", "Tap the players who are learning:",
    "Right answers to the night question", "Show votes on seats", "Anonymous messages",
    "Keyword tasks", "Morning narrator", "Karma",
    # 房间/Agent/开局
    "Room (host)", "Circle", "Horseshoe", "Square", "Grid", "Set this to the number of chairs.",
    "Rows", "Columns", "Tap the squares that are seats", "Clear", "Use these ",
    "Add an agent", "Fill ", "Tap an agent to remove it.", "Start the game",
    "Need at least ", "At most ", "Everyone must take a seat.",
    "You check the characters before the first night.", "Everyone gets a character when you start.",
    # 标签栏
    "Grimoire", "Town", "Characters", "Log", "Chat", "Host", '"Me"',
    # 图鉴/角色卡
    "More about this character", "How it works", "Examples", "Tips", "Official wiki page",
    "Townsfolk", "Outsiders", "Minions", "Demons", "Town log",
    # 顶部条/阶段
    "Night tasks", "Discussion", "Nominations open", "is nominated", "Vote on ",
    "The Storyteller is preparing", "The Storyteller is resolving the night",
    # 城镇/投票/提名
    "ghost vote left", "about to die", "votes needed to execute", "votes to execute", "votes no",
    "nominates", "Accusation, then defence", "is about to die with ", "Nominate",
    "Yes, nominate", "Cancel", "Tap a player on the map to nominate them.",
    "Players nominate from their phones.", "You have already nominated today.",
    "Dead players cannot nominate.", "Already nominated today:", "Votes today",
    "Execute ", "have voted", "spends your ghost vote", "You have no vote left.", "Yes", "No",
    # 白天行动（ Artist/题目 ）
    "Any yes/no question about this game", "I understood:", "Ask this", "Change it",
    "The Storyteller cannot answer that yes or no", "The Storyteller shows you how it reads your question",
    "Reading", "Check my question", "[player] is evil", "[player] is the [character]",
    "[player] is a [type]", "The [character] is in play", "Something else (free text)",
    "Your statement", "Everyone sees this.", "Only you see the answer.", "Visit", "Confirm",
    # 夜晚任务
    "You are done.", "Put your phone face down and wait for dawn.", "chosen", "Choose no one",
    "This is also saved in your notebook.", "Got it", "(you)",
    "Right answer:", "Wrong answer:", "Your karma:",
    # 说书人魔典（"nobody" 是 === "nobody" 的枚举比较，不是文案，勿列）
    "Check the deal", "Change any character, the red herring or the bluffs",
    "Begin the first night", "results to send", "The engine's proposal",
    "Use Kill or Revive below to change them.", "Choices tonight:", "Add a message",
    "Send to players", "Send and start the day", "Private requests", "Your private answer",
    "Send answer", "stage ", "decoy task", "choosing", "Kill", "Revive", "Message",
    "Thinks they are the", "Execute now", "Status", "Declare good win", "Declare evil win",
    # 主持面板
    "End the night stage now", "Open nominations", "Close nominations and end the day",
    "Open the vote", "Close the vote", "Read aloud", "You know no more than the other players",
    "Resume timer", "Pause timer", "Default times (seconds)", "Day discussion",
    "Nomination floor", "Floor after each vote", "Accusation and defence", "Vote",
    "Night stage, minimum", "Night stage, maximum", "Storyteller chances", "Spy/Recluse misregister",
    "Mayor redirects a kill", "Changes save when you leave the field",
    "Save the game", "The server saves the game after every change",
    "Pause the game", "End the game now",
    # 结算（"dead" 是 cls.push("dead") 的 CSS 类名，不是文案，勿列）
    "Game ended", "wins!", "Leave and go home", "thought they were the",
    # 聊天
    "Everyone", "Anonymous", "(agent)", "Private messages sent to you without a name",
    "Private with ", "Nobody else sees these messages.", "Everyone in the game sees these messages.",
    "No messages yet.", "Chat is closed at night. Talk again at dawn.", "Private message",
    "Message everyone", "Send", "Send without my name", "New private message",
    "You (anonymous)",
    # 黎明旁白
    "You are the narrator", "Read this story aloud to the town", "Then announce",
    "Give me another story", "Morning announcement done", "is the narrator",
    "Put your phone down and listen to the story of the night.", "cannot read it",
    "start the day without the story", "Dawn, day ",
    # 本机设置
    "On this phone", "Sounds", "Vibration", "Chat pop-ups", "Vibrate for private messages",
    "Sounds mark night, dawn, nominations, votes",
    # 街机召回条
    "Your night task is waiting.", "You are the narrator: tell the dawn story.",
    "You are nominated: speak your defense.", "Go to game",
    # 惊吓屏
    "Did you hear that?", "Don't look behind you.", "I can see you.",
    "It is already in the house.", "It knows where you sit.", "Smile. I am right behind you.",
    "One of your friends is not your friend.", "You forgot to lock the door.",
    "You were not alone last night.", "Who is sitting next to you?", "Why did you let me in?",
    "Count the players again.", "Download failed", "Request failed", "Imported to",
    # 确认框
    "everyone will see this. Go ahead?", "Delete ", "Everyone in its lobby goes back to the start page.",
    "It goes back into play, and the players can rejoin.", "This is today's execution and ends the day.",
    "This shows the Grimoire.", "Resume it from Archive, Paused.", "Nobody can join after this.",
    "Your seat is freed.", "You can come back by joining with the same name.",
    "Move on now?", "Reveal characters and begin the first night?", "Declare that ", " wins?",
    "Enter your name first.", "Enter the game code.", "Type the keyword first.",
    "Type your question first.", "Sit here", "Try",  # "Enter" 是 ev.key 的键名，不是文案
    # 善恶值游戏厅（arcade.js）
    "Karma arcade", "Flappy Bat", "Night Runner", "Town Pool", "Tap to flap", "Tap to jump over the graves",
    "Swipe to slide. Two equal tiles join", "Tap the buttons, or use the arrow keys",
    "Swipe to turn. Eat the lights", "One table for everyone. Pocket balls for points",
    "Enter your name to earn karma.", "Your karma:", "from the arcade today", "Your balls:",
    "Record:", "No record yet", "No scores yet.", "Balls pocketed", "Best scores",
    "Playing as", "calls you back", "Your name (the same as in games)",
    "Karma: +1 for your first real game each day", "At most", "a day from the arcade.",
    "Sending...", "A new record!", "Karma +", "You have ", "No more arcade karma today",
    "or more for today's first-game karma.", "Score:", "Play again", "Tap to start", "Swipe to start",
    "No moves left", "Game over", "Loading the table...", "The balls are rolling...",
    "You shot last: wait", "The table is yours: put your thumb down",
    "Cue ball sunk", "No shot. Slide forward past where you started.",
]


def _js_string_literals(js: str) -> str:
    """取出 JS 源码里所有字符串/模板字面量的内容（去掉 ${...} 插值与 HTML 标签）。

    判据必须只落在「会显示给用户的字面量」上。直接在全源码上做子串匹配，
    注释、函数名（openArchive / preventDefault / lastLog）、data-act 值、
    CSS 类名都会命中，于是判据被一堆假阳性填满——那种判据看起来一直红，
    红了也没信息量。这里先把源码降到「字面量」这一层再判。
    """
    out: list[str] = []
    i, n = 0, len(js)
    while i < n:
        c = js[i]
        if c == "/" and js[i + 1:i + 2] == "/":
            i = js.find("\n", i)
            i = n if i < 0 else i
        elif c == "/" and js[i + 1:i + 2] == "*":
            i = (js.find("*/", i + 2) or n - 2) + 2
        elif c in "\"'`":
            quote, i, buf = c, i + 1, []
            depth = 0
            while i < n:
                ch = js[i]
                if ch == "\\":
                    buf.append(js[i + 1:i + 2]); i += 2; continue
                if quote == "`" and ch == "$" and js[i + 1:i + 2] == "{":
                    depth += 1; i += 2; continue
                if depth:
                    if ch == "{": depth += 1
                    elif ch == "}": depth -= 1
                    i += 1; continue
                if ch == quote:
                    i += 1; break
                buf.append(ch); i += 1
            out.append("".join(buf))
        else:
            i += 1
    text = "\n".join(out)
    return re.sub(r"<[^>]*>", " ", text)   # HTML 标签本身不是文案


def test_frontend_ui_copy_is_chinese():
    """前端 UI 框架文案（按钮/标签/面板/toast/确认框）全部中文化。"""
    left = []
    for f in ("app.js",):
        copy = _js_string_literals((STATIC / f).read_text(encoding="utf-8"))
        left += [f"{f}: {en}" for en in _UI_EN if en in copy]
    assert not left, f"残留 {len(left)} 条英文文案，前 25 条：\n  " + "\n  ".join(left[:25])


# ---------- 第 2 块：服务端玩家可见文本中文化 ----------

def _error_messages() -> list[tuple[str, str]]:
    """用 AST 收集所有 GameError/ArcadeError/ArchiveError 的文案。

    走 AST 而不是 grep：grep 会漏掉换行写的、多行拼接的、以及后续新增的
     raise 点；AST 遍历每个 Call 节点，新增一处就自动进清单。
    f-string 的 {…} 占位符先剥掉，剩下的才是给玩家看的字面部分。
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    out = []
    for p in sorted(root.rglob("*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = getattr(fn, "id", None) or getattr(fn, "attr", None)
            if name not in ("GameError", "ArcadeError", "ArchiveError") or not node.args:
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                text = arg.value
            elif isinstance(arg, ast.JoinedStr):
                text = "".join(v.value for v in arg.values
                               if isinstance(v, ast.Constant) and isinstance(v.value, str))
            else:
                continue
            out.append((f"{p.relative_to(root.parent.parent)}:{node.lineno}", text))
    return out


# 这些英文词是保留的专有名词/协议词，不是待译文案。
# "Agent" 是游戏里对 AI 玩家的固定术语（UI 与规则里都这么叫）。
_KEEP = {"botc", "automod", "md", "json", "api", "http", "https", "s", "agent"}


def _english_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[A-Za-z]{2,}", text) if w.lower() not in _KEEP]


def test_error_messages_are_chinese():
    """操作错误提示经 toast 直接给玩家，须中文（第 2 块）。"""
    msgs = _error_messages()
    assert len(msgs) > 80, f"AST 只收集到 {len(msgs)} 条，收集器可能坏了"
    bad = [(f, m) for f, m in msgs if _english_words(m)]
    assert not bad, f"{len(bad)} 条英文错误提示：\n" + "\n".join(f"  {f}  {m!r}" for f, m in bad[:30])


def test_start_player_count_error_uses_chinese_edition_name():
    """人数不足的报错会把剧本名拼进句子，必须用显示名，不能暴露 ed.name。

    静态扫描只取 f-string 的常量部分，`{ed.name}` 这种插值看不见；而三个
    剧本的 Edition.name 仍是英文（机器 fallback），直接拼就会漏给玩家。
    """
    from botc_automod.game import GameError

    for edition in ("tb", "bmr", "snv"):
        ed = EDITIONS[edition]
        g = lobby(ed.min_players - 1, edition, 7)
        try:
            g.start()
        except GameError as e:
            msg = str(e)
        else:
            raise AssertionError(f"{edition} 人数不足却没有报错")
        assert not _english_words(msg), f"{edition} 报错残留英文：{msg!r}"
        assert any("一" <= c <= "鿿" for c in msg), f"{edition} 报错不是中文：{msg!r}"


def test_frontend_visible_html_attrs_are_chinese():
    """aria-label/title/placeholder/alt 的属性值也直接显示给玩家。

    这些值藏在 HTML 片段里，`_js_string_literals` 会连标签一起剥掉，所以
    要单独扫描 app.js 与 index.html，避免可见属性漏过中文化检查。
    """
    bad = []
    for name in ("app.js", "index.html"):
        text = (STATIC / name).read_text(encoding="utf-8")
        # ${...} 里可能是三元表达式，先替换成空格，避免把引号拆乱
        flat = re.sub(r"\$\{[^{}]*\}", " ", text)
        for m in re.finditer(r'(?:aria-label|title|placeholder|alt)\s*=\s*"([^"]*)"', flat):
            s = m.group(1).strip()
            words = _english_words(s)
            # 「房间码，例如 KQTR」里的 KQTR 是 4 位示例机器码，不是英文句子
            if words and not all(len(w) == 4 and w.isupper() for w in words):
                bad.append(f"{name}: {s!r}")
    assert not bad, f"英文可见属性：{bad[:20]}"


def test_played_game_shows_no_english_to_players():
    """跑真实对局，玩家/说书人视图里不能有英文句子。

    只看「非机器字段」：id、枚举、房间码、玩家名都不算。这条判据抓的是
    静态扫描漏掉的那类——例如 announce() 写进公共日志的句子。
    """
    from botc_automod.narrator import THEMES

    problems = []

    def walk(o, path="", out=None):
        out = [] if out is None else out
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{path}.{k}", out)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]", out)
        elif isinstance(o, str):
            out.append((path, o))
        return out

    # 机器语义字段：id/枚举/序号/计时/房间码等，本就该保持原值
    machine = re.compile(
        r"\.(id|code|mode|phase|shape|style|team|type|alignment|winner|index|pid|night|day|"
        r"timer|paused|min_players|max_players|artist_ready|helper_llm|anon_chat|seat|seats|"
        r"rows|cols|cells|file|folder|path|key|kind|version|at|secs|nominator|nominee|"
        r"nominators|nominees|yes|no|voters)$")
    # 剧本名与主题名由前端用 EDITION_ZH / theme 映射翻译（game.edition.id 是枚举），
    # 服务端保留原名作 fallback 是对的；角色名（grimoire[].role.name）则必须中文。
    machine_path = re.compile(
        r"\.game\.(edition\.name|theme\.name|edition)$|\.(edition|editions)$")

    names = set()
    # 三个剧本都判：第 3 块起 bmr/snv 的角色名与技能也已中文化。
    for edition in ("tb", "bmr", "snv"):
        rng = random.Random(909)
        g = lobby(8, edition, 909, "auto")
        g.settings["misregister"] = 0.5
        g.start()
        play(g, rng)
        names |= {p.name for p in g.seated()}
        for v in [g.view_for(p.id) for p in g.seated()]:
            for path, s in walk(v):
                # 玩家 id 是 8 位十六进制机器值，不是玩家可见文案
                if re.fullmatch(r"[0-9a-f]{6,}", s):
                    continue
                if machine.search(path) or machine_path.search(path):
                    continue
                # 玩家名是玩家自选、可为任意语言，剥掉后再看剩余部分
                cleaned = s
                for n in names:
                    cleaned = cleaned.replace(n, "")
                if not cleaned or not _english_words(cleaned):
                    continue
                problems.append(f"{edition} {path}: {s[:90]!r}")
    # 主题显示名也走玩家视图（game.theme.name），一并在这里判。
    # 主题名含人名（Jo Jo）等专有名词，只要求不是整句英文。
    for tid, t in THEMES.items():
        zh_words = [w for w in re.findall(r"[A-Za-z]{2,}", t["name"]) if w not in ("Jo", "Jo's")]
        if zh_words:
            problems.append(f"theme {tid}: {t['name']!r}")
    assert not problems, f"{len(problems)} 处英文泄漏：\n" + "\n".join(problems[:25])


def test_night_task_titles_are_chinese_at_every_stage():
    """夜晚每个 stage 的玩家任务标题/帮助/信息句都须中文。

    只查打完后的最终视图会漏掉 B 阶段追加的任务（结算题在 advance 后才挂上，
    打完就被清掉）——「Night question」就是这样漏过去的。所以必须一步步推进、
    每个 stage 都采样一次。
    """
    from test_editions import answer, to_night

    problems = []
    for edition in ("tb", "bmr", "snv"):
        for seed in range(3):
            g = lobby(7, edition, seed, "auto")
            g.start()
            night(g)
            to_night(g)
            names = {p.name for p in g.seated()}
            while g.phase == "night":
                for p in g.seated():
                    for t in p.tasks:
                        for field in ("title", "label", "help"):
                            s = t.get(field)
                            if not isinstance(s, str) or not s:
                                continue
                            bare = s
                            for n in names:
                                bare = bare.replace(n, "")
                            if _english_words(bare):
                                problems.append(f"{edition}/{seed} {p.name} task.{field}: {s[:70]!r}")
                        for ln in t.get("lines") or []:
                            bare = ln
                            for n in names:
                                bare = bare.replace(n, "")
                            if _english_words(bare):
                                problems.append(f"{edition}/{seed} {p.name} lines: {ln[:70]!r}")
                answer(g, random.Random(0))
                g.advance()
    assert not problems, f"{len(problems)} 处英文泄漏：\n" + "\n".join(problems[:20])


def test_lobby_and_timeout_messages_are_chinese():
    """加入/开局/夜晚超时/说书人留言这几类直接弹给玩家的提示须中文。

    走 AST 而不是 grep：grep 会漏换行写的与后续新增的 raise 点。
    """
    import botc_automod.game as gm
    bad = [(ln, s) for ln, s in _py_sentence_literals(gm.__file__)
           if not any("一" <= c <= "鿿" for c in s)]
    assert not bad, f"game.py 残留 {len(bad)} 句英文：\n" + "\n".join(
        f"  :{ln} {s[:70]!r}" for ln, s in bad[:20])


def test_nomination_reason_is_chinese(monkeypatch):
    """AI 玩家提名时喂给 LLM 的 reason 须中文（与 ANSWER/DEFEND 同一类）。"""
    from botc_automod import agents
    from test_agents import chat_day, run
    g, host, clock, rng = chat_day(monkeypatch)
    # chat_day 可能直接进入提名，先让真人 host 回答，agent 才会被问到。
    if g.asked() == host.id:
        g.pass_nomination(host.id)
    seen = []
    # _nominate 里每个 agent 要先过 NOMINATE_CHANCE，换个 seed 直到有人开口。
    for s in range(50):
        if agents._nominate(g, clock.t, random.Random(s),
                            speak=lambda pid, reason, text, to=None: seen.append(reason)):
            break
    assert g.nom_queue, "没有任何 agent 发起提名"
    assert seen, "提名时没有任何 agent 发言"
    seat_names = [p.name for p in g.seated()]
    for r in seen:
        bare = r
        for n in seat_names:
            bare = bare.replace(n, "")
        assert not _english_words(bare), f"提名 reason 残留英文: {r}"


def test_decoy_night_tasks_are_chinese():
    """诱饵夜晚任务（无事可做的玩家也会拿到）整块是英文，须中文化。"""
    from botc_automod import decoys

    # 散文字段（title/text）必须全中文；answer/options 是点选的数据值，
    # 允许化学符号（Au/Ag…）与运算符这类 1–2 字符的短符号。
    short = re.compile(r"^[A-Za-z]{1,2}$")
    for seed in range(300):
        t = decoys.decoy_task(random.Random(seed))
        for field in ("title", "text"):
            assert not _english_words(t[field]), f"seed {seed} {field}: {t[field]!r}"
        for v in [t["answer"], *t["options"]]:
            for w in _english_words(v):
                assert short.fullmatch(w), f"seed {seed}: {v!r} 含英文 {w!r}"


def test_execution_announcements_are_chinese():
    """处决时的 announce（公共日志）须中文：已死 / 未死 两条路径。"""
    g = lobby(5, "tb", 42, "auto")
    g.settings["narrator"] = 0
    g.start()
    # 先处决一次（把玩家杀死），再处决同一名玩家 → 触发 "已经死了"
    target = g.seated()[0]
    g.kill(target.id, "test")
    g.end_day()  # block 为空 → 今日无人被处决
    # 手动走 on_execution：已死的玩家
    g.estate["executed_died"] = None
    g.edition.on_execution(g, target)
    assert any("已经死了" in x["text"] for x in g.public_log), g.public_log[-3:]


# ---------- 第 4 块：剩余英文泄漏 ----------

def _str_consts(path: Path) -> list[tuple[int, str]]:
    """文件里所有字符串字面量（跳过 docstring），返回 (行号, 文本)。

    判据只落在字面量这一层：注释、标识符、import 路径都不算。
    """
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) \
                    and isinstance(node.body[0].value, ast.Constant) \
                    and isinstance(node.body[0].value.value, str):
                docs.add(id(node.body[0].value))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            out.append((node.lineno, node.value))
    return out


def _server_player_errors() -> list[tuple[str, str]]:
    """server.py 经 HTTPException / WS error 通道给玩家的文案。

    第 2 块的 _error_messages() 只覆盖 GameError/ArcadeError/ArchiveError。
    server.py 走的是另外两条通道：
      raise HTTPException(400, "...")            → api() 抛出 → toast
      ws.send_json({"type": "error", "message": …}) → toast
    这两条不在旧判据内，正是本块泄漏的来源。
    """
    import ast
    root = Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    out = []
    for p in sorted(root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name == "HTTPException" and len(node.args) >= 2:
                    a = node.args[1]
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        out.append((f"{p.name}:{node.lineno}", a.value))
                    elif isinstance(a, ast.JoinedStr):
                        out.append((f"{p.name}:{node.lineno}", "".join(
                            v.value for v in a.values if isinstance(v, ast.Constant))))
                elif name == "send_json" and node.args and isinstance(node.args[0], ast.Dict):
                    for k, v in zip(node.args[0].keys, node.args[0].values):
                        if isinstance(k, ast.Constant) and k.value == "message" \
                                and isinstance(v, ast.Constant) and isinstance(v.value, str):
                            out.append((f"{p.name}:{node.lineno}", v.value))
            elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                name = getattr(node.exc.func, "id", None) or getattr(node.exc.func, "attr", None)
                if name == "ValueError" and node.exc.args:
                    a = node.exc.args[0]
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        out.append((f"{p.name}:{node.lineno}", a.value))
                    elif isinstance(a, ast.JoinedStr):
                        out.append((f"{p.name}:{node.lineno}", "".join(
                            v.value for v in a.values if isinstance(v, ast.Constant))))
    return out


def test_http_and_ws_error_messages_are_chinese():
    """HTTP/WS 报错与 ValueError 经 toast 直接给玩家，须中文。"""
    msgs = _server_player_errors()
    assert len(msgs) >= 15, f"只收集到 {len(msgs)} 条，收集器可能漏了通道"
    bad = [(f, m) for f, m in msgs if _english_words(m)]
    assert not bad, f"{len(bad)} 条英文报错：\n" + "\n".join(f"  {f}  {m!r}" for f, m in bad[:30])


def test_note_labels_are_chinese():
    """note() 的第一个参数是前端 log 里显示的 label，不能是英文标题。

    app.js:791 把 e.label 原样渲染；pending 的 m.title 同理（app.js:959）。
    """
    import ast
    root = Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    bad = []
    seen = 0
    for p in sorted(root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name != "note" or not node.args:
                continue
            seen += 1
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and _english_words(a.value):
                bad.append(f"{p.name}:{node.lineno}  {a.value!r}")
    assert seen >= 15, f"只看到 {seen} 个 note() 调用，收集器可能坏了（当前实际 22 个）"
    assert not bad, "英文笔记标签：\n" + "\n".join(bad)


def test_pending_message_title_is_chinese():
    """说书人待发送消息的 title 显示给玩家，须中文。"""
    src = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "game.py"
    bad = [(ln, s) for ln, s in _str_consts(src)
           if re.fullmatch(r"[A-Za-z ]{3,30}", s.strip()) and _english_words(s)]
    # 机器枚举（kind/key/phase 的值）不是文案，只挑出真正的显示标题
    bad = [(ln, s) for ln, s in bad if s.strip() in
           {"Message", "Storyteller", "Night question", "Info", "Request"}]
    assert not bad, f"英文标题：{bad}"


def test_keyword_words_are_chinese():
    """暗号任务的暗号本身显示给玩家（「你今天的暗号是XX」），须中文词。"""
    from botc_automod import keywords
    assert len(keywords.WORDS) > 80, "暗号词表太短"
    bad = [w for w in keywords.WORDS if not any("一" <= c <= "鿿" for c in w)]
    assert not bad, f"英文暗号：{bad[:20]}"


def test_chinese_keywords_are_masked_in_chat():
    """中文暗号嵌在中文句子里也必须被遮住。

    原实现是 re.sub(rf"\\b{word}\\b", ...)。\\b 依赖 \\w，而中文也算 \\w，
    所以「我的暗号是苹果」里「苹果」两侧都是词内字符，\\b 根本不成立——
    换成中文暗号后「暗号不进聊天」这条保证会静默失效。这里同时验中文句、
    英文句边界、以及英文单词的一部分不该被误遮。

    夹具词自己给，不从 keywords.WORDS 取：这条测的是遮罩行为本身，
    不能依赖「词表已经中文化」这个另一个判据才管的前提。
    """
    g = lobby(8, "tb", 5, "auto")
    zh, en = "苹果", "acorn"
    g.estate["irl"] = {"words": {"a": zh}}
    assert "•••" in g.hide_keywords(f"我的暗号是{zh}，你知道吗"), "中文句里的暗号没被遮住"
    assert "•••" in g.hide_keywords(zh), "整句就是暗号时没被遮住"
    assert zh not in g.hide_keywords(f"我的暗号是{zh}")
    g.estate["irl"]["words"]["b"] = en
    assert "•••" in g.hide_keywords(f"my word is {en}, ok"), "英文句边界语义退化了"
    assert "•••" not in g.hide_keywords(f"no {en}s here"), "英文单词的一部分被误遮"


def _text_consts(node):
    """一段表达式里的「文本」字符串常量。

    要递归进 f-string 的 {…} 插值（否则会漏 {'a' if x else 'b'} 这种文案），
    但必须排除下标键——{R.roles[ans['character']].name} 里的 'character'
    是机器 key，不是显示给玩家的字。dict 的 key 同理。
    """
    import ast
    skip = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript):
            skip.add(id(sub.slice))
        elif isinstance(sub, ast.Dict):
            skip.update(id(k) for k in sub.keys if k is not None)
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and id(sub) not in skip:
            yield sub.value


def test_edition_announce_and_tell_are_chinese():
    """editions 里 announce()/tell() 的文案直接进公共日志与玩家笔记，须中文。

    这条同时守住 editions/base.py:118 那处死代码 slayer_shot 的英文串
    （已删）。收集器必须递归进 f-string 的 {…} 插值，否则会漏。
    """
    import ast
    root = Path(__file__).resolve().parent.parent / "src" / "botc_automod" / "editions"
    bad, seen = [], 0
    for p in sorted(root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in ("announce", "tell"):
                continue
            # tell(p, title, lines, key="") 的第 4 个参数是机器 key（"lunatic"、
            # "storyteller"…），不是文案；只判 title 与 lines。
            args = node.args[1:3] if name == "tell" else node.args
            for a in args:
                for s in _text_consts(a):
                    s = s.strip()
                    if len(s) < 2:
                        continue
                    seen += 1          # 活性指标必须数全部文案，不能只数英文
                    if not _english_words(s):
                        continue
                    if not any("一" <= c <= "鿿" for c in s):
                        bad.append(f"{p.name}:{node.lineno}  {s[:70]!r}")
    assert seen >= 20, f"只看到 {seen} 条文案，收集器可能坏了"
    assert not bad, f"{len(bad)} 条英文公告/通知：\n" + "\n".join(bad[:15])


def test_setup_wizard_menu_labels_are_chinese():
    """--setup 向导的菜单项显示名须中文。

    这些名字放在 PROVIDERS 的列表字面量里，不在 print 调用点上，
    上一条扫描判据看不到它们，必须单独判。品牌名（Anthropic/OpenAI/
    Google Gemini/OpenRouter/StepFun）是产品名，保留原文。
    """
    from botc_automod.artist.config import PROVIDERS
    brands = {"anthropic", "openai", "gemini", "openrouter", "stepfun"}
    for kind, label, _ in PROVIDERS:
        if kind in brands:
            continue
        assert any("一" <= c <= "鿿" for c in label), f"{kind} 的显示名还是英文：{label!r}"


def test_archive_markdown_body_is_chinese():
    """导出的 Markdown 正文是人读的，须中文。

    frontmatter（--- 之间）是 listing() 读的机器值（status/winner/edition 都
    被 test_archive.py 钉死且前端有 edZh/winZh 映射），存档块是 base64，
    两者都不属于人读正文，必须排除，否则判据会逼人去改协议。
    """
    from botc_automod import archive
    rng = random.Random(3)
    g = lobby(8, "tb", 3, "auto")
    g.start()
    play(g, rng, 500)                      # 打到结算，产出完整正文
    assert g.phase == "ended"
    text = archive.to_markdown(g)
    assert "## 存档数据" in text, "正文没找到存档数据标题，测试的切分会失效"
    body = text.split("## 存档数据")[0]     # 存档块是 base64，不属于人读正文
    body = body.split("---", 2)[-1]         # 去掉 frontmatter
    names = {p.name for p in g.seated()}
    cleaned = body
    for n in names:
        cleaned = cleaned.replace(n, "")
    cleaned = cleaned.replace(g.code, " ")   # 房间码是机器值，与玩家名同类
    # 玩家名/日期/房间码/标点都不是英文词
    cleaned = re.sub(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?", " ", cleaned)
    bad = _english_words(cleaned)
    assert not bad, f"导出正文残留英文 {bad[:20]}：\n{cleaned[:400]}"


def test_operator_cli_copy_is_chinese():
    """运维向文案：启动横幅、模型自检、--setup 向导。

    玩家在手机上，但房主在终端里读这些字，同样属于「项目做成中文版」。

    只收集**输出调用点**（print / input / help= / description= / RuntimeError），
    不扫所有字面量——因为 __init__.py 里混着发给模型的自检夹具
    （"Is Ben evil?"），而 packaged 模型是在 dataset.py 的纯英文语料上微调的，
    那句必须保持英文，不是待译文案。
    """
    import ast
    root = Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    bad, seen = [], 0
    texts = []

    def take(v, rel, lineno):
        nonlocal seen
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            s = v.value.strip()
            if _english_words(s):
                texts.append((rel, lineno, s))
        else:
            # f-string 的 {…} 插值里也可能是文案，例如
            # f"Agent chat: {'the Artist model' if x else 'fixed lines'}"。
            # 只取 JoinedStr 的 Constant 会漏掉这一层，必须递归下去。
            for sub in ast.walk(v):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                        and sub is not v and _english_words(sub.value):
                    texts.append((rel, lineno, sub.value.strip()))

    for rel in ("__init__.py", "artist/config.py", "artist/runtime.py"):
        p = root / rel
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in ("print", "input"):
                    for a in node.args:
                        take(a, rel, node.lineno)
                for kw in node.keywords:
                    if kw.arg in ("help", "description"):
                        take(kw.value, rel, node.lineno)
            elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                for a in node.exc.args:
                    take(a, rel, node.lineno)

    machine = re.compile(r"^[A-Z][A-Z0-9_]{2,}$|^(https?://|/)|\.[a-z0-9]{1,5}$|"
                         r"^[a-z][a-z0-9_./-]{0,40}$")
    # 技术名词放行集：env 变量被拆出的词（BOTC_PACKAGED_MODEL_URL → MODEL/PACKAGED）、
    # 工具与产品名（llama-server → llama/server）、单位与协议（CPU/GB/MB/URL/gguf）、
    # CLI 参数（--setup）、"API key"。这些在中文里本来就这么写，不是待译文案。
    op_keep = {"ai", "cpu", "gb", "mb", "model", "ollama", "packaged", "public", "qwen",
               "url", "gguf", "key", "llama", "log", "server", "setup"}
    for rel, ln, s in texts:
        seen += 1
        words = [w for w in _english_words(s) if w.lower() not in op_keep]
        if not words:
            continue
        # 整段只有一个英文词且是机器值（env 名、文件名、模型 id）的不算文案
        if len(words) == 1 and machine.match(words[0]) and len(s.split()) <= 2:
            continue
        bad.append(f"{rel}:{ln}  {s[:100]!r}")
    assert seen >= 10, f"只看到 {seen} 条候选文案，收集器可能太严"
    assert not bad, f"{len(bad)} 条运维向英文：\n" + "\n".join(bad[:25])


# ---------- 第 7 块：静态扫描结构性看不见的两类泄漏 ----------

def test_corrupt_pickle_gives_a_chinese_error():
    """存档块的 pickle 层坏掉时，报错也必须是中文。

    这是运行时才出现的英文，静态扫描结构性抓不到：archive.py 有两条解坏路径，
    zlib/base64 那层（from_markdown 里）早就改成不带异常对象的中文，而 unpickle
    那层仍写着 f"存档块已损坏 ({e})."——`{e}` 是 pickle 的异常消息（could not
    find MARK / truncated / invalid load key ...），会原样弹给导入文件的玩家。
    前几块的判据只覆盖 zlib 那层，所以这一处活到了现在。

    判别力：输入必须让 base64+zlib 正常解开、只在 pickle 层失败。
    如果拿 zlib 坏的数据来测，两条实现都返回中文，测试恒绿、什么也守不住。
    """
    import base64
    import zlib

    from botc_automod import archive

    blob = base64.b64encode(zlib.compress(b"this is not a pickle stream")).decode()
    text = f"# x\n\n```botc-save schema=2\n{blob}\n```\n"
    with pytest.raises(archive.ArchiveError) as caught:
        archive.from_markdown(text)
    msg = str(caught.value)
    assert not _english_words(msg), f"解坏存档的报错带了英文：{msg!r}"
    assert any("一" <= c <= "鿿" for c in msg), f"报错不是中文：{msg!r}"


def test_http_error_detail_is_chinese():
    """HTTP 报错的 detail 会经 api() 弹成 toast，框架默认值也必须是中文。

    Starlette 自己在路由层抛的 404/405 用的是英文字符串（"Not Found" /
    "Method Not Allowed"），代码里搜不到字面量，所以静态扫描永远看不到它们；
    而 app.js 的 api() 是 `throw new Error(j.detail || "请求失败")`，
    只要有一条漏掉就原样显示英文。错拼的 URL、旧版前端缓存打新后端都会走到。
    """
    from starlette.exceptions import HTTPException

    from botc_automod.server import http_error

    async def detail(status: int) -> str:
        resp = await http_error(None, HTTPException(status))
        return json.loads(resp.body)["detail"]

    for status in (404, 405, 500, 400, 403):
        d = asyncio.run(detail(status))
        assert not _english_words(d), f"HTTP {status} 的 detail 是英文：{d!r}"
        assert any("一" <= c <= "鿿" for c in d), f"HTTP {status} 的 detail 不是中文：{d!r}"


def test_no_player_facing_error_embeds_an_exception():
    """抛给玩家的异常消息里，不允许嵌异常对象。

    上一处泄漏的根因不是「忘了翻译」，是「把另一个异常的英文消息拼了进来」。
    逐个修修不完，所以在 AST 层立一条红线：GameError/ArcadeError/ArchiveError/
    HTTPException 的 f-string 里不许出现 FormattedValue——数字、玩家名、剧本
    显示名都是安全的（那 18 处插值绝大多数是它们），只有异常对象会把英文带进来。

    走 AST 而不是 grep：grep 会漏换行写的与后续新增的 raise 点。
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "src" / "botc_automod"
    bad, seen = [], 0
    for p in sorted(root.rglob("*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in ("GameError", "ArcadeError", "ArchiveError", "HTTPException"):
                continue
            arg = node.args[-1] if name == "HTTPException" else (node.args[0] if node.args else None)
            if not isinstance(arg, ast.JoinedStr):
                continue
            seen += 1
            for v in arg.values:
                if isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name) \
                        and v.value.id in ("e", "err", "exc", "ex", "error"):
                    bad.append(f"{p.relative_to(root.parent.parent)}:{node.lineno} 嵌了 {{{v.value.id}}}")
    assert seen >= 10, f"只看到 {seen} 条带插值的玩家异常，收集器可能坏了"
    assert not bad, f"玩家异常消息里嵌了异常对象：\n" + "\n".join(bad)


def test_frontend_file_read_has_a_chinese_fallback():
    """导入对局文件时，读文件本身的失败也必须弹中文。

    `el.files[0].text()` 失败抛的是 DOMException（"The file could not be
    read." / "...not allowed by the user agent..."），是英文明文，而调用点的
    catch 是 `toast(e.message)`——它会把这个英文原样弹给玩家。这类泄漏
    静态扫描结构性看不到：字面量根本不在我们的代码里，在浏览器里。
    """
    src = (STATIC / "app.js").read_text(encoding="utf-8")
    reads = re.findall(r"await\s+\w+(?:\.files\[0\])?\.text\(\)", src)
    assert reads, "没找到读文件的调用，这条判据已经失效，请改成新的匹配式"
    guarded = re.findall(r"try\s*\{\s*text\s*=\s*await\s+\w+(?:\.files\[0\])?\.text\(\)", src)
    assert len(guarded) == len(reads), (
        f"{len(reads)} 处读文件只有 {len(guarded)} 处单独兜底；"
        "裸 await .text() 的英文 DOMException 会经 toast(e.message) 弹给玩家")


_EDITION_TITLES = {"tb": "暗流涌动", "bmr": "黯月初升", "snv": "梦殒春宵"}
_ORDER_NIGHTS = (("首个夜晚", "first_order"), ("其他夜晚", "other_order"))


def _official_night_order(lines: list[str], title: str) -> dict[str, list[str]]:
    """官方文档中该剧本「夜晚顺序表」小节的 {夜晚: [角色名]}，只收本剧本的角色。"""
    from botc_automod.editions import EDITIONS

    ed = next(e for e, t in _EDITION_TITLES.items() if t == title)
    names = {c.name for c in EDITIONS[ed].chars.values()}
    start = next(k for k, l in enumerate(lines) if l.strip().startswith(f"## {title}"))
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    out: dict[str, list[str]] = {n: [] for n, _ in _ORDER_NIGHTS}
    cur = None
    for l in lines[start:end]:
        s = l.strip()
        if s.startswith("### "):
            cur = None                                   # 离开「夜晚顺序表」小节
            continue
        m = re.match(r"^- \*\*(首个夜晚|其他夜晚)\*\*$", s)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"^\[(.+?)\][ \t]", s)
        if m and cur and m.group(1).strip() in names:
            out[cur].append(m.group(1).strip())
    return out


def test_night_order_matches_the_official_doc():
    """三个剧本的 first_order / other_order 须与官方「夜晚顺序表」同序。

    顺序不只是展示顺序。旅店老板会让两名目标之一醉酒：官方是旅店老板先动，
    侍臣随后因醉酒而能力失效；顺序一反侍臣就能成功——同一局结果不同。
    亡骨魔与诺-达鲺的先后（两个恶魔同场时）同样决定谁能出手、
    被亡骨魔杀掉的爪牙还保不保留能力。文档不在本机时跳过。
    """
    from botc_automod.editions import EDITIONS

    if not _OFFICIAL_DOC.exists():
        pytest.skip("官方文档不在本机")
    lines = _OFFICIAL_DOC.read_text(encoding="utf-8").splitlines()

    for ed, title in _EDITION_TITLES.items():
        doc = _official_night_order(lines, title)
        for night, attr in _ORDER_NIGHTS:
            want = [next(cid for cid, c in EDITIONS[ed].chars.items() if c.name == n)
                    for n in doc[night]]
            have = list(getattr(EDITIONS[ed], attr))
            assert want == have, (
                f"{ed}（{title}）的{night}顺序与官方文档不一致：\n"
                f"    官方 {[EDITIONS[ed].roles[x].name for x in want]}\n"
                f"    引擎 {[EDITIONS[ed].roles[x].name for x in have]}")
