"""Seeded agent-driven games, digested. Run on two checkouts and diff.

test_editions.play() does not drive the agents, so the other replay says nothing about
them. This one fills the table with agents, lets agents.act() make every nomination,
vote, night choice and remark, and hashes the result - including every line said.
"""
import hashlib
import json
import random
import sys
import time
from pathlib import Path

# The dawn story, the tips and the scares deliberately draw from an unseeded
# SystemRandom so that cosmetic text can never perturb the game (see helper.py,
# narrator.py). That is right for the game and wrong for a replay digest, so seed it
# before anything imports it - each module grabs its instance at import time.
random.SystemRandom = lambda *a, **k: random.Random(20261127)

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from botc_automod import agents  # noqa: E402
from botc_automod.editions import EDITIONS  # noqa: E402
from botc_automod.game import Game  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def run(edition: str, seed: int, mode: str):
    clock = Clock(1_000_000.0)
    time.time = clock
    g = Game("TEST", edition_id=edition, seed=seed)
    g.set_room("circle", seats=8)
    host = g.join("Hana", is_host=True)
    if mode == "human":
        g.set_mode("human")
    else:
        g.claim_seat(host.id, 0)
    g.fill_with_agents()
    g.settings["narrator"] = 1
    g.start()
    rng = random.Random(seed)
    for _ in range(40_000):
        if g.phase == "ended":
            break
        clock.t += 0.5
        if mode == "human":                       # 真人主持人只负责确认
            if g.phase == "setup":
                g.begin_game()
            elif g.phase == "night" and g.stage in ("review", "review_b"):
                g.send_pending()
        n = g.estate.get("narration")
        if g.stage == "narration" and n and not g.p(n["pid"]).agent and clock.t % 10 == 0:
            g.finish_narration(n["pid"])
        g.tick(clock.t)
        agents.act(g, clock.t, rng,
                   speak=lambda pid, reason, text, to=None: agents._post(g, pid, text, clock.t, to))
    return g


def digest(g) -> str:
    seat = {p.id: p.seat for p in g.seated()}
    state = {
        "winner": g.winner, "reason": g.win_reason, "days": g.day, "phase": g.phase,
        "players": [{"seat": p.seat, "role": p.role, "shown": p.shown, "team": p.alignment,
                     "alive": p.alive, "ghost_vote": p.ghost_vote, "agent": p.agent,
                     "log": [[e["label"], e["text"]] for e in p.log]} for p in g.seated()],
        "public": [[e["label"], e["text"]] for e in g.public_log],
        "chat": [[seat.get(m["from"], "?"), seat.get(m.get("to"), "all"), m["text"]]
                 for m in g.estate.get("chat", [])],       # Agent 说过的每一句话
    }
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False,
                                     default=str).encode()).hexdigest()[:16]


print(f"botc_automod from: {__import__('botc_automod').__file__}")
for edition in EDITIONS:
    for seed in range(N):
        mode = "human" if seed % 4 == 0 else "auto"
        g = run(edition, seed, mode)
        print(f"{edition} seed={seed:3d} {mode:5} -> {g.winner or '?':6} day{g.day:2d} "
              f"发言{len(g.estate.get('chat', [])):3d}条 {digest(g)}")
