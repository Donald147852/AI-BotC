"""Bad Moon Rising characters.

Automod choices where a human storyteller would decide:
- Sailor: a chosen Townsfolk gets drunk; otherwise the Sailor does.
- Innkeeper: one of the two protected players, at random, is drunk.
- Gossip: a true statement kills a random living, killable player tonight.
- Tinker: dies at night with chance `tinker_chance`.
- Pacifist: an executed good player survives with chance `pacifist_save`.
- Shabaloth: regurgitates with chance `shabaloth_regurgitate`.
- Godfather: the Outsider change (-1 or +1) is random.
"""

from __future__ import annotations

from .chars_tb import demon_attack, demon_blocked, lunatic_report
from .rules import Char, choose, choose_character, choose_player_character, demon_targets, everyone, others


def alive_ids(game):
    return everyone(game, alive=True)


class Grandmother(Char):
    id, name, type, style, first_night = "grandmother", "祖母", "townsfolk", "chill", True
    tip = "你得知一名善良玩家是你的孙子。他若被恶魔杀死，你也会死。"

    def setup(self, R, game, p):
        good = [x for x in game.seated() if x.id != p.id and R.roles[x.role].team == "good"]
        if good:
            game.estate["grandchild"] = game.rng.choice(good).id

    def retire(self, R, game, p):
        # 她不再是祖母了，孙子这个身份跟着作废——官方《重要细节·七》：「他会立即获得
        # 这个新角色的能力，并失去原本的角色能力。」不清的话，一个已经不是祖母的玩家
        # 仍会在孙子被恶魔杀死时同死（on_any_death），而且新上任的祖母会拿到别人的孙子。
        if game.estate.get("grandchild"):
            game.estate.pop("grandchild", None)

    def resolve(self, R, ctx, p, ans):
        # 官方能力是「在你的首个夜晚」。祖母又列在官方其他夜晚顺序表里（那条是
        # 「孙子被恶魔杀死，祖母也死」的死亡触发提示，走 on_any_death），所以
        # resolve_a 每个其他夜晚都会调到这里。不拦这一下，她会每晚再听一遍孙子
        # 是谁；更糟的是她一旦在后面的夜晚醉酒，truthful 会另摇一个错误答案，
        # 同一条信息自相矛盾。
        # 但「今晚才拿到这个角色」也要放行：官方《重要细节·七》「如果新的能力原本只在
        # 游戏的首个夜晚产生效果，那么它会在角色变化的当晚产生效果」。魔典里把祖母换上
        # 桌时 setup 已经选好了孙子，就差这一句告诉她是谁。
        g = ctx.game
        if not ctx.first and R.ability_since(g, p, self.id) != g.night:
            return
        gc = g.estate.get("grandchild")
        if not gc:
            return
        t = g.p(gc)
        role = R.roles[t.role]
        if not R.truthful(g, p, self.id):
            t = R.pick_other(g, {p.id}) or t
            role = g.rng.choice([r for r in R.roles.values() if r.team == "good" and r.id != t.role])
        ctx.tell(p, self.name, [f"你的孙子是{t.name}，{role.name}。"], self.id)

    def on_any_death(self, R, game, holder, dead, cause, ctx):
        if (holder.role == self.id and cause == "demon" and dead.id == game.estate.get("grandchild")
                and holder.alive and not R.malfunction(game, holder)):
            R.die(game, holder, "grandmother", None, ctx)


class Sailor(Char):
    id, name, type, style = "sailor", "水手", "townsfolk", "chill"
    first_night = other_nights = True
    tip = "选自己或别人：你们中总有一个会醉酒。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名存活玩家：你或他会醉酒到黄昏。",
                      1, alive_ids(game))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if not R.works(g, p, self.id):
            return
        drunk = t if (t.id != p.id and R.type_of(t.role) == "townsfolk") else p
        R.add_status(g, drunk.id, "drunk", "水手", "dusk")


