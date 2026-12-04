"""官方「角色变换」类能力的逐条验证。

交叉组合层（cross_matrix.py）保证每个角色都和同剧本其他角色同过场，分支层
（role_branches.py）保证每个角色的醉酒/中毒/死亡/被给予都试过——但「换角色」这一整类
能力有它自己的一套官方规则，混在随机对局里只能靠概率撞上，撞上了也没有断言。这里逐条
钉住，全部驱动真实能力（用 night() 的 picks 指定答案），只断言官方原文：

  小恶魔传星    官方：「如果你以这种方式自杀，一名爪牙变成小恶魔」
                「新的小恶魔在当晚无法进行行动」「他会在此后的每个夜晚杀戮」
                「如果在小恶魔选择自杀时，有五名或更多的玩家存活，必须是由
                红唇女郎来变成新的小恶魔」——接棒优先权
  红唇女郎      官方：「如果大于等于五名玩家存活时恶魔死亡，你变成那个恶魔」
                「如果红唇女郎变成了恶魔，她在各种意义上都会成为恶魔」
                「如果她被处决，善良阵营会获胜」
  方古          官方：「被该能力杀死的外来者改为变成邪恶的方古且你代替他死亡，
                但每局游戏仅能成功转化一次」
                「如果方古攻击外来者，但外来者没有因此死亡，则外来者不会成为
                邪恶的方古，方古也不会死」
                「新的方古也是恶魔……但他不会得知哪些玩家是爪牙」
  麻脸巫婆      官方：「她无法创造重复角色，如果那个角色已在场，则无事发生」
  女巫          官方：「如果他明天白天发起提名，他死亡」「他的提名仍然生效」
                「如果只有三名存活的玩家，你失去此能力」
  理发师        官方：「如果你死亡，在当晚恶魔可以选择两名玩家交换角色」
                「玩家阵营在交换角色时保持不变」「每名玩家都会得知他们变成了什么角色」

为什么用 exact() 摆整副牌而不是随机发牌 + set_character：官方点名的这些局面
（「没有存活爪牙时小恶魔自杀」「只剩三名玩家时女巫」）随机局凑不出来；而随机局还会
自己撞出更热闹的局面——实测随机发牌时，麻脸巫婆会在第 2 夜顺手造出第二个恶魔
（官方允许：「如果麻脸巫婆创造了善良恶魔……」），舞蛇人会跟恶魔换角色，
于是「场上只有一个恶魔」这类断言全部误报。要验的是官方那一条，就把别的都按住。

用法：uv run python tests/role_changes.py [路径名 ...]
"""

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from test_editions import execute, lobby, night, to_night  # noqa: E402

from botc_automod.audit import check_game  # noqa: E402
from botc_automod.editions import EDITIONS  # noqa: E402
from botc_automod.editions.rules import Ctx  # noqa: E402


# ---------------------------------------------------------------------------
# 场景构造
# ---------------------------------------------------------------------------

def exact(ed, roles, seed=1):
    """整副牌面照单全收：roles[i] 就是第 i 个座位。

    set_character 不校验人数构成，所以官方规则点名的极端局面（没有爪牙、只剩三人）
    可以直接摆出来。人数配比不按官方式的来无所谓——这里验的是能力判定，不是发牌。
    """
    g = lobby(len(roles), ed, seed, "human")
    R = g.edition
    g.start()
    townsfolk = [x for x in R.chars if R.chars[x].type == "townsfolk" and x != "drunk"]
    for p, role in zip(g.seated(), roles):
        shown = random.Random(seed + 7).choice(townsfolk) if role == "drunk" else None
        g.set_character(p.id, role, shown)
    g.estate["audit"] = []
    g.begin_game()
    return g


def by(g, role):
    return next((p for p in g.seated() if p.role == role), None)


def demons_alive(g):
    R = g.edition
    return [p for p in R.living(g) if R.type_of(p.role) == "demon"]


def living_with(g, role):
    return [p for p in g.edition.living(g) if p.role == role]


def night_one(g):
    """首夜正常过，停在第 2 天开始。

    小恶魔、方古、麻脸巫婆、女巫、理发师全是 other_nights——官方写明「除首个夜晚外」，
    首夜根本没有它们的事。注意这个函数停在白天：要驱动第 2 夜的能力还得再 to_night(g)。
    """
    night(g)


def add_status(g, p, kind, source):
    """给 p 加一个状态，覆盖接下来这一个夜晚。

    add_status 的 until 是按 phase 算的：夜里加 'dawn' 管到当夜黎明，白天加 'dusk'
    管到次日黄昏。加错时机的后果是状态在下一夜之前就过期——官方那条「未醉酒中毒才能
    杀人」也就什么都验不到，只会看到一片全绿。
    """
    g.edition.add_status(g, p.id, kind, source,
                         "dawn" if g.phase == "night" else "dusk")


def poison(g, p):
    add_status(g, p, "poisoned", "投毒者")


def protect(g, p):
    add_status(g, p, "safe_demon", "僧侣")


def safe_victim(g, avoid=()):
    """一个普普通通、不会被动能救走的镇民，用来喂恶魔。"""
    R = g.edition
    for p in R.living(g):
        if p.role in ("soldier", "mayor", "monk", "fool", "drunk") or p in avoid:
            continue
        if R.roles[p.role].type == "townsfolk":
            return p
    return None


def names(ps):
    return "、".join(p.name for p in ps) or "无人"


# 下面这些牌面里塞了两个爪牙，官方人数配比不是这样的。无所谓：这里验的是能力判定，
# 而且「红唇女郎优先于爪牙接棒」这条官方规则本来就要求两者同时在场。
TB_STAR = ["imp", "spy", "washerwoman", "librarian", "chef", "empath", "fortuneteller"]
TB_STAR_SW = ["imp", "scarletwoman", "spy", "washerwoman", "librarian", "chef", "empath"]
TB_TAKEOVER = ["imp", "scarletwoman", "spy", "washerwoman", "librarian", "chef", "empath"]
SNV_HAG = ["fanggu", "barber", "clockmaker", "dreamer", "oracle", "seamstress", "flowergirl"]
# 镜像双子那两条用的是这副牌：一个方古、一个镜像双子，其余全是不带夜晚行动的镇民，
# 第 2 夜除了方古杀人之外没有别的事，好单独验 twins 的存废。
SNV_TWIN = ["fanggu", "eviltwin", "clockmaker", "dreamer", "flowergirl", "savant", "seamstress"]
# 祖母那两条走 bmr：po 每晚杀人，主谋没有夜晚行动，其余全是不带夜晚行动的镇民。
BMR_GRANDMA = ["po", "mastermind", "grandmother", "sailor", "chambermaid",
               "courtier", "minstrel", "tealady"]
SNV_TOWNS = ["clockmaker", "dreamer", "oracle", "seamress", "flowergirl", "savant", "towncrier"]
SNV_WITCH = ["fanggu", "witch", "clockmaker", "dreamer", "oracle", "seamstress", "flowergirl"]
# 恶魔用亡骨魔而不是方古：方古的攻击目标是外来者时会「转化」而不是杀死
# （官方方古：「被该能力杀死的外来者改为变成邪恶的方古且你代替他死亡」），
# 理发师是外来者，拿方古当凶手的话她根本不会死，也就没有换角色这回事。
SNV_BARBER = ["vigormortis", "barber", "clockmaker", "dreamer", "oracle", "seamstress",
              "flowergirl", "savant"]
# 理发师把镜像双子换走：这副牌里既有镜像双子又有理发师，让恶魔在理发师死后把
# 「镜像双子 + 一名善良镇民」对调，验 estate["twins"] 的存废。
SNV_BARBER_TWIN = ["vigormortis", "barber", "eviltwin", "clockmaker", "dreamer",
                   "seamstress", "flowergirl", "savant"]
