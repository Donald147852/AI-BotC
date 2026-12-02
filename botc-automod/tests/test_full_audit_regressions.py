"""2026-12-02 全面审核回归：每项均先观察 RED，再由最小修复转 GREEN。"""

from botc_automod.editions.rules import Ctx

from test_editions import by, execute, night, rigged, to_night, ensure_nominations


def test_house_rule_all_living_evil_wins_immediately():
    g = rigged(["imp", "poisoner", "chef", "washerwoman", "monk"], "tb")
    R = g.edition
    by(g, "chef").alignment = "evil"
    by(g, "washerwoman").alive = False
    by(g, "monk").alive = False

    assert R.check_win(g) == ("evil", "存活玩家全部为邪恶阵营。")
    g._check_win()
    assert g.phase == "ended" and g.winner == "evil"


def test_fake_dead_good_player_still_prevents_all_evil_win():
    """假死善良玩家实际仍存活，不能判邪恶阵营提前获胜。"""
    g = rigged(["imp", "poisoner", "chef", "washerwoman", "monk"], "tb")
    by(g, "washerwoman").alive = False
    by(g, "monk").alive = False
    by(g, "chef").fake_dead = True

    assert g.edition.check_win(g) is None
    g._check_win()
    assert g.phase != "ended" and g.winner is None


def test_counted_dead_butler_vote_consumes_ghost_vote():
    g = rigged(["imp", "butler", "chef", "washerwoman", "monk", "soldier", "empath"], "tb")
    butler, chef = by(g, "butler"), by(g, "chef")
    butler.alive = False
    butler.ghost_vote = True
    g.estate["master"] = {butler.id: chef.id}
    g.phase = "vote"
    g.current_nom = {
        "nominator": chef.id,
        "nominee": by(g, "imp").id,
        "votes": {butler.id: True, chef.id: False},
    }

    g.close_vote()

    assert not butler.ghost_vote
    assert g.nom_history[-1]["votes"] == 1
    assert g.nom_history[-1]["yes"] == [butler.id]


def test_monk_protected_imp_cannot_suicide_or_pass_demon_role():
    g = rigged(["imp", "monk", "poisoner", "chef", "washerwoman", "librarian", "investigator"], "tb")
    R, imp = g.edition, by(g, "imp")
    R.add_status(g, imp.id, "safe_demon", "僧侣", "dawn")

    R.resolve_a(g, {imp.id: {"imp": [imp.id]}})

    assert imp.alive
    assert [p.id for p in g.seated() if p.role == "imp"] == [imp.id]


def test_poisoned_butler_does_not_register_master():
    g = rigged(["butler", "imp", "chef", "washerwoman", "librarian", "investigator", "empath"], "tb")
    R, butler = g.edition, by(g, "butler")
    R.add_status(g, butler.id, "poisoned", "探针", "dusk")

    R.resolve_a(g, {butler.id: {"butler": [by(g, "imp").id]}})

    assert butler.id not in g.estate.get("master", {})


def test_poisoner_changing_role_immediately_ends_old_poison():
    g = rigged(["poisoner", "imp", "chef", "washerwoman", "librarian", "investigator", "empath"], "tb")
    R, poisoner, chef = g.edition, by(g, "poisoner"), by(g, "chef")
    R.resolve_a(g, {poisoner.id: {"poisoner": [chef.id]}})
    assert R.malfunction(g, chef)

    R.become(g, poisoner, "imp")

    assert not R.malfunction(g, chef)


def test_revived_virgin_regains_once_per_game_ability():
    g = rigged(["virgin", "chef", "imp", "washerwoman", "librarian", "investigator"], "tb")
    R, virgin, nominator = g.edition, by(g, "virgin"), by(g, "chef")
    g.phase = "nominations"
    assert R.on_nominate(g, nominator, virgin)
    assert R.die(g, virgin, "demon", by(g, "imp"))

    R.revive(g, virgin)
    nominator.alive = True
    assert R.on_nominate(g, nominator, virgin)


