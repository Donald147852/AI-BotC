"""全方位交叉组合测试：每个角色都要上场，和同剧本其他角色两两、三三同场。

用法：uv run python tests/cross_matrix.py [层] [人数]
层：solo | pair | triple | all（默认 all）

设计：
- 用说书人的 set_character 在 setup 阶段把指定角色摆上桌，走真实 API。不去改
  ScriptEdition.setup 的算术——男爵的 +2 外来者、醉鬼的假身份都在 setup 里算，
  绕开它只会造出引擎自己永远发不出来的局，测出来的问题也不是真问题。
- 每一场都跑完整局，然后过 check_game（信息准确性 / 完整性 / 送达，权威判据）＋
  静态的顺序表 ↔ 夜标志一致性（就是它抓出祖母「其他夜晚也报孙子」那条）＋
  处决即终局那两条官方规则。

为什么不自己再写「死者不得发动能力」这类逐场判据：check_game 里对守鸦人、贤者、
  呆瓜这些「当晚死亡仍给信息」的情况已经有精确处理，另写一套只会更粗、误报更多。
"""

import collections
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from test_editions import lobby, play  # noqa: E402

from botc_automod.audit import check_game  # noqa: E402
from botc_automod.editions import EDITIONS  # noqa: E402

EDITION_IDS = ("tb", "bmr", "snv")
# 层和人数在 __main__ 里解析：这个文件同时被 tests/test_cross_matrix.py 当模块导入，
# 导入时就啃 sys.argv 会被 pytest 自己的参数炸掉。
LAYER = "all"
SEATS = 9


def scene(ed: str, must: list[str], n: int, seed: int):
    """一场必须包含 must 全部角色的对局。返回 (game, rng, 没摆上的角色)。"""
    g = lobby(n, ed, seed, "human")
    R = g.edition
    g.start()                                       # 随机发牌，phase=setup
    seated = g.seated()
    have = {p.role for p in seated}
    townsfolk = [x for x in R.chars if R.chars[x].type == "townsfolk" and x != "drunk"]
    used: set[str] = set()                          # 已经摆了人的座位，别再摆第二个
    need = set(must)                                # 必须留在桌上的角色，谁的座位都不能占
    for c in must:
        if c in have:
            continue
        ty = R.chars[c].type
        # 优先摆在同类型的座位上，保持发牌时的类型构成；没有空位才退到非恶魔座位。
        # 两个排除都要有：used 防止第二个角色覆盖第一个，need 防止把发牌时已经凑巧
        # 在场的必须角色顶掉——不排 need 的后果就是 34 场「没能同时上场」。
        cand = [p for p in seated if R.chars[p.role].type == ty
                and p.role not in need and p.id not in used]
        if not cand:
            cand = [p for p in seated if R.chars[p.role].type != "demon"
                    and p.role not in need and p.id not in used]
        if not cand:
            continue
        # 醉鬼的 shown 必须是镇民，这是 set_character 自己的守卫，照它来
        shown = random.Random(seed + 7).choice(townsfolk) if c == "drunk" else None
        g.set_character(cand[0].id, c, shown)
        used.add(cand[0].id)
    g.estate["audit"] = []
    g.begin_game()
    return g, random.Random(seed * 7919 + n), [c for c in must if c not in {p.role for p in g.seated()}]


# ---------------------------------------------------------------------------
# 静态检查：夜晚顺序表 ↔ first_night / other_nights
# ---------------------------------------------------------------------------

