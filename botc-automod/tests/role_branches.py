"""每个角色在自己的各个分支状态下，按官方规则行事。

交叉组合层（cross_matrix.py）保证每个角色都和同剧本其他角色同过场；这一层反过来针对
单个角色，把它放进官方文档点名的那些状态里，看能力判定对不对：

  poisoned   投毒者选中它 → 能力失效，但信息位仍要给出该类型的信息
  drunk      它本人就是酒鬼 → 同上，而且它永远不知道自己是酒鬼
  dead       它在第 2 夜之前死亡 → 失去能力（除词条写明 works_dead 的）
  protected  僧侣保住它 → 恶魔打不死
  gained     它的能力被哲学家/麻脸巫婆/女巫给出去 → 真生效，不是摆着好看
  vortox     涡流在场 → 信息位即使清醒也给错信息

每一条都在官方文档里有出处，注释里抄了原文。用法：
    uv run python tests/role_branches.py [角色id ...]
不给参数就跑全部 72 个。

判据的口径：信息位「醉酒/中毒也必须给信息」是有前提的——官方那句针对的是「她本该给出
信息」的场合。送葬者今天没人被处决、赌徒没猜、茶坊女没见到邪恶玩家被处决，这些角色
就是一条不给。所以不断言绝对值，而是和基准局比：基准局给了信息的角色，醉酒/中毒局也
必须给；基准局就没给的，不罚。
"""

import collections
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from test_editions import answer, lobby, night, play, to_night  # noqa: E402

from botc_automod.audit import FIRST_NIGHT_INFO, check_game  # noqa: E402
from botc_automod.editions import EDITIONS  # noqa: E402
from botc_automod.editions.rules import Ctx  # noqa: E402

SEATS = 13
EDITION_IDS = ("tb", "bmr", "snv")


# 自己产出信息的角色。哲学家/恶魔的拥护者/教授/月之子/修补匠不在里面——它们不产出信息，
# 醉酒中毒也就无从「仍然要给」。
_INFO_KEYS = {
    "washerwoman", "librarian", "investigator", "chef", "empath", "fortuneteller",
    "undertaker", "clockmaker", "flowergirl", "towncrier", "oracle", "seamstress",
    "dreamer", "mathematician", "savant", "artist", "chambermaid", "minstrel",
    "tealady", "gambler", "gossip", "snakecharmer", "sage",
    "godfather", "spy", "ravenkeeper",
}

# 官方明写「即使醉酒/中毒/死亡也照常生效」的，检查时要放过
_IMMUNE = {
    ("tb", "ravenkeeper"): "官方规则细节：「醉酒或中毒的守鸦人……如果在夜晚死亡，仍然会被唤醒并使用能力」",
    ("tb", "slayer"): "官方提示标记：「不论猎手是否醉酒中毒，都要放置该标记」",
    ("bmr", "lunatic"): "官方：认知覆盖类能力不因醉酒中毒失效",
    ("snv", "klutz"): "官方：呆瓜死亡时才选人，与醉酒无关",
    ("snv", "sweetheart"): "官方：心上人死亡即生效",
    ("snv", "sage"): "官方：恶魔杀死贤者即唤醒他",
    ("snv", "eviltwin"): "官方：处决即终局，与醉酒无关",
}


# ---------------------------------------------------------------------------
# 场景构造
# ---------------------------------------------------------------------------

def base_game(ed: str, cids, seed: int):
    """一场 cids 里所有角色都在场、其余随机的对局。走 set_character 真实 API。"""
    if isinstance(cids, str):
        cids = [cids]
    g = lobby(SEATS, ed, seed, "human")
    R = g.edition
    g.start()
    seated = g.seated()
    need = set(cids)
    used: set[str] = set()
    tf = [x for x in R.chars if R.chars[x].type == "townsfolk" and x != "drunk"]
    for cid in cids:
        if cid in {p.role for p in seated}:
            continue
        ty = R.chars[cid].type
        cand = [p for p in seated if R.chars[p.role].type == ty
                and p.role not in need and p.id not in used]
        if not cand:
            cand = [p for p in seated if R.chars[p.role].type != "demon"
                    and p.role not in need and p.id not in used]
        if not cand:
            continue
        shown = random.Random(seed + 7).choice(tf) if cid == "drunk" else None
        g.set_character(cand[0].id, cid, shown)
        used.add(cand[0].id)
    g.estate["audit"] = []
    g.begin_game()
    return g


