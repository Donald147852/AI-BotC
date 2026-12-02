"""Full-audit negative controls: each mutation must make its regression test fail."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable

CONTROLS = [
    (
        "house-rule",
        "src/botc_automod/editions/rules.py",
        '''        if alive and all(self.alignment(p) == "evil" for p in alive):
            return "evil", "存活玩家全部为邪恶阵营。"
''',
        "",
        "tests/test_full_audit_regressions.py::test_house_rule_all_living_evil_wins_immediately",
    ),
    (
        "poisoner-role-change",
        "src/botc_automod/editions/chars_tb.py",
        "source_role=self.id, end_on_role_change=True)",
        "source_role=self.id)",
        "tests/test_full_audit_regressions.py::test_poisoner_changing_role_immediately_ends_old_poison",
    ),
    (
        "virgin-revive",
        "src/botc_automod/editions/rules.py",
        '''        used_virgin = game.estate.setdefault("virgin_used", [])
        if p.id in used_virgin:
            used_virgin.remove(p.id)
''',
        "",
        "tests/test_full_audit_regressions.py::test_revived_virgin_regains_once_per_game_ability",
    ),
    (
        "pukka-death-callback-poison",
        "src/botc_automod/editions/chars_bmr.py",
        '''            victim = es.get("pukka_victim")
            if ans and not exorcised:
                R.chose(g, p, [g.p(ans[0])])
            if victim:
                R.die(g, g.p(victim), "demon", p, ctx)
            if ans and not exorcised:
                es["pukka_victim"] = ans[0]
            else:
                es.pop("pukka_victim", None)''',
        '''            victim = es.pop("pukka_victim", None)
            if ans and not exorcised:
                t = g.p(ans[0])
                R.chose(g, p, [t])
                es["pukka_victim"] = t.id
            if victim:
                R.die(g, g.p(victim), "demon", p, ctx)''',
        "tests/test_full_audit_regressions.py::test_pukka_victim_remains_poisoned_during_death_callbacks",
    ),
    (
        "mathematician-reset",
        "src/botc_automod/editions/chars_snv.py",
        '''        g.estate["abnormal"] = []
''',
        "",
        "tests/test_full_audit_regressions.py::test_mathematician_abnormal_markers_reset_after_report",
    ),
    (
        "sage-actual-killer",
        "src/botc_automod/editions/chars_snv.py",
        '''        source = getattr(ctx, "death_source", None)
        demon = source if source is not None and R.type_of(source.role) == "demon" else next(
            (x for x in game.seated() if R.type_of(x.role) == "demon"), None)''',
        '''        demon = next((x for x in game.seated() if R.type_of(x.role) == "demon"), None)''',
        "tests/test_full_audit_regressions.py::test_sage_names_the_demon_that_actually_killed_it",
    ),
    (
        "barber-one-demon",
        "src/botc_automod/editions/chars_snv.py",
        '''            demons = [x for x in game.seated() if R.type_of(x.role) == "demon" and x.alive]
            if demons:
                d = game.rng.choice(demons)
                game.estate["barber_demon"] = d.id
                ctx.out[d.id].append(self._task(R, game, d))''',
        '''            for d in (x for x in game.seated() if R.type_of(x.role) == "demon" and x.alive):
                ctx.out[d.id].append(self._task(R, game, d))''',
        "tests/test_full_audit_regressions.py::test_barber_death_assigns_exactly_one_demon_prompt",
    ),
    (
        "flowergirl-vote-snapshot",
        "src/botc_automod/editions/chars_snv.py",
        '''        yes = any(h.get("yes_demons") for h in g.nom_history)
        if not any("yes_demons" in h for h in g.nom_history):
            voters = {x for h in g.nom_history for x in h["yes"]}
            yes = any(R.type_of(g.p(x).role) == "demon" for x in voters)''',
        '''        voters = {x for h in g.nom_history for x in h["yes"]}
        yes = any(R.type_of(g.p(x).role) == "demon" for x in voters)''',
        "tests/test_full_audit_regressions.py::test_flowergirl_counts_demon_vote_before_role_change",
    ),
    (
        "vigormortis-dynamic-target",
        "src/botc_automod/editions/rules.py",
        '''        for mid in es.get("vig_poison", {}):
                if self.type_of(game.p(mid).role) != "minion":
                    continue
                side = es.get("vig_side", {}).get(mid)
                if side is None:
                    seated = game.seated()
                    i, j = seated.index(game.p(mid)), seated.index(game.p(es["vig_poison"][mid]))
                    side = 1 if (j - i) % len(seated) <= len(seated) // 2 else -1
                target = self.nearest_townsfolk_on_side(game, game.p(mid), side)
                if target:
                    out.add(target.id)''',
        '''        for mid, tid in es.get("vig_poison", {}).items():
                if self.type_of(game.p(mid).role) == "minion":
                    out.add(tid)''',
        "tests/test_full_audit_regressions.py::test_vigormortis_poison_moves_to_new_nearest_townsfolk",
    ),
    (
        "poisoned-butler",
        "src/botc_automod/editions/chars_tb.py",
        '''            if R.works(ctx.game, p, self.id):
                ctx.game.estate.setdefault("master", {})[p.id] = ans[0]
                p.note(ctx.game.label(), f"你明天的主人是{ctx.game.p(ans[0]).name}。")''',
        '''            ctx.game.estate.setdefault("master", {})[p.id] = ans[0]
            p.note(ctx.game.label(), f"你明天的主人是{ctx.game.p(ans[0]).name}。")''',
        "tests/test_full_audit_regressions.py::test_poisoned_butler_does_not_register_master",
    ),
    (
        "fake-dead-zombuul",
        "src/botc_automod/editions/chars_bmr.py",
        '''        if p.fake_dead or game.estate.get("died_today"):
            return None''',
        '''        if game.estate.get("died_today"):
            return None''',
        "tests/test_full_audit_regressions.py::test_fake_dead_zombuul_gets_no_next_night_task_or_attack",
    ),
]


def replace_once(path: Path, old: str, new: str) -> None:
    data = path.read_bytes()
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    before = old.encode().replace(b"\n", newline)
    after = new.encode().replace(b"\n", newline)
    if data.count(before) != 1:
        raise RuntimeError(f"{path}: expected one match, found {data.count(before)}")
    path.write_bytes(data.replace(before, after, 1))


def main() -> None:
    failures = []
    with tempfile.TemporaryDirectory(prefix="botc-negative-", dir=ROOT / "temp") as td:
        temp_src = Path(td) / "src"
        shutil.copytree(ROOT / "src", temp_src)
        for name, rel, fixed, broken, test in CONTROLS:
            target = temp_src / Path(rel).relative_to("src")
            replace_once(target, fixed, broken)
            env = dict(os.environ)
            env["PYTHONPATH"] = f"{temp_src}:{ROOT / 'tests'}"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.run(
                [PYTHON, "-m", "pytest", "-q", test], cwd=ROOT, env=env,
                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            if proc.returncode == 0:
                failures.append(f"{name}: mutation was not caught")
                print(f"FAIL {name}: test stayed green")
            else:
                print(f"PASS {name}: mutation caught")
            shutil.copy2(ROOT / rel, target)
    if failures:
        raise SystemExit("\n".join(failures))
    print(f"{len(CONTROLS)}/{len(CONTROLS)} negative controls caught")


if __name__ == "__main__":
    main()