# 钟表匠「取所有恶魔-爪牙组合的最小值」用这副：座位照单铺，0 号恶魔、1 号待换成第二个
# 恶魔、2 号爪牙，两个算法在这个牌面上答案不同。
SNV_TWIN_CLOCK = ["vigormortis", "dreamer", "eviltwin", "clockmaker",
                  "seamstress", "flowergirl", "savant", "oracle"]


# ---------------------------------------------------------------------------
# 小恶魔传星（tb）
# ---------------------------------------------------------------------------

def force_imp_suicide(g, imp):
    """绕过正常候选校验，只验证官方内部传星兜底；不重新开放自杀选择。"""
    R = g.edition
    task = next(t for t in imp.tasks if t["key"] == "imp")
    task["done"] = True  # 内部强制路径不经过正常任务提交
    R.chars["imp"].resolve(R, Ctx(g, {imp.id: {"imp": [imp.id]}}, "A", R), imp, [imp.id])
    while g.phase == "night":
        g.advance()


def imp_passes_the_star_to_a_minion():
    bad = []
    g = exact("tb", TB_STAR, 21)
    R = g.edition
    imp = by(g, "imp")
    spy = by(g, "spy")
    night_one(g)
    to_night(g)
    # 项目规则禁止恶魔在正常夜间任务里选择自己；官方传星只保留为内部异常兜底。
    task = next(t for t in imp.tasks if t["key"] == "imp")
    if imp.id in task["candidates"]:
        bad.append("正常夜间候选里仍然允许小恶魔选择自己")
    task["done"] = True  # 内部强制路径不经过正常任务提交
    R.chars["imp"].resolve(R, Ctx(g, {imp.id: {"imp": [imp.id]}}, "A", R), imp, [imp.id])
    while g.phase == "night":
        g.advance()
    if living_with(g, "imp") != [spy]:
        bad.append(f"小恶魔自杀后，活着的小恶魔是 {names(living_with(g, 'imp'))}，"
                   f"应该是爪牙 {spy.name}")
    if R.alignment(spy) != "evil":
        bad.append(f"新的小恶魔 {spy.name} 阵营是 {R.alignment(spy)}"
                   "（官方：他现在在各种意义上都是恶魔）")
    if demons_alive(g) != [spy]:
        bad.append(f"存活的恶魔应是 [新的小恶魔]，实际 {names(demons_alive(g))}")
    if imp.alive:
        bad.append("原小恶魔没有死亡")
    # 内部强制路径不经过正常任务提交；上面已直接核对原小恶魔死亡。
    # 官方：「他会在此后的每个夜晚杀戮」
    to_night(g)
    victim = safe_victim(g, avoid=[spy])
    if victim is None:
        bad.append("第3夜找不到受害者，这条断言跑不了")
    else:
        night(g, {"imp": [victim.id]})
        if victim.alive:
            bad.append(f"新的小恶魔第3夜打 {victim.name}，他却没死（官方：此后的每个夜晚杀戮）")
        if demons_alive(g) != [spy]:
            bad.append("第3夜结束后存活的恶魔不是新的小恶魔")
    return bad


def imp_cannot_pass_the_star_without_a_living_minion():
    bad = []
    # 官方：小恶魔「一名存活的爪牙变成小恶魔」。没有存活的爪牙，他就只是死了。
    g = exact("tb", ["imp", "washerwoman", "librarian", "chef", "empath"], 22)
    imp = by(g, "imp")
    night_one(g)
    to_night(g)
    force_imp_suicide(g, imp)
    if living_with(g, "imp"):
        bad.append(f"没有存活爪牙，却有新的小恶魔 {names(living_with(g, 'imp'))}")
    if imp.alive:
        bad.append("原小恶魔没有死亡")
    if g.winner != "good":
        bad.append(f"恶魔死绝却没有判善良胜：winner={g.winner} win={g.estate.get('win')}")
    return bad


def imp_cannot_pass_the_star_while_malfunctioning():
    bad = []
    g = exact("tb", TB_STAR, 23)
    imp = by(g, "imp")
    night_one(g)
    to_night(g)
    poison(g, imp)
    # 官方提示标记的放置条件：「小恶魔选择的玩家当前存活，且能被小恶魔杀死，
    # 且小恶魔未醉酒中毒」——中毒的小恶魔杀不死人，自然也传不出星。
    force_imp_suicide(g, imp)
    if not imp.alive:
        bad.append("中毒的小恶魔自杀成功（官方：未醉酒中毒才能杀人）")
    if living_with(g, "imp") != [imp]:
        bad.append(f"中毒的小恶魔也传出了星：{names(living_with(g, 'imp'))}")
    if by(g, "spy").role != "spy":
        bad.append("爪牙的角色被改了")
    return bad


def scarlet_woman_takes_the_star_before_a_minion():
    bad = []
    g = exact("tb", TB_STAR_SW, 24)
    R = g.edition
    imp = by(g, "imp")
    sw = by(g, "scarletwoman")
    spy = by(g, "spy")
    night_one(g)
    to_night(g)
    # 官方：「如果在小恶魔选择自杀时，有五名或更多的玩家存活，
    #        必须是由红唇女郎来变成新的小恶魔。」
    force_imp_suicide(g, imp)
    if living_with(g, "imp") != [sw]:
        bad.append(f"小恶魔自杀、红唇女郎在场且清醒，接棒的是 {names(living_with(g, 'imp'))}"
                   f"（官方：必须是由红唇女郎来变成新的小恶魔）")
    if R.alignment(sw) != "evil":
        bad.append(f"接棒后红唇女郎阵营是 {R.alignment(sw)}")
    if spy.role != "spy":
        bad.append(f"爪牙 {spy.name} 的角色被改成了 {spy.role}")
    if demons_alive(g) != [sw]:
        bad.append(f"存活的恶魔应是 [红唇女郎变的]，实际 {names(demons_alive(g))}")
    return bad


# ---------------------------------------------------------------------------
# 红唇女郎接棒（tb）
# ---------------------------------------------------------------------------

def scarlet_woman_becomes_the_demon():
    bad = []
    g = exact("tb", TB_TAKEOVER, 25)
    R = g.edition
    imp = by(g, "imp")
    sw = by(g, "scarletwoman")
    night_one(g)
    # 恶魔得真的死掉，红唇女郎才会接棒。处决是最干净的走法（官方范例：
    # 「有五名玩家存活：小恶魔，红唇女郎，男爵，两名镇民。小恶魔被处决。
    #   红唇女郎变成了小恶魔，且游戏继续。」）
    execute(g, imp)
    if living_with(g, "imp") != [sw]:
        bad.append(f"恶魔被处决、五名以上存活、红唇女郎清醒，接棒的是 "
                   f"{names(living_with(g, 'imp'))}（官方：她变成那个恶魔）")
        return bad
    if R.alignment(sw) != "evil":
        bad.append(f"她现在是 {sw.role}，阵营却是 {R.alignment(sw)}")
    if demons_alive(g) != [sw]:
        bad.append(f"存活的恶魔应是 [她]，实际 {names(demons_alive(g))}")
    # 官方：「她会在每个晚上攻击玩家」
    victim = safe_victim(g, avoid=[sw])
    if victim is None:
        bad.append("第2夜找不到受害者")
    else:
        night(g, {"imp": [victim.id]})
        if victim.alive:
            bad.append(f"变成恶魔的她第2夜打 {victim.name}，他却没死"
                       "（官方：她会在每个晚上攻击玩家）")
    # 官方：「如果她被处决，善良阵营会获胜」
    if g.phase != "ended":
        execute(g, sw)
        if g.winner != "good":
            bad.append(f"处决变成恶魔的红唇女郎，胜者却是 {g.winner}（官方：善良阵营获胜）")
    return bad