class Chambermaid(Char):
    id, name, type, style = "chambermaid", "侍女", "townsfolk", "think"
    first_night = other_nights = True
    tip = "每晚选两人，得知他们今晚有几人被唤醒。"

    def task(self, R, game, p, first):
        candidates = others(game, p)
        if len(candidates) < 2:
            return None
        return choose(self.id, self.name, "选择2名存活玩家（不能是自己）：你得知他们今晚有几人因自身能力被唤醒。",
                      2, candidates)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        targets = [g.p(x) for x in ans]
        R.chose(g, p, targets)
        woke = set(g.estate.get("own_woke", []))
        count = sum(1 for t in targets if t.id in woke)
        if not R.truthful(g, p, self.id):
            count = g.rng.choice([k for k in range(3) if k != count])
        ctx.tell(p, self.name, [f"{' 和 '.join(t.name for t in targets)}中有{count}人今晚被唤醒。"], self.id)


class Exorcist(Char):
    id, name, type, style, other_nights = "exorcist", "驱魔人", "townsfolk", "think", True
    tip = "选中恶魔，他今晚就无法行动。"

    def task(self, R, game, p, first):
        last = game.estate.get("exorcist_last", {}).get(p.id)
        return choose(self.id, self.name, "选择一名玩家（不能是上一夜选的那名）。如果他是恶魔，他今晚无法行动。",
                      1,
                      [x for x in everyone(game, alive=True) if x != last])

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        if not ans:
            return
        t = g.p(ans[0])
        g.estate.setdefault("exorcist_last", {})[p.id] = t.id
        R.chose(g, p, [t])
        if R.works(g, p, self.id) and R.type_of(t.role) == "demon":
            g.estate["exorcised"] = [t.id]
            ctx.tell(t, "驱魔人", [f"{p.name}是驱魔人并选择了你。你今晚无法行动。"],
                     self.id)


class Innkeeper(Char):
    id, name, type, style, other_nights = "innkeeper", "旅店老板", "townsfolk", "think", True
    tip = "保护两名玩家，但其中一人会醉酒。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择2名玩家：他们今晚不会死亡，但其中一人会醉酒到黄昏。",
                      2, everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        targets = [g.p(x) for x in ans]
        R.chose(g, p, targets)
        if not R.works(g, p, self.id):
            return
        for t in targets:
            # 绑来源：旅店老板死亡或醉酒时，他放出的「不会死亡」随之失效
            # （官方提示标记移除时机「在黎明时，或旅店老板死亡或离场时」）。
            R.add_status(g, t.id, "safe_all", "旅店老板", "dawn", source_pid=p.id,
                         source_role=self.id)
        R.add_status(g, R.pick_victim(g, targets).id, "drunk", "旅店老板", "dusk")


class Gambler(Char):
    id, name, type, style, other_nights = "gambler", "赌徒", "townsfolk", "think", True
    tip = "猜错角色你就会死。"

    def task(self, R, game, p, first):
        return choose_player_character(self.id, self.name, "选择一名玩家并猜测他的角色。猜错你就会死亡。",
                                       everyone(game, alive=True), list(R.roles.values()))

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans["player"])
        R.chose(g, p, [t])
        if R.works(g, p, self.id) and t.role != ans["character"]:
            R.die(g, p, "gambler", p, ctx)


class Gossip(Char):
    id, name, type, style, other_nights = "gossip", "造谣者", "townsfolk", "chill", True
    tip = "公开声明：说对了今晚就会死人。"

    def public_action(self, R, game, p=None):
        return {"key": "gossip", "label": "发表造谣者声明", "kind": "statement", "public": True,
                "help": "任何人都可以声称自己是造谣者。如果真正的造谣者发表的声明为真，"
                        "今晚会有一名玩家死亡。"}

    def do_action(self, R, game, p, payload):
        es = game.estate
        text = R.statement_text(game, payload)
        if not text:
            from ..game import GameError
            raise GameError("先做一次声明。")
        truth = R.statement_true(game, payload)
        if truth is None and game.mode != "human":
            from ..game import GameError
            raise GameError("自动说书人无法判定自由文本，请使用结构化声明。")
        game.announce(f"{p.name}作为造谣者声明：“{text}。”")
        if p.shown == self.id or self.id in p.gained:
            if truth is None:
                # 自由文本只有人类说书人能裁决。先挂起，不能把尚未判定当成 False。
                es.setdefault("gossip_pending", []).append({
                    "id": f"{game.day}:{p.id}", "pid": p.id, "day": game.day, "text": text})
            else:
                es["gossip_true"] = bool(truth)
        # 校验通过、声明确实发表后才消耗当天机会；空白或自动模式无法判定的自由文本可重试。
        es.setdefault("claimed", {}).setdefault(p.id, []).append("gossip")

    def step(self, R, ctx):
        g = ctx.game
        es = g.estate
        if not es.pop("gossip_true", False):
            return
        if not any(R.works(g, x, self.id) for x in g.seated()):
            return
        pool = [x for x in R.living(g) if not R.protected(g, x, "ability")]
        if pool:
            R.die(g, R.pick_victim(g, pool), "gossip", None, ctx)


