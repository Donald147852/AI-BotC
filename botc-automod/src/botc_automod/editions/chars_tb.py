"""Trouble Brewing characters."""

from __future__ import annotations

from .rules import KIND_ZH, Char, choose, demon_targets, everyone, info, others, wrong_number


class Washerwoman(Char):
    id, name, type, style, first_night = "washerwoman", "洗衣妇", "townsfolk", "chill", True
    tip = "你在首夜获得信息，适时分享。"
    kind = "townsfolk"

    def resolve(self, R, ctx, p, ans):
        ctx.tell(p, self.name, ping(R, ctx.game, p, self.kind, self.id), self.id)


class Librarian(Washerwoman):
    id, name, kind = "librarian", "图书管理员", "outsider"
    tip = "你在首夜获得信息。外来者常隐藏，找出他们。"


class Investigator(Washerwoman):
    id, name, kind = "investigator", "调查员", "minion"
    tip = "你在首夜获得信息。你的两名玩家之一是邪恶的。"


def _ping_key(p, cid: str) -> str:
    return f"{p.id}|{cid}"


def _make_ping(R, game, p, kind: str, cid: str) -> dict:
    """生成一次首夜信息，并保存说书人本应放置的提示标记。"""
    rng = game.rng
    seated = game.seated()
    pool = [r for r in R.roles.values() if r.type == kind]
    none_in_play = f"场上没有{KIND_ZH.get(kind, kind)}。"
    if R.truthful(game, p, cid):
        # 信息位角色本人也可以是那两名玩家之一：官方洗衣妇规则细节明说 5 人局且有
        # 男爵时，洗衣妇会得知自己与任意一名玩家之中有洗衣妇；图书管理员/调查员的
        # 运作方式也写着把标记放在"任意一个"该类型角色标记旁，其中就包括她自己的。
        # 把自己排除在外，就会在她是该类型唯一角色时错误地报"场上没有XX"。
        hits = [x for x in seated if R.type_of(x.role) == kind or R.reg(game, x, p, cid)["type"] == kind]
        # 洗衣妇是镇民，所以 hits 对她永远非空——官方规则细节：「洗衣妇永远不可能
        # 得知没有镇民在场」。图书管理员与调查员则确实可能得知"0"。
        if not hits:
            return {"asker": p.id, "source": cid, "kind": kind, "role": None,
                    "target": None, "wrong": None, "zero": True, "lines": [none_in_play]}
        hit = rng.choice(hits)
        shown_role = hit.role if R.type_of(hit.role) == kind else R.reg(game, hit, p, cid)["role"]
        role = R.roles[shown_role]
        wrong = rng.choice([x for x in seated if x is not hit])
        pair = [hit, wrong]
    else:
        # 醉酒/中毒时官方仍要求给出该类型的角色（否则等同于明示她醉酒中毒了）。
        # 只有图书管理员可能用"0"来混淆——官方规则细节明写这一条；调查员词条
        # 没有对应说法，所以不给她这条路。
        if kind == "outsider" and any(R.type_of(x.role) == kind for x in seated) \
                and rng.random() < 0.3:
            return {"asker": p.id, "source": cid, "kind": kind, "role": None,
                    "target": None, "wrong": None, "zero": True, "lines": [none_in_play]}
        pair = rng.sample(seated, 2)
        wrong_roles = [r for r in pool if r.id not in (pair[0].role, pair[1].role)]
        role = rng.choice(wrong_roles or pool)
    rng.shuffle(pair)
    return {"asker": p.id, "source": cid, "kind": kind, "role": role.id,
            "target": pair[0].id, "wrong": pair[1].id, "zero": False,
            "lines": [f"{pair[0].name}和{pair[1].name}之一是{role.name}。"]}


def prepare_ping_markers(R, game) -> None:
    """在间谍查看魔典前，准备好首夜信息位本应放置的标记。"""
    if game.night != 1:
        return
    markers = game.estate.setdefault("ping_markers", {})
    for cid in ("washerwoman", "librarian", "investigator"):
        if cid not in R.chars:
            continue
        for p in R.acting(game, cid):
            key = _ping_key(p, cid)
            if key not in markers:
                markers[key] = _make_ping(R, game, p, R.chars[cid].kind, cid)