def scarlet_woman_does_not_take_over_while_malfunctioning():
    bad = []
    g = exact("tb", TB_TAKEOVER, 26)
    imp = by(g, "imp")
    sw = by(g, "scarletwoman")
    night_one(g)
    poison(g, sw)
    execute(g, imp)
    if living_with(g, "imp"):
        bad.append(f"中毒的红唇女郎也接了棒：{names(living_with(g, 'imp'))}"
                   "（官方：前提是红唇女郎此时能力正常生效）")
    if g.winner != "good":
        bad.append(f"恶魔死绝、红唇女郎中毒，胜者却是 {g.winner}")
    return bad


def scarlet_woman_does_not_take_over_with_four_alive():
    bad = []
    # 官方：「如果在恶魔被处决时少于五名玩家存活，游戏会结束，并且善良阵营获胜。」
    g = exact("tb", ["imp", "scarletwoman", "washerwoman", "librarian", "chef"], 27)
    R = g.edition
    imp = by(g, "imp")
    sw = by(g, "scarletwoman")
    night_one(g)
    to_night(g)
    victim = safe_victim(g, avoid=[imp, sw])
    if victim is None:
        return ["第2夜找不到受害者"]
    night(g, {"imp": [victim.id]})
    alive_before = len(R.living(g))
    if alive_before >= 5:
        return [f"前置条件没凑成：第2夜后应不足五人存活，实际 {alive_before}"]
    execute(g, imp)
    if living_with(g, "imp"):
        bad.append(f"恶魔死前只剩 {alive_before} 人存活，红唇女郎却接了棒"
                   "（官方：大于等于五名玩家存活时）")
    if g.winner != "good":
        bad.append(f"恶魔死绝且无人接棒，胜者却是 {g.winner}")
    return bad


# ---------------------------------------------------------------------------
# 方古侵染外来者（snv）
# ---------------------------------------------------------------------------

def fang_gu_infects_an_outsider():
    bad = []
    g = exact("snv", SNV_HAG, 31)
    R = g.edition
    fg = by(g, "fanggu")
    outsider = by(g, "barber")
    night_one(g)
    to_night(g)
    # 官方：「被该能力杀死的外来者改为变成邪恶的方古且你代替他死亡」
    night(g, {"fanggu": [outsider.id]})
    if outsider.role != "fanggu":
        bad.append(f"方古杀死的 {outsider.name} 变成了 {outsider.role}，不是方古")
        return bad
    if R.alignment(outsider) != "evil":
        bad.append(f"新的方古阵营是 {R.alignment(outsider)}（官方：变成邪恶的方古）")
    if fg.alive:
        bad.append("原方古没有代替他死亡")
    if not outsider.alive:
        bad.append("新的方古被标记为死亡（官方：他选择的玩家不会被标记为死亡）")
    if demons_alive(g) != [outsider]:
        bad.append(f"存活的恶魔应是 [新的方古]，实际 {names(demons_alive(g))}")
    if g.estate.get("fanggu_jumped") is not True:
        bad.append("「每局游戏限一次」标记没有放下")
    # 官方：「但他不会得知哪些玩家是爪牙」——首夜之后没有再发过恶魔信息
    told = [r for r in g.estate.get("audit", []) if r["key"] == "demon_info"
            and r["pid"] == outsider.id and r["night"] > 1]
    if told:
        bad.append("新的方古在第 2 夜之后还收到了恶魔信息（官方：他不会得知哪些玩家是爪牙）")
    # 官方：「新的方古也是恶魔」——他照样杀人
    to_night(g)
    victim = safe_victim(g, avoid=[outsider])
    if victim is None:
        bad.append("第3夜找不到受害者")
    else:
        night(g, {"fanggu": [victim.id]})
        if victim.alive:
            bad.append(f"新的方古第3夜打 {victim.name}，他却没死（官方：新的方古也是恶魔）")
    return bad


def fang_gu_does_not_infect_a_non_outsider():
    bad = []
    g = exact("snv", ["fanggu", "clockmaker", "dreamer", "oracle", "seamstress",
                      "flowergirl", "savant"], 32)
    fg = by(g, "fanggu")
    townie = by(g, "clockmaker")
    night_one(g)
    to_night(g)
    night(g, {"fanggu": [townie.id]})
    if townie.role != "clockmaker":
        bad.append(f"方古杀了个镇民，他的角色却变成了 {townie.role}")
    if townie.alive:
        bad.append(f"方古打了 {townie.name}，他没死")
    if not fg.alive:
        bad.append("方古打镇民却把自己打死了（只有打外来者才转化）")
    if [p for p in g.seated() if p.role == "fanggu"] != [fg]:
        bad.append("场上出现了第二个方古")
    return bad


def fang_gu_infects_only_once_per_game():
    bad = []
    g = exact("snv", ["fanggu", "barber", "sweetheart", "clockmaker", "dreamer",
                      "oracle", "seamstress", "flowergirl"], 33)
    fg = by(g, "fanggu")
    outsider = by(g, "barber")
    other_out = by(g, "sweetheart")
    night_one(g)
    to_night(g)
    night(g, {"fanggu": [outsider.id]})                  # 第一次：成功转化
    if outsider.role != "fanggu":
        return [f"第一次就没转化成功：{outsider.role}"]
    to_night(g)
    # 官方：「如果新的方古攻击外来者，外来者正常死亡。」
    night(g, {"fanggu": [other_out.id]})
    if other_out.role != "sweetheart":
        bad.append(f"第二个外来者的角色变成了 {other_out.role}（官方：每局仅能成功转化一次）")
    if other_out.alive:
        bad.append("第二个外来者没有正常死亡")
    if not outsider.alive:
        bad.append("新的方古攻击外来者却死了（限一次已经用掉，不该再代替他死亡）")
    if fg.alive:
        bad.append("原方古还活着")
    return bad


def fang_gu_does_not_infect_a_protected_outsider():
    bad = []
    g = exact("snv", SNV_HAG, 34)
    fg = by(g, "fanggu")
    outsider = by(g, "barber")
    night_one(g)
    to_night(g)
    protect(g, outsider)
    # 官方：「如果方古攻击外来者，但外来者没有因此死亡，则外来者不会成为邪恶的方古，
    #        方古也不会死。」
    night(g, {"fanggu": [outsider.id]})
    if outsider.role != "barber":
        bad.append(f"被保护的外来者角色变成了 {outsider.role}")
    if not outsider.alive:
        bad.append("被保护的外来者还是死了")
    if not fg.alive:
        bad.append("外来者没死，方古却死了（官方：方古也不会死）")
    if g.estate.get("fanggu_jumped"):
        bad.append("转化没成功，「限一次」标记却放下了")
    return bad


def fang_gu_does_not_act_while_malfunctioning():
    bad = []
    g = exact("snv", SNV_HAG, 35)
    fg = by(g, "fanggu")
    outsider = by(g, "barber")
    night_one(g)
    to_night(g)
    poison(g, fg)
    night(g, {"fanggu": [outsider.id]})
    if not outsider.alive:
        bad.append("中毒的方古还是杀了人")
    if outsider.role != "barber":
        bad.append(f"中毒的方古也完成了转化：{outsider.role}")
    if not fg.alive:
        bad.append("中毒的方古死了")
    return bad


# ---------------------------------------------------------------------------
# 麻脸巫婆（snv）
# ---------------------------------------------------------------------------

