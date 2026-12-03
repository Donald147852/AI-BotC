"""game.py 阶段转换与引擎流程测试。

对照官方规则，测试游戏引擎的 8 个阶段及其转换逻辑。
"""
import pytest
from botc_automod.game import Game, GameError
from tests.test_editions import rigged, by


def finish_nomination_questions(g: Game) -> None:
    """当前提名后，让其余被问到的存活玩家依次放弃提名。"""
    while g.asked() is not None:
        g.pass_nomination(g.asked())


def vote_out_nomination(g: Game, yes: bool = True) -> None:
    """完成当前投票，跳过已由 start_vote 自动记票的提名者。"""
    for p in g.seated():
        if g.phase != "vote":
            break
        if g.can_vote(p) and p.id not in g.current_nom["votes"]:
            g.vote(p.id, yes)
    assert g.phase != "vote", "最后一名可投票玩家应自动关票"


def test_phase_starts_in_lobby():
    """游戏初始阶段为 lobby。"""
    g = Game("TEST", edition_id="tb", seed=1)
    assert g.phase == "lobby"


def test_lobby_to_setup_human_mode():
    """human 模式下，start() 从 lobby 进入 setup。"""
    g = Game("TEST", edition_id="tb", seed=1)
    g.set_room("circle", seats=7)
    g.set_mode("human")
    g.join("Storyteller", is_host=True)
    for i in range(7):
        p = g.join(f"Player{i}")
        g.claim_seat(p.id, i)
    g.start()
    assert g.phase == "setup"


def test_setup_to_night_human_mode():
    """human 模式下，begin_game() 从 setup 进入 night。"""
    g = Game("TEST", edition_id="tb", seed=1)
    g.set_room("circle", seats=7)
    g.set_mode("human")
    g.join("Storyteller", is_host=True)
    for i in range(7):
        p = g.join(f"Player{i}")
        g.claim_seat(p.id, i)
    g.start()
    g.begin_game()
    assert g.phase == "night"
    assert g.night == 1


def test_lobby_to_night_auto_mode():
    """auto 模式下，start() 直接从 lobby 进入 night。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    assert g.phase == "night"
    assert g.night == 1


def test_night_to_free_discussion():
    """黎明后先进入自由讨论，不自动开始逐人提名。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    assert g.phase == "day" and g.day == 1
    assert g.asked() is None
    assert g.nom_queue == []
    assert g.remaining() is not None


def test_day_to_nominations():
    """自由讨论结束后，房主推进才依次收集提名。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    assert g.phase == "day"
    g.advance()
    assert g.phase == "nominations" and g.stage == "ask"


def test_nominations_to_defense():
    """所有存活玩家回答提名问题后，才从 nominations 进入 defense。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    assert g.phase == "nominations"
    finish_nomination_questions(g)
    assert g.phase == "defense"


def test_start_vote_rejects_an_unfinished_nomination_round():
    """询问尚未结束时不能提前开始投票。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    with pytest.raises(GameError, match="现在不能开始投票"):
        g.start_vote()


def test_one_shared_defense_then_separate_votes_in_nomination_order():
    """三笔提名只经过一次统一辩护，随后按提名顺序逐笔投票，且不再穿插辩护。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    players = list(g.seated())
    players[3].alive = False
    living = [p for p in players if g.living(p)]
    nominations = [(players[0], players[1]), (players[2], players[3]), (players[4], players[5])]
    planned = {nominator.id: nominee for nominator, nominee in nominations}

    g.open_nominations()
    asked_order = []
    while g.asked() is not None:
        asked = g.p(g.asked())
        asked_order.append(asked.id)
        if asked.id in planned:
            g.nominate(asked.id, planned[asked.id].id)
        else:
            g.pass_nomination(asked.id)
        if len(asked_order) < len(living):
            assert g.phase == "nominations", "所有人回答之前不能进入辩护或投票"
        else:
            assert g.phase == "defense", "最后一人回答后才应进入统一辩护"

    assert asked_order == [p.id for p in living], "询问必须按座位顺序并跳过死者"
    expected_queue = [(n.id, t.id) for n, t in nominations]
    assert [(n["nominator"], n["nominee"]) for n in g.nom_queue] == expected_queue
    assert g.phase == "defense"

    # 全部提名人共享一次辩护；结束时直接进入第一笔投票。
    assert g.view_for(players[0].id)["day"]["queue"] == [
        {"nominator": n.id, "nominee": t.id} for n, t in nominations
    ]
    g.advance()
    assert g.phase == "vote"
    assert g.current_nom["nominee"] == nominations[0][1].id

    for index, (nominator, nominee) in enumerate(nominations):
        assert g.phase == "vote"
        assert g.current_nom["nominee"] == nominee.id
        assert g.current_nom["votes"][nominator.id] is True, "提名者必须自动投赞成票"
        assert g.view_for(nominator.id)["day"]["current"]["auto"] is True
        current = g.current_nom
        for p in g.seated():
            if g.current_nom is not current:
                break
            if g.can_vote(p) and p.id not in current["votes"]:
                g.vote(p.id, False)
        assert g.current_nom is not current, "最后一名可投票玩家应自动关票"
        if index < 2:
            assert g.phase == "vote", "后续投票之间不能重新进入辩护"
            assert g.current_nom["nominee"] == nominations[index + 1][1].id
    assert g.phase == "night"


def test_vote_announcement_does_not_declare_execution_before_later_nominations():
    """临时最高票只说暂时领先，不能提前宣布处决。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.advance()
    vote_out_nomination(g, yes=True)
    messages = [e["text"] for e in g.public_log]
    assert any("暂时领先，等待后续投票" in text for text in messages)
    assert not any("即将被处决" in text for text in messages)


def test_defense_to_vote():
    """所有辩护完成后，start_vote() 从 defense 进入 vote。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.start_vote()
    assert g.phase == "vote"


