"""Sects & Violets characters.

Automod choices where a human storyteller would decide:
- Mutant and Cerenovus depend on judging "madness", so they are only
  dealt when a human storyteller runs the game.
- Savant: two generated statements about the game, one true, one false.
- Artist: the question is built from a menu (or free text, which gets
  "I don't know" from the automod).
- Pit-Hag: creating a Demon causes no extra deaths.
- Sweetheart: a random other living player becomes drunk.
- Vigormortis: which of two Townsfolk neighbours is poisoned is random.
"""

from __future__ import annotations

from .chars_tb import demon_attack, demon_blocked, lunatic_report
from .rules import (ALIGN_ZH, KIND_ZH, Char, choose, choose_character, choose_player_character,
                    demon_targets, everyone, info, others, wrong_number)


def seat_distance(game, a, b) -> int:
    seated = game.seated()
    i, j, n = seated.index(a), seated.index(b), len(seated)
    d = abs(i - j)
    return min(d, n - d)


class Clockmaker(Char):
    id, name, type, style, first_night = "clockmaker", "钟表匠", "townsfolk", "think", True
    tip = "你得知恶魔与最近的爪牙相距几步。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        demons = [x for x in g.seated() if R.reg(g, x, p, self.id)["type"] == "demon"]
        minions = [x for x in g.seated() if R.reg(g, x, p, self.id)["type"] == "minion"]
        if not demons or not minions:
            # 官方规则细节：「然而，在极端情况下，如果场上缺乏某种类型的角色，如无恶魔或
            # 无爪牙的时候，钟表匠会得知"0"。」不能就这么安静地返回——她的位置在首夜顺序表
            # 上，玩家会盯着这一格等一个数字。两个恶魔（麻脸巫婆造的第二只）把爪牙吃光的局
            # 是真实能走到的。
            steps = 0
        else:
            # 官方规则细节：「说书人需要每次抽取两名玩家（其中一名为恶魔，另一名为爪牙，
            # 必须是两名不同的玩家）进行距离计算，直到将场上所有的"恶魔-爪牙"组合遍历
            # 完毕……最后，说书人将这些距离值中的最小值作为信息提供给钟表匠。」
            # 只拿 demons[0] 算的话，场上出现第二个恶魔（麻脸巫婆、舞蛇人换角色都会）
            # 时可能报出一个比真实最小值更大的数。已死亡的玩家也要算（官方：「即使是已
            # 死亡的玩家也依然会被钟表匠进行探查」），g.seated() 就是全体在座。
            steps = min(seat_distance(g, d, m) for d in demons for m in minions)
        if not R.truthful(g, p, self.id):
            steps = g.rng.choice([k for k in range(1, max(2, len(g.seated()) // 2) + 1) if k != steps] or [steps])
        ctx.tell(p, self.name, [f"恶魔与离他最近的爪牙相距{steps}步。"],
                 self.id)


class Dreamer(Char):
    id, name, type, style = "dreamer", "筑梦师", "townsfolk", "think"
    first_night = other_nights = True
    tip = "每晚选一名玩家，得知一个善良和一个邪恶角色。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家（不能是自己）：你会得知一个善良角色和一个邪恶角色，"
                      "该玩家是其中一个角色。", 1, others(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        true = R.roles[R.reg(g, t, p, self.id)["role"]]
        goods = [r for r in R.roles.values() if r.team == "good" and r.id != true.id]
        evils = [r for r in R.roles.values() if r.team == "evil" and r.id != true.id]
        if R.truthful(g, p, self.id):
            pair = [true, g.rng.choice(evils if true.team == "good" else goods)]
        else:
            pair = [g.rng.choice(goods), g.rng.choice(evils)]
        g.rng.shuffle(pair)
        ctx.tell(p, self.name, [f"{t.name}是{pair[0].name}或{pair[1].name}。"], self.id)


def swap_characters(R, ctx, a, b, alignments: bool) -> None:
    g = ctx.game
    # 两人的旧角色先记下来：下一行就把 role 对调了，之后就查不到「他原本是不是镜像
    # 双子」，estate["twins"] 里那份过期配对也就没人清。
    old_a, old_b = a.role, b.role
    a.role, b.role = b.role, a.role
    a.shown, b.shown = b.shown, a.shown
    a.gained, b.gained = b.gained, a.gained
    if alignments:
        a.alignment, b.alignment = R.alignment(b), R.alignment(a)
    for x, old in ((a, old_a), (b, old_b)):
        g.estate.setdefault("used", {}).pop(x.id, None)
        # 官方《重要细节·七》：「他会立即获得这个新角色的能力，并失去原本的角色能力。」
        # 「从死亡中复活，或因为交换角色的能力而改变了角色的，也用上述同样的方式来重新
        # 获得新角色的能力。」换角色路径上该做的 retire/setup 补跑，这里一条都不能少：
        # 恶魔让理发师换走的如果是镜像双子，estate["twins"] 不撤掉，一个已经不是镜像
        # 双子的玩家还会挡住善良获胜；换过来的那个也得补 setup，不然他没有对立双子。
        oc = R.chars.get(old)
        if oc is not None and oc.id != x.role:
            oc.retire(R, g, x)
        nc = R.chars.get(x.role)
        if nc is not None:
            nc.setup(R, g, x)
        # 官方《重要细节·七》：「如果新的能力原本只在游戏的首个夜晚产生效果，那么它会
        # 在角色变化的当晚产生效果。」换过来的「在你的首个夜晚」能力从今晚算起，
        # 见 rules.ability_since。
        R.mark_ability(g, x, x.role)
        r = R.roles[x.shown]
        line = f"你的角色变了。你现在是{r.name}。你属于{ALIGN_ZH.get(R.alignment(x), R.alignment(x))}阵营。{r.ability}"
        if ctx.stage == "A":
            ctx.out[x.id].append(info("new_character", "你的角色变了", [line]))
        else:
            ctx.messages[x.id].append(line)


class SnakeCharmer(Char):
    id, name, type, style = "snakecharmer", "舞蛇人", "townsfolk", "think"
    first_night = other_nights = True
    tip = "选中恶魔就和他交换角色与阵营。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名存活玩家。如果你选中了恶魔，你和他交换角色和阵营。",
                      1, everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if t.id == p.id or R.type_of(t.role) != "demon":
            return
        if not R.works(g, p, self.id):
            R.abnormal(g, p)
            return
        swap_characters(R, ctx, p, t, alignments=True)
        R.add_status(g, t.id, "poisoned", "舞蛇人", "never",
                     source_pid=p.id, source_role=self.id, source_death_only=True)


class Mathematician(Char):
    id, name, type, style = "mathematician", "数学家", "townsfolk", "think"
    first_night = other_nights = True
    tip = "你得知有多少名玩家的能力没有正常生效。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        count = len([x for x in g.estate.get("abnormal", []) if x != p.id])
        if not R.truthful(g, p, self.id):
            count = wrong_number(g.rng, count, 3)
        ctx.tell(p, self.name, [f"自上个黎明以来，有{count}名玩家的能力因其他角色的能力未正常生效。"],
                 self.id)
        # 官方运作方式：数学家看完数字后，移除全部「未正常生效」标记。
        g.estate["abnormal"] = []


class Flowergirl(Char):
    id, name, type, style, other_nights = "flowergirl", "卖花女孩", "townsfolk", "think", True
    tip = "你得知今天是否有恶魔投过票。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        voters = {x for h in g.nom_history for x in h["yes"]}
        if "demon_voted_today" in g.estate:
            yes = g.estate["demon_voted_today"]
        else:
            # 兼容改动前保存的白天存档；新存档记录投票当时的角色，不随夜间换角色改变。
            yes = any(R.type_of(g.p(x).role) == "demon" for x in voters)
        if not R.truthful(g, p, self.id):
            yes = not yes
        ctx.tell(p, self.name, [f"{'是，今天有恶魔投过票' if yes else '否，今天没有恶魔投过票'}。"], self.id)


class TownCrier(Char):
    id, name, type, style, other_nights = "towncrier", "城镇公告员", "townsfolk", "think", True
    tip = "你得知今天是否有爪牙发起过提名。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        if "minion_nominated_today" in g.estate:
            yes = g.estate["minion_nominated_today"]
        else:
            # 兼容旧存档；新存档在提名发生的那一瞬间就固定角色类型。
            yes = any(R.type_of(g.p(x).role) == "minion" for x in g.nominators_today)
        if not R.truthful(g, p, self.id):
            yes = not yes
        ctx.tell(p, self.name, [f"{'是，今天有爪牙发起过提名' if yes else '否，今天没有爪牙发起过提名'}。"],
                 self.id)


class Oracle(Char):
    id, name, type, style, other_nights = "oracle", "神谕者", "townsfolk", "think", True
    tip = "你得知有多少名死亡玩家是邪恶的。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        count = sum(1 for x in g.seated()
                    if (not x.alive or x.fake_dead) and R.reg(g, x, p, self.id)["team"] == "evil")
        if not R.truthful(g, p, self.id):
            count = wrong_number(g.rng, count, 3)
        ctx.tell(p, self.name, [f"有{count}名死亡玩家是邪恶的。"], self.id)


class Savant(Char):
    id, name, type, style = "savant", "博学者", "townsfolk", "think"
    tip = "每天一次：私下问说书人两条信息，一真一假。"

    def day_action(self, R, game, p):
        if game.estate.get("savant_day", {}).get(p.id) == game.day:
            return None
        return {"key": "savant", "label": "私下询问说书人（博学者）", "kind": "visit", "public": False,
                "help": "私下得知两条信息：一条为真，一条为假。"}

    def do_action(self, R, game, p, payload):
        game.estate.setdefault("savant_day", {})[p.id] = game.day
        if game.mode == "human":
            facts = savant_facts(R, game, p)
            rng = game.rng
            false_facts = [f for f in facts if not f[1]]
            if R.vortox_active(game):
                # 涡流覆盖角色文本：博学者不是「一真一假」，而是两条都必须为假。
                R.abnormal(game, p)
                a, b = rng.sample(false_facts, 2)
                R.request(game, p, "博学者", "受涡流影响，两条信息都必须为假。"
                          f"建议：“{a[0]}”和“{b[0]}”。")
            else:
                t = rng.choice([f for f in facts if f[1]])[0]
                f = rng.choice(false_facts)[0]
                R.request(game, p, "博学者", f"想要他的两条信息（一真一假）。"
                          f"建议：真“{t}”，假“{f}”。")
            return
        facts = savant_facts(R, game, p)
        rng = game.rng
        true = rng.choice([f for f in facts if f[1]])
        false = rng.choice([f for f in facts if not f[1]])
        if R.vortox_active(game):
            R.abnormal(game, p)
            pool = [f for f in facts if not f[1]]
            true, false = rng.sample(pool, 2) if len(pool) >= 2 else (true, false)
        elif R.malfunction(game, p):
            R.abnormal(game, p)
            pool = [f for f in facts if f[1]] if rng.random() < 0.5 else [f for f in facts if not f[1]]
            true, false = rng.sample(pool, 2) if len(pool) >= 2 else (true, false)
        pair = [true[0], false[0]]
        rng.shuffle(pair)
        p.note(game.label(), f"博学者：“{pair[0]}”和“{pair[1]}”。一条为真，一条为假。")


def savant_facts(R, game, p) -> list[tuple[str, bool]]:
    """Candidate statements with their truth, decided from the true game state.

    Many kinds, so a pair can be about seats, teams, the dead, the day's
    nominations or the script. Each kind gives both true and false
    candidates, so the false statement looks as likely as the true one.
    """
    rng = game.rng
    seated = game.seated()
    n = len(seated)
    living = R.living(game)
    evil = lambda x: R.alignment(x) == "evil"
    kind = lambda x: R.type_of(x.role)
    others = [x for x in seated if x is not p]
    facts = []
    evil_alive = sum(1 for x in living if evil(x))
    for k in range(0, 4):
        facts.append((f"有{k}名邪恶玩家存活。", k == evil_alive))
    for x in rng.sample(seated, min(4, n)):
        for t in ("townsfolk", "outsider", "minion", "demon"):
            facts.append((f"{x.name}是{KIND_ZH[t]}。", kind(x) == t))
    for _ in range(4):
        a, b = rng.sample(seated, 2)
        facts.append((f"{a.name}和{b.name}属于同一阵营。", R.alignment(a) == R.alignment(b)))
        facts.append((f"{a.name}和{b.name}中恰好有一人是邪恶的。", evil(a) != evil(b)))
    for x in rng.sample(others, min(3, len(others))):
        facts.append((f"{x.name}和你属于同一阵营。", R.alignment(x) == R.alignment(p)))
    # Seats: neighbours and halves of the circle.
    for x in rng.sample(seated, min(3, n)):
        i = seated.index(x)
        nb = [seated[(i - 1) % n], seated[(i + 1) % n]]
        facts.append((f"{x.name}的邻座中至少有一人是邪恶的。", any(evil(y) for y in nb)))
        facts.append((f"{x.name}与一名爪牙邻座。", any(kind(y) == "minion" for y in nb)))
    i = seated.index(p)
    half = [seated[(i + k) % n] for k in range(1, (n - 1) // 2 + 1)]
    if half:
        names = f"你左侧（顺时针）的{len(half)}名玩家"
        facts.append((f"恶魔在{names}之中。", any(kind(y) == "demon" for y in half)))
        facts.append((f"爪牙在{names}之中。", any(kind(y) == "minion" for y in half)))
    nb = [seated[(i - 1) % n], seated[(i + 1) % n]]
    facts.append(("你与一名邪恶玩家邻座。", any(evil(y) for y in nb)))
    demon = next((x for x in seated if kind(x) == "demon"), None)
    if demon and demon is not p:
        d = seat_distance(game, p, demon)
        for k in (1, 2, 3):
            facts.append((f"恶魔与你相距{k}个座位之内。", d <= k))
    # The script.
    outsiders = sum(1 for x in seated if kind(x) == "outsider")
    for k in range(0, 4):
        facts.append((f"场上有{k}名外来者。", k == outsiders))
    for r in rng.sample(list(R.roles.values()), 6):
        facts.append((f"{r.name}在场。", any(x.role == r.id for x in seated)))
    # The dead.
    dead = [x for x in seated if x not in living]
    if dead:
        facts.append(("至少有一名死亡玩家是邪恶的。", any(evil(y) for y in dead)))
        for x in rng.sample(dead, min(2, len(dead))):
            facts.append((f"{x.name}已死亡，他是镇民。", kind(x) == "townsfolk"))
    # Today's nominations.
    noms = [game.p(x) for x in game.nominators_today if x in game.players]
    if noms:
        facts.append(("今天已有邪恶玩家发起过提名。", any(evil(y) for y in noms)))
        facts.append(("今天已有爪牙发起过提名。", any(kind(y) == "minion" for y in noms)))
    return facts


class Seamstress(Char):
    id, name, type, style = "seamstress", "女裁缝", "townsfolk", "think"
    first_night = other_nights = True
    tip = "整局一次：得知两名玩家是否同阵营。"

    def task(self, R, game, p, first):
        if R.used(game, p, self.id):
            return None
        return choose(self.id, self.name, "整局游戏限一次：选择除你以外的两名玩家。你会得知他们是否为同一阵营。"
                      "或选择无人来等待。", 2, others(game, p),
                      allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        R.use(g, p, self.id)
        a, b = g.p(ans[0]), g.p(ans[1])
        R.chose(g, p, [a, b])
        same = R.reg(g, a, p, self.id)["team"] == R.reg(g, b, p, self.id)["team"]
        if not R.truthful(g, p, self.id):
            same = not same
        ctx.tell(p, self.name, [f"{a.name}和{b.name}是{'同一' if same else '不同'}阵营。"],
                 self.id)


class Philosopher(Char):
    id, name, type, style = "philosopher", "哲学家", "townsfolk", "think"
    first_night = other_nights = True
    tip = "整局一次：获得一个善良角色的能力。"

    def task(self, R, game, p, first):
        if R.used(game, p, self.id):
            return None
        good = [r for r in R.roles.values() if r.team == "good" and r.id != self.id and R.chars[r.id].available(game)]
        return choose_character(self.id, self.name, "整局游戏限一次：选择一个善良角色：你获得该角色的能力。"
                                "或选择无人来等待。", good, allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        R.use(g, p, self.id)
        if not R.works(g, p, self.id):
            R.abnormal(g, p)
            return
        p.gained = [*p.gained, ans]
        c = R.chars[ans]
        R.mark_ability(g, p, ans)
        wakes = (ctx.first and c.first_night) or (not ctx.first and c.other_nights)
        t = c.task(R, g, p, ctx.first) if wakes else None
        if t:
            ctx.out[p.id].append(t)


class Artist(Char):
    """Automated games need a question translator (see artist/); otherwise a human storyteller answers."""
    id, name, type, style = "artist", "\u827a\u672f\u5bb6", "townsfolk", "think"
    tip = "\u6574\u5c40\u4e00\u6b21\uff1a\u767d\u5929\u79c1\u4e0b\u95ee\u8bf4\u4e66\u4eba\u4e00\u4e2a\u662f\u975e\u95ee\u9898\u3002"

    def available(self, game) -> bool:
        return game.mode == "human" or getattr(game, "artist_ready", False)

    def day_action(self, R, game, p):
        if R.used(game, p, self.id):
            return None
        return {"key": "artist", "label": "\u79c1\u4e0b\u8be2\u95ee\u8bf4\u4e66\u4eba\u4e00\u4e2a\u662f\u975e\u95ee\u9898\uff08\u827a\u672f\u5bb6\uff09", "kind": "question",
                "public": False, "free_text": game.mode == "human" or getattr(game, "artist_ready", False),
                "help": "\u6574\u5c40\u6e38\u620f\u9650\u4e00\u6b21\u3002\u53ea\u6709\u4f60\u80fd\u770b\u5230\u7b54\u6848\u3002"}

    def do_action(self, R, game, p, payload):
        from ..artist.query import World, evaluate, render

        text = str(payload.get("text", "")).strip()
        if game.mode == "human":
            R.use(game, p, self.id)
            R.request(game, p, "\u827a\u672f\u5bb6", f"\u8be2\u95ee\uff1a\u201c{text or R.statement_text(game, payload)}\u201d")
            return
        query = payload.get("query")
        op = (query or {}).get("op")
        if not query or op == "unanswerable":
            p.note(game.label(), "\u827a\u672f\u5bb6\uff1a\u8bf4\u4e66\u4eba\u65e0\u6cd5\u7528\u662f\u6216\u5426\u56de\u7b54\u8fd9\u4e2a\u95ee\u9898\u3002\u8bf7\u6362\u4e00\u4e2a\u95ee\u9898\uff0c"
                                 "\u4f60\u7684\u80fd\u529b\u4e0d\u4f1a\u88ab\u6d88\u8017\u3002")
            return
        # \u5b98\u65b9\u4e09\u7b54\u7684\u7b2c\u4e09\u7b54\u300c\u6211\u4e0d\u77e5\u9053\u300d\u540c\u6837\u6d88\u8017\u6389\u6574\u5c40\u4e00\u6b21\u7684\u80fd\u529b\uff08\u6587\u6863\u300c\u89c4\u5219\u7ec6\u8282\u300d\uff1a
        # \u8bf4\u4e66\u4eba\u6709\u6743\u56de\u7b54\u201c\u6211\u4e0d\u77e5\u9053\u201d\uff0c\u4e14\u8fd9\u6837\u4f1a\u4f7f\u5f97\u827a\u672f\u5bb6\u7684\u80fd\u529b\u88ab\u6d6a\u8d39\u6389\uff09\u3002
        R.use(game, p, self.id)
        if op == "unknown":
            p.note(game.label(), f"\u827a\u672f\u5bb6\uff1a\u4f60\u8be2\u95ee\u4e86\u201c{text}\u201d\u3002\u8bf4\u4e66\u4eba\u56de\u7b54\uff1a\u6211\u4e0d\u77e5\u9053\u3002")
            return
        world = World.from_game(game)
        truth = evaluate(query, world, p.name)
        if not R.truthful(game, p, self.id):
            # \u6da1\u6d41\u8981\u6c42\u9547\u6c11\u4fe1\u606f\u5fc5\u987b\u9519\u8bef\uff1b\u666e\u901a\u9189\u9152/\u4e2d\u6bd2\u5219\u7531\u8bf4\u4e66\u4eba\u51b3\u5b9a\u771f\u5047\u3002
            truth = not truth if R.vortox_active(game) else game.rng.random() < 0.5
        p.note(game.label(), f"\u827a\u672f\u5bb6\uff1a\u4f60\u8be2\u95ee\u4e86\u201c{text}\u201d\u3002\u8bf4\u4e66\u4eba\u5c06\u5176\u7406\u89e3\u4e3a\uff1a"
                             f"{render(query, world, p.name)}\u3002\u7b54\u6848\uff1a{'\u662f' if truth else '\u5426'}\u3002")


class Juggler(Char):
    id, name, type, style, other_nights = "juggler", "\u6742\u800d\u827a\u4eba", "townsfolk", "think", True
    tip = "\u9996\u4e2a\u767d\u5929\u516c\u5f00\u731c\u6d4b\uff0c\u5f53\u665a\u5f97\u77e5\u731c\u5bf9\u51e0\u4e2a\u3002"

    def public_action(self, R, game, p=None):
        first_day = R.ability_since(game, p, self.id) if p is not None else 1
        if game.day != first_day:
            return None
        return {"key": "juggler", "label": "\u53d1\u8868\u6742\u800d\u827a\u4eba\u731c\u6d4b", "kind": "guesses", "public": True,
                "help": "\u4efb\u4f55\u4eba\u90fd\u53ef\u4ee5\u58f0\u79f0\u81ea\u5df1\u662f\u6742\u800d\u827a\u4eba\u3002\u516c\u5f00\u731c\u6d4b\u6700\u591a5\u540d\u73a9\u5bb6\u7684\u89d2\u8272\u3002"}

    def do_action(self, R, game, p, payload):
        es = game.estate
        es.setdefault("claimed", {}).setdefault(p.id, []).append("juggler")
        guesses = [(game.p(x["player"]), R.roles[x["character"]]) for x in payload.get("guesses", [])][:5]
        text = "；".join(f"{t.name}是{r.name}" for t, r in guesses) or "没有猜测"
        game.announce(f"{p.name}自称是杂耍艺人，猜测：{text}。")
        if p.shown == self.id or self.id in p.gained:
            es.setdefault("juggler", {})[p.id] = sum(1 for t, r in guesses if R.reg(game, t, p, self.id)["role"] == r.id)

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        count = g.estate.get("juggler", {}).pop(p.id, None)
        if count is None or not p.alive:
            return
        if not R.truthful(g, p, self.id):
            count = wrong_number(g.rng, count, 5)
        ctx.tell(p, self.name, [f"你猜对了{count}个角色。"], self.id)


class Sage(Char):
    id, name, type, style = "sage", "贤者", "townsfolk", "chill"
    tip = "若恶魔杀你，你得知两名玩家其中之一是恶魔。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if cause != "demon" or not R.holds(p, self.id) or ctx is None:
            return
        # 官方必须是「杀死你的那个恶魔」。麻脸巫婆能制造第二个恶魔，不能随手取场上第一个。
        demon = source if source is not None and R.type_of(source.role) == "demon" else None
        if demon is None:
            demon = next((x for x in game.seated() if R.type_of(x.role) == "demon"), None)
        if not demon:
            return
        if R.truthful(game, p, self.id):
            pair = [demon, R.pick_other(game, {demon.id, p.id})]
        else:
            # 涡流等造成的错误信息不能包含真恶魔；官方范例明确两名都不是恶魔。
            pool = [x for x in game.seated() if x is not p and R.type_of(x.role) != "demon"]
            pair = game.rng.sample(pool, 2) if len(pool) >= 2 else [demon, R.pick_other(game, {demon.id, p.id})]
        game.rng.shuffle(pair)
        ctx.tell(p, self.name, [f"恶魔是{pair[0].name}或{pair[1].name}。"], self.id)


class Mutant(Char):
    id, name, type, style, auto_ok = "mutant", "畸形秀演员", "outsider", "chill", False
    tip = "如果你“疯狂”地证明自己是外来者，你可能被处决。"


class Sweetheart(Char):
    id, name, type, style, works_dead = "sweetheart", "心上人", "outsider", "chill", True
    tip = "你死亡时，会有一名玩家开始醉酒。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if not R.holds(p, self.id):
            return
        if R.malfunction(game, p):
            R.abnormal(game, p)
            return
        pool = [x for x in game.seated() if x.id != p.id]
        if pool:
            R.add_status(game, R.pick_victim(game, pool).id, "drunk", "心上人", "never")


class Barber(Char):
    id, name, type, style, works_dead = "barber", "理发师", "outsider", "chill", True
    other_nights = True
    tip = "你死亡时，恶魔可以交换两名玩家的角色。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if not R.holds(p, self.id):
            return
        if R.malfunction(game, p):
            R.abnormal(game, p)
            return
        if game.phase == "night" and ctx is not None and ctx.stage == "A":
            demons = [x for x in game.seated() if R.type_of(x.role) == "demon" and x.alive]
            if demons:
                demon = R.pick_victim(game, demons)
                ctx.out[demon.id].append(self._task(R, game, demon))
        else:
            game.estate["haircut"] = True

    def _task(self, R, game, demon):
        cands = [x.id for x in game.seated()
                 if (x is demon or R.type_of(x.role) != "demon") and game.living(x)]
        return {**choose(self.id, "理发师已死亡", "你可以选择2名玩家（不能选择其他恶魔）交换角色。或选择无人。",
                         2, cands, allow_none=True), "delegated": True}

    def extra_tasks(self, R, game, first):
        if not game.estate.pop("haircut", False):
            return {}
        demons = [d for d in game.seated() if R.type_of(d.role) == "demon" and d.alive]
        if not demons:
            return {}
        demon = R.pick_victim(game, demons)
        return {demon.id: self._task(R, game, demon)}

    def step(self, R, ctx):
        for pid, keys in ctx.answers.items():
            if keys.get(self.id) and R.type_of(ctx.game.p(pid).role) == "demon":
                self.resolve_b(R, ctx, ctx.game.p(pid), keys[self.id])

    def resolve_b(self, R, ctx, p, ans):
        if not ans or len(ans) != 2:
            return
        a, b = ctx.game.p(ans[0]), ctx.game.p(ans[1])
        swap_characters(R, ctx, a, b, alignments=False)


class Klutz(Char):
    id, name, type, style, works_dead = "klutz", "呆瓜", "outsider", "chill", True
    tip = "你死亡时公开选择一名玩家：他若邪恶则你的阵营落败。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if not R.holds(p, self.id):
            return
        key = "death_prompts_pending" if game.phase == "night" else "death_prompts"
        game.estate.setdefault(key, []).append(p.id)

    def death_prompt(self, R, game, p):
        return {"key": "klutz", "label": "你已死亡：选择一名玩家（呆瓜）", "kind": "target",
                "public": True, "forced": True, "allow_none": True, "candidates": everyone(game, alive=True),
                "help": "公开选择一名存活玩家。如果他是邪恶的，你的阵营落败。或放弃。"}

    def do_action(self, R, game, p, payload):
        game.estate["death_prompts"].remove(p.id)
        if payload.get("target") is None:
            game.announce(f"{p.name}作为呆瓜放弃了选择。")
            return
        t = game.p(payload["target"])
        game.announce(f"{p.name}作为呆瓜选择了{t.name}。")
        if R.works(game, p, self.id) and R.alignment(t) == "evil":
            winner = "good" if R.alignment(p) == "evil" else "evil"
            game.estate["win"] = (winner, f"呆瓜{p.name}选择了{t.name}，一名邪恶玩家。")
            game._check_win()
        elif not R.works(game, p, self.id):
            R.abnormal(game, p)


class EvilTwin(Char):
    id, name, type, style, first_night = "eviltwin", "镜像双子", "minion", "think", True
    tip = "你与一名对立阵营的玩家互为双子。善良双子被处决则邪恶获胜。"

    def setup(self, R, game, p):
        self.pair(R, game, p)

    def retire(self, R, game, p):
        # 这名玩家不再是镜像双子了。官方《重要细节·七》：「他会立即获得这个新角色的
        # 能力，并失去原本的角色能力。」不清这一笔，estate["twins"] 还指着他：
        # twins_block 会让一个已经没有该能力的玩家挡住善良获胜，after_execution
        # 也会在他被处决时判邪恶胜。主持人用魔典换角色、麻脸巫婆把他变成别的角色，
        # 走的都是这条路（rules.become / Game.set_character 都会调到这里）。
        if p.id in (game.estate.get("twins") or []):
            game.estate["twins"] = None

    def pair(self, R, game, p) -> None:
        """给 p 配一名对立双子。官方运作方式明确这不是只在开局跑一次的事：
        「如果麻脸巫婆在最后一夜创造了一个镜像双子，你可以选择恶魔或一名死亡的
        玩家作为对立双子，这样的话，善良玩家仍然有机会获胜。」所以 R.become
        换角色时也会走到这里（见 rules.become）。"""
        pair = game.estate.get("twins")
        if pair and game.p(pair[0]).role != self.id:
            # 原来那个镜像双子已经换角色了（主持人在魔典里改的），这一对就此作废。
            # 不清的后果：twins_block 会让一个已经不是镜像双子的玩家挡住善良获胜，
            # after_execution 也会在他被处决时判邪恶胜——两条都是引擎自己发不出来的局。
            pair = None
            game.estate["twins"] = None
        if pair and p.id in pair:
            return                                   # 已经是这一对里的，别重复配
        if pair and game.p(pair[0]).alive:
            # 已经有一对活着的双子。官方规则细节：「如果两个双子都是相同阵营，则由
            # 说书人为镜像双子重新选择一名玩家成为对立双子」——两个活人的配对怎么摆
            # 是说书人级别的判断，引擎不另配一对，留给真人主持人。
            return
        # 官方角色简介：「另一个双子是什么角色并不重要，真正重要的是他们的阵营。」
        # 所以对立双子按阵营反着找，而不是写死找善良玩家——麻脸巫婆把善良玩家变成
        # 镜像双子时（keep_alignment），对立双子必须是邪恶的。
        want = "evil" if R.alignment(p) == "good" else "good"
        pool = [x for x in game.seated() if x.id != p.id and R.alignment(x) == want]
        if not pool:
            return
        other = game.rng.choice(pool)
        # 场内约定固定为「持有镜像双子角色的人、对立方」。通常是邪恶双子在前，
        # 但麻脸巫婆把善良玩家变成镜像双子时，新双子本人就是能力持有者。
        game.estate["twins"] = [p.id, other.id]
        # 官方规则细节建议混合剧本里分别唤醒两名双子并单独提示，而不是让他们眼神
        # 接触——引擎就按这条来，写进各自的日志。开局那条不走这里：首夜由 step 统一
        # 唤醒并提示（见 EvilTwin.step），在这里也写一份就重复了。
        if game.phase != "setup":
            p.note(game.label(), f"你的对立双子{other.name}，{R.roles[other.shown].name}。")
            other.note(game.label(), f"{p.name}是你的对立双子，{R.roles[p.role].name}。"
                                     "你们中一人善良，一人邪恶。")

    def step(self, R, ctx):
        g = ctx.game
        pair = g.estate.get("twins")
        if not pair or not ctx.first:
            return
        et, gt = g.p(pair[0]), g.p(pair[1])
        ctx.tell(et, "你的对立双子", [f"你的对立双子{gt.name}，{R.roles[gt.shown].name}。"], self.id)
        ctx.tell(gt, "你的对立双子", [f"{et.name}是你的对立双子，{R.roles[et.role].name}。"
                                   "你们中一人善良，一人邪恶。"], "storyteller")

    def after_execution(self, R, game, player, died, working_before=frozenset()):
        pair = game.estate.get("twins")
        if not pair or player.id not in pair or R.alignment(player) != "good":
            return
        et = next((game.p(pid) for pid in pair if R.alignment(game.p(pid)) == "evil"), None)
        if et is None:
            return
        # 常态下能力属于邪恶双子；麻脸巫婆把善良玩家变成镜像双子时，能力则属于
        # 这名善良玩家，必须用处决前的快照判断。邪恶双子先死且失去能力时，两条
        # 路径都不成立；被亡骨魔杀死并保留能力时，后者仍成立。
        if "eviltwin" in working_before or R.works(game, et, "eviltwin"):
            game.estate["win"] = ("evil", f"{player.name}，善良的双子，被处决。")


class Witch(Char):
    id, name, type, style = "witch", "女巫", "minion", "think"
    first_night = other_nights = True
    tip = "诅咒一名玩家：他若明天提名就会死。"

    def task(self, R, game, p, first):
        if len(R.living(game)) <= 3:
            return None
        return choose(self.id, self.name, "选择一名玩家：如果他明天白天发起提名，他死亡。", 1,
                      everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if R.works(g, p, self.id):
            R.add_status(g, t.id, "cursed", "女巫", "dusk", source_pid=p.id,
                         source_role=self.id)
        else:
            R.abnormal(g, p)

    def on_nominate(self, R, game, nominator, nominee):
        if R.has(game, nominator, "cursed") and len(R.living(game)) > 3:
            R.die(game, nominator, "witch")
        return False


class Cerenovus(Char):
    id, name, type, style, auto_ok = "cerenovus", "洗脑师", "minion", "think", False
    first_night = other_nights = True
    tip = "让一名玩家明天“疯狂”地认为自己是某个善良角色。"

    def task(self, R, game, p, first):
        return choose_player_character(self.id, self.name, "选择一名玩家和一个善良角色：他明天白天和夜晚会"
                                       "“疯狂”地认为自己是这个角色。", everyone(game, alive=True),
                                       [r for r in R.roles.values() if r.team == "good"])

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans["player"])
        R.chose(g, p, [t])
        if R.works(g, p, self.id):
            # 官方提示标记「疯狂」移除时机：「在下一个夜晚的黎明时」——洗脑师第 N 夜
            # 选的人，第 N 个白天要「疯狂」，第 N+1 夜洗脑师再行动、标记转移给他选的新
            # 目标，但「此时到黎明之前，上一夜洗脑师选择的玩家仍然还处于疯狂状态」。
            # 所以是 dawn+1，不是 dusk：dusk 在第 N+1 夜降临时就过期，早了一整夜。
            R.add_status(g, t.id, "mad", f"洗脑师：{R.roles[ans['character']].name}", "dawn+1",
                         source_pid=p.id, source_role=self.id)
            ctx.tell(t, "洗脑师", [f"洗脑师选择了你。明天你必须“疯狂”地认为自己是"
                                          f"{R.roles[ans['character']].name}，否则你可能被处决。"],
                     "storyteller")
        else:
            R.abnormal(g, p)


class PitHag(Char):
    id, name, type, style, other_nights = "pithag", "麻脸巫婆", "minion", "think", True
    tip = "把一名玩家变成不在场的角色。"

    def task(self, R, game, p, first):
        return choose_player_character(self.id, self.name, "选择一名玩家和一个角色：他会变成该角色"
                                       "（如果该角色不在场）。", everyone(game, alive=True),
                                       [r for r in R.roles.values() if R.chars[r.id].available(game)])

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans["player"])
        R.chose(g, p, [t])
        if not R.works(g, p, self.id):
            R.abnormal(g, p)
            return
        if any(x.role == ans["character"] for x in g.seated()):
            return
        R.become(g, t, ans["character"], keep_alignment=True, ctx=ctx)


class FangGu(Char):
    id, name, type, style, other_nights = "fanggu", "方古", "demon", "think", True
    outsider_mod = (1,)
    tip = "被你杀死的外来者会变成邪恶的方古。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家：他死亡。", 1, demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans or lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if demon_blocked(R, ctx, p):
            return
        if (R.type_of(t.role) == "outsider" and not g.estate.get("fanggu_jumped") and t.alive
                and not R.protected(g, t, "demon") and t.id != p.id):
            g.estate["fanggu_jumped"] = True
            R.become(g, t, "fanggu", tell="方古选择了你。", ctx=ctx)
            R.die(g, p, "fanggu", None, ctx, force=True)
            return
        demon_attack(R, ctx, p, t)


class Vigormortis(Char):
    id, name, type, style, other_nights = "vigormortis", "亡骨魔", "demon", "think", True
    outsider_mod = (-1,)
    tip = "你杀死的爪牙会保留能力。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家：他死亡。你杀死的爪牙会保留他的能力。", 1,
                      demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans or lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if demon_blocked(R, ctx, p):
            return
        if demon_attack(R, ctx, p, t) and R.type_of(t.role) == "minion" and not t.alive:
            es = g.estate
            es.setdefault("vig_minions", []).append(t.id)
            nb = R.townsfolk_neighbours(g, t)
            if nb:
                es.setdefault("vig_poison", {})[t.id] = R.pick_victim(g, nb).id


class NoDashii(Char):
    id, name, type, style, other_nights = "nodashii", "诺-达鲺", "demon", "think", True
    tip = "与你邻近的两名镇民会中毒。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家：他死亡。", 1, demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans or lunatic_report(R, ctx, p, ans):
            return
        t = ctx.game.p(ans[0])
        R.chose(ctx.game, p, [t])
        if not demon_blocked(R, ctx, p):
            demon_attack(R, ctx, p, t)


class Vortox(NoDashii):
    id, name = "vortox", "涡流"
    tip = "所有镇民的信息都是错的。"

    def after_no_execution(self, R, game):
        if R.vortox_active(game):
            game.estate["win"] = ("evil", "涡流存活期间无人被处决。")


CHARS = [Clockmaker(), Dreamer(), SnakeCharmer(), Mathematician(), Flowergirl(), TownCrier(), Oracle(),
         Savant(), Seamstress(), Philosopher(), Artist(), Juggler(), Sage(), Mutant(), Sweetheart(), Barber(),
         Klutz(), EvilTwin(), Witch(), Cerenovus(), PitHag(), FangGu(), Vigormortis(), NoDashii(), Vortox()]