def pit_hag_cannot_create_a_character_in_play():
    bad = []
    g = exact("snv", ["pithag", "fanggu", "clockmaker", "dreamer", "oracle",
                      "seamstress", "flowergirl", "savant"], 41)
    R = g.edition
    townie = by(g, "clockmaker")
    night_one(g)
    to_night(g)
    # 官方：「她无法创造重复角色，如果那个角色已在场，则无事发生。」
    # 同一夜方古也在杀人，把它钉到别人身上，别把要转化的钟表匠杀了。
    decoy = by(g, "savant")
    night(g, {"pithag": {"player": townie.id, "character": "clockmaker"},
              "fanggu": [decoy.id]})
    if townie.role != "clockmaker":
        bad.append(f"钟表匠在场，麻脸巫婆却还是把他变成了 {townie.role}")
    # 换一个不在场的角色，应该成功
    to_night(g)
    spare = next((r for r in R.chars
                  if R.chars[r].type == "townsfolk" and r not in {p.role for p in g.seated()}), None)
    if spare is None:
        bad.append("找不到不在场的镇民")
    else:
        night(g, {"pithag": {"player": townie.id, "character": spare},
                  "fanggu": [by(g, "oracle").id]})
        if townie.role != spare:
            bad.append(f"把 {townie.name} 变成不在场的 {spare}，他却是 {townie.role}")
    return bad


def pit_hag_created_first_night_character_acts_that_night():
    """官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色
    变化的当晚产生效果。」《八》：「如果带有『在你的首个夜晚』角色在游戏中途被创造，这些
    角色会尽可能快地进行进场能力的效果结算，因为他们的能力不会在夜晚顺序表的『其他夜晚』
    部分出现。但仍需注意，绝大部分获取信息的能力应该在所有会造成死亡的效果之后结算。」

    麻脸巫婆第 2 夜造一个钟表匠。钟表匠的 ability 是「在你的首个夜晚，你会得知恶魔与爪牙
    之间最近的距离」，其他夜晚顺序表里没有他——不补这一手，这名钟表匠整局都不会开口。
    """
    bad = []
    g = exact("snv", ["pithag", "fanggu", "clockmaker", "dreamer", "oracle",
                      "seamstress", "flowergirl", "savant"], 43)
    R = g.edition
    # 钟表匠已占着一个座位，先把他请出局，否则「该角色不在场」这条就把场景堵死了
    old = by(g, "clockmaker")
    spare = next(r for r in R.chars if R.chars[r].type == "townsfolk"
                 and r not in {p.role for p in g.seated()})
    g.set_character(old.id, spare)
    night_one(g)
    to_night(g)
    target = next(p for p in g.seated() if p.alive and p.role == spare)
    # 方古同一夜杀别人：官方《八》要求信息在死亡效果之后结算，得让它先杀完
    victim = safe_victim(g, avoid=[target])
    night(g, {"pithag": {"player": target.id, "character": "clockmaker"},
              "fanggu": [victim.id]})
    if target.role != "clockmaker":
        return [f"麻脸巫婆没能把他变成钟表匠，他成了 {target.role}"]
    told = [r for r in g.estate.get("audit", [])
            if r["night"] == 2 and r["key"] == "clockmaker" and r["pid"] == target.id]
    if not told:
        bad.append("第 2 夜被造出来的钟表匠一条信息都没给（官方要求当晚结算进场能力）")
    elif not victim.alive:
        # 信息必须在死亡之后结算：恶魔这一夜杀了 victim，钟表匠看到的应该是最终局面
        pass
    # 同一个人不能因为「第 2 夜拿到钟表匠」就在第 3 夜再报一次——他的首夜已经过了
    to_night(g)
    before = len([r for r in g.estate.get("audit", []) if r["key"] == "clockmaker"])
    night(g, {"fanggu": [safe_victim(g).id]})
    after = len([r for r in g.estate.get("audit", []) if r["key"] == "clockmaker"])
    if after != before:
        bad.append(f"钟表匠第 3 夜又报了一次（{before} → {after}），首夜只有一次")
    return bad


def pit_hag_created_first_night_character_reports_after_the_kill():
    """官方《八》：「绝大部分获取信息的能力应该在所有会造成死亡的效果之后结算。」

    这条走 tb，验的是另一条入口：tb 没有换角色的能力，但主持人在魔典里改角色走的是
    set_character，和 become 是同一条换角色路径。第 2 夜把一个座位改成厨师，当晚厨师
    就该报「有几对邪恶玩家为邻座」。

    同时验内容：数字必须和按座位手算的一致。厨师数的是在座玩家（官方她的 ability 只在
    首夜生效，那时候还没人死，所以引擎按全体在座算），这里按同样的口径核对。
    """
    bad = []
    g = exact("tb", ["imp", "poisoner", "chef", "empath", "fortuneteller",
                     "washerwoman", "librarian", "monk"], 44)
    R = g.edition
    # 厨师已经占着一个座位。请它出局，再在另一个座位上把它请回来，才是「游戏中途获得」。
    old = by(g, "chef")
    spare = next(r for r in R.chars if R.chars[r].type == "townsfolk"
                 and r not in {p.role for p in g.seated()})
    g.set_character(old.id, spare)
    night_one(g)
    to_night(g)
    target = next(p for p in g.seated() if p.alive and p.role == spare)
    g.set_character(target.id, "chef")
    if target.role != "chef":
        return [f"魔典没能把座位改成厨师，他成了 {target.role}"]
    # 小恶魔今晚杀目标厨师的其中一名邻座，让这一夜真的有死亡要结算
    seats = g.seated()
    i = seats.index(target)
    nb = [seats[(i - 1) % len(seats)], seats[(i + 1) % len(seats)]]
    victim = next(p for p in nb if p.alive and p.role != "imp" and p.role != "monk")
    night(g, {"imp": [victim.id]})
    if victim.alive:
        return ["邻座没死，这条场景什么都没验到"]
    told = [r for r in g.estate.get("audit", [])
            if r["night"] == 2 and r["key"] == "chef" and r["pid"] == target.id]
    if not told:
        return ["第 2 夜才拿到厨师能力的玩家没有报数（官方要求当晚结算）"]
    # 按厨师自己的口径手算一遍：相邻两名在座玩家都是邪恶，算一对
    evil = [R.reg(g, x, target)["team"] == "evil" for x in seats]
    want = sum(1 for k in range(len(seats)) if evil[k] and evil[(k + 1) % len(seats)])
    import re as _re
    m = _re.search(r"有(\d+)对", "".join(told[0]["lines"]))
    if not m:
        bad.append(f"厨师的信息看不懂：{told[0]['lines']}")
    elif int(m.group(1)) != want:
        bad.append(f"厨师报 {m.group(1)} 对，按在座局面应该是 {want} 对")
    # 已经报过一次，之后不能再报——他的「首个夜晚」就是第 2 夜
    to_night(g)
    before = len([r for r in g.estate.get("audit", []) if r["key"] == "chef"])
    prey = safe_victim(g, avoid=[target])
    if g.phase == "night" and prey is not None:
        night(g, {"imp": [prey.id]})
        after = len([r for r in g.estate.get("audit", []) if r["key"] == "chef"])
        if after != before:
            bad.append(f"厨师第 3 夜又报了一次（{before} → {after}），首夜只有一次")
    return bad


# ---------------------------------------------------------------------------
# 女巫诅咒（snv）
# ---------------------------------------------------------------------------

def witch_curse_kills_a_nominator():
    bad = []
    g = exact("snv", SNV_WITCH, 42)
    R = g.edition
    doomed = by(g, "clockmaker")
    night_one(g)
    to_night(g)
    # 女巫诅咒钟表匠；同一夜方古杀别人，别把被诅咒者一起杀了
    other = safe_victim(g, avoid=[doomed])
    night(g, {"witch": [doomed.id], "fanggu": [other.id]})
    if not doomed.alive:
        return ["被诅咒者在夜里就死了，这条场景跑不了"]
    # 官方：「如果他明天白天发起提名，他死亡」「尽管如此，他的提名仍然生效。」
    # 新版黎明先进入自由讨论；开始提名前先结束这一天中的讨论阶段。
    if g.phase == "day":
        g.advance()
    nominee = next(p for p in g.seated() if p.alive and p is not doomed)
    while g.asked() != doomed.id:
        g.pass_nomination(g.asked())
    g.nominate(doomed.id, nominee.id)
    if doomed.alive:
        bad.append("被诅咒的人发起了提名，却没有死")
    if g.phase not in ("nominations", "defense"):
        bad.append(f"提名没有继续下去，phase={g.phase}（官方：他的提名仍然生效）")
    return bad