def test_fake_dead_zombuul_gets_no_next_night_task_or_attack():
    g = rigged(["zombuul", "godfather", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    R, zombuul, victim = g.edition, by(g, "zombuul"), by(g, "chambermaid")
    assert R.die(g, zombuul, "minion", by(g, "godfather"), force=True)
    assert zombuul.alive and zombuul.fake_dead

    R.on_dawn(g)
    to_night(g)
    g.begin_night()
    assert not any(t["key"] == "zombuul" for t in zombuul.tasks)
    R.resolve_a(g, {zombuul.id: {"zombuul": [victim.id]}})
    assert victim.alive


def test_pukka_victim_remains_poisoned_during_death_callbacks():
    g = rigged(["pukka", "moonchild", "exorcist", "sailor", "professor", "tinker"], "bmr")
    R = g.edition
    pukka, moonchild, exorcist = by(g, "pukka"), by(g, "moonchild"), by(g, "exorcist")
    night(g, {"pukka": [moonchild.id], "exorcist": [exorcist.id], "sailor": [exorcist.id]})
    to_night(g)
    g.begin_night()

    R.resolve_a(g, {pukka.id: {"pukka": [exorcist.id]}, exorcist.id: {"exorcist": [pukka.id]}})

    assert not moonchild.alive
    assert not g.estate.get("moonchild_eligible", {}).get(moonchild.id)
    R.on_dawn(g)
    g.phase = "day"
    professor = by(g, "professor")
    R.do_day_action(g, moonchild, "moonchild", {"target": professor.id})
    g.phase = "night"
    R.chars["moonchild"].step(R, Ctx(g, {}, "A", R))
    assert professor.alive


def test_fake_dead_zombuul_does_not_count_as_outsider_death():
    g = rigged(["zombuul", "godfather", "gambler", "chambermaid", "sailor", "exorcist"], "bmr")
    zombuul = by(g, "zombuul")
    night(g)
    ensure_nominations(g)
    execute(g, zombuul)

    assert zombuul.fake_dead
    assert not g.estate.get("outsider_died_today")


def test_mathematician_abnormal_markers_reset_after_report():
    g = rigged(["mathematician", "dreamer", "oracle", "sage", "fanggu"], "snv")
    R, mathematician = g.edition, by(g, "mathematician")
    g.night, g.phase, g.stage = 2, "night", "A"
    g.estate["abnormal"] = [by(g, "dreamer").id]

    first = Ctx(g, {}, "A", R)
    R.chars["mathematician"].resolve(R, first, mathematician, None)
    second = Ctx(g, {}, "A", R)
    R.chars["mathematician"].resolve(R, second, mathematician, None)

    assert "有1名" in first.out[mathematician.id][0]["lines"][0]
    assert "有0名" in second.out[mathematician.id][0]["lines"][0]
    assert g.estate["abnormal"] == []


def test_gained_first_night_ability_wakes_on_gain_night():
    g = rigged(["clockmaker", "philosopher", "dreamer", "oracle", "fanggu"], "snv")
    R, philosopher = g.edition, by(g, "philosopher")
    g.night, g.phase, g.stage = 2, "night", "A"
    R.become(g, philosopher, "clockmaker")

    out = R.resolve_a(g, {})

    assert any("相距" in line for t in out[philosopher.id] for line in t.get("lines", []))


def test_sage_names_the_demon_that_actually_killed_it():
    g = rigged(["fanggu", "sage", "dreamer", "oracle", "vigormortis"], "snv", seed=0)
    R, sage, killer = g.edition, by(g, "sage"), by(g, "vigormortis")
    g.night, g.phase, g.stage = 2, "night", "A"
    ctx = Ctx(g, {}, "A", R)

    assert R.die(g, sage, "demon", killer, ctx, force=True)

    text = "".join(ctx.out[sage.id][0]["lines"])
    assert killer.name in text


def test_barber_death_assigns_exactly_one_demon_prompt():
    g = rigged(["barber", "fanggu", "nodashii", "dreamer", "oracle"], "snv")
    R, barber = g.edition, by(g, "barber")
    g.night, g.phase, g.stage = 2, "night", "A"
    ctx = Ctx(g, {}, "A", R)

    R.chars["barber"].on_death(R, g, barber, "demon", ctx)

    prompts = [t for tasks in ctx.out.values() for t in tasks if t["key"] == "barber"]
    assert len(prompts) == 1


def test_flowergirl_counts_demon_vote_before_role_change():
    g = rigged(["flowergirl", "fanggu", "dreamer", "oracle", "sage"], "snv")
    R, flowergirl, voter = g.edition, by(g, "flowergirl"), by(g, "fanggu")
    g.night, g.phase, g.stage = 2, "night", "A"
    g.phase = "vote"
    g.current_nom = {
        "nominator": by(g, "sage").id,
        "nominee": by(g, "oracle").id,
        "votes": {},
    }
    g.vote(voter.id, True)
    assert g.estate.get("demon_voted_today")
    g.close_vote()
    g.phase, g.stage = "night", "A"
    R.become(g, voter, "dreamer", keep_alignment=True)
    ctx = Ctx(g, {}, "A", R)

    R.chars["flowergirl"].resolve(R, ctx, flowergirl, None)

    assert "是，今天有恶魔投过票" in ctx.out[flowergirl.id][0]["lines"][0]


def test_vigormortis_poison_moves_to_new_nearest_townsfolk():
    g = rigged(["vigormortis", "witch", "dreamer", "fanggu", "sage"], "snv")
    R = g.edition
    minion, old = by(g, "witch"), by(g, "dreamer")
    g.estate["vig_minions"] = [minion.id]
    g.estate["vig_poison"] = {minion.id: old.id}
    assert R.malfunction(g, old)

    R.become(g, old, "mutant", keep_alignment=True)
    new = by(g, "fanggu")
    R.become(g, new, "dreamer", keep_alignment=True)

    assert not R.malfunction(g, old)
    assert R.malfunction(g, new)
