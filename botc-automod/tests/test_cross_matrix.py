"""交叉组合与角色分支的回归。

全量跑法（脚本，分钟级）：
    uv run python tests/cross_matrix.py triple 15     # 每个角色和同剧本其他角色三三同场
    uv run python tests/role_branches.py              # 每个角色的各个分支状态

这里放的是每次提交都要跑的抽样：静态检查全量（便宜且精确），同场和分支按固定步长抽样。
抽样是确定性的——同一个种子永远抽到同一批，不会这次过下次红。
"""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cross_matrix  # noqa: E402
import role_branches  # noqa: E402
import role_changes  # noqa: E402

from botc_automod.editions import EDITIONS  # noqa: E402
from botc_automod.audit import check_game  # noqa: E402


def test_night_flags_match_the_order_tables():
    """顺序表 ↔ first_night/other_nights：72 个角色 × 2 夜，一条不漏。"""
    assert cross_matrix.flag_problems() == []


@pytest.mark.parametrize("ed", ["tb", "bmr", "snv"])
def test_every_character_takes_the_field(ed):
    """每个角色至少实打实上一场，并和一名固定搭档同场。"""
    ids = sorted(EDITIONS[ed].chars)
    bad = []
    for i, cid in enumerate(ids):
        partner = ids[(i * 7 + 3) % len(ids)]
        for must in ([cid], [cid, partner] if partner != cid else [cid]):
            g, rng, missing = cross_matrix.scene(ed, list(must), 11, 1000 + i * 3 + len(must))
            if missing:
                bad.append(f"{'+'.join(must)}: 没能同时上场 {missing}")
                continue
            try:
                role_branches.play(g, rng)
                if g.phase != "ended":
                    role_branches.play(g, rng, steps=4000)
                if g.phase != "ended":
                    bad.append(f"{'+'.join(must)}: 加跑 4000 步仍未结束")
                bad += [f"{'+'.join(must)}: {b}" for b in cross_matrix.game_problems(g)]
            except Exception as e:                              # noqa: BLE001
                bad.append(f"{'+'.join(must)}: {type(e).__name__}: {e}")
    assert not bad, "\n".join(bad[:20])


@pytest.mark.parametrize("ed", ["tb", "bmr", "snv"])
@pytest.mark.parametrize("step", range(6))
def test_character_branches_sample(ed, step):
    """每个剧本按固定步长抽 4-5 个角色，跑它们的全部分支场景。"""
    ids = sorted(EDITIONS[ed].chars)
    picked = ids[step::6]
    bad = []
    for cid in picked:
        for name, problems in role_branches.play_scenarios(ed, cid):
            bad += [f"{ed}/{cid} [{name}] {b}" for b in problems]
    assert not bad, "\n".join(bad[:20])


@pytest.mark.parametrize("ed", ["tb", "bmr", "snv"])
@pytest.mark.parametrize("mode", ["auto", "human"])
@pytest.mark.parametrize("seed", [1, 7, 19])
def test_storyteller_info_reaches_notes_in_both_modes(ed, mode, seed):
    """三种剧本在自动与人工说书人模式下，所有产生的被动信息都必须进入笔记。"""
    from test_editions import lobby, play

    g = lobby(9, ed, seed, mode)
    g.estate["audit"] = []
    g.start()
    play(g, random.Random(seed * 7919 + 9), steps=4000)
    assert g.phase == "ended", f"对局未结束：{g.phase}/{g.stage}"
    assert g.estate["audit"], "测试没有产生任何说书人信息"
    assert cross_matrix.game_problems(g) == []


def test_info_delivery_counts_repeated_messages(monkeypatch):
    """同一文案第二次应发却没发时，不能被第一条历史笔记掩盖。"""
    from types import SimpleNamespace

    player = SimpleNamespace(log=[{"text": "本轮信息"}])
    game = SimpleNamespace(
        p=lambda pid: player,
        estate={"audit": [
            {"pid": "p", "key": "empath", "lines": ["本轮信息"]},
            {"pid": "p", "key": "empath", "lines": ["本轮信息"]},
        ]},
    )
    monkeypatch.setattr(cross_matrix, "check_game", lambda g: [])
    assert cross_matrix.game_problems(game) == [
        "empath 的信息没有进入玩家笔记：本轮信息"
    ]


def test_role_change_paths_follow_the_official_text():
    """官方「换角色」那一类能力的逐条判定（小恶魔传星、红唇女郎接棒、方古侵染、
    麻脸巫婆、女巫诅咒、理发师换角色）。每条官方原文都抄在 role_changes.py 的注释里。"""
    bad = []
    for name, fn in role_changes.SCENARIOS.items():
        bad += [f"{name}: {b}" for b in fn()]
    assert not bad, "\n".join(bad)


def test_poisoned_and_dead_still_follow_the_official_rules():
    """官方两条最硬的规则，拿两个具体角色钉住：
    醉酒/中毒的信息位仍然给出该类型的信息；死去的角色失去能力。"""
    # 中毒的洗衣妇仍然要说「某两人之一是某镇民」——不能一条不给
    g = role_branches.base_game("tb", ["washerwoman", "poisoner"], 2)
    R = g.edition
    seat = role_branches.holder_of(g, "washerwoman")
    R.add_status(g, seat.id, "poisoned", "投毒者", "dawn",
                 source_pid=next(p.id for p in g.seated() if p.role == "poisoner"))
    role_branches.night(g)
    told = [r for r in g.estate.get("audit", []) if r["key"] == "washerwoman"]
    assert told, "中毒的洗衣妇也必须给出信息（官方规则细节）"

    # 第 2 夜前死掉的共情者不再报数字
    from test_editions import to_night
    g2 = role_branches.base_game("tb", "empath", 4)
    role_branches.night(g2)
    to_night(g2)                                        # 走到第 2 夜
    R2 = g2.edition
    R2.die(g2, role_branches.holder_of(g2, "empath"), "demon", None, None)
    role_branches.night(g2)
    night2 = g2.estate.get("audit_nights", {}).get(2, {}).get("start", [])
    was_alive = next(x["alive"] for x in night2
                     if x["id"] == role_branches.holder_of(g2, "empath").id)
    assert not was_alive
    assert not [r for r in g2.estate.get("audit", [])
                if r["key"] == "empath" and r["night"] == 2], "死掉的共情者第2夜还在报数字"