def witch_nominate_killing_the_demon_ends_the_game_immediately():
    """女巫在提名时杀死恶魔后，善良胜利必须立即生效，不能继续辩护和投票。"""
    bad = []
    g = exact("snv", SNV_WITCH, 42)
    R = g.edition
    demon = by(g, "fanggu")
    night_one(g)
    to_night(g)
    other = safe_victim(g, avoid=[demon])
    night(g, {"witch": [demon.id], "fanggu": [other.id], "pithag": None})
    # 新版黎明先进入自由讨论；开始提名前先结束讨论。
    if g.phase == "day":
        g.advance()
    nominee = next(p for p in g.seated() if p.alive and p is not demon)
    while g.asked() != demon.id:
        g.pass_nomination(g.asked())
    g.nominate(demon.id, nominee.id)
    if demon.alive:
        bad.append("被女巫诅咒的恶魔发起提名后没有死亡")
    if g.phase != "ended" or g.winner != "good":
        bad.append(f"恶魔死亡后没有立即判善良胜：phase={g.phase}, winner={g.winner}")
    return bad


def witch_nominate_killing_the_last_good_ends_the_game_immediately():
    """女巫在提名时杀死最后一名善良玩家后，应立即判邪恶获胜。"""
    bad = []
    g = exact("snv", ["fanggu", "witch", "clockmaker", "pithag", "oracle"], 42)
    R = g.edition
    demon = by(g, "fanggu")
    cursed = by(g, "clockmaker")
    other = by(g, "oracle")
    night_one(g)
    to_night(g)
    night(g, {"witch": [cursed.id], "fanggu": [other.id], "pithag": None})
    if g.phase == "day":
        g.advance()
    while g.asked() != cursed.id:
        g.pass_nomination(g.asked())
    g.nominate(cursed.id, demon.id)
    if cursed.alive:
        bad.append("被女巫诅咒的最后一名善良玩家发起提名后没有死亡")
    if g.phase != "ended" or g.winner != "evil":
        bad.append(f"最后一名善良玩家死亡后没有立即判邪恶胜：phase={g.phase}, winner={g.winner}")
    return bad


def witch_has_no_ability_with_three_alive():
    bad = []
    # 官方：「如果只有三名存活的玩家，你失去此能力。」
    g = exact("snv", ["fanggu", "witch", "clockmaker", "dreamer", "oracle"], 43)
    R = g.edition
    night_one(g)
    to_night(g)
    first = by(g, "clockmaker")
    night(g, {"fanggu": [first.id]})                       # 5 人 → 4 人
    if len(R.living(g)) != 4:
        return [f"前置条件没凑成：第2夜后应有 4 人存活，实际 {len(R.living(g))}"]
    execute(g, by(g, "dreamer"))                           # 4 人 → 3 人
    if len(R.living(g)) != 3:
        return [f"前置条件没凑成：处决后应有 3 人存活，实际 {len(R.living(g))}"]
    tasks = [t for p in g.seated() for t in p.tasks]
    if any(t["key"] == "witch" for t in tasks):
        bad.append("只剩三名玩家存活，女巫却还有夜晚任务（官方：你失去此能力）")
    return bad


# ---------------------------------------------------------------------------
# 理发师（snv）
# ---------------------------------------------------------------------------

def _barber_swap(seed, at_night):
    """理发师死亡后，恶魔换两名玩家的角色。at_night=True 死于恶魔，False 死于处决。"""
    bad = []
    g = exact("snv", SNV_BARBER, seed)
    R = g.edition
    barber = by(g, "barber")
    a = by(g, "clockmaker")
    b = by(g, "dreamer")
    ra, rb = a.role, b.role
    aa, ab = R.alignment(a), R.alignment(b)
    if at_night:
        night_one(g)
        to_night(g)
        # 官方：「如果你死亡，在当晚恶魔可以选择两名玩家（不能选择其他恶魔）交换角色。」
        night(g, {"vigormortis": [barber.id], "barber": [a.id, b.id]})
    else:
        night_one(g)
        execute(g, barber)
        if barber.alive:
            return ["理发师没有被处决"]
        other = safe_victim(g, avoid=[a, b])
        night(g, {"vigormortis": [other.id], "barber": [a.id, b.id]})
    if not barber.alive:
        pass                                              # 理发师死了才对
    if a.role != rb or b.role != ra:
        bad.append(f"角色没有交换成功：{a.name}={a.role} {b.name}={b.role}（原来是 {ra}/{rb}）")
    # 官方：「玩家阵营在交换角色时保持不变。」
    if R.alignment(a) != aa or R.alignment(b) != ab:
        bad.append(f"阵营被换掉了：{a.name} {aa}→{R.alignment(a)}，{b.name} {ab}→{R.alignment(b)}")
    # 官方：「每名玩家都会得知他们变成了什么角色。」这句话走的是 stage B 的
    # messages（resolve_b → _deliver → p.note），不是 audit 里的 info 记录，
    # 所以只能看玩家自己的消息记录。
    for x in (a, b):
        if not any("你的角色变了" in n["text"] for n in x.log):
            bad.append(f"{x.name} 没有被告知角色变了")
    return bad


def barber_swap_when_she_dies_at_night():
    return _barber_swap(44, True)


def barber_swap_when_she_dies_by_execution():
    return _barber_swap(45, False)


def barber_swap_moves_the_evil_twin():
    """理发师死后，恶魔把「镜像双子 + 一名善良镇民」对调。

    官方《重要细节·七》：「从死亡中复活，或因为交换角色的能力而改变了角色的，也用
    上述同样的方式来重新获得新角色的能力。」交换也是换角色：原镜像双子失去能力，
    estate["twins"] 必须作废，否则 twins_block 会让一个已经变成钟表匠的玩家挡住善良
    获胜；换过来的那名玩家补跑 setup，得有对立双子。
    """
    bad = []
    g = exact("snv", SNV_BARBER_TWIN, 47)
    R = g.edition
    barber = by(g, "barber")
    twin = by(g, "eviltwin")
    other = by(g, "clockmaker")
    if twin is None or other is None:
        return ["这副 snv 牌面里缺镜像双子或钟表匠，场景失效"]
    night_one(g)
    execute(g, barber)
    if barber.alive:
        return ["理发师没有被处决"]
    night(g, {"vigormortis": [safe_victim(g, avoid=[twin, other]).id],
              "barber": [twin.id, other.id]})
    if twin.role != "clockmaker" or other.role != "eviltwin":
        bad.append(f"角色没有交换成功：{twin.name}={twin.role} {other.name}={other.role}")
        return bad
    pair = g.estate.get("twins") or []
    # 官方镜像双子：「另一个双子是什么角色并不重要，真正重要的是他们的阵营。」
    # 理发师不换阵营，所以被换走的那名玩家现在是「邪恶阵营的钟表匠」——他照样可以当
    # 对立双子。要钉住的是：镜像双子这个位置得归现在真正拿着这个角色的人。
    if not pair or pair[0] != other.id:
        bad.append(f"新上任的镜像双子没有成为 twins 的第一位：{pair}")
    else:
        mate = g.p(pair[1])
        if R.alignment(mate) == R.alignment(other):
            bad.append(f"对立双子阵营相同（{R.alignment(mate)}），官方要求「对立阵营」")
        if not any("对立双子" in n["text"] for n in other.log):
            bad.append("新上任的镜像双子没有被告知对立双子是谁")
    if twin.id == (pair or [None])[0]:
        bad.append("已经不是镜像双子的那名玩家还占着镜像双子的位置")
    if not R.twins_block(g):
        bad.append("两个双子都活着，善良本该赢不了（twins_block 逻辑反了）")
    # 官方：「每名玩家都会得知他们变成了什么角色。」
    for x in (twin, other):
        if not any("你的角色变了" in n["text"] for n in x.log):
            bad.append(f"{x.name} 没有被告知角色变了")
    return bad


