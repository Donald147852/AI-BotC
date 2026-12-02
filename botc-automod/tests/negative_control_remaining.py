"""剩余覆盖的反向控制：把新增测试守护的守卫拆掉，确认测试抓得到。

覆盖 test_engine_remaining.py 的 16 个测试中除基类 no-op 和异常处理外的 14 个。

用法：uv run python tests/negative_control_remaining.py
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
AGENTS = project_root / "src/botc_automod/agents.py"

# (文件, 说明, 原串, 破坏串, 期望变红的测试)
MUTATIONS = [
    # ── rules.py ──
    (
        RULES,
        "statement_true 的自由文本分支被拆 → 返回 True 而不是 None",
        "        return None  # free text: only a human storyteller can judge",
        "        return True  # BROKEN",
        "test_statement_text_and_true_cover_all_kinds",
    ),
    (
        RULES,
        "st_set 的伪装设置守卫被拆 → 任何数量都接受",
        "            if not (isinstance(value, list) and len(value) == 3 and all(v in self.roles for v in value)):\n"
        "                raise GameError(\"挑选 3 个角色作为伪装。\")",
        "            if False:\n"
        "                raise GameError(\"挑选 3 个角色作为伪装。\")",
        "test_st_set_bluffs_and_red_herring",
    ),
    (
        RULES,
        "st_status 的双胞胎分支被拆 → 不再报告 twins",
        "        if es.get(\"twins\"):\n"
        "            rows.append({\"label\": \"双子（邪恶、善良）\", \"value\": \" & \".join(name(x) for x in es[\"twins\"])})",
        "        if False:\n"
        "            rows.append({\"label\": \"双子（邪恶、善良）\", \"value\": \" & \".join(name(x) for x in es[\"twins\"])})",
        "test_st_status_reports_twins_and_grandchild",
    ),
    (
        RULES,
        "revive 的 used 清除被拆 → 复活后 used 标记仍在",
        "    def revive(self, game: Game, p: Player) -> None:\n"
        "        if p.alive and not p.fake_dead:\n"
        "            return\n"
        "        p.alive = True\n"
        "        p.fake_dead = False\n"
        "        p.ghost_vote = True\n"
        "        game.estate.setdefault(\"used\", {}).pop(p.id, None)",
        "    def revive(self, game: Game, p: Player) -> None:\n"
        "        if p.alive and not p.fake_dead:\n"
        "            return\n"
        "        p.alive = True\n"
        "        p.fake_dead = False\n"
        "        p.ghost_vote = True\n"
        "        pass  # BROKEN",
        "test_rules_revive_clears_used_and_tonight_deaths",
    ),
    (
        RULES,
        "not_in_play 的过滤逻辑被拆 → 返回所有角色",
        "        return [r.id for r in self.roles.values() if r.type in types and r.id not in used]",
        "        return list(self.roles.keys())",
        "test_not_in_play_lists_unused_roles",
    ),
    (
        RULES,
        "player_notes 的阵营变化标注被拆 → 不再标注阵营",
        "        if self.alignment(p) != self.roles[p.role].team:\n"
        "            notes.append(f\"阵营{ALIGN_ZH.get(self.alignment(p), self.alignment(p))}\")",
        "        if False:\n"
        "            notes.append(f\"阵营{ALIGN_ZH.get(self.alignment(p), self.alignment(p))}\")",
        "test_player_notes_reports_alignment_change",
    ),
    (
        RULES,
        "become 的 ctx.out 通知被拆 → 阶段 A 不通过 ctx.out 通知",
        "        if ctx is not None and ctx.stage == \"A\":\n"
        "            ctx.out[p.id].append(info(\"new_character\", \"你的角色变了\", [line]))",
        "        if False:\n"
        "            ctx.out[p.id].append(info(\"new_character\", \"你的角色变了\", [line]))",
        "test_become_notifies_via_ctx",
    ),
    (
        RULES,
        "alive_neighbours 的环绕逻辑被拆 → 索引错误",
        "    def alive_neighbours(self, game: Game, p: Player) -> list[Player]:\n"
        "        seated = game.seated()\n"
        "        i, n = seated.index(p), len(seated)\n"
        "        found: list[Player] = []\n"
        "        for step in (-1, 1):\n"
        "            for k in range(1, n):\n"
        "                x = seated[(i + step * k) % n]",
        "    def alive_neighbours(self, game: Game, p: Player) -> list[Player]:\n"
        "        seated = game.seated()\n"
        "        i, n = seated.index(p), len(seated)\n"
        "        found: list[Player] = []\n"
        "        for step in (-1, 1):\n"
        "            for k in range(1, n):\n"
        "                x = seated[abs(i + step * k)]  # BROKEN: 不环绕",
        "test_townsfolk_and_alive_neighbours_wrap_around",
    ),
    (
        RULES,
        "do_day_action 的分发逻辑被拆 → 不调用角色的 do_action",
        "        self.chars[cid].do_action(self, game, p, payload or {})",
        "        pass  # BROKEN",
        "test_do_day_action_dispatches_to_char",
    ),
    # ── agents.py ──
    (
        AGENTS,
        "new_name 的回退逻辑被拆 → 预设名用完后不返回 Agent N",
        "    while f\"agent {i}\" in taken:\n        i += 1\n    return f\"Agent {i}\"",
        "    return \"not-an-agent\"  # BROKEN",
        "test_new_name_falls_back_to_agent_n",
    ),
    (
        AGENTS,
        "llm_check 的元信息检查被拆 → 不拒绝包含 '作为ai' 的输出",
        "    if not text or any(m in low for m in _META):\n        return None",
        "    if False:\n        return None",
        "test_llm_check_rejects_meta_leakage_and_evil_tells",
    ),
    (
        AGENTS,
        "llm_check 的邪恶泄漏守卫被拆 → 邪恶Agent可以泄漏队友名",
        "            return None      # it gave itself or its team away",
        "            return text[:300]  # BROKEN: 不拦截",
        "test_llm_check_rejects_meta_leakage_and_evil_tells",
    ),
    (
        AGENTS,
        "_replies 的队列处理被拆 → 不移除已处理的回复",
        "        queue.remove(r)",
        "        pass  # BROKEN",
        "test_replies_processes_chat_queue",
    ),
    (
        AGENTS,
        "_answer 的邪恶阵营目标选择被拆 → 可以选邪恶目标",
        "            good = [c for c in cands if not _evil(game, game.p(c)) and c != p.id]",
        "            good = cands  # BROKEN: 不过滤邪恶",
        "test_answer_evil_picks_good_target",
    ),
]


def clear_caches():
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def run(test_name):
    for cache in (project_root / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    r = subprocess.run(
        [VENV_PY, "-m", "pytest",
         f"tests/test_engine_remaining.py::{test_name}", "-q",
         "-p", "no:cacheprovider"],
        cwd=project_root, capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode == 0, r.stdout + r.stderr


def main():
    originals = {p: p.read_text(encoding="utf-8") for p in (RULES, AGENTS)}
    ok = True
    try:
        for target, what, old, new, must_fail in MUTATIONS:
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
            finally:
                target.write_text(original, encoding="utf-8")
                clear_caches()
    finally:
        for target, text in originals.items():
            target.write_text(text, encoding="utf-8")
        clear_caches()
    print("\n" + ("✓ 全部反向控制通过：每条守卫都拆得掉，测试抓得到。"
                  if ok else "✗ 有反向控制未通过，见上。"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())


# ─────────────────────────────────────────────────────────────────────────────
# 追加：check_win 漏判「全邪恶存活」的守卫
# ─────────────────────────────────────────────────────────────────────────────
MUTATIONS.append(
    (
        RULES,
        "check_win 的全邪恶胜利判据被拆 → 全邪恶存活的局永不判 evil 胜",
        "        if alive and all(self.alignment(p) == \"evil\" for p in alive) and demons:\n"
        "            return \"evil\", \"善良阵营已无法获胜。\"",
        "        if False:\n"
        "            return \"evil\", \"善良阵营已无法获胜。\"",
        "test_check_win_evil_when_only_evil_alive",
    ),
)
