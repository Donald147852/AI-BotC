"""Check night information for accuracy, completeness and delivery.

The rules engine records every piece of night info with a snapshot of the
game at that moment (when game.estate["audit"] is a list). This checker
re-derives each fact from the snapshot on its own, without the engine's
info code, and reports anything wrong.

Rules the checker applies:
- Only "sober" info must be true: the player is not drunk or poisoned, and
  the Vortox does not falsify it.
- The Spy and Recluse may register as another character, type or team.
  The snapshot holds how they registered that night; either their true
  identity or that registration is accepted.
- A player whose true type is Townsfolk/Outsider/Minion is never hidden
  from the Washerwoman/Librarian/Investigator.
"""

from __future__ import annotations

import re

from .game import Game

FIRST_NIGHT_INFO = {"washerwoman", "librarian", "investigator", "chef", "clockmaker", "grandmother", "godfather"}
EVERY_NIGHT_INFO = {"empath", "spy", "mathematician"}
OTHER_NIGHT_INFO = {"oracle", "flowergirl", "towncrier"}
CHOICE_INFO = {"fortuneteller", "dreamer", "chambermaid", "seamstress"}


class Snap:
    def __init__(self, rec: dict, roles: dict):
        self.rec = rec
        self.roles = roles
        self.players = rec["players"]
        self.by_name = {p["name"]: p for p in self.players}
        self.by_id = {p["id"]: p for p in self.players}

    def reg(self, p: dict) -> dict:
        return self.rec["reg"].get(p["id"]) or {"team": p["align"], "type": self.roles[p["role"]].type,
                                                "role": p["role"], "false": False}

    def roles_ok(self, p: dict) -> set[str]:
        return {p["role"], self.reg(p)["role"]}

    def types_ok(self, p: dict) -> set[str]:
        return {self.roles[p["role"]].type, self.reg(p)["type"]}

    def team(self, p: dict) -> str:
        return self.reg(p)["team"]

    def role_id(self, name: str) -> str | None:
        return next((r.id for r in self.roles.values() if r.name == name), None)

    def who(self, name: str) -> dict | None:
        """A seated player by name, or None when an info line names someone not in play.

        新增角色的信息句可能提到不在场的人；那本身就该被报告，而不是让 KeyError
        把整个审计炸掉。
        """
        return self.by_name.get(name)

    def living(self, p: dict) -> bool:
        return p["alive"] and not p["fake_dead"]

    def neighbours(self, p: dict) -> list[dict]:
        seats = self.players
        i, n = seats.index(p), len(seats)
        out: list[dict] = []
        for step in (-1, 1):
            for k in range(1, n):
                x = seats[(i + step * k) % n]
                if x is p:
                    break
                if self.living(x):
                    if x not in out:
                        out.append(x)
                    break
        return out


