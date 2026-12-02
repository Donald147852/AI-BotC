"""
engine_phases 的反向控制：故意破坏阶段转换逻辑，验证测试能捕获。
"""
import subprocess
import sys
from pathlib import Path

# 添加项目根目录到路径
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

sys.path.insert(0, str(project_root))

from botc_automod.game import Game, GameError
from test_editions import rigged


def run_test(test_name, file="test_engine_phases.py"):
    """运行单个测试并返回结果。"""
    result = subprocess.run(
        [VENV_PY, "-m", "pytest", f"tests/{file}::{test_name}", "-v"],
        cwd=project_root,
        capture_output=True,
        text=True
    )
    return result.returncode == 0, result.stdout + result.stderr


def test_phase_transition_broken():
    """破坏 night → day 转换，验证 test_night_to_day 能捕获。"""
    # 读取原始代码
    game_file = project_root / "src/botc_automod/game.py"
    original_code = game_file.read_text(encoding="utf-8")

    # 破坏 dawn 方法：不改变 phase
    broken_code = original_code.replace(
        '    def dawn(self) -> None:\n        self.phase = "day"',
        '    def dawn(self) -> None:\n        # BROKEN: self.phase = "day"'
    )

    try:
        # 写入破坏后的代码
        game_file.write_text(broken_code, encoding="utf-8")

        # 运行测试
        passed, output = run_test("test_night_to_day")

        if not passed:
            print("✓ 测试正确捕获到错误：test_night_to_day 失败了")
            return True
        else:
            print("✗ 测试没有捕获到错误：test_night_to_day 仍然通过")
            return False
    finally:
        # 恢复原始代码
        game_file.write_text(original_code, encoding="utf-8")


def test_nomination_check_broken():
    """破坏提名检查逻辑，验证 test_nominate_checks_living 能捕获。"""
    # 读取原始代码
    game_file = project_root / "src/botc_automod/game.py"
    original_code = game_file.read_text(encoding="utf-8")

    # 破坏 nominate 方法：不检查 nominator 是否存活
    broken_code = original_code.replace(
        '        if not self.living(nominator):\n            raise GameError("死去的玩家不能提名。")',
        '        # BROKEN: if not self.living(nominator):\n        #     raise GameError("死去的玩家不能提名。")'
    )

    try:
        # 写入破坏后的代码
        game_file.write_text(broken_code, encoding="utf-8")

        # 运行测试
        passed, output = run_test("test_nominate_checks_living")

        if not passed:
            print("✓ 测试正确捕获到错误：test_nominate_checks_living 失败了")
            return True
        else:
            print("✗ 测试没有捕获到错误：test_nominate_checks_living 仍然通过")
            return False
    finally:
        # 恢复原始代码
        game_file.write_text(original_code, encoding="utf-8")


def test_ghost_vote_broken():
    """破坏鬼魂投票消耗逻辑，验证 test_ghost_vote_consumed 能捕获。"""
    # 读取原始代码
    game_file = project_root / "src/botc_automod/game.py"
    original_code = game_file.read_text(encoding="utf-8")

    # 破坏 close_vote 方法：不消耗鬼魂投票
    broken_code = original_code.replace(
        '            if yes and not self.living(p):\n                p.ghost_vote = False',
        '            # BROKEN: if yes and not self.living(p):\n            #     p.ghost_vote = False'
    )

    try:
        # 写入破坏后的代码
        game_file.write_text(broken_code, encoding="utf-8")

        # 清除 Python 缓存
        cache_dir = project_root / "src/botc_automod/__pycache__"
        if cache_dir.exists():
            import shutil
            shutil.rmtree(cache_dir)

        # 运行测试
        passed, output = run_test("test_ghost_vote_consumed")

        if not passed:
            print("✓ 测试正确捕获到错误：test_ghost_vote_consumed 失败了")
            return True
        else:
            print("✗ 测试没有捕获到错误：test_ghost_vote_consumed 仍然通过")
            print("输出:", output[:500])
            return False
    finally:
        # 恢复原始代码
        game_file.write_text(original_code, encoding="utf-8")


def test_ghost_vote_abstention_broken():
    """把消耗条件里的 yes 去掉（任何方向的投票都消耗），验证弃权测试能捕获。"""
    game_file = project_root / "src/botc_automod/game.py"
    original_code = game_file.read_text(encoding="utf-8")
    broken_code = original_code.replace(
        "            if yes and not self.living(p):\n                p.ghost_vote = False",
        "            if not self.living(p):\n                p.ghost_vote = False"
    )
    try:
        game_file.write_text(broken_code, encoding="utf-8")
        cache_dir = project_root / "src/botc_automod/__pycache__"
        if cache_dir.exists():
            import shutil
            shutil.rmtree(cache_dir)
        passed, output = run_test("test_dead_player_abstaining_keeps_the_ghost_vote",
                                  file="test_editions.py")
        if not passed:
            print("✓ 测试正确捕获到错误：弃权被误判为消耗投票标记")
            return True
        print("✗ 测试没有捕获到错误：去掉 yes 条件后仍然通过")
        return False
    finally:
        game_file.write_text(original_code, encoding="utf-8")


if __name__ == "__main__":
    print("=== 引擎阶段测试的反向控制 ===\n")

    results = []

    print("1. 测试 night → day 转换被破坏：")
    results.append(test_phase_transition_broken())
    print()

    print("2. 测试提名检查被破坏：")
    results.append(test_nomination_check_broken())
    print()

    print("3. 测试鬼魂投票消耗被破坏：")
    results.append(test_ghost_vote_broken())
    print()

    print("4. 测试弃权被误判为消耗投票标记：")
    results.append(test_ghost_vote_abstention_broken())
    print()

    if all(results):
        print("✓ 所有反向控制测试通过！测试能正确捕获错误。")
        sys.exit(0)
    else:
        print("✗ 部分反向控制测试失败！测试没有正确捕获错误。")
        sys.exit(1)