def finish(g, rng, tag: str) -> list[str]:
    """跑完整局，返回问题清单（卡住也算问题）。"""
    bad = list(check_game(g))
    if g.phase != "ended":
        # 长局不是死锁：驱魔人每晚挡住恶魔就没人死，15 人局实测能拖到 79 天
        play(g, rng, steps=4000)
    if g.phase != "ended":
        bad.append(f"{tag}: 加跑 4000 步仍未结束（{g.phase}/{g.stage} 第{g.day}天）")
    return bad


def holder_of(g, cid: str):
    return next((p for p in g.seated() if p.role == cid), None)


def records_for(g, cid: str) -> list[dict]:
    """这名角色（或获得它能力的人）给出的、以它自己为键的信息记录。"""
    out = []
    for r in g.estate.get("audit", []):
        if r["key"] != cid:
            continue
        p = g.p(r["pid"])
        if p.role == cid or cid in p.gained:
            out.append(r)
    return out


# ---------------------------------------------------------------------------
# 各个分支
# ---------------------------------------------------------------------------

def scenario_baseline(ed, cid):
    g = base_game(ed, cid, 1)
    rng = random.Random(11)
    play(g, rng)
    return g, finish(g, rng, "基准")


def _poison_twin(ed, cid, poison: bool):
    """同一种子、同一批角色的两局，唯一差别是这名角色中没中毒。"""
    g = base_game(ed, [cid, "poisoner"], 2)
    if poison:
        R = g.edition
        seat = holder_of(g, cid)
        R.add_status(g, seat.id, "poisoned", "投毒者", "dawn",
                     source_pid=next(p.id for p in g.seated() if p.role == "poisoner"))
    rng = random.Random(11)
    play(g, rng)
    return g, rng


def scenario_poisoned(ed, cid, gave_in_baseline):
    if "poisoner" not in EDITIONS[ed].chars or cid == "poisoner":
        return None
    g, rng = _poison_twin(ed, cid, True)
    bad = finish(g, rng, "中毒")
    # 官方洗衣妇规则细节：「醉酒或中毒时官方仍要求给出该类型的角色」——前提是这局本来
    # 会给。所以不能拿 seed 1 的基准局来比：两局的座位、夜晚、胜负都不一样，中毒局完全
    # 可能第一天就结束了（送葬者要靠白天有人被处决、且那之后还有夜晚才开口，实测过：
    # 中毒局第 1 天圣徒被处决直接终局，一条信息都不该有）。要比就比双胞胎——同种子、
    # 同角色、只差一个中毒状态，这时「不中毒会说、中毒了不说」才是真的漏了。
    twin, _ = _poison_twin(ed, cid, False)
    if records_for(twin, cid) and (ed, cid) not in _IMMUNE and cid in _INFO_KEYS \
            and not records_for(g, cid):
        bad.append("中毒: 同种子的不中毒局给了信息，中毒局却一条不给（官方要求仍给该类型信息）")
    return bad


def scenario_drunk(ed, cid):
    if "drunk" not in EDITIONS[ed].chars or cid in ("drunk", "lunatic"):
        return None
    if EDITIONS[ed].chars[cid].type not in ("townsfolk", "outsider"):
        return None
    g = base_game(ed, cid, 3)
    R = g.edition
    seat = holder_of(g, cid)
    tf = [x for x in R.chars if R.chars[x].type == "townsfolk" and x != "drunk"]
    g.set_character(seat.id, "drunk", random.Random(37).choice(tf))
    rng = random.Random(11)
    play(g, rng)
    bad = finish(g, rng, "本人是酒鬼")
    if g.p(seat.id).shown not in tf:
        bad.append(f"酒鬼: shown={g.p(seat.id).shown} 不是镇民（官方：醉鬼必须相信自己是镇民）")
    return bad


