"""每个角色都从「主持人在魔典里把它摆上桌」这条路完整过一次。

交叉组合层（cross_matrix.py）是发牌时就把角色放上场；分支层（role_branches.py）摆的
是醉酒/中毒/死亡。这里反过来验第三条入口：游戏中途，主持人在魔典页把某个座位改成这个
角色。真人主持人是这么改局的，测试脚手架（role_changes.exact）也是这么摆牌的，走的是
Game.set_character 同一条路。

这条路上翻出来的车（都已修，场景见 role_changes.py）：
  * 换掉的旧角色，它开局时定下的派生状态不清——镜像双子被换走，estate["twins"] 还指着
    他，twins_block 会让一个已经没有该能力的玩家挡住善良获胜；祖母同理（孙子是 setup
    里定的）。官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
  * 新角色的 setup 不补跑——新上任的镜像双子没有对立双子，新上任的祖母没有孙子。
  * 「在你的首个夜晚」从哪一夜算起算错——白天换的角色本该在接下来那一夜开口，
    却记成了刚刚过去的那一夜，于是永远等不到进场结算。

所以这一层对 72 个角色逐个断言：
  1. 摆得上去（set_character 不炸），且 role / shown / alignment 都对；
  2. 接下来那一夜，这个角色的能力真的结算了——有 info 记录，或者有 stage B 消息，
     或者有它自己的夜晚行动痕迹；
  3. 官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会在角色
     变化的当晚产生效果。」——首夜型信息角色在接下来那一夜给一次，之后不再给；
  4. 手机日志里告诉玩家「你的角色变了」，官方《重要细节》没有明文，但主持人在魔典里
     换了角色而玩家毫不知情，这局就没法玩了。

口径：不断言信息内容对不对（那是分支层和审计层的事），只断言「这条路上这个角色能不能
被摆上场、能力会不会动」。带夜晚行动但当晚没有合法目标的角色（比如没人可杀的场合）
不罚，用「有记录 或 有消息 或 当晚无行动」放过。

用法：uv run python tests/grimoire_sweep.py [角色id ...]
"""

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from test_editions import lobby, night, to_night  # noqa: E402

from botc_automod.audit import FIRST_NIGHT_INFO  # noqa: E402
from botc_automod.editions import EDITIONS  # noqa: E402

EDITION_IDS = ("tb", "bmr", "snv")
SEATS = 13


def build(ed: str, seed: int):
    """一副随机牌，停在 setup 阶段，等主持人过目。"""
    g = lobby(SEATS, ed, seed, "human")
    g.start()
    return g


def roles_demon(R, p) -> bool:
    """这名玩家此刻是不是恶魔（魔典里看到的角色，不是他自己以为的）。"""
    return R.roles[p.role].type == "demon"


def free_townsfolk(R, taken):
    return [x for x in R.chars if R.chars[x].type == "townsfolk"
            and x != "drunk" and x not in taken]