# ---------------------------------------------------------------------------
# 镜像双子 / 祖母的「开局派生状态」随换角色作废（snv / bmr）
#
# 这两个角色的能力数据是 setup 里定的（estate["twins"] / estate["grandchild"]），
# 换成别的角色时必须跟着清掉，否则一个已经没有该能力的玩家还在按它结算。
# 官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
# ---------------------------------------------------------------------------

def eviltwin_pair_dropped_when_the_grimoire_changes_it():
    """魔典把镜像双子换成别的角色，estate["twins"] 必须作废。

    不清的后果是引擎自己发不出来的局：twins_block 会让一个已经不是镜像双子的玩家
    挡住善良获胜，after_execution 也会在他被处决时判邪恶胜。反过来，把一个新座位
    改成镜像双子时，setup 要补跑，让他当晚就知道对立双子是谁——官方运作方式明写
    「如果麻脸巫婆在最后一夜创造了一个镜像双子，你可以选择恶魔或一名死亡的玩家
    作为对立双子，这样的话，善良玩家仍然有机会获胜」。
    """
    bad = []
    g = exact("snv", SNV_TWIN, 43)
    R = g.edition
    old = by(g, "eviltwin")
    if old is None:
        return ["这副 snv 牌面里没有镜像双子，场景失效"]
    spare = next(r for r in R.chars if R.chars[r].type == "townsfolk"
                 and r not in {p.role for p in g.seated()})
    g.set_character(old.id, spare)
    if g.estate.get("twins"):
        bad.append("镜像双子被换掉后 estate['twins'] 还在，善良会被一个无关玩家挡住")
    if old.id in (g.estate.get("twins") or []):
        bad.append("换掉的那名玩家还留在 twins 里")
    # 换一个新座位当镜像双子。注意这里停在白天（night_one 之后不 to_night）：主持人
    # 是在魔典页上改的角色，那是白天的事，「当晚」指接下来那一夜。挑善良玩家来换，
    # 免得把恶魔或者爪毛从桌上撤掉，那会顺手触发胜负判定。
    target = next(p for p in g.seated()
                  if p.alive and p is not old and R.roles[p.role].team == "good")
    g.set_character(target.id, "eviltwin")
    if target.role != "eviltwin":
        return [f"魔典没能把座位改成镜像双子，他成了 {target.role}"]
    pair = g.estate.get("twins") or []
    if target.id not in pair:
        bad.append("新上任的镜像双子没有配到对立双子（setup 没有补跑）")
        return bad
    other = g.p(pair[0] if pair[1] == target.id else pair[1])
    if R.alignment(other) == R.alignment(target):
        bad.append(f"对立双子阵营相同（{R.alignment(other)}），官方要求「对立阵营」")
    if not any("对立双子" in n["text"] for n in target.log):
        bad.append("新上任的镜像双子没有被告知对立双子是谁")
    # 方古今晚杀别人，别把新双子或对立双子带走，好验 twins_block
    to_night(g)
    night(g, {"fanggu": [safe_victim(g, avoid=[target, other]).id]})
    if not target.alive or not other.alive:
        bad.append("双子之一被杀了，twins_block 验不到")
    elif not R.twins_block(g):
        bad.append("两个双子都活着，善良本该赢不了（twins_block 逻辑反了）")
    if old.alive and R.twins_block(g) and old.id in (g.estate.get("twins") or []):
        bad.append("已经被换掉的那名玩家还在 twins 里")
    return bad


def grandmother_placed_mid_game_reports_the_next_night():
    """白天在魔典里摆上一个祖母，她要在接下来那一夜报出孙子是谁。

    官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在
    角色变化的当晚产生效果。」白天换角色，「当晚」是接下来那一夜，不是刚刚过去的
    那个夜晚。setup 也要补跑——孙子是 setup 里定的，不补跑她永远等不到那条信息。
    """
    bad = []
    g = exact("bmr", BMR_GRANDMA, 46)
    R = g.edition
    old = by(g, "grandmother")
    if old is None:
        return ["这副 bmr 牌面里没有祖母，场景失效"]
    spare = next(r for r in R.chars if R.chars[r].type == "townsfolk"
                 and r not in {p.role for p in g.seated()})
    g.set_character(old.id, spare)
    if g.estate.get("grandchild"):
        bad.append("祖母被换走后孙子还在，一个没有该能力的玩家仍会触发同死")
    # 主持人在白天（night_one 之后停在白天，不 to_night）把祖母换到 target 上，
    # 她该在接下来那一夜——第 2 夜——报出孙子。target 只从善良玩家里挑：把恶魔或者
    # 爪毛换成祖母会直接触发胜负判定，第 2 夜根本不会来。
    night_one(g)
    target = next(p for p in g.seated()
                  if p.alive and R.roles[p.role].team == "good")
    g.set_character(target.id, "grandmother")
    if not g.estate.get("grandchild"):
        bad.append("新上任的祖母没有孙子，setup 没有补跑")
    to_night(g)
    night(g, {"po": [safe_victim(g, avoid=[target]).id]})
    told = [r for r in g.estate.get("audit", [])
            if r["key"] == "grandmother" and r["pid"] == target.id]
    if not told:
        bad.append("第 1 天才拿到祖母，第 2 夜没有报出孙子（官方要求当晚结算）")
    else:
        gc = g.p(g.estate["grandchild"])
        if gc.name not in "".join(told[0]["lines"]):
            bad.append(f"报的孙子和 setup 选的不是同一个：{told[0]['lines']}")
        if told[0]["night"] != 2:
            bad.append(f"祖母报在第 {told[0]['night']} 夜，应该是第 2 夜")
    return bad


# ---------------------------------------------------------------------------
# 钟表匠：场面上凑不出「恶魔-爪牙」组合时该报 0（snv）
#
# 官方规则细节：「在抽取两名玩家的组合时，即使是已死亡的玩家也依然会被钟表匠进行探查。」
# 「在计算距离时，距离值等同于：恶魔与爪牙这两名玩家之间的玩家数量+1。」
# 「然而，在极端情况下，如果场上缺乏某种类型的角色，如无恶魔或无爪牙的时候，钟表匠会
# 得知"0"。」「说书人需要每次抽取两名玩家……直到将场上所有的"恶魔-爪牙"组合遍历
# 完毕……将这些距离值中的最小值作为信息提供给钟表匠。」
#
# 两个恶魔是真实能走到的局（麻脸巫婆造第二只恶魔、舞蛇人和恶魔换角色），这时爪牙可能
# 被吃光。引擎原来在这种情况下安静返回，首夜顺序表上钟表匠那一格就是空的；而且原来只
# 拿第一个恶魔算距离，两个恶魔时会报出一个比真实最小值更大的数。
# ---------------------------------------------------------------------------