def scenario_dead(ed, cid):
    g = base_game(ed, cid, 4)
    R = g.edition
    seat = holder_of(g, cid)
    night(g)                                       # 第 1 夜正常过（任何死亡之前）
    R.die(g, seat, "demon", None, None)            # 然后死
    rng = random.Random(11)
    play(g, rng)
    bad = finish(g, rng, "第2夜前死亡")
    # 官方：死去的角色失去能力。守鸦人/贤者/呆瓜/心上人这些「死亡时触发」的由 _IMMUNE 放过
    if getattr(R.chars.get(cid), "works_dead", False) or (ed, cid) in _IMMUNE:
        return bad
    for r in records_for(g, cid):
        p = g.p(r["pid"])
        start = g.estate.get("audit_nights", {}).get(r["night"], {}).get("start", [])
        was = next((x for x in start if x["id"] == p.id), None)
        if was is not None and not was["alive"]:
            bad.append(f"第2夜前死亡: {p.name}({cid}) 在第{r['night']}夜开始前已死，却仍给出信息")
    return bad


def scenario_protected(ed, cid):
    """官方僧侣「保护其免受恶魔袭击」。只有 tb 有僧侣，所以这条分支也只在 tb 跑。"""
    if "monk" not in EDITIONS[ed].chars or cid in ("monk", "soldier", "imp"):
        return None
    g = base_game(ed, [cid, "monk"], 45)
    R = g.edition
    monk = next(p for p in g.seated() if p.role == "monk")
    target = holder_of(g, cid)
    R.add_status(g, target.id, "safe_demon", "僧侣", "dawn", source_pid=monk.id)
    # 只跑第 1 夜，并且逼恶魔打这个被保护的人——否则「还活着」什么也没验到。
    # 处决发生在第 1 天，跑完整局就分不清他是被恶魔杀的还是被投死的了。
    night(g, {"imp": [target.id]})
    if target.alive:
        return []
    return ["被僧侣保护: 恶魔第1夜打他，他却死了"]


def scenario_gained(ed, cid):
    """官方哲学家：「每局游戏限一次……你可以选择一个善良角色：你获得该角色的能力。
    如果这个角色在场，他醉酒。」官方麻脸巫婆：「选择一名玩家和一个角色：他会变成该角色
    （如果该角色不在场）」。

    两条都驱动真实能力（用 night() 的 picks 指定答案），不假造 p.gained——假造的状态会被
    当夜真实能力覆盖，验到的就不是这条路径了。
    注意：snv 的女巫是诅咒者，不换角色；换角色的是麻脸巫婆。
    """
    out = []

    # 哲学家：第 1 夜就能选，选一个善良角色
    if "philosopher" in EDITIONS[ed].chars and cid != "philosopher"             and EDITIONS[ed].roles[cid].team == "good":
        g = base_game(ed, [cid, "philosopher"], 5)
        night(g, {"philosopher": cid})
        gp = holder_of(g, "philosopher")
        bad = []
        if cid not in gp.gained:
            bad.append(f"哲学家第1夜选了 {cid}，却没有获得它的能力")
        # 官方：「如果这个角色在场，他醉酒」
        holder = holder_of(g, cid)
        if holder is not None and not g.edition.malfunction(g, holder):
            bad.append(f"哲学家获得了在场的 {cid}，原持有者却没有醉酒")
        out.append(("能力被哲学家给予", bad))

    # 麻脸巫婆：其他夜晚才醒，且要求该角色不在场
    if "pithag" in EDITIONS[ed].chars and cid != "pithag":
        g = base_game(ed, ["pithag"], 5)
        R = g.edition
        # 官方麻脸巫婆：「他会变成该角色（如果该角色不在场）」。随机发的牌里很可能就
        # 含着 cid，先把它请出局，否则这条路径根本走不到。
        seat = holder_of(g, cid)
        if seat is not None:
            spare = next((r for r in R.chars
                          if R.chars[r].type == "townsfolk" and r not in {p.role for p in g.seated()}), None)
            if spare:
                g.set_character(seat.id, spare)
        night(g)                                           # 第 1 夜
        from test_editions import to_night
        to_night(g)                                        # 走到第 2 夜（麻脸巫婆其他夜晚才醒）
        target = next(p for p in g.seated() if p.role != "pithag")
        night(g, {"pithag": {"player": target.id, "character": cid}})
        bad = []
        if target.role != cid:
            bad.append(f"麻脸巫婆把 {target.name} 变成 {cid}，他的角色却是 {target.role}")
        out.append(("能力被麻脸巫婆给予", bad))
    return out