def names(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[、，,]| and ", text) if x.strip() and x.strip() not in ("none", "无")]


def check_record(rec: dict, roles: dict) -> list[str]:
    """Problems with one sober info record."""
    if not rec["sober"]:
        return []
    S = Snap(rec, roles)
    me = S.by_id[rec["pid"]]
    key = rec["key"]
    bad = []
    kinds = {"washerwoman": "townsfolk", "librarian": "outsider", "investigator": "minion"}
    for line in rec["lines"]:
        where = f"{key} ({me['name']}, night {rec['night']}): {line}"
        m = re.fullmatch(r"(.+)和(.+)之一是(.+)。", line)
        if key in kinds and m:
            a, b, rname = S.who(m[1]), S.who(m[2]), S.role_id(m[3])
            if a is None or b is None:
                bad.append(f"names a player not in play: {where}")
                continue
            if roles[rname].type != kinds[key]:
                bad.append(f"wrong type shown: {where}")
            elif not any(rname in S.roles_ok(x) for x in (a, b)):
                bad.append(f"neither player is that character: {where}")
            continue
        m = re.fullmatch(r"场上没有(外来者|镇民|爪牙|恶魔)。", line)
        if key in kinds and m:
            kind = kinds[key]
            if any(kind in S.types_ok(x) for x in S.players if x is not me):
                bad.append(f"says none, but one is in play: {where}")
            continue
        m = re.fullmatch(r"有(\d+)对邪恶玩家为邻座。", line)
        if key == "chef" and m:
            n = len(S.players)
            evil = [S.team(x) == "evil" for x in S.players]
            true = sum(1 for i in range(n) if evil[i] and evil[(i + 1) % n])
            if int(m[1]) != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"你邻近的存活玩家中有(\d+)人是邪恶的。", line)
        if key == "empath" and m:
            true = sum(1 for x in S.neighbours(me) if S.team(x) == "evil")
            if int(m[1]) != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"(.+)和(.+)：(是|否).*", line)
        if key == "fortuneteller" and m:
            ts = [S.who(m[1]), S.who(m[2])]
            if None in ts:
                bad.append(f"names a player not in play: {where}")
                continue
            true = any("demon" in S.types_ok(t) or t["id"] == rec["red_herring"] for t in ts)
            if (m[3] == "是") != true:
                bad.append(f"expected {'是' if true else '否'}: {where}")
            continue
        m = re.fullmatch(r"今天被处决的玩家(.+)是(.+)。", line)
        if key == "undertaker" and m:
            t = S.who(m[1])
            if t is None:
                bad.append(f"names a player not in play: {where}")
                continue
            if t["id"] != rec["executed_died"]:
                bad.append(f"that player did not die by execution today: {where}")
            elif S.role_id(m[2]) not in S.roles_ok(t):
                bad.append(f"wrong character: {where}")
            continue
        m = re.fullmatch(r"(.+)是(.+)。", line)
        if key == "ravenkeeper" and m:
            t = S.who(m[1])
            if t is None:
                bad.append(f"names a player not in play: {where}")
                continue
            if S.role_id(m[2]) not in S.roles_ok(t):
                bad.append(f"wrong character: {where}")
            continue
        m = re.fullmatch(r"你的孙子是(.+)，(.+)。", line)
        if key == "grandmother" and m:
            t = S.who(m[1])
            if t is None:
                bad.append(f"names a player not in play: {where}")
                continue
            if t["id"] != rec["grandchild"] or S.role_id(m[2]) != t["role"]:
                bad.append(f"wrong grandchild or character: {where}")
            continue
        m = re.fullmatch(r"在场的外来者：(.+)。", line)
        if key == "godfather" and m:
            got = sorted(names(m[1]))
            true = sorted(roles[x["role"]].name for x in S.players if roles[x["role"]].type == "outsider")
            if got != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"恶魔与离他最近的爪牙相距(\d+)步。", line)
        if key == "clockmaker" and m:
            seats, n = S.players, len(S.players)
            dist = lambda a, b: min(abs(seats.index(a) - seats.index(b)), n - abs(seats.index(a) - seats.index(b)))
            demons = [x for x in seats if S.reg(x)["type"] == "demon"]
            minions = [x for x in seats if S.reg(x)["type"] == "minion"]
            # 官方规则细节：「说书人需要每次抽取两名玩家……直到将场上所有的"恶魔-爪牙"
            # 组合遍历完毕……将这些距离值中的最小值作为信息提供给钟表匠。」以及：「然而，
            # 在极端情况下，如果场上缺乏某种类型的角色，如无恶魔或无爪牙的时候，钟表匠
            # 会得知"0"。」两项都和 chars_snv.Clockmaker.resolve 同一口径。
            true = (min(dist(d, x) for d in demons for x in minions)
                    if demons and minions else 0)
            if int(m[1]) != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"(.+)是(.+)或(.+)。", line)
        if key == "dreamer" and m:
            t = S.who(m[1])
            if t is None:
                bad.append(f"names a player not in play: {where}")
                continue
            pair = [S.role_id(m[2]), S.role_id(m[3])]
            right = [r for r in pair if r in S.roles_ok(t)]
            if not right:
                bad.append(f"neither character is right: {where}")
            elif len(right) == 1:
                other = pair[1 - pair.index(right[0])]
                if roles[other].team == roles[right[0]].team:
                    bad.append(f"the wrong one is on the same team: {where}")
            continue
        m = re.fullmatch(r"(是|否)，今天(?:有|没有)恶魔投过票。", line)
        if key == "flowergirl" and m:
            true = rec.get("demon_voted_today")
            if true is None:  # 兼容没有快照字段的旧审计记录
                true = any(roles[S.by_id[x]["role"]].type == "demon" for x in rec["voters"])
            if (m[1] == "是") != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"(是|否)，今天(?:有|没有)爪牙发起过提名。", line)
        if key == "towncrier" and m:
            true = rec.get("minion_nominated_today")
            if true is None:  # 兼容没有快照字段的旧审计记录
                true = any(roles[S.by_id[x]["role"]].type == "minion" for x in rec["nominators"])
            if (m[1] == "是") != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"有(\d+)名死亡玩家是邪恶的。", line)
        if key == "oracle" and m:
            true = sum(1 for x in S.players if not S.living(x) and S.team(x) == "evil")
            if int(m[1]) != true:
                bad.append(f"expected {true}: {where}")
            continue
        m = re.fullmatch(r"(.+)和(.+)是(同一|不同)阵营。", line)
        if key == "seamstress" and m:
            a, b = S.who(m[1]), S.who(m[2])
            if a is None or b is None:
                bad.append(f"names a player not in play: {where}")
                continue
            same = S.team(a) == S.team(b)
            if (m[3] == "同一") != same:
                bad.append(f"expected same={same}: {where}")
            continue
        m = re.fullmatch(r"恶魔是(.+)或(.+)。", line)
        if key == "sage" and m:
            pair = [S.who(m[1]), S.who(m[2])]
            if None in pair:
                bad.append(f"names a player not in play: {where}")
                continue
            if not any(roles[x["role"]].type == "demon" for x in pair):
                bad.append(f"neither is the Demon: {where}")
            continue
        m = re.fullmatch(r"(.+)和(.+)中有(\d+)人今晚被唤醒。", line)
        if key == "chambermaid" and m:
            if not 0 <= int(m[3]) <= 2:
                bad.append(f"impossible count: {where}")
            continue
        if key == "spy":
            # 魔典表头「魔典：」用全角冒号，数据行仍是 "{玩家名}: {角色名}"。两种分隔符
            # 都要认，否则表头被"意外不匹配"跳过倒是无害，数据行一旦改成全角就会让整条
            # spy 审计静默失效。
            m = re.fullmatch(r"(.+?)[:：]\s*([^(]+?)(?:\s*\(.*\))?", line)
            if m and m[1] in S.by_name and S.role_id(m[2]) != S.by_name[m[1]]["role"]:
                bad.append(f"wrong Grimoire entry: {where}")
            continue
        if key == "minion_info":
            m = re.fullmatch(r"恶魔是(.+)。", line)
            if m and sorted(names(m[1])) != sorted(x["name"] for x in S.players
                                                   if roles[x["role"]].type == "demon"):
                bad.append(f"wrong Demon: {where}")
            m = re.fullmatch(r"你的爪牙同伴：(.+)。", line)
            if m and sorted(names(m[1])) != sorted(x["name"] for x in S.players if x is not me
                                                   and roles[x["role"]].type == "minion"):
                bad.append(f"wrong Minions: {where}")
            continue
        if key == "demon_info":
            m = re.fullmatch(r"你的爪牙：(.+)。", line)
            if m and sorted(names(m[1])) != sorted(x["name"] for x in S.players
                                                   if roles[x["role"]].type == "minion"):
                bad.append(f"wrong Minions: {where}")
            m = re.fullmatch(r"你的恶魔同伴：(.+)。", line)
            if m and sorted(names(m[1])) != sorted(x["name"] for x in S.players if x is not me
                                                   and roles[x["role"]].type == "demon"):
                bad.append(f"wrong Demons: {where}")
            m = re.fullmatch(r"这些善良角色不在场，可安全伪装：(.*)。", line)
            if m:
                used = {x["role"] for x in S.players} | {x["shown"] for x in S.players}
                shown = [S.role_id(x) for x in names(m[1])]
                if len(shown) != 3 or any(r in used or roles[r].team != "good" for r in shown):
                    bad.append(f"unsafe bluffs: {where}")
            continue
    if rec.get("night") == 1 and key in ("demon_info", "minion_info") and me["role"] != "lunatic":
        prefixes = []
        if roles[me["role"]].type == "demon":
            prefixes = ["你的爪牙："]
            if any(x is not me and roles[x["role"]].type == "demon" for x in S.players):
                prefixes.append("你的恶魔同伴：")
        elif roles[me["role"]].type == "minion":
            prefixes = ["恶魔是"]
            if any(x is not me and roles[x["role"]].type == "minion" for x in S.players):
                prefixes.append("你的爪牙同伴：")
        for prefix in prefixes:
            if not any(line.startswith(prefix) for line in rec["lines"]):
                bad.append(f"missing {prefix} ({me['name']}, night {rec['night']})")
    return bad