def ping(R, game, p, kind: str, cid: str) -> list[str]:
    markers = game.estate.setdefault("ping_markers", {})
    key = _ping_key(p, cid)
    rec = markers.get(key)
    if rec is None:
        rec = _make_ping(R, game, p, kind, cid)
        markers[key] = rec
    return list(rec["lines"])


class Chef(Char):
    id, name, type, style, first_night = "chef", "厨师", "townsfolk", "think", True
    tip = "一对指两名相邻而坐的邪恶玩家。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        seated = g.seated()
        n = len(seated)
        evil = [R.reg(g, x, p, self.id)["team"] == "evil" for x in seated]
        pairs = sum(1 for i in range(n) if evil[i] and evil[(i + 1) % n])
        if not R.truthful(g, p, self.id):
            pairs = wrong_number(g.rng, pairs, 3)
        ctx.tell(p, self.name, [f"有{pairs}对邪恶玩家为邻座。"], self.id)


class Empath(Char):
    id, name, type, style = "empath", "共情者", "townsfolk", "think"
    first_night = other_nights = True
    tip = "邻居死亡时你的数字会变，每晚追踪。"

    def resolve(self, R, ctx, p, ans):
        if not p.alive:
            return
        g = ctx.game
        count = sum(1 for x in R.alive_neighbours(g, p) if R.reg(g, x, p, self.id)["team"] == "evil")
        if not R.truthful(g, p, self.id):
            count = wrong_number(g.rng, count, 2)
        ctx.tell(p, self.name, [f"你邻近的存活玩家中有{count}人是邪恶的。"], self.id)


class FortuneTeller(Char):
    id, name, type, style = "fortuneteller", "占卜师", "townsfolk", "think"
    first_night = other_nights = True
    tip = "总有一名善良玩家对你显示“是”：干扰项。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择2名玩家。你得知其中是否有恶魔。", 2, everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        if not ans or not p.alive:
            return
        g = ctx.game
        targets = [g.p(x) for x in ans]
        R.chose(g, p, targets)
        yes = any(R.reg(g, t, p, self.id)["type"] == "demon" or t.id == g.estate.get("red_herring") for t in targets)
        if not R.truthful(g, p, self.id):
            yes = not yes
        names = "和".join(t.name for t in targets)
        ctx.tell(p, self.name, [f"{names}：{'是，其中有恶魔' if yes else '否，其中无恶魔'}。"], self.id)


class Undertaker(Char):
    id, name, type, style, other_nights = "undertaker", "送葬者", "townsfolk", "think", True
    # 和官方能力文本对齐：「每个夜晚*，你会得知今天白天死于处决的玩家的角色。」
    # 旧文案写「每名被处决玩家的真实角色」两处都不对：一天就一次处决，而且间谍/陌客被
    # 处决时看到的是他当时「被当作」的角色（官方范例：「送葬者被展示了管家标记，因为
    # 此时间谍被当作了管家」），不一定是真实角色。
    tip = "你得知今天死于处决的玩家的角色。"

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        executed = g.estate.get("executed_died")  # only a player who died by execution counts
        if not p.alive or not executed:
            return
        t = g.p(executed)
        role = R.reg(g, t, p, self.id)["role"]
        if not R.truthful(g, p, self.id):
            role = g.rng.choice([r for r in R.roles if r != role])
        ctx.tell(p, self.name, [f"今天被处决的玩家{t.name}是{R.roles[role].name}。"], self.id)


