"""Play many seeded games and print a digest of every judgment the engine made.

Run this against two checkouts and diff the output: identical output means the rules,
the night resolution, the win checks and everything the players were told are unchanged.

Usage: python replay_digest.py [games-per-edition]
"""
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from test_editions import lobby, play  # noqa: E402

from botc_automod.editions import EDITIONS  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 40


def digest(g) -> str:
    """Everything the engine decided, in a stable order.

    Player ids are random tokens (secrets.token_hex), so they are replaced by seat
    numbers: otherwise two runs of the same code never match and the comparison is
    worthless.
    """
    seat = {p.id: p.seat for p in g.seated()}
    state = {
        "winner": g.winner,
        "reason": g.win_reason,
        "days": g.day,
        "phase": g.phase,
        "players": [{"name": p.name, "seat": p.seat, "role": p.role, "shown": p.shown,
                     "team": p.alignment, "alive": p.alive, "ghost_vote": p.ghost_vote,
                     "karma": p.karma,
                     # 说书人私下告诉过他的每一句话：判定的最终体现
                     "log": [[e["label"], e["text"]] for e in p.log]} for p in g.seated()],
        "public": [[e["label"], e["text"]] for e in g.public_log],
        "grimoire": [{k: seat.get(v, v) if k == "id" else v for k, v in row.items()}
                     for row in g.grimoire()],
    }
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False,
                                     default=str).encode()).hexdigest()[:16]


print(f"botc_automod from: {__import__('botc_automod').__file__}")
for edition in EDITIONS:
    for seed in range(N):
        rng = random.Random(seed)
        n = rng.randint(5, 15)
        mode = "human" if seed % 4 == 0 else "auto"
        g = lobby(n, edition, seed, mode)
        g.settings.update({"misregister": 0.5, "tinker_chance": 0.2, "pacifist_save": 0.5,
                           "shabaloth_regurgitate": 0.5, "narrator": seed % 2})
        g.start()
        play(g, rng)
        print(f"{edition} seed={seed:3d} n={n:2d} {mode:5} -> {g.winner or '?':6} "
              f"day{g.day:2d} {digest(g)}")
