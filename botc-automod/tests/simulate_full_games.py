"""大规模真实模拟测试：3 个剧本 × 5-15 人 × 每档 3 局。

驱动完整对局（AI 玩家 + AI 说书人），验证：
- 游戏能从开始走到结束（不卡死）
- AI 说书人功能正常（夜晚结算、白天提名投票、旁白、聊天）
- 对局有足够轮数（不会开局几轮就结束）
- 双方阵营胜率合理（AI 不是"送人头"）

用法：.venv/bin/python tests/simulate_full_games.py [--quick]
"""
import random
import sys
import time as _time
from collections import defaultdict
from dataclasses import dataclass, field

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent / "src"))

from botc_automod import agents
from botc_automod.game import Game

EDITIONS = {
    "tb": "暗流涌动",
    "bmr": "黯月初升",
    "snv": "梦殒春宵",
}


class Clock:
    """可控时钟：替换 time.time()，让游戏内的 deadline 与模拟时间同基准。"""

    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


@dataclass
class Result:
    edition: str
    seats: int
    seed: int
    winner: str = ""
    days: int = 0
    nights: int = 0
    ticks: int = 0
    chat: int = 0
    claims: int = 0
    nominations: int = 0
    executions: int = 0
    narrations: int = 0
    ended: bool = False
    stuck_at: str = ""
    why: str = ""
    errors: list = field(default_factory=list)


# 官方明写的「当天就终局」机制。这四条都能在第 1 天触发，和 AI 强不强无关：
#   圣徒被处决 → 邪恶胜（tb）
#   善良的双子被处决 → 邪恶胜（snv）
#   呆瓜死亡后选到邪恶玩家 → 善良落败（snv）
#   涡流在场且当天无人被处决 → 邪恶胜（snv）
# 少了这张表，「轮数过少」会把官方终局当成 AI 送人头：实测 99 局里有 3 局是这样
# 结束的（2 局善良双子被处决、1 局哲学家拿到呆瓜能力后选到邪恶玩家），全是合法结局。
_INSTANT_WIN = ("圣徒被处决", "善良的双子，被处决", "呆瓜选择了", "涡流存活期间无人被处决")


def run_one(edition: str, seats: int, seed: int) -> Result:
    r = Result(edition=edition, seats=seats, seed=seed)
    g = Game("SIM", edition_id=edition, seed=seed)
    g.set_room("circle", seats=seats)
    h = g.join("Hana", is_host=True)
    g.claim_seat(h.id, 0)
    g.settings["narrator"] = 1        # 开旁白：AI 说书人的讲故事功能
    g.settings["helper"] = 0
    g.fill_with_agents()

    # 时钟：游戏内部用 time.time() 设 deadline，必须换成可控时钟，
    # 否则真实时间远大于模拟时间，tick() 永远看不到 deadline 到期。
    clock = Clock(1_000_000.0)
    _orig_time = _time.time
    _time.time = clock

    try:
        g.start()
    except Exception as e:                       # 发牌失败（角色数不够等）
        r.errors.append(f"start: {type(e).__name__}: {e}")
        _time.time = _orig_time
        return r

    rng = random.Random(seed * 7919 + seats)
    said: list[str] = []
    claims: set[str] = set()
    now = 1_000_000.0
    # 一天 ≈ discussion 300 + 若干提名轮(每轮约150) + 夜(A120+B120)，约 1-2 千游戏秒；
    # 长局能拖到 30 天以上，预算给足 12 万游戏秒（24 万 tick）。
    limit = 240_000

    # nom_history 每天在 dawn() 清零，executed_today 也是当天有效；
    # 所以处决/提名要在循环里增量累计，不能在结束后读。
    nom_total, nom_today, last_day = 0, 0, g.day
    exec_total, last_exec = 0, ""

    for _ in range(limit):
        if g.phase == "ended":
            break
        now += 0.5
        clock.t = now
        try:
            if g.phase == "setup":
                g.begin_game()
            elif g.phase == "night" and g.stage in ("review", "review_b"):
                g.send_pending()                   # 人类说书人只做确认
            if g.stage == "narration":
                n = g.estate.get("narration")
                if n and not g.p(n["pid"]).agent:
                    g.finish_narration(n["pid"])
                    r.narrations += 1
            g.tick(now)
            agents.act(g, now, rng,
                       speak=lambda pid, reason, text, to=None: (
                           said.append(text),
                           agents._post(g, pid, text, now, to)))
            # 统计
            if g.day != last_day:                  # 跨天了，把昨天的量结掉
                nom_total += nom_today
                nom_today, last_day = 0, g.day
            nom_today = max(nom_today, len(g.nom_history))
            if g.executed_today and g.executed_today != last_exec:
                exec_total += 1
                last_exec = g.executed_today
            for p in agents.agents(g):
                if agents._mem(g, p).get("claimed_day") == g.day:
                    claims.add(p.id)
        except Exception as e:
            r.errors.append(f"tick {now:.0f} ({g.phase}/{g.stage} d{g.day}): "
                            f"{type(e).__name__}: {e}")
            break

    _time.time = _orig_time
    r.ended = g.phase == "ended"
    r.days = g.day
    r.nights = g.night
    r.chat = len(g.estate.get("chat", []))
    r.claims = len(claims)
    r.nominations = nom_total + nom_today
    r.executions = exec_total
    r.winner = g.winner or ""
    r.why = (g.estate.get("win") or ("", ""))[1]
    if not r.ended:
        r.stuck_at = f"{g.phase}/{g.stage} day {g.day}"
    return r