class Monk(Char):
    id, name, type, style, other_nights = "monk", "僧侣", "townsfolk", "think", True
    tip = "保护你认为恶魔想杀的玩家。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家，保护其免受恶魔袭击。", 1, others(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        t = ctx.game.p(ans[0])
        R.chose(ctx.game, p, [t])
        if R.works(ctx.game, p, self.id):
            R.add_status(ctx.game, t.id, "safe_demon", self.name, "dawn",
                         source_pid=p.id, source_role=self.id)


class Ravenkeeper(Char):
    id, name, type, style = "ravenkeeper", "守鸦人", "townsfolk", "chill"
    tip = "若恶魔杀你，你获得一条强信息。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if game.phase == "night" and ctx is not None and ctx.stage == "A" and R.holds(p, self.id):
            ctx.out[p.id].append(choose(self.id, self.name,
                                        "你今晚死亡。选择一名玩家：你得知其角色。",
                                        1, everyone(game, alive=True)))

    def resolve_b(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        role = R.reg(g, t, p, self.id)["role"]
        if R.malfunction(g, p) or (R.vortox_active(g)):
            R.abnormal(g, p)
            role = g.rng.choice([r for r in R.roles if r != role])
        ctx.tell(p, self.name, [f"{t.name}是{R.roles[role].name}。"], self.id)


class Virgin(Char):
    id, name, type, style = "virgin", "贞洁者", "townsfolk", "chill"
    tip = "引人提名你：能证明谁是镇民。"

    def on_nominate(self, R, game, nominator, nominee):
        es = game.estate
        if nominee.shown != self.id or nominee.id in es.setdefault("virgin_used", []):
            return False
        es["virgin_used"].append(nominee.id)
        if R.works(game, nominee, self.id) and R.reg(game, nominator, nominee, self.id)["type"] == "townsfolk":
            game.executed_today = nominator.id
            game.announce(f"{nominator.name}被立即处决！白天结束。")
            if R.die(game, nominator, "execution"):
                game.estate["executed_died"] = nominator.id
            return True
        return False


class Slayer(Char):
    id, name, type, style = "slayer", "猎手", "townsfolk", "chill"
    tip = "在城镇界面使用猎手按钮。"

    def public_action(self, R, game, p=None):
        # 真实猎手无论能力是否生效都能发动；do_action 负责让醉毒状态只失效效果、
        # 仍消耗次数。服务端 day_actions/do_day_action 也通过这里校验，不能仅靠前端隐藏。
        if p is None or p.role != self.id:
            return None
        return {"key": "slayer", "label": "猎手开枪", "kind": "target", "public": True,
                "help": "使用猎手能力射击一名玩家；醉酒或中毒时不会生效，但仍会消耗机会。"}

    def do_action(self, R, game, p, payload):
        es = game.estate
        t = game.p(payload["target"])
        es.setdefault("claimed", {}).setdefault(p.id, []).append("slayer")
        p.slayer_claimed = True
        text = f"{p.name}声称是猎手，向{t.name}开枪。"
        # 官方猎手词条「失去能力」提示标记：「不论猎手是否醉酒中毒，都要放置该标记」；
        # 角色简介：「处于醉酒或中毒状态下且使用了自己能力的猎手将无法再次使用他的能力。」
        if not R.used(game, p, self.id):
            R.use(game, p, self.id)
            if R.works(game, p, self.id) and t.alive and not t.fake_dead \
                    and R.reg(game, t, p, self.id)["type"] == "demon":
                if R.die(game, t, "slayer", p):
                    game.announce(f"{text}{t.name}死亡！")
                    return
        game.announce(f"{text}没有发生任何事。")


class Soldier(Char):
    id, name, type, style = "soldier", "士兵", "townsfolk", "chill"
    tip = "恶魔在夜晚无法杀你。"


class Mayor(Char):
    id, name, type, style = "mayor", "镇长", "townsfolk", "chill"
    tip = "剩 3 人时，说服大家不要处决。"

    def after_no_execution(self, R, game):
        alive = R.living(game)
        # 官方镇长运作方式：「在《暗流涌动》里，镇长的能力描述中'你的阵营获胜'始终意味着
        # '善良阵营获胜'，因为镇长始终会是善良角色。在其他剧本中，如果出现了邪恶的镇长，
        # 他的能力意味着'邪恶阵营获胜'。」
        # 邪恶镇长不是假想：麻脸巫婆/理发师/舞蛇人换角色、主持人在魔典里摆角色，都能把
        # 镇长放到一个邪恶座位上（阵营和角色是两个独立状态，官方《重要细节·三·2》）。
        # 原来写死 ("good", ...)，一个邪恶镇长活到最后三天不处决，判的却是善良胜。
        mayors = [x for x in alive if R.works(game, x, self.id)]
        if len(alive) == 3 and mayors:
            game.estate["win"] = (R.alignment(mayors[0]),
                                  "仅存3名玩家、今日无人被处决，且镇长存活。")


class Butler(Char):
    id, name, type, style = "butler", "管家", "outsider", "think"
    first_night = other_nights = True
    tip = "每天只能在主人举手后投票；违规举手仍会计票。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name,
                      "选择你的主人。明天只能在他举手后投票；违规举手仍会计票。", 1, others(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        if not R.works(ctx.game, p, self.id):
            R.abnormal(ctx.game, p)
            return
        if ans:
            R.chose(ctx.game, p, [ctx.game.p(ans[0])])
            ctx.game.estate.setdefault("master", {})[p.id] = ans[0]
            p.note(ctx.game.label(), f"你明天的主人是{ctx.game.p(ans[0]).name}。")


class Drunk(Char):
    id, name, type, style = "drunk", "酒鬼", "outsider", "chill"
    tip = "你的信息可能是错的。"


class Recluse(Char):
    id, name, type, style = "recluse", "陌客", "outsider", "chill"
    tip = "别人可能得知你是邪恶的。"


class Saint(Char):
    id, name, type, style = "saint", "圣徒", "outsider", "chill"
    tip = "远离处决台。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if cause == "execution" and R.holds(p, self.id) and not R.malfunction(game, p):
            # 官方规则细节：圣徒的能力写的是「你的阵营落败」。圣徒始终是善良角色时，
            # 这就是邪恶获胜；官方同时明确「如果一名邪恶的圣徒被处决，善良阵营获胜」。
            # 按 R.alignment 判，而不是写死 evil——这条规则才真的被表达出来。
            # （三个剧本里没有改变阵营的途径能让圣徒变邪恶，所以正常对局行为不变；
            # 见 test_saint_execution_loses_for_the_saints_own_team。）
            loser = R.alignment(p)
            game.estate["win"] = ("evil" if loser == "good" else "good", "圣徒被处决。")


class Poisoner(Char):
    id, name, type, style = "poisoner", "投毒者", "minion", "think"
    first_night = other_nights = True
    tip = "给可能暴露你团队的信息位下毒。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家下毒。", 1, everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        if ans:
            t = ctx.game.p(ans[0])
            R.chose(ctx.game, p, [t])
            if R.works(ctx.game, p, self.id):
                R.add_status(ctx.game, t.id, "poisoned", self.name, "dusk", source_pid=p.id,
                             source_role=self.id)


class Spy(Char):
    id, name, type, style = "spy", "间谍", "minion", "think"
    first_night = other_nights = True
    tip = "你能看到所有角色。给恶魔真相，对小镇撒谎。"

    def before_step(self, R, game, first):
        if first:
            prepare_ping_markers(R, game)

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        if not p.alive:
            return
        rows = [(x, R.roles[x.role].name) for x in g.seated()]
        poisoned = R.malfunction(g, p)
        if poisoned and len(rows) > 2:
            i, j = g.rng.sample(range(len(rows)), 2)
            rows[i], rows[j] = (rows[i][0], rows[j][1]), (rows[j][0], rows[i][1])
        lines = ["魔典："]
        for x, name in rows:
            tags = []
            if x.shown != x.role and not poisoned:
                tags.append(f"以为自己是{R.roles[x.shown].name}")
            if not x.alive:
                tags.append("已死亡")
            tags += [n for n in R.player_notes(g, x, spy=True) if n != "被当作已死亡"]
            if g.estate.get("red_herring") == x.id and "fortuneteller" in R.chars:
                tags.append("占卜师干扰项")
            lines.append(f"{x.name}: {name}" + (f" ({', '.join(tags)})" if tags else ""))
        ctx.tell(p, self.name, lines, self.id)


class ScarletWoman(Char):
    id, name, type, style = "scarletwoman", "红唇女郎", "minion", "chill"
    tip = "保住自己。恶魔早死则由你接替。"


class Baron(Char):
    id, name, type, style = "baron", "男爵", "minion", "chill"
    outsider_mod = (2,)
    tip = "因为你，场上多了两名外来者。"


def demon_attack(R, ctx, demon, target, cause="demon") -> bool:
    """A standard Demon kill with the Mayor's bounce. Returns True if someone died."""
    g = ctx.game
    # 恶魔可能在这一夜的中途失去能力：莽夫会让首个选择他的玩家立即醉酒
    # （官方运作方式「那么该玩家立即醉酒」），多目标恶魔排在后面的攻击随之失效。
    # 恶魔自己在本次行动中先死也同样如此——官方提示标记的放置条件本就是逐名
    # 目标判断「能被恶魔杀死，且恶魔未醉酒中毒」。
    if not R.works(g, demon, demon.role):
        return False
    if not target.alive and not target.fake_dead:
        return False
    if R.works(g, target, "mayor") and not R.protected(g, target, cause) \
            and R.lucky(g, target, g.settings["mayor_bounce"]):
        pool = [x for x in R.living(g) if x.id not in (target.id, demon.id) and not R.protected(g, x, cause)]
        if pool:
            target = R.pick_victim(g, pool)
    return R.die(g, target, cause, demon, ctx)


def demon_blocked(R, ctx, demon) -> bool:
    """The Demon does not act: Exorcist, drunk or poisoned, or no attack earned."""
    g = ctx.game
    if demon.id in g.estate.get("exorcised", []):
        return True
    if R.malfunction(g, demon):
        R.abnormal(g, demon)
        return True
    return False


def lunatic_report(R, ctx, p, ans) -> bool:
    """A Lunatic acting as a Demon: tell the real Demon. Return True if p is the Lunatic."""
    if p.role != "lunatic":
        return False
    g = ctx.game
    names = "、".join(g.p(x).name for x in (ans or [])) or "无人"
    for d in (x for x in g.seated() if R.type_of(x.role) == "demon" and x.alive):
        ctx.tell(d, "疯子", [f"疯子（{p.name}）选择了：{names}。"], "lunatic")
    return True


class Imp(Char):
    id, name, type, style, other_nights = "imp", "小恶魔", "demon", "think", True
    tip = "夜晚杀人。白天伪装成善良角色。"

    def task(self, R, game, p, first):
        # 候选只有「除自己以外还活着的人」：被提名处决过的、已经死了的，都不能再杀；
        # 恶魔自己也不在名单里（见 rules.demon_targets）。
        return choose(self.id, self.name,
                      "选择一名玩家杀害。", 1,
                      demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans or lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        target = g.p(ans[0])
        R.chose(g, p, [target])
        if demon_blocked(R, ctx, p):
            return
        if target.id == p.id:
            # 名单里已经没有自己了，这条路只剩说书人硬改答案时才走得到。
            # 官方小恶魔：「如果你以这种方式自杀，一名爪牙变成小恶魔。」
            if R.die(g, p, "demon", p, ctx) and not any(
                    R.type_of(x.role) == "demon" for x in R.living(g)):
                minions = [x for x in R.living(g) if R.type_of(x.role) == "minion"]
                if minions:
                    R.become(g, g.rng.choice(minions), "imp", tell="小恶魔死亡。", ctx=ctx)
            return
        demon_attack(R, ctx, p, target)


CHARS = [Washerwoman(), Librarian(), Investigator(), Chef(), Empath(), FortuneTeller(), Undertaker(),
         Monk(), Ravenkeeper(), Virgin(), Slayer(), Soldier(), Mayor(), Butler(), Drunk(), Recluse(),
         Saint(), Poisoner(), Spy(), ScarletWoman(), Baron(), Imp()]
