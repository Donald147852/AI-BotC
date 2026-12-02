"""处决优先级与弄臣角色卡修复的反向控制：把修复破坏掉，确认测试抓得到。

一、处决优先级（官方「处决」）：第3步检查游戏结束条件，第4步结算其他与处决相关或
由死亡触发的能力（吟游诗人等）；游戏在第3步结束时，第4步的效果不再结算。

两个方向都要钉：
- 边界被拆掉 → 守护它的测试必须红（证明测试有判别力）；
- 第4步在正常对局里被架空 → 存量测试必须红（证明修复不是"把吟游诗人关了"）。

二、弄臣角色卡 tip：官方能力是「当你首次将要死亡时，你不会死亡」（任何死因），
旧文案写成"第一次被处决时不会死"，与同一张卡上的 ability 直接矛盾。
把 tip 还原成旧文案，文案测试必须红。

三、A 类覆盖（submit_task / day_action / st_execute 的边界守卫）：
把每条守卫拆掉，验证对应测试变红。这些是防玩家把夜问指向规则不允许的对象、
白天阶段误调夜问、说书人处决在非白天触发、一天处决两次等越界输入。

用法：uv run python tests/negative_control_execution_order.py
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

GAME = project_root / "src/botc_automod/game.py"
RULES = project_root / "src/botc_automod/editions/rules.py"
BMR = project_root / "src/botc_automod/editions/chars_bmr.py"

NEW = "test_minstrel_does_not_resolve_when_the_execution_ends_the_game"
OLD = "test_minstrel_makes_everyone_drunk"

# (文件, 说明, 原串, 破坏串, 期望变红的测试, 期望仍然绿的测试)
MUTATIONS = [
    # ── 一、处决优先级 ──
    (
        GAME,
        "end_day 退回旧顺序：先跑第4步钩子再查胜负",
        "                if self._check_win():\n"
        "                    return\n"
        "                self.edition.after_win_check(self, p, died)",
        "                self.edition.after_win_check(self, p, died)\n"
        "                if self._check_win():\n"
        "                    return",
        NEW,
        OLD,
    ),
    (
        BMR,
        "吟游诗人的钩子退回 after_execution → 混进第3步那批",
        "    def after_win_check(self, R, game, player, died):",
        "    def after_execution(self, R, game, player, died):",
        NEW,
        None,
    ),
    (
        RULES,
        "第4步 dispatcher 被架空 → 正常对局里吟游诗人也不再生效",
        "        for c in self.chars.values():\n"
        "            hook = getattr(c, \"after_win_check\", None)\n"
        "            if hook:\n"
        "                hook(self, game, player, died)",
        "        return",
        OLD,
        None,
    ),
    # ── 二、弄臣 tip ──
    (
        BMR,
        "弄臣 tip 还原成旧文案「第一次被处决时不会死」→ 与 ability 任何死因矛盾",
        '    tip = "你首次因任何理由死亡时，依然存活。"',
        '    tip = "你第一次被处决时不会死。"',
        "test_fool_card_tip_covers_every_cause_of_death",
        None,
    ),
    # ── 三、A 类覆盖：submit_task / day_action / st_execute 边界守卫 ──
    (
        GAME,
        "submit_task 的白天阶段守卫被拆 → 白天也能提交夜问",
        "        if self.phase != \"night\":\n            raise GameError(\"现在不是夜晚。\")",
        "        pass  # BROKEN",
        "test_submit_task_rejects_invalid_responses",
        None,
    ),
    (
        GAME,
        "submit_task 的 choose 数量守卫被拆 → 选1人也通过",
        "                if len(picks) != task[\"pick\"] or len(set(picks)) != len(picks):\n"
        "                    raise GameError(f\"请选择恰好{task['pick']}名玩家。\")",
        "                pass  # BROKEN",
        "test_submit_task_rejects_invalid_responses",
        None,
    ),
    (
        GAME,
        "day_action 的未知 key 守卫被拆 → 任何 key 都能用",
        "        if action is None:\n            raise GameError(\"现在不能这么做。\")",
        "        pass  # BROKEN",
        "test_day_action_rejects_unknown_and_invalid_inputs",
        None,
    ),
    (
        GAME,
        "st_execute 的白天阶段守卫被拆 → 夜晚也能处决",
        "        if self.phase not in (\"day\", \"nominations\", \"defense\", \"vote\"):\n"
        "            raise GameError(\"处决发生在白天。\")",
        "        pass  # BROKEN",
        "test_st_execute_validates_state_and_resolves_execution",
        None,
    ),
    (
        GAME,
        "st_execute 的一天两次处决守卫被拆 → 一天能处决多次",
        "        if self.executed_today:\n            raise GameError(\"今天已经处决过了。\")",
        "        pass  # BROKEN",
        "test_st_execute_validates_state_and_resolves_execution",
        None,
    ),
]


def run(test_name):
    # 变异可能恰好与原文同长（after_execution / after_win_check 都是 16 个字符），
    # 加上同秒 mtime，CPython 会直接吃旧 .pyc——所以每次跑之前清掉 src 下全部
    # __pycache__（含 editions/ 子目录），并禁止再写新的。
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    r = subprocess.run(
        [VENV_PY, "-m", "pytest", f"tests/test_editions.py::{test_name}", "-q",
         "-p", "no:cacheprovider"],
        cwd=project_root, capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode == 0, r.stdout + r.stderr


def clear_caches():
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def main():
    originals = {p: p.read_text(encoding="utf-8") for p in (GAME, RULES, BMR)}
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
                        print(f"  ✓ {must_pass} 仍然绿（正常对局的第4步没被牵连）")
                    else:
                        print(f"  ✗ {must_pass} 也变红了")
                        ok = False
            finally:
                # 每条变异跑完立刻还原本文件：跨文件的变异会互相残留，
                # 让后一条在对"上一条破坏过的代码"做判断。
                target.write_text(original, encoding="utf-8")
                clear_caches()
    finally:
        for target, text in originals.items():
            target.write_text(text, encoding="utf-8")
        clear_caches()
    print("\n" + ("✓ 全部反向控制通过：边界拆得掉，测试抓得到，且正常对局不受影响。"
                  if ok else "✗ 有反向控制未通过，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