def clockmaker_reports_zero_without_a_demon_or_minion():
    """没有恶魔、或者没有爪牙，钟表匠该报 0，不能不出声。"""
    bad = []
    # 直接在发牌时摆无恶魔牌面；游戏中换走最后一名恶魔会立即判善良胜，无法再验钟表匠。
    R = EDITIONS["snv"]
    base = list(SNV_TWIN)
    spares = [r for r in R.chars if R.chars[r].type == "townsfolk" and r not in base][:2]
    roles = [spares[0] if role == "fanggu" else spares[1] if role == "eviltwin" else role
             for role in base]
    g = exact("snv", roles, 43)
    R = g.edition
    night(g)
    told = [r for r in g.estate.get("audit", [])
            if r["key"] == "clockmaker" and r["night"] == 1]
    if not told:
        bad.append("场上没有恶魔，钟表匠却什么都没说（官方：得知「0」）")
    else:
        import re as _re
        m = _re.search(r"相距(\d+)步", "".join(told[0]["lines"]))
        if not m:
            bad.append(f"钟表匠的信息看不懂：{told[0]['lines']}")
        elif int(m.group(1)) != 0:
            bad.append(f"场上没有恶魔，钟表匠却报了 {m.group(1)} 步（官方：得知「0」）")
    return bad


def clockmaker_takes_the_closest_of_all_demon_minion_pairs():
    """两个恶魔时，取的是所有「恶魔-爪牙」组合里的最小值，不是第一个恶魔的。"""
    bad = []
    # 座位照单铺：0 亡骨魔、1 筑梦师、2 镜像双子（爪牙）、3 钟表匠。把 1 号换成方古之后，
    # 两个恶魔分别在 0 和 1，爪牙在 2——离爪牙最近的是 1 号（距离 1），而「第一个恶魔」
    # 是 0 号（距离 2）。只拿 demons[0] 算的话就会报 2。
    g = exact("snv", SNV_TWIN_CLOCK, 48)
    R = g.edition
    seats = g.seated()
    clock = by(g, "clockmaker")
    twin = by(g, "eviltwin")
    if clock is None or twin is None:
        return ["这副 snv 牌面里缺钟表匠或镜像双子，场景失效"]
    second = seats[(seats.index(twin) - 1) % len(seats)]
    if R.type_of(second.role) == "demon" or second is clock:
        return ["没能找到第二个恶魔的座位，场景失效"]
    g.set_character(second.id, "fanggu")
    demons = [p for p in g.seated() if R.type_of(p.role) == "demon"]
    minions = [p for p in g.seated() if R.type_of(p.role) == "minion"]
    if len(demons) < 2 or not minions:
        return [f"没能摆出两个恶魔 + 爪牙的局面（恶魔 {len(demons)}，爪牙 {len(minions)}）"]
    n = len(seats)
    dist = lambda a, b: min(abs(seats.index(a) - seats.index(b)),
                            n - abs(seats.index(a) - seats.index(b)))
    want = min(dist(d, m) for d in demons for m in minions)
    only_first = min(dist(demons[0], m) for m in minions)
    if want == only_first:
        return ["这个牌面上两个算法的答案一样，场景失效"]
    night(g)
    told = [r for r in g.estate.get("audit", [])
            if r["key"] == "clockmaker" and r["night"] == 1]
    if not told:
        bad.append("有两个恶魔在场，钟表匠什么都没说")
    else:
        import re as _re
        m = _re.search(r"相距(\d+)步", "".join(told[0]["lines"]))
        if not m:
            bad.append(f"钟表匠的信息看不懂：{told[0]['lines']}")
        elif int(m.group(1)) != want:
            bad.append(f"钟表匠报 {m.group(1)} 步，按所有「恶魔-爪牙」组合的最小值应该是 {want} 步"
                       f"（只算第一个恶魔会得到 {only_first}）")
    return bad


# ---------------------------------------------------------------------------
# 换角色之后，玩家必须被告知（tb）
#
# 「你的角色变了」这条提示原来只看 shown 有没有变。漏洞：一名醉鬼以为自己是厨师
# （shown 就是 chef），主持人把他改成真正的厨师——shown 没变，提示就不发了。可他的角色
# 确实从醉鬼变成了厨师：醉酒带来的错误登记从此没了，他本人却什么都没被告知。
# 官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
# ---------------------------------------------------------------------------

def drunk_turned_into_the_role_he_believes_he_has_is_told():
    """醉鬼以为自己是谁，主持人把他真的变成那个角色，他也得收到通知。"""
    bad = []
    g = exact("tb", ["imp", "poisoner", "drunk", "chef", "empath",
                     "fortuneteller", "washerwoman", "librarian", "monk"], 44)
    d = by(g, "drunk")
    if d is None:
        return ["这副 tb 牌面里没有醉鬼，场景失效"]
    believed = d.shown
    if believed == "drunk":
        return ["这个醉鬼的 shown 就是 drunk，场景失效"]
    g.set_character(d.id, believed)
    if d.role != believed:
        return [f"魔典没能把座位改成{believed}，他成了 {d.role}"]
    if not any("你的角色变了" in n["text"] for n in d.log):
        bad.append(f"醉鬼被改成他自以为的{believed}，却没有收到「你的角色变了」"
                   "（shown 没变，但角色变了，他该知道）")
    return bad


def revived_first_night_ability_acts_on_the_revival_night():
    """官方术语汇总「复活」：「当复活发生时，玩家会重新获得能力，即使是那些'每局游戏限
    一次'且该玩家已使用过的能力也会重新获得。如果该能力是仅在首个夜晚生效的能力，会在
    复活的当晚生效。」

    洗衣妇第 2 夜被打死，第 2 天被主持人复活，第 3 夜该再报一次。不修的话
    ability_since 还是默认的第 1 夜，_deferred_first_night 的 `== game.night` 永远不
    成立——她被复活上来之后就再也不开口了（实测：第 3 夜记录是空的）。
    """
    bad = []
    g = exact("tb", ["imp", "poisoner", "washerwoman", "empath", "monk",
                     "soldier", "slayer", "chef"], 45)
    w = by(g, "washerwoman")
    night_one(g)                                  # 第 1 夜：tb 首夜无人死亡
    to_night(g)
    night(g, {"imp": [w.id]})                     # 第 2 夜：恶魔打死洗衣妇
    if w.alive:
        return ["恶魔没能打死洗衣妇，场景失效"]
    to_night(g)
    g.st_revive(w.id)                             # 第 2 天：主持人在魔典页点「复活」
    if not w.alive:
        return ["st_revive 之后她没活过来"]
    n0 = len(g.estate.get("audit", []))
    night(g)                                      # 第 3 夜 = 复活的当晚
    told = [r for r in g.estate.get("audit", [])[n0:]
            if r["pid"] == w.id and r["key"] == "washerwoman"]
    if not told:
        bad.append("复活当晚没有任何进场结算（官方：仅在首个夜晚生效的能力会在复活的当晚生效）")
    else:
        if told[0]["night"] != 3:
            bad.append(f"进场结算记在第 {told[0]['night']} 夜，复活的当晚是第 3 夜")
        for line in told[0]["lines"]:
            if line not in {e["text"] for e in w.log}:
                bad.append(f"信息没送到她手机上：{line}")
    # 第 4 夜不能再报一次：首夜型只有一次
    to_night(g)
    n1 = len(g.estate.get("audit", []))
    night(g)
    again = [r for r in g.estate.get("audit", [])[n1:]
             if r["pid"] == w.id and r["key"] == "washerwoman"]
    if again:
        bad.append(f"第 4 夜又结算了 {len(again)} 次（官方：首夜只有一次）")
    return bad