def check_game(g: Game) -> list[str]:
    """All accuracy, completeness and delivery problems in a finished automod game."""
    R = g.edition
    recs = g.estate.get("audit", [])
    bad = [b for r in recs for b in check_record(r, R.roles)]
    for r in recs:
        if r["key"] != "demon_info" or r.get("night") != 1:
            continue
        p = g.p(r["pid"])
        with_bluffs = len(g.seated()) >= 7 or bool(g.settings.get("demon_bluffs", 1))
        if p.role != "lunatic" and R.type_of(p.role) == "demon" and with_bluffs:
            if not any("可安全伪装" in line for line in r["lines"]):
                bad.append(f"night 1: missing safe bluffs for {p.name}")
    # Delivery: every recorded line reached the player's notebook.
    for r in recs:
        log = {e["text"] for e in g.p(r["pid"]).log}
        for line in r["lines"]:
            if line not in log:
                bad.append(f"not delivered to {g.p(r['pid']).name}: {line}")
    # Completeness: everyone who should get info got some.
    got = {(r["night"], r["pid"], r["key"]) for r in recs}
    for night, info in g.estate.get("audit_nights", {}).items():
        deaths = set(info["deaths"])
        for x in info["start"]:
            if not x["alive"]:
                continue
            ends_alive = x["id"] not in deaths
            name = g.p(x["id"]).name
            ans = info["answers"].get(x["id"], {})
            want = set()
            # A character changed tonight (Imp star-pass, Pit-Hag, Barber, Snake Charmer)
            # acts as whatever it is when its turn comes, so expect only abilities held
            # at both dusk and dawn.
            held = [ab for ab in x["abilities"] if ab in info.get("end", {}).get(x["id"], x["abilities"])]
            for ab in held:
                if night == 1 and ab in FIRST_NIGHT_INFO:
                    if ab != "grandmother" or g.estate.get("grandchild"):
                        want.add(ab)
                if ab in EVERY_NIGHT_INFO and ends_alive:
                    want.add(ab)
                if night > 1 and ab in OTHER_NIGHT_INFO and ends_alive:
                    want.add(ab)
                if ab in CHOICE_INFO and ans.get(ab) and ends_alive:
                    want.add(ab)
                if ab == "undertaker" and night > 1 and info["executed_died"] and ends_alive:
                    want.add(ab)
                if ab == "juggler" and x["id"] in info["juggler"] and ends_alive:
                    want.add(ab)
                if ab == "ravenkeeper" and x["id"] in deaths and ans.get(ab):
                    want.add(ab)
                if ab == "sage" and x["id"] in info["demon_kills"]:
                    want.add(ab)
            # 首夜邪恶团队互相认人，与人数无关（rules.stage_a 一律发 _evil_info）。
            # 恶魔那句里的伪装仍可被房主关掉，但「谁是自己人」一定发。
            if night == 1 and R.type_of(x["role"]) == "demon":
                want.add("demon_info")
            if night == 1 and R.type_of(x["role"]) == "minion":
                want.add("minion_info")
            for k in want:
                if (night, x["id"], k) not in got:
                    bad.append(f"night {night}: {name} ({k}) got no info")
    return bad