# 官方夜晚顺序表里有、却在那个夜晚没有 first_night/other_nights 的角色。这些条目是
# 「条件唤醒」，不是每夜都醒——逐条对着官方各剧本的「夜晚顺序表」核过，原文抄在下面。
# 键是 (剧本, 角色, 夜晚)。新增角色要是落进这一类而没登记，静态检查就会红，逼人去核对
# 官方原文而不是默默放过。
_CONDITIONAL_WAKE = {
    ("tb", "ravenkeeper", 2): "官方其他夜晚：「如果守鸦人今晚死亡，唤醒他并让他选择一名玩家」",
    ("tb", "scarletwoman", 2): "官方其他夜晚：「如果红唇女郎今天变成了小恶魔，对她展示“你是”信息标记」",
    ("bmr", "grandmother", 2): "官方其他夜晚：「如果孙子被恶魔杀死，祖母也会一同死亡」",
    ("bmr", "lunatic", 1): "疯子每个夜晚都被唤醒，但引擎把它并进恶魔那一格行动"
                           "（chars_tb.lunatic_report），首夜信息由 rules._evil_info 发",
    ("bmr", "lunatic", 2): "同上：疯子的攻击选择由恶魔那一格代劳，见 chars_bmr 各恶魔的 resolve",
    ("snv", "sage", 2): "官方其他夜晚：「如果恶魔杀死了贤者，唤醒贤者并指向两名玩家」",
    ("snv", "sweetheart", 2): "官方其他夜晚：「如果心上人死亡，会有一名玩家立刻醉酒」",
}


def flag_problems() -> list[str]:
    """顺序表里有的角色，那个夜晚的夜标志必须说它醒；不在顺序表里的不能有夜标志。

    官方「夜晚顺序表」和引擎的 first_order / other_order 在 test_zh.py 里逐项比对过，
    这里查的是另一半：night_tasks 靠 first_night / other_nights 决定要不要发任务。
    两边对不上就是「醒了但没任务」或「有任务但没人醒」——祖母那条就是这么漏的：
    她在官方其他夜晚顺序表里（死亡触发提示），却没有 other_nights，于是 resolve_a
    每个其他夜晚都调到她，把首夜的信息又报一遍。
    """
    bad = []
    for ed in EDITION_IDS:
        R = EDITIONS[ed]
        for cid, c in R.chars.items():
            for night, order, flag in ((1, R.first_order, "first_night"),
                                       (2, R.other_order, "other_nights")):
                in_order = cid in order
                acts = bool(getattr(c, flag, False))
                if in_order and not acts and (ed, cid, night) not in _CONDITIONAL_WAKE:
                    bad.append(f"{ed}/{cid}: 在第{night}夜顺序表里，却没有 {flag}")
                if acts and not in_order:
                    bad.append(f"{ed}/{cid}: 有 {flag}，却不在第{night}夜顺序表里")
    # 登记表本身不能过期
    for (ed, cid, night), why in _CONDITIONAL_WAKE.items():
        R = EDITIONS[ed]
        c = R.chars.get(cid)
        if c is None:
            bad.append(f"登记表里有 {ed}/{cid}，但该剧本没这个角色")
            continue
        flag = "first_night" if night == 1 else "other_nights"
        if getattr(c, flag, False):
            bad.append(f"{ed}/{cid} 第{night}夜已登记为条件唤醒，却又有 {flag}")
        order = R.first_order if night == 1 else R.other_order
        if cid not in order:
            bad.append(f"{ed}/{cid} 第{night}夜登记为条件唤醒，却不在那一夜的顺序表里")
    return bad


# ---------------------------------------------------------------------------
# 逐场检查
# ---------------------------------------------------------------------------

def game_problems(g) -> list[str]:
    bad = list(check_game(g))
    # 所有由 Ctx.tell 产生的说书人信息，最终都必须落到玩家笔记。
    # 自动模式走 _start_stage，人工模式经 review/send_pending 后也必须到达同一层。
    # 按 (玩家, 技能) 逐条计数：同一文案连续两夜都该发时，第一条历史笔记
    # 不能替第二条漏发兜底。只在整局出现过一次，证明不了每次都应发的那次送到了。
    expected: dict[tuple[str, str], collections.Counter] = {}
    for rec in g.estate.get("audit", []):
        counts = expected.setdefault((rec["pid"], rec["key"]), collections.Counter())
        counts.update(rec["lines"])
    for (pid, key), counts in expected.items():
        delivered = collections.Counter(e["text"] for e in g.p(pid).log)
        for line, count in counts.items():
            if delivered[line] < count:
                bad.append(f"{key} 的信息没有进入玩家笔记：{line}")
    w = g.estate.get("win")
    if w:
        # 官方：圣徒被处决 → 邪恶胜；善良的双子被处决 → 邪恶胜。两条都是「被处决即终局」。
        if "圣徒" in w[1] and w[0] != "evil":
            bad.append(f"圣徒被处决却判 {w[0]} 胜：{w[1]}")
        if "善良的双子" in w[1] and w[0] != "evil":
            bad.append(f"善良的双子被处决却判 {w[0]} 胜：{w[1]}")
    return bad