class Courtier(Char):
    id, name, type, style = "courtier", "侍臣", "townsfolk", "think"
    first_night = other_nights = True
    tip = "整局一次：让一名角色醉酒三夜三天。"

    def task(self, R, game, p, first):
        if R.used(game, p, self.id):
            return None
        return choose_character(self.id, self.name, "整局游戏限一次：选择一个角色。他醉酒三夜三天。"
                                "或选择无人来等待。", list(R.roles.values()),
                                allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        R.use(g, p, self.id)
        if not R.works(g, p, self.id):
            return
        matches = [t for t in g.seated() if t.role == ans]
        if not matches:
            return
        # 其他剧本可能出现多个同名角色，侍臣只让其中一人醉酒。
        t = g.rng.choice(matches)
        R.chose(g, p, [t])
        if R.malfunction(g, p):
            # 选中莽夫会让侍臣当场醉酒，本次能力失败。
            R.abnormal(g, p)
            return
        R.add_status(g, t.id, "drunk", "侍臣", "dusk+3", source_pid=p.id,
                     source_role=self.id)


class Professor(Char):
    id, name, type, style, other_nights = "professor", "教授", "townsfolk", "think", True
    tip = "整局一次：复活一名已死亡的镇民。"
    _early_lethal = {"gambler", "zombuul", "pukka", "shabaloth", "po", "assassin", "godfather"}

    def _death_possible(self, R, game, first):
        """已有死者，或教授之前仍有角色可能造成死亡时，才唤醒教授。"""
        if any(not p.alive for p in game.seated()):
            return True
        order = R.first_order if first else R.other_order
        for cid in order[:order.index(self.id)]:
            if cid not in self._early_lethal:
                continue
            c = R.chars[cid]
            for actor in R.acting(game, cid):
                if not R.works(game, actor, cid):
                    continue
                if cid == "pukka":
                    victim = game.estate.get("pukka_victims", {}).get(actor.id) or game.estate.get("pukka_victim")
                    if not victim or not game.p(victim).alive:
                        continue
                task = c.task(R, game, actor, first)
                if task and (task["kind"] != "choose" or task["candidates"]):
                    return True
        return False

    def task(self, R, game, p, first):
        if R.used(game, p, self.id) or not self._death_possible(R, game, first):
            return None
        # 阶段 A 的选择在夜间结算前一次收齐，但教授排在恶魔之后。候选必须包含
        # 开场时还活着、可能被更早角色当晚杀死的玩家；到教授行动时再检查死亡状态。
        return choose(self.id, self.name, "整局游戏限一次：选择一名玩家。如果轮到你时他已死亡且是镇民，"
                      "他会复活。或选择无人来等待。", 1, everyone(game), allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        R.use(g, p, self.id)
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if R.works(g, p, self.id) and R.type_of(t.role) == "townsfolk" and not t.alive:
            R.revive(g, t)


class Minstrel(Char):
    id, name, type, style = "minstrel", "吟游诗人", "townsfolk", "chill"
    tip = "爪牙被处决时，所有其他玩家醉酒两天。"

    def after_win_check(self, R, game, player, died):
        # 官方「处决」第4步的能力：对局已因本次处决结束时不会结算（见 Edition.after_win_check）。
        if not died or R.type_of(player.role) != "minion":
            return
        m = next((x for x in game.seated() if R.works(game, x, self.id)), None)
        if not m:
            return
        for x in game.seated():
            if x.id != m.id:
                # 绑来源：吟游诗人死亡时，他造成的全员醉酒随之解除
                # （官方「全员醉酒」提示标记移除时机「吟游诗人死亡或离场时，也要移除此标记」）。
                R.add_status(game, x.id, "drunk", "吟游诗人", "dusk+2", source_pid=m.id,
                             source_role=self.id)


class TeaLady(Char):
    id, name, type, style = "tealady", "茶艺师", "townsfolk", "chill"
    tip = "与你邻近的两名玩家不会因自身能力死亡。"


class Pacifist(Char):
    id, name, type, style = "pacifist", "和平主义者", "townsfolk", "chill"
    tip = "被处决的善良玩家有可能不会死。"


class Fool(Char):
    id, name, type, style = "fool", "弄臣", "townsfolk", "chill"
    tip = "你首次因任何理由死亡时，依然存活。"


class Tinker(Char):
    id, name, type, style, other_nights = "tinker", "修补匠", "outsider", "chill", True
    tip = "某个夜晚你可能会意外死亡。"

    def step(self, R, ctx):
        g = ctx.game
        for p in g.seated():
            if R.works(g, p, self.id) and R.unlucky(g, p, g.settings["tinker_chance"]):
                R.die(g, p, "tinker", None, ctx)


class Moonchild(Char):
    id, name, type, style, other_nights = "moonchild", "月之子", "outsider", "chill", True
    works_dead = True
    tip = "你死亡时公开选择一名玩家：他若善良则死。"

    def on_death(self, R, game, p, cause, ctx, source=None):
        if not R.holds(p, self.id):
            return
        # 月之子看的是死亡那一刻是否醉酒/中毒。死亡提示可能到天亮才回答，
        # 不能到时候再查状态，否则黎明到期或死后新增的醉酒都会改写历史。
        game.estate.setdefault("moonchild_active", {})[p.id] = not R.malfunction(game, p)
        key = "death_prompts_pending" if game.phase == "night" else "death_prompts"
        game.estate.setdefault(key, []).append(p.id)

    def death_prompt(self, R, game, p):
        return {"key": "moonchild", "label": "你已死亡：选择一名玩家（月之子）", "kind": "target",
                "public": True, "forced": True, "allow_none": True, "candidates": everyone(game, alive=True),
                "help": "公开选择一名存活玩家。今晚，如果他是善良的，他会死亡。或放弃。"}

    def do_action(self, R, game, p, payload):
        game.estate["death_prompts"].remove(p.id)
        active = game.estate.setdefault("moonchild_active", {}).pop(p.id, None)
        if payload.get("target") is None:
            game.announce(f"{p.name}作为月之子放弃了选择。")
            return
        t = game.p(payload["target"])
        game.announce(f"{p.name}作为月之子选择了{t.name}。")
        if active is None:
            active = R.works(game, p, self.id)
        active = active and R.holds(p, self.id)
        if active and R.reg(game, t, p, self.id)["team"] == "good":
            game.estate["moonchild_target"] = t.id
        elif not active:
            R.abnormal(game, p)

    def step(self, R, ctx):
        tid = ctx.game.estate.pop("moonchild_target", None)
        if tid:
            R.die(ctx.game, ctx.game.p(tid), "moonchild", None, ctx)


class Goon(Char):
    id, name, type, style = "goon", "莽夫", "outsider", "chill"
    tip = "你醉酒时也会被当作邪恶玩家。"


class Lunatic(Char):
    id, name, type, style = "lunatic", "疯子", "outsider", "chill"
    tip = "你以为自己是恶魔，但会把选择告诉真正的恶魔。"


class Godfather(Char):
    id, name, type, style = "godfather", "教父", "minion", "think"
    first_night = other_nights = True
    outsider_mod = (-1, 1)
    tip = "你得知在场的外来者；有外来者白天死亡时你可杀人。"

    def task(self, R, game, p, first):
        if first or not game.estate.get("outsider_died_today"):
            return None
        return choose(self.id, self.name, "今天有一名外来者死亡。选择一名玩家：他死亡。", 1,
                      everyone(game, alive=True))

    def resolve(self, R, ctx, p, ans):
        g = ctx.game
        if not ctx.first and R.ability_since(g, p, self.id) != g.night:
            return
        outs = [R.roles[x.role].name for x in g.seated() if R.type_of(x.role) == "outsider"]
        if not R.truthful(g, p, self.id):
            outs = [r.name for r in g.rng.sample([r for r in R.roles.values() if r.type == "outsider"], 2)]
        ctx.tell(p, self.name, ["在场的外来者：" + ("、".join(outs) or "无") + "。"], self.id)

    def step(self, R, ctx):
        g = ctx.game
        for p in R.acting(g, self.id):
            if ctx.first:
                self.resolve(R, ctx, p, None)
                continue
            ans = ctx.answer(p, self.id)
            if ans:
                t = g.p(ans[0])
                R.chose(g, p, [t])
                if R.works(g, p, self.id):
                    R.die(g, t, "minion", p, ctx)


class DevilsAdvocate(Char):
    id, name, type, style = "devilsadvocate", "魔鬼代言人", "minion", "think"
    first_night = other_nights = True
    tip = "保护一名玩家免于明天被处决。"

    def task(self, R, game, p, first):
        last = game.estate.get("da_last", {}).get(p.id)
        return choose(self.id, self.name, "选择一名存活玩家（不能是上一夜选的那名）：如果他明天被处决，他不会死亡。",
                      1, [x for x in everyone(game, alive=True) if x != last])

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        t = g.p(ans[0])
        g.estate.setdefault("da_last", {})[p.id] = t.id
        R.chose(g, p, [t])
        if R.works(g, p, self.id):
            R.add_status(g, t.id, "safe_exec", "魔鬼代言人", "dusk", source_pid=p.id,
                         source_role=self.id)


class Assassin(Char):
    id, name, type, style, other_nights = "assassin", "刺客", "minion", "think", True
    tip = "整局一次：杀死任何玩家。"

    def task(self, R, game, p, first):
        if R.used(game, p, self.id):
            return None
        return choose(self.id, self.name, "整局游戏限一次：选择一名玩家。他死亡，即使他本不会死。"
                      "或选择无人来等待。", 1, everyone(game, alive=True), allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if not ans:
            return
        g = ctx.game
        R.use(g, p, self.id)
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if R.works(g, p, self.id):
            R.die(g, t, "minion", p, ctx, force=True)


class Mastermind(Char):
    id, name, type, style = "mastermind", "主谋", "minion", "chill"
    tip = "恶魔死亡后，你还能多活一天。"

    def after_execution(self, R, game, player, died, _working_before=frozenset()):
        es = game.estate
        if es.get("mastermind_day") and game.day == es["mastermind_day"]:
            team = R.alignment(player)
            es["win"] = ("evil", f"主谋的额外一天：{player.name}，一名善良玩家，被处决。") \
                if team == "good" else ("good", f"主谋的额外一天：{player.name}是邪恶的。")
            es["mastermind_day"] = None
            return
        if not died or R.type_of(player.role) != "demon":
            return
        if any(R.type_of(x.role) == "demon" for x in game.seated() if x.alive):
            return
        if any(R.works(game, x, self.id) for x in game.seated()):
            es["mastermind_day"] = game.day + 1

    def after_no_execution(self, R, game):
        es = game.estate
        if es.get("mastermind_day") and game.day == es["mastermind_day"]:
            es["win"] = ("good", "主谋的额外一天在无人被处决中结束。")
            es["mastermind_day"] = None


class Zombuul(Char):
    id, name, type, style, other_nights = "zombuul", "僵怖", "demon", "think", True
    tip = "你今天可能假死一次。"

    def retire(self, R, game, p):
        # 假死是僵怖的持续效果；失去角色后立即恢复为公开存活。
        p.fake_dead = False
        game.tonight_deaths = [x for x in game.tonight_deaths if x != p.id]

    def task(self, R, game, p, first):
        if game.estate.get("died_today"):
            return None
        return choose(self.id, self.name, "今天无人死亡。选择一名玩家：他死亡。", 1,
                      demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if not ans or lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        t = g.p(ans[0])
        R.chose(g, p, [t])
        if not demon_blocked(R, ctx, p):
            demon_attack(R, ctx, p, t)


class Pukka(Char):
    id, name, type, style = "pukka", "普卡", "demon", "think"
    first_night = other_nights = True
    tip = "每晚中毒一名玩家，上一晚的选择会死亡。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择一名玩家：他中毒。你上一晚的选择会死亡。",
                      1, demon_targets(game, p))

    def step(self, R, ctx):
        g = ctx.game
        es = g.estate
        for p in R.acting(g, self.id):
            ans = ctx.answer(p, self.id)
            if lunatic_report(R, ctx, p, ans):
                continue
            if R.malfunction(g, p):
                # 醉酒或中毒的普卡既不放新毒，也不让旧毒致死；旧目标保留，
                # 恢复清醒后动态中毒立即恢复（官方普卡范例）。
                R.abnormal(g, p)
                continue
            exorcised = p.id in es.get("exorcised", [])
            if ans and not exorcised:
                t = g.p(ans[0])
                R.chose(g, p, [t])
                if R.malfunction(g, p):
                    # 莽夫可能让普卡在选择当场醉酒。此时本次选择不算成功，旧目标继续等待。
                    R.abnormal(g, p)
                    continue
            victims = es.setdefault("pukka_victims", {})
            victim = victims.get(p.id)
            if victim is None and "pukka_victim" in es:
                victim = es.pop("pukka_victim")
                victims[p.id] = victim
            if ans and not exorcised:
                victims[p.id] = g.p(ans[0]).id
            if victim:
                # 旧目标即使再次被选中也要先毒发；旅店老板等保护挡下死亡时，
                # 旧毒标记已经移除，受害者恢复健康，不会下一夜再被结算。
                died = R.die(g, g.p(victim), "demon", p, ctx)
                if victim == victims.get(p.id):
                    victims.pop(p.id, None)
                    if not died:
                        R.abnormal(g, p)


class Shabaloth(Char):
    id, name, type, style, other_nights = "shabaloth", "沙巴洛斯", "demon", "think", True
    tip = "每晚杀两人，可能复活上一晚的死者。"

    def task(self, R, game, p, first):
        return choose(self.id, self.name, "选择2名玩家：他们死亡。", 2, demon_targets(game, p))

    def resolve(self, R, ctx, p, ans):
        if lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        es = g.estate
        if R.works(g, p, self.id):
            last = [g.p(x) for x in es.get("shabaloth_last", []) if not g.p(x).alive]
            if last:
                back = R.pick_lucky(g, last)
                if R.lucky(g, back, g.settings["shabaloth_regurgitate"]):
                    R.revive(g, back)
        es["shabaloth_last"] = list(ans or [])
        if not ans or demon_blocked(R, ctx, p):
            return
        # 逐名目标结算：莽夫让沙巴洛斯醉酒的那一刻起，后面的攻击全部失效
        # （官方运作方式「按照选择的顺序，每名所选玩家依次死亡」）。
        for x in ans:
            t = g.p(x)
            R.chose(g, p, [t])
            demon_attack(R, ctx, p, t)


class Po(Char):
    id, name, type, style, other_nights = "po", "珀", "demon", "think", True
    tip = "不杀人就能在下一晚杀三人。"

    def task(self, R, game, p, first):
        if game.estate.get("po_charged", {}).get(p.id):
            candidates = demon_targets(game, p)
            if len(candidates) < 3:
                return None
            return choose(self.id, self.name, "你上一晚没有选择任何人。选择3名玩家：他们死亡。", 3,
                          candidates)
        return choose(self.id, self.name, "选择一名玩家：他死亡。或选择无人，下一晚选择3名玩家。",
                      1, demon_targets(game, p), allow_none=True)

    def resolve(self, R, ctx, p, ans):
        if lunatic_report(R, ctx, p, ans):
            return
        g = ctx.game
        es = g.estate
        if p.id in es.get("exorcised", []):
            return
        charged = es.setdefault("po_charged", {})
        charged[p.id] = not ans
        if not ans or demon_blocked(R, ctx, p):
            return
        # 逐名目标结算：莽夫让珀醉酒的那一刻起，后面的攻击全部失效
        # （官方运作方式「让珀依次指向三名玩家……按照选择的顺序，每名所选玩家依次死亡」）。
        for x in ans:
            t = g.p(x)
            R.chose(g, p, [t])
            demon_attack(R, ctx, p, t)


CHARS = [Grandmother(), Sailor(), Chambermaid(), Exorcist(), Innkeeper(), Gambler(), Gossip(), Courtier(),
         Professor(), Minstrel(), TeaLady(), Pacifist(), Fool(), Tinker(), Moonchild(), Goon(), Lunatic(),
         Godfather(), DevilsAdvocate(), Assassin(), Mastermind(), Zombuul(), Pukka(), Shabaloth(), Po()]