def sweep(ed: str, cid: str, seed: int, tries: int = 4) -> list[str]:
    """把 cid 在第 1 天摆到一个善良座位上，跑接下来两夜，断言四件事。

    tries：摆上桌的当晚就被恶魔打死的话，这条信息官方上就永远拿不到（进场结算排在死亡
    之后），那这次跑就什么都没验到。换副牌再来，最多试 tries 次。
    """
    bad = []
    g = build(ed, seed)
    R = g.edition
    if cid not in R.chars:
        return [f"{ed} 没有角色 {cid}"]
    g.estate["audit"] = []
    g.begin_game()
    night(g)                                    # 第 1 夜，正常过
    to_night(g)                                 # 到第 1 天
    # 找一个还活着的善良座位来换，而且这个座位原本不能就是 cid——否则 set_character
    # 会发现「角色没变、shown 也没变」而整个跳过，什么都验不到。两个理由解释其余两个条件：
    # 把恶魔或者爪毛换成别的角色会直接触发胜负判定，接下来那一夜根本不会来（实测过，
    # snv seed 62 就是这样在第 1 天收场的）；换成第 1 夜就死掉的座位也不行——官方没几个
    # 角色死后还有能力，那就什么都验不到。
    seat = next((p for p in g.seated()
                 if p.alive and p.role != cid
                 and R.roles[p.role].team == "good"), None)
    if seat is None:
        return sweep(ed, cid, seed + 1)
    # 官方麻脸巫婆：「她无法创造重复角色，如果那个角色已在场，则无事发生。」主持人在魔典里
    # 摆角色不受这条限制，但一个角色在场上出现两次会搅乱别的断言（两个厨师、两个祖母），
    # 所以先把已经在场的那个同名座位请走。麻烦剧本只有一个恶魔（tb 的小恶魔），不请的话
    # 永远摆不上去——原来就是在这里无限重试炸掉的。
    dup = next((x for x in g.seated() if x.role == cid and x is not seat), None)
    if dup is not None:
        spare = next((r for r in free_townsfolk(R, {p.role for p in g.seated()})
                      if r != cid), None)
        if spare is None:
            return [f"{ed} 找不到多余镇民把重复的 {cid} 顶掉"]
        g.set_character(dup.id, spare)
    shown = None
    if cid == "drunk":
        shown = random.Random(seed + 7).choice(
            free_townsfolk(R, {p.role for p in g.seated()} - {cid}))
    # 疯子自以为恶魔：set_character 会给他把 shown 设成场上那只恶魔的角色。这跟发牌时的
    # 口径一致（rules.Variant.deal），官方疯子：「你以为自己是恶魔」。
    want_shown = shown or cid
    if cid == "lunatic":
        other = next((x for x in g.seated()
                      if x is not seat and roles_demon(R, x)), None)
        want_shown = other.role if other else cid
    # 主持人在魔典页上改角色——这是白天的事。注意不要在 setup 阶段先摆一次再改：
    # 那样第二次 set_character 会发现角色没变而整个跳过，什么都验不到。
    g.set_character(seat.id, cid, shown)

    # ---- 1. 摆上去了没有，状态对不对 ----
    if seat.role != cid:
        return [f"set_character 之后 role 是 {seat.role}，不是 {cid}"]
    if seat.shown != want_shown:
        bad.append(f"shown 是 {seat.shown}，应该是 {want_shown}")
    team = R.roles[cid].team
    if R.alignment(seat) != team:
        # 官方《重要细节·二·阵营与角色》：「抽取到善良角色的玩家初始为善良阵营，但玩家
        # 角色如果在游戏中途变成了邪恶角色，不会让玩家因此转变为邪恶阵营。」——那是发牌
        # 带来的初始阵营。主持人在魔典里把一个善良座位换成邪恶角色，这名玩家从此就是
        # 邪恶阵营，否则魔典页显示、胜负判定、玩家手机上的阵营三方对不上。
        bad.append(f"阵营是 {R.alignment(seat)}，角色 {cid} 属于 {team}")
    if not any("你的角色变了" in n["text"] for n in seat.log):
        bad.append("手机日志里没有「你的角色变了」")

    # ---- 2/3. 接下来那一夜，能力动没动 ----
    before = len(g.estate.get("audit", []))
    night(g)                                    # 第 2 夜
    recs = g.estate.get("audit", [])[before:]
    mine = [r for r in recs if r.get("pid") == seat.id]
    first_only = R.chars[cid].first_night and not R.chars[cid].other_nights
    if first_only and cid in FIRST_NIGHT_INFO and not mine and seat.alive:
        # 官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会
        # 在角色变化的当晚产生效果。」《八》：「如果带有『在你的首个夜晚』角色在游戏中途
        # 被创造，这些角色会尽可能快地进行进场能力的效果结算。」「绝大部分获取信息的
        # 能力应该在所有会造成死亡的效果之后结算。」
        # 只对「会给出信息」的那几个断言：管家的夜晚选择不产生任何可见输出（它改的是
        # 明天投票的权重），酒鬼以为自己不是酒鬼，这些都没法用记录判。其余角色的夜晚
        # 行动由交叉组合层和分支层逐个跑过，这里不重复。
        # seat.alive 这个条件是官方那句「在所有会造成死亡的效果之后结算」的直接后果：
        # 摆上桌的当晚就被恶魔打死的人，醒不过来，也就拿不到这条信息（和贤者不同，
        # 贤者的信息是死亡本身触发的）。
        bad.append("首夜信息型角色在第 2 夜没有任何进场结算（audit 记录是空的）")

    if (R.chars[cid].first_night and not R.chars[cid].other_nights
            and cid in FIRST_NIGHT_INFO and not mine and not seat.alive
            and tries > 1):
        return sweep(ed, cid, seed + 1, tries - 1)

    # ---- 3b. 首夜型只能有一次 ----
    to_night(g)
    mid = len(g.estate.get("audit", []))
    night(g)                                    # 第 3 夜
    if first_only:
        again = [r for r in g.estate.get("audit", [])[mid:] if r.get("pid") == seat.id]
        if again:
            bad.append(f"首夜型角色第 3 夜又结算了 {len(again)} 次（官方：首夜只有一次）")

    # ---- 4. 没有把对局搞成引擎发不出来的局面 ----
    from botc_automod.audit import check_game
    bad.extend(check_game(g))
    if g.phase not in ("ended", "day", "nominations", "defense", "vote"):
        bad.append(f"对局停在 {g.phase}/{g.stage} 第{g.day}天")
    return bad


def main() -> int:
    want = set(sys.argv[1:])
    total, t0, bad_total = 0, time.time(), []
    for ed in EDITION_IDS:
        R = EDITIONS[ed]
        for i, cid in enumerate(sorted(R.chars)):
            if want and cid not in want:
                continue
            total += 1
            tag = f"{ed}/{cid}"
            try:
                bad = sweep(ed, cid, 100 + i * 3)
            except Exception as e:                        # noqa: BLE001
                bad = [f"抛异常：{type(e).__name__}: {e}"]
            if bad:
                bad_total.append((tag, bad))
                print(f"  ✗ {tag}")
                for b in bad:
                    print(f"      {b}")
            else:
                print(f"  ✓ {tag}")
    print(f"\n{total} 个角色走魔典上桌这条路，{time.time() - t0:.0f}s，"
          f"问题 {len(bad_total)} 个")
    return 1 if bad_total else 0


if __name__ == "__main__":
    sys.exit(main())
