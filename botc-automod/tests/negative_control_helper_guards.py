"""helper.py / game.py 新增守卫的反向控制：把守卫逐个拆掉，确认对味的测试会红。

每条对照两件事：
1. 守卫被拆掉  → 守护它的测试必须红（证明测试有判别力）；
2. 守卫被改松 → 反向控制的测试必须红（证明守卫不是"一律丢弃"）。

用法：uv run python tests/negative_control_helper_guards.py
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent

def _venv_python() -> str:
    """本仓 .venv 里的 python。写死 ".venv/bin/python" 只有 POSIX 能跑，Windows 上
    是 .venv/Scripts/python.exe——所以按布局找，找不到就退回当前解释器（至少还能跑，
    只是变异的是同一份源码，结论要打折看）。
    """
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe", ".venv/Scripts/python"):
        cand = project_root / rel
        if cand.exists():
            return str(cand)
    return sys.executable


VENV_PY = _venv_python()

HELPER = project_root / "src/botc_automod/helper.py"
GAME = project_root / "src/botc_automod/game.py"

# (文件, 说明, 原串, 破坏串, 期望变红的测试, 期望仍然绿的测试)
MUTATIONS = [
    (
        HELPER,
        "中文是否判决守卫被拆掉",
        "    if not text or _VERDICT_START.search(text) or _VERDICT_START_ZH.search(text) \\\n",
        "    if not text or _VERDICT_START.search(text) \\\n",
        "test_chinese_yes_no_answers_are_dropped",
        None,
    ),
    (
        HELPER,
        "中文元话语守卫被还原成旧版（只认 as an ai）",
        '                   r"|作为(一个)?(大?语言模型|ai|人工智能)|系统提示|我的指令", re.I)',
        '                   r"|作为ai|作为人工智能|系统提示|我的指令", re.I)',
        "test_chinese_meta_talk_is_dropped",
        None,
    ),
    (
        HELPER,
        "玩家名过滤退回不加复数",
        "        if name_re(x.name, plural=True).search(text):",
        "        if name_re(x.name).search(text):",
        "test_plural_player_name_is_dropped",
        None,
    ),
    (
        HELPER,
        "中文判决守卫被改松（去掉标点要求）→ 误杀一般性建议",
        "    r\"^\\s*(是的|对的|对|没错|不对|不是|没有|不|嗯|大概|也许|可能|肯定|一定)[吧呀啊呢了]?[，。！？、,.!?]\")",
        "    r\"^\\s*(是的|对的|对|没错|不对|不是|没有|不|嗯|大概|也许|可能|肯定|一定)\")",
        "test_general_advice_starting_with_those_words_still_passes",
        "test_chinese_yes_no_answers_are_dropped",
    ),
    (
        HELPER,
        "nudge 的「有用」分支被拆掉 → 善良玩家不再被指向清醒镇民",
        "        if useful and _rng.random() < nudge_chance(game, p):\n            pick = _rng.choice(useful)",
        "        if useful and _rng.random() < nudge_chance(game, p):\n            pass",
        "test_nudge_points_a_good_player_at_a_sober_good_townsfolk",
        None,
    ),
    (
        HELPER,
        "nudge 的「有用」分支对邪恶玩家也生效 → 恶魔被引向信息位",
        '    if team == "good" and hasattr(R, "malfunction"):',
        '    if hasattr(R, "malfunction"):',
        "test_nudge_never_points_an_evil_player_at_a_townsfolk",
        None,
    ),
    # --- 遗留四处补完后的守卫 ---
    (
        HELPER,
        "无主语判决守卫被拆掉",
        "            or _VERDICT_ZH_ANON.search(text) or _META.search(text):",
        "            or _META.search(text):",
        "test_anonymous_game_state_verdicts_are_dropped",
        None,
    ),
    (
        HELPER,
        "无主语守卫被改宽（gap 不再排除 hedge 词）→ 误杀带 hedge 的数量句",
        '    r"[^\\s。！？\\n可也许大或]{0,8}?"',
        '    r"[^。！？\\n]{0,8}?"',
        "test_hedged_or_universal_claims_still_pass",
        "test_anonymous_game_state_verdicts_are_dropped",
    ),
    (
        HELPER,
        "单字名跳过被恢复 → 叫「王」的玩家可被点名而不被发现",
        "        if x is p:\n            continue\n",
        "        if x is p or len(x.name) < 2:\n            continue\n",
        "test_single_character_player_name_is_filtered_like_any_other",
        None,
    ),
    (
        HELPER,
        "can_tip 的 shown 越界校验被拆掉 → take_tip 崩 KeyError",
        "    if p.seat is None or not p.shown or p.shown not in game.edition.roles \\\n",
        "    if p.seat is None or not p.shown \\\n",
        "test_take_tip_does_not_crash_when_shown_is_cross_edition",
        None,
    ),
    (
        GAME,
        "_believed_team 的安全查找被还原成下标 → view_for 崩 KeyError",
        "        shown_role = self.edition.roles.get(p.shown)",
        "        shown_role = self.edition.roles[p.shown]",
        "test_believed_team_does_not_crash_when_shown_is_cross_edition",
        None,
    ),
    # --- situation_tip 的五个"公开事实"分支 ---
    (
        HELPER,
        "死者分支的遗言票判断被拆掉 → 有票也告诉玩家已用完",
        '    if not game.living(p):\n'
        '        tips.append("你已死亡，但仍可发言。把仅有的一票遗言票留给关键的投票。"\n'
        '                    if p.ghost_vote else "你已用过遗言票。你仍可发言，帮大家分析局势。")',
        '    if not game.living(p):\n'
        '        tips.append("你已用过遗言票。你仍可发言，帮大家分析局势。")',
        "test_situation_tip_speaks_to_a_dead_player",
        None,
    ),
    (
        HELPER,
        "存活人数判断被改成恒假 → 残局不再提醒",
        "    if alive <= 4:",
        "    if False:",
        "test_situation_tip_warns_when_only_a_few_are_left_alive",
        None,
    ),
    (
        HELPER,
        "提名阶段判断被拆掉 → 不告诉玩家需要几票",
        '    if game.phase in ("nominations", "defense", "vote"):',
        "    if False:",
        "test_situation_tip_counts_the_votes_needed_during_nominations",
        None,
    ),
    (
        HELPER,
        "邪恶阵营建议被改成通用建议 → 邪恶玩家收到的是另一句",
        '        tips.append("你的阵营靠融入取胜。和队友统一口径，但不要同时互相包庇。")',
        '        tips.append("问问其他玩家得知了什么，并记下谁说了什么。")',
        "test_situation_tip_tells_an_evil_player_to_blend_in",
        None,
    ),
    (
        HELPER,
        "第2天起的对比建议判断被改成恒假 → 不再提示对比信息",
        "    elif game.day >= 2:",
        "    elif False:",
        "test_situation_tip_suggests_comparing_information_from_day_two",
        None,
    ),
]


def run(test_name):
    clear_caches()
    r = subprocess.run(
        [VENV_PY, "-m", "pytest", f"tests/test_helper.py::{test_name}", "-q",
         "-p", "no:cacheprovider"],
        cwd=project_root, capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode == 0, r.stdout + r.stderr


def clear_caches():
    # 变异可能与原文同长，加上同秒 mtime，CPython 会吃旧 .pyc；每次跑前清干净。
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def main():
    originals = {HELPER: HELPER.read_text(encoding="utf-8"),
                 GAME: GAME.read_text(encoding="utf-8")}
    ok = True
    try:
        for target, what, old, new, must_fail, must_pass in MUTATIONS:
            print(f"\n=== {target.name}：{what} ===")
            original = originals[target]
            if old not in original:
                print(f"  ✗ 原串未找到，变异无效（改写已过时？）：{old[:60]!r}")
                ok = False
                continue
            target.write_text(original.replace(old, new, 1), encoding="utf-8")
            clear_caches()
            try:
                passed, out = run(must_fail)
                if passed:
                    print(f"  ✗ {must_fail} 仍然通过，测试没有判别力")
                    ok = False
                else:
                    print(f"  ✓ {must_fail} 变红")

                if must_pass:
                    passed, out = run(must_pass)
                    if passed:
                        print(f"  ✓ {must_pass} 仍然绿（守卫未被改松到一律丢弃）")
                    else:
                        print(f"  ✗ {must_pass} 也变红了，守卫过宽")
                        ok = False
            finally:
                # 每条变异跑完立刻还原，避免跨文件残留污染下一条变异的判定。
                target.write_text(original, encoding="utf-8")
                clear_caches()
    finally:
        for target, text in originals.items():
            target.write_text(text, encoding="utf-8")
        clear_caches()

    print("\n" + ("✓ 全部反向控制通过：守卫拆得掉，测试抓得到，且不会误杀。"
                  if ok else "✗ 有反向控制未通过，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