def night_without(g, key: str, picks=None) -> None:
    """过一夜，但 key 那个任务交「无人 / 不选」，把能力留到后面再用。

    官方哲学家规则细节：「他可以摇头不使用能力。」摇头不消耗能力——Philosopher.resolve
    里 `if not ans: return` 排在 R.use 之前。test_editions.night 的 picks 用 None 表示
    「这个键没指定」，交不了 None，所以只能自己送。
    """
    rng = random.Random(3)
    picks = dict(picks or {})
    while g.phase == "night":
        for p in g.seated():
            for t in p.tasks:
                if t["done"] or t["key"] != key or key in picks:
                    continue
                if t.get("allow_none"):
                    g.submit_task(p.id, t["id"], None)
        answer(g, rng, picks)
        g.advance()


def scenario_gained_late(ed, cid):
    """官方哲学家 + 官方《重要细节·七/八》：第 2 夜才拿到的「首夜」能力，当晚就结算一次。

    官方哲学家规则细节：「如果哲学家获得了一种在夜晚使用的能力，他将在该角色应该被唤醒
    的时候被唤醒。如果这个角色能力是'首个夜晚'能力，他会在当晚使用该能力。」官方
    《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色变化的
    当晚产生效果。」

    哲学家整局一次，第 1 夜摇头不消耗，第 2 夜再选——正是官方例子（规则细节）那个情形：
    「在第三个夜晚，哲学家选择获得钟表匠的能力。当晚，他得知了恶魔与爪牙之间的最近的距离。」

    首夜型角色不在夜晚顺序表的「其他夜晚」里，引擎靠 _deferred_first_night 在整轮走完后
    补一次（官方《八》：「绝大部分获取信息的能力应该在所有会造成死亡的效果之后结算」）。
    这条路径只由换角色触发，发牌时不会走到，所以单独验。

    哲学家只有 snv 有，所以这一层在 snv 里也只覆盖得到 snv 的善良角色；同一条引擎路径
    在另外两个剧本由 grimoire_sweep（主持人在魔典里换角色）覆盖。
    """
    R = EDITIONS[ed]
    if cid not in R.chars or "philosopher" not in R.chars or cid == "philosopher":
        return []
    c = R.chars[cid]
    if R.roles[cid].team != "good":
        return []
    first_only = c.first_night and not c.other_nights
    if first_only and cid not in FIRST_NIGHT_INFO:
        # 首夜才醒、但当晚不产出可见信息的（比如管家改的是明天投票权重），这条判不了。
        return []
    bad: list[str] | None = None
    for seed in (21, 22, 23, 24):
        g = base_game(ed, [cid, "philosopher"], seed)
        ph = holder_of(g, "philosopher")
        night_without(g, "philosopher")             # 第 1 夜：摇头，能力留着
        if g.phase != "day" or not ph.alive:
            continue                                # 第 1 夜就死了 / 提前收场，换副牌
        to_night(g)
        if g.phase != "night":
            continue
        n0 = len(g.estate.get("audit", []))
        night(g, {"philosopher": cid})              # 第 2 夜：选 cid
        recs = g.estate.get("audit", [])
        mine = [r for r in recs[n0:] if r["pid"] == ph.id]
        bad = []
        if cid not in ph.gained:
            bad.append(f"哲学家第2夜选了 {cid}，却没有获得它的能力")
        if first_only:
            # 官方哲学家：「如果这个角色能力是'首个夜晚'能力，他会在当晚使用该能力。」
            if not mine:
                bad.append(f"第2夜获得 {cid}，当夜没有任何进场结算（官方：当晚就该用）")
            else:
                r = mine[0]
                if r["night"] != g.night:
                    bad.append(f"进场结算记在第 {r['night']} 夜，当晚是第 {g.night} 夜")
                for line in r["lines"]:
                    if line not in {e["text"] for e in ph.log}:
                        bad.append(f"信息没送到哲学家手机上：{line}")
        if not ph.alive and not mine:
            continue                                # 第 2 夜也死了，什么都验不到
        # 第 3 夜：一次性能力已经用掉；首夜型也只结一次
        to_night(g)
        if g.phase != "night":
            break
        n1 = len(g.estate.get("audit", []))
        night(g)
        again = [r for r in g.estate.get("audit", [])[n1:] if r["pid"] == ph.id]
        if again and first_only:
            bad.append(f"第3夜又结算了 {len(again)} 次（官方：整局一次 + 首夜只有一次）")
        bad += finish(g, random.Random(5), "哲学家迟来的首夜能力")
        break
    return [("哲学家第2夜才获得能力", bad or [])]