def test_vote_to_night():
    """最后一名玩家投票后自动关票并进入下一夜，不再回到 nominations。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.start_vote()
    vote_out_nomination(g)
    assert g.phase == "night"
    assert g.night == 2


def test_nominations_to_night():
    """end_day() 从 nominations 进入 night（下一夜）。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    g.end_day()
    assert g.phase == "night"
    assert g.night == 2


def test_advance_routes_correctly():
    """advance() 根据当前阶段路由到正确方法。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    while g.phase == "night":
        g.advance()
    assert g.phase == "day"
    g.advance()
    assert g.phase == "nominations" and g.stage == "ask"


def test_nominate_checks_phase():
    """nominate() 在错误阶段抛异常。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    players = list(g.seated())
    with pytest.raises(GameError, match="现在没有轮到你提名"):
        g.nominate(players[0].id, players[1].id)


def test_nomination_questions_only_allow_asked_player():
    """提名询问期间，只有 g.asked() 返回的玩家可以提名或放弃。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    first, second = g.seated()[:2]
    assert g.asked() == first.id
    with pytest.raises(GameError, match="现在没有轮到你提名"):
        g.nominate(second.id, first.id)
    with pytest.raises(GameError, match="现在没有轮到你"):
        g.pass_nomination(second.id)
    g.pass_nomination(first.id)
    assert g.asked() == second.id


def test_nominate_checks_living():
    """nominate() 禁止死亡玩家提名。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    players[0].alive = False
    with pytest.raises(GameError, match="死去的玩家不能提名"):
        g.nominate(players[0].id, players[1].id)


def test_nominate_allows_dead_nominee():
    """官方提名规则允许已死亡玩家被提名；只有发起提名者必须存活。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    players[1].alive = False
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    assert g.phase == "defense"
    assert g.current_nom["nominee"] == players[1].id


def test_nominate_checks_once_per_day():
    """每名玩家每天只能提名一次；重复提名在继续询问前就会被拒绝。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    with pytest.raises(GameError, match="你今天已经提过名了"):
        g.nominate(players[0].id, players[2].id)


def test_nominate_checks_once_per_target():
    """每名玩家每天只能被提名一次；后续被问到的玩家不能重复提名同一目标。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    g.pass_nomination(players[1].id)
    assert g.asked() == players[2].id
    with pytest.raises(GameError, match="已经被提过名了"):
        g.nominate(players[2].id, players[1].id)


def test_vote_checks_phase():
    """vote() 在错误阶段抛异常。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    with pytest.raises(GameError, match="现在没有投票"):
        g.vote(players[0].id, True)


def test_ghost_vote_consumed():
    """鬼魂弃权不消耗机会，只有实际统计的赞成票会消耗。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    players[2].alive = False
    assert players[2].ghost_vote
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.start_vote()
    vote_out_nomination(g, yes=False)
    assert players[2].ghost_vote, "鬼魂弃权不应消耗投票机会"

    g.dawn()
    g.open_nominations()
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.start_vote()
    g.vote(players[2].id, True)
    for p in players:
        if g.phase == "vote" and g.can_vote(p) and p.id not in g.current_nom["votes"]:
            g.vote(p.id, False)
    assert g.phase == "night", "最后一名可投票玩家应自动关票"
    assert not players[2].ghost_vote

    g.dawn()
    g.open_nominations()
    g.pass_nomination(players[0].id)
    g.pass_nomination(players[1].id)
    assert g.asked() == players[3].id
    g.nominate(players[3].id, players[4].id)
    finish_nomination_questions(g)
    g.start_vote()
    with pytest.raises(GameError, match="你已经用过鬼魂投票了"):
        g.vote(players[2].id, True)


def test_check_win_good_wins():
    """无恶魔存活时善良获胜。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    # 杀死所有恶魔
    for p in g.seated():
        if g.edition.type_of(p.role) == "demon":
            p.alive = False
    assert g._check_win()
    assert g.winner == "good"


def test_check_win_evil_wins():
    """仅剩 2 名玩家且恶魔存活时邪恶获胜。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    # 杀死 5 名玩家，留 1 恶魔 + 1 善良
    alive = [p for p in g.seated() if p.alive]
    demon = next(p for p in alive if g.edition.type_of(p.role) == "demon")
    others = [p for p in alive if p is not demon]
    for p in others[:5]:
        p.alive = False
    assert g._check_win()
    assert g.winner == "evil"


def test_check_win_continues():
    """游戏未结束时 _check_win() 返回 False。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    assert not g._check_win()
    assert g.winner is None


def test_votes_needed_calculation():
    """votes_needed() 计算正确：存活玩家数的一半向上取整。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    # 7 名玩家全部存活，需要 4 票
    assert g.votes_needed() == 4
    # 杀死 1 名，剩 6 名，需要 3 票
    list(g.seated())[0].alive = False
    assert g.votes_needed() == 3


def test_end_day_executes_block():
    """全票通过后，最后一名玩家投票会自动结算处决并进入下一夜。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    players = list(g.seated())
    g.nominate(players[0].id, players[1].id)
    finish_nomination_questions(g)
    g.start_vote()
    vote_out_nomination(g)
    assert g.phase == "night"
    assert g.executed_today == players[1].id


def test_end_day_no_execution():
    """end_day() 在无 block 时宣布无人处决。"""
    g = rigged(["imp", "poisoner", "chef", "empath", "washerwoman", "monk", "soldier"], "tb")
    g.dawn()
    g.open_nominations()
    g.end_day(skip_block=True)
    assert g.executed_today is None