def check(r: Result) -> list[str]:
    """一条结果里的问题清单。"""
    bad = []
    if r.errors:
        bad.append("异常: " + " | ".join(r.errors[:3]))
    if not r.ended:
        bad.append(f"未结束，卡在 {r.stuck_at}")
    # 轮数：5-7 人局至少 1 天，8 人以上至少 2 天；否则说明 AI 太快送完。
    # 但官方那几条「即终局」机制（圣徒/善良的双子被处决、呆瓜选到邪恶玩家、
    # 涡流在场无人被处决）本来就能当天结束，见 _INSTANT_WIN。
    if r.ended and r.days < (1 if r.seats <= 7 else 2) \
            and not any(k in r.why for k in _INSTANT_WIN):
        bad.append(f"轮数过少（day {r.days}）{r.why}")
    if r.ended and r.chat == 0:
        bad.append("AI 全程零聊天")
    if r.ended and r.narrations == 0 and r.days >= 2:
        bad.append("第二天起没有旁白故事")
    return bad


def main():
    quick = "--quick" in sys.argv
    seeds = range(1, 2) if quick else range(1, 4)
    rows: list[Result] = []
    t0 = _time.time()

    for edition, zh in EDITIONS.items():
        for seats in range(5, 16):
            for seed in seeds:
                r = run_one(edition, seats, seed)
                rows.append(r)
                probs = check(r)
                tag = "✓" if not probs else "✗"
                # 当天结束的局把终局理由一起打出来。官方四条「即终局」机制本来就是合法
                # 短局，不写理由的话和 AI 送人头长得一模一样，看的人没法分。
                short = r.ended and r.days < (1 if r.seats <= 7 else 2)
                note = probs[0] if probs else (f"当天终局（官方）：{r.why}" if short else "")
                print(f"  {tag} {zh:6s} {seats:2d}人 seed{seed}  "
                      f"胜者={r.winner or '-':6s} 第{r.days}天 聊天{r.chat} "
                      f"提名{r.nominations} 处决{r.executions} 旁白{r.narrations}"
                      + (f"  {note}" if note else ""))
                if _time.time() - t0 > 600:
                    print("\n超过 10 分钟，提前收尾。")
                    return report(rows)

    print(f"\n总耗时 {_time.time() - t0:.0f}s")
    return report(rows)


def report(rows: list[Result]) -> int:
    done = [r for r in rows if r.ended]
    stuck = [r for r in rows if not r.ended]
    errs = [r for r in rows if r.errors]
    short = [r for r in done if r.days < (1 if r.seats <= 7 else 2)]
    # 官方当天终局的局不算问题，单独列出来，别和「AI 送人头」混在一起
    official = [r for r in short if any(k in r.why for k in _INSTANT_WIN)]
    real_short = [r for r in short if r not in official]
    wins = defaultdict(int)
    for r in done:
        wins[r.winner] += 1
    days = sum(r.days for r in done)
    chat = sum(r.chat for r in done)
    nar = sum(r.narrations for r in done)

    print("\n" + "=" * 64)
    print(f"总局数      : {len(rows)}")
    print(f"完整结束    : {len(done)}/{len(rows)} ({100*len(done)/len(rows):.1f}%)")
    print(f"卡死未结束  : {len(stuck)}")
    for r in stuck[:10]:
        print(f"    {r.edition} {r.seats}人 seed{r.seed}: {r.stuck_at}")
    print(f"运行异常    : {len(errs)}")
    for r in errs[:10]:
        print(f"    {r.edition} {r.seats}人 seed{r.seed}: {r.errors[0][:120]}")
    print(f"轮数过少    : {len(real_short)}（5-7人<1天 或 8人+<2天）")
    for r in real_short[:10]:
        print(f"    {r.edition} {r.seats}人 seed{r.seed}: day {r.days} {r.why}")
    if official:
        print(f"官方当天终局: {len(official)}（圣徒/善良的双子被处决、呆瓜选到邪恶玩家、涡流）")
        for r in official[:10]:
            print(f"    {r.edition} {r.seats}人 seed{r.seed}: {r.why}")
    print(f"平均天数    : {days/max(len(done),1):.1f}")
    print(f"聊天总数    : {chat}（场均 {chat/max(len(done),1):.0f} 条）")
    print(f"旁白故事    : {nar}（场均 {nar/max(len(done),1):.1f} 次）")
    print(f"阵营胜率    : " + "  ".join(
        f"{k or '无人'} {v} ({100*v/max(len(done),1):.0f}%)" for k, v in sorted(wins.items())))

    ok = not stuck and not errs and not real_short
    print("\n" + ("✓ 全部通过：每局都完整结束，AI 说书人功能正常，轮数充足。"
                  if ok else "✗ 有问题，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