def scenario_vortox(ed, cid, gave_in_baseline):
    """官方涡流：「涡流在场时，所有信息位角色能力失效」——即使清醒也给错信息。"""
    if ed != "snv" or cid == "vortox" or cid not in _INFO_KEYS:
        return None
    g = base_game(ed, [cid, "vortox"], 6)
    R = g.edition
    rng = random.Random(11)
    play(g, rng)
    # 只验「跑得完 + 信息准」。准确性那条 rules.truthful 已经处理：涡流在场时镇民的
    # 信息一律为假，check_game 会逐条核对。这里不再自己断言「必须给信息」——卖花女孩
    # 今天恶魔没提名就是一条不给，和涡流无关，硬要求只会误报。
    return finish(g, rng, "涡流在场")


# ---------------------------------------------------------------------------

def play_scenarios(ed: str, cid: str):
    base, base_bad = scenario_baseline(ed, cid)
    out = [("基准", base_bad)]
    gave = bool(records_for(base, cid))
    for name, fn in (
        ("中毒", lambda: scenario_poisoned(ed, cid, gave)),
        ("本人是酒鬼", lambda: scenario_drunk(ed, cid)),
        ("第2夜前死亡", lambda: scenario_dead(ed, cid)),
        ("被僧侣保护", lambda: scenario_protected(ed, cid)),
        ("涡流在场", lambda: scenario_vortox(ed, cid, gave)),
    ):
        bad = fn()
        if bad is not None:
            out.append((name, bad))
    out += scenario_gained(ed, cid)
    out += scenario_gained_late(ed, cid)
    return out


def main() -> int:
    want = sys.argv[1:]
    total_bad, scenes = 0, 0
    kinds = collections.Counter()
    t0 = time.time()
    for ed in EDITION_IDS:
        ids = [c for c in sorted(EDITIONS[ed].chars) if not want or c in want]
        for cid in ids:
            got = play_scenarios(ed, cid)
            for name, bad in got:
                scenes += 1
                for b in bad:
                    total_bad += 1
                    kinds[b.split(": ", 1)[-1][:110]] += 1
                    print(f"  ✗ {ed}/{cid} [{name}] {b}", flush=True)
            print(f"  {ed}/{cid}: {len(got)} 个分支", flush=True)
    print(f"\n{scenes} 个分支场景，{time.time() - t0:.0f}s，问题 {total_bad} 个")
    for k, v in kinds.most_common(30):
        print(f"  {v:5}  {k}")
    return 1 if total_bad else 0


if __name__ == "__main__":
    sys.exit(main())