def combos_for(layer: str, ids: list[str]) -> list[tuple]:
    """某一层的组合清单。

    solo/pair/triple/quad 是穷举（保证每个角色都和同剧本其他角色同过场）；quint 及更高
    改用随机抽样——25 个角色的全部子集是 2^25，穷举不下去，而随机对局本来就会大量出现
    五人以上的组合，用种子抽样把它变成可断言的覆盖。
    """
    out = []
    if layer in ("solo", "all"):
        out += [(c,) for c in ids]
    if layer in ("pair", "all"):
        out += [(ids[i], ids[j]) for i in range(len(ids)) for j in range(i + 1, len(ids))]
    if layer in ("triple", "all"):
        out += [(ids[i], ids[j], ids[k])
                for i in range(len(ids)) for j in range(i + 1, len(ids))
                for k in range(j + 1, len(ids))]
    if layer in ("quad", "all"):
        out += [(ids[i], ids[j], ids[k], ids[l])
                for i in range(len(ids)) for j in range(i + 1, len(ids))
                for k in range(j + 1, len(ids)) for l in range(k + 1, len(ids))]
    if layer in ("quint", "all"):
        rng = random.Random(12345)
        seen = set()
        while len(seen) < 400:
            combo = tuple(sorted(rng.sample(ids, 5)))
            if combo not in seen:
                seen.add(combo)
                out.append(combo)
    return out


def run_layer(layer: str) -> int:
    static = flag_problems()
    if static:
        print(f"静态检查（顺序表 ↔ 夜标志）就有 {len(static)} 个问题：")
        for b in static:
            print("   *", b)
    else:
        print("静态检查（顺序表 ↔ 夜标志）：72 个角色 × 2 夜全部一致")

    total, bad, notes = 0, [], collections.Counter()
    t0 = time.time()
    for ed in EDITION_IDS:
        combos = combos_for(layer, sorted(EDITIONS[ed].chars))
        for must in combos:
            total += 1
            tag = f"{ed} {'+'.join(must)}"
            try:
                g, rng, missing = scene(ed, list(must), SEATS, total)
                if missing:
                    notes["没能同时上场"] += 1
                    continue
                play(g, rng)
                if g.phase != "ended":
                    # 长局不是死锁：驱魔人每晚挡住恶魔就没人死，15 人局实测能拖到 79 天才
                    # 终局。play() 默认 500 步不够，加跑到 4000 步再判。
                    play(g, rng, steps=4000)
                if g.phase != "ended":
                    bad.append(f"{tag}: 加跑到 4000 步仍卡在 {g.phase}/{g.stage} 第{g.day}天")
                for b in game_problems(g):
                    bad.append(f"{tag}: {b}")
            except Exception as e:                              # noqa: BLE001
                bad.append(f"{tag}: {type(e).__name__}: {e}")
        print(f"  {ed}: {len(combos)} 种组合跑完（累计 {total} 场，{time.time() - t0:.0f}s）", flush=True)
    print(f"\n{layer}: {total} 场，{time.time() - t0:.0f}s，问题 {len(bad)} 个")
    for k, v in notes.most_common():
        print(f"   注意：{v} 场 {k}")
    for k, v in collections.Counter(b.split(": ", 2)[-1][:100] for b in bad).most_common(30):
        print(f"  {v:6}  {k}")
    for b in bad[:25]:
        print("   *", b)
    return len(bad) + len(static)


if __name__ == "__main__":
    LAYER = sys.argv[1] if len(sys.argv) > 1 else "all"
    SEATS = int(sys.argv[2]) if len(sys.argv) > 2 else 9
    sys.exit(1 if run_layer(LAYER) else 0)