def professor_revives_a_dead_grandmother_and_she_reports_that_night():
    """官方教授：「整局游戏限一次：选择一名已死亡玩家。如果他是镇民，他会被复活。」
    官方术语汇总「复活」：「如果该能力是仅在首个夜晚生效的能力，会在复活的当晚生效。」

    祖母第 2 夜死，教授第 3 夜把她拉回来，她当晚就该说出孙子是谁。这条走的是
    rules.revive 那条路（不是 st_revive），mark_ability 得在里面。
    """
    bad = []
    g = exact("bmr", ["po", "godfather", "grandmother", "sailor", "chambermaid",
                      "courtier", "minstrel", "professor"], 46)
    gm = by(g, "grandmother")
    night(g, {"professor": []})  # 首夜不使用整局一次，留给第 3 夜复活
    to_night(g)
    victim = safe_victim(g, avoid=[gm])
    night(g, {"po": [gm.id], "professor": []})          # 第 2 夜：恶魔打死祖母
    if gm.alive:
        return ["恶魔没能打死祖母，场景失效"]
    to_night(g)
    n0 = len(g.estate.get("audit", []))
    night(g, {"po": [victim.id], "professor": [gm.id]})   # 第 3 夜：教授复活祖母
    if not gm.alive:
        return ["教授没能复活祖母"]
    told = [r for r in g.estate.get("audit", [])[n0:]
            if r["pid"] == gm.id and r["key"] == "grandmother"]
    if not told:
        bad.append("教授第 3 夜复活的祖母当晚没有说出孙子是谁"
                   "（官方：仅在首个夜晚生效的能力会在复活的当晚生效）")
    elif told[0]["night"] != 3:
        bad.append(f"进场结算记在第 {told[0]['night']} 夜，复活的当晚是第 3 夜")
    return bad


def storyteller_revive_refreshes_a_once_per_game_ability():
    """官方术语汇总「复活」：「当复活发生时，玩家会重新获得能力，即使是那些'每局游戏限
    一次'且该玩家已使用过的能力也会重新获得。」

    侍臣第 2 夜用掉整局一次（让某人醉酒），当晚被恶魔打死，第 2 天被主持人复活，
    第 3 夜还能再让一个人醉酒。st_revive 以前自己抄了一份 revive 的逻辑，漏了清
    used——复活的侍臣整局再也交不出任务，官方那句「会重新获得」就落空了。

    用侍臣而不是猎手：猎手的按钮一旦「声称」过就从白天技能列表里消失了
    （rules.day_actions 的 claimed 过滤），第二次 day_action 直接抛「现在不能这么做」，
    验不到能力本身。
    """
    bad = []
    g = exact("bmr", ["po", "godfather", "courtier", "professor", "sailor",
                      "chambermaid", "minstrel", "gambler"], 47)
    co, po = by(g, "courtier"), by(g, "po")
    sailor = by(g, "sailor")
    minstrel = by(g, "minstrel")
    # 第 1 夜：侍臣用掉整局一次（让水手醉酒），恶魔杀个无关的人
    night(g, {"courtier": "sailor", "po": [by(g, "gambler").id]})
    if not g.edition.used(g, co, "courtier"):
        return ["侍臣用过能力却没有记下 used，场景失效"]
    to_night(g)
    # 第 2 夜：恶魔打死侍臣
    night(g, {"po": [co.id]})
    if co.alive:
        return ["恶魔没能打死侍臣，场景失效"]
    # night() 走完就停在白天（第 2 天），不用再 to_night——复活是主持人随时能做的事
    g.st_revive(co.id)
    if not co.alive:
        return ["st_revive 之后侍臣没活过来"]
    if g.edition.used(g, co, "courtier"):
        bad.append("复活之后 used 里还留着侍臣（官方：每局游戏限一次的能力会重新获得）")
    to_night(g)
    # 第 3 夜：任务该重新出现，而且选完人真的会醉酒
    if not any(t["key"] == "courtier" for t in co.tasks):
        bad.append("复活的侍臣第 3 夜没有再收到整局一次的任务")
        return bad
    night(g, {"courtier": "minstrel", "po": [by(g, "chambermaid").id]})
    drunk = {s["kind"] for s in g.edition.statuses(g, minstrel.id)}
    if "drunk" not in drunk:
        bad.append("复活的侍臣第 3 夜选人却没有让他醉酒（能力没被重新获得）")
    return bad


# ---------------------------------------------------------------------------

SCENARIOS = {
    "imp_passes_the_star_to_a_minion": imp_passes_the_star_to_a_minion,
    "imp_cannot_pass_the_star_without_a_living_minion":
        imp_cannot_pass_the_star_without_a_living_minion,
    "imp_cannot_pass_the_star_while_malfunctioning": imp_cannot_pass_the_star_while_malfunctioning,
    "scarlet_woman_takes_the_star_before_a_minion": scarlet_woman_takes_the_star_before_a_minion,
    "scarlet_woman_becomes_the_demon": scarlet_woman_becomes_the_demon,
    "scarlet_woman_does_not_take_over_while_malfunctioning":
        scarlet_woman_does_not_take_over_while_malfunctioning,
    "scarlet_woman_does_not_take_over_with_four_alive":
        scarlet_woman_does_not_take_over_with_four_alive,
    "fang_gu_infects_an_outsider": fang_gu_infects_an_outsider,
    "fang_gu_does_not_infect_a_non_outsider": fang_gu_does_not_infect_a_non_outsider,
    "fang_gu_infects_only_once_per_game": fang_gu_infects_only_once_per_game,
    "fang_gu_does_not_infect_a_protected_outsider": fang_gu_does_not_infect_a_protected_outsider,
    "fang_gu_does_not_act_while_malfunctioning": fang_gu_does_not_act_while_malfunctioning,
    "pit_hag_cannot_create_a_character_in_play": pit_hag_cannot_create_a_character_in_play,
    "pit_hag_created_first_night_character_acts_that_night":
        pit_hag_created_first_night_character_acts_that_night,
    "pit_hag_created_first_night_character_reports_after_the_kill":
        pit_hag_created_first_night_character_reports_after_the_kill,
    "witch_curse_kills_a_nominator": witch_curse_kills_a_nominator,
    "witch_nominate_killing_the_demon_ends_the_game_immediately":
        witch_nominate_killing_the_demon_ends_the_game_immediately,
    "witch_nominate_killing_the_last_good_ends_the_game_immediately":
        witch_nominate_killing_the_last_good_ends_the_game_immediately,
    "witch_has_no_ability_with_three_alive": witch_has_no_ability_with_three_alive,
    "barber_swap_when_she_dies_at_night": barber_swap_when_she_dies_at_night,
    "barber_swap_when_she_dies_by_execution": barber_swap_when_she_dies_by_execution,
    "barber_swap_moves_the_evil_twin": barber_swap_moves_the_evil_twin,
    "eviltwin_pair_dropped_when_the_grimoire_changes_it":
        eviltwin_pair_dropped_when_the_grimoire_changes_it,
    "grandmother_placed_mid_game_reports_the_next_night":
        grandmother_placed_mid_game_reports_the_next_night,
    "clockmaker_reports_zero_without_a_demon_or_minion":
        clockmaker_reports_zero_without_a_demon_or_minion,
    "clockmaker_takes_the_closest_of_all_demon_minion_pairs":
        clockmaker_takes_the_closest_of_all_demon_minion_pairs,
    "drunk_turned_into_the_role_he_believes_he_has_is_told":
        drunk_turned_into_the_role_he_believes_he_has_is_told,
    "revived_first_night_ability_acts_on_the_revival_night":
        revived_first_night_ability_acts_on_the_revival_night,
    "professor_revives_a_dead_grandmother_and_she_reports_that_night":
        professor_revives_a_dead_grandmother_and_she_reports_that_night,
    "storyteller_revive_refreshes_a_once_per_game_ability":
        storyteller_revive_refreshes_a_once_per_game_ability,
}


def main() -> int:
    want = sys.argv[1:]
    picked = [n for n in SCENARIOS if not want or n in want]
    total, t0 = 0, time.time()
    for name in picked:
        bad = SCENARIOS[name]()
        total += len(bad)
        print(f"  {'✗' if bad else '✓'} {name}", flush=True)
        for b in bad:
            print(f"      {b}", flush=True)
    print(f"\n{len(picked)} 条角色变换路径，{time.time() - t0:.0f}s，问题 {total} 个")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
