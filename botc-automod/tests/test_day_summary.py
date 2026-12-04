"""上一轮白天摘要：夜晚城镇页要能回看提名、投票和处决结果。"""

from test_editions import lobby


def ready_day(n=5):
    game = lobby(n, "tb")
    game.start()
    game.dawn()
    return game


def one_nomination(game, nominee_role="chef"):
    nominator, nominee = game.seated()[:2]
    nominator.role = nominator.shown = "chef"
    nominator.alignment = "good"
    nominee.role = nominee.shown = nominee_role
    nominee.alignment = "good"
    game.open_nominations()
    game.ask_order = [nominator.id]
    game.ask_index = 0
    game.nominate(nominator.id, nominee.id)
    return nominator, nominee


def test_role_counts_are_a_public_setup_snapshot():
    """顶栏显示开局角色构成，中途换角色不能改变这份公共信息。"""
    game = lobby(5, "tb")
    game.start()
    counts = game.role_counts()
    assert counts == {"demon": 1, "minion": 1, "townsfolk": 3, "outsider": 0}
    assert game.estate["role_counts"] == counts

    game.seated()[0].role = "outsider"
    assert game.role_counts() == counts

    # 旧存档没有快照时，从当前已发牌的角色补一份。
    old = lobby(5, "tb")
    old.start()
    old.estate.pop("role_counts")
    assert old.migrate_role_counts()
    assert old.estate["role_counts"] == counts


def test_night_keeps_a_day_with_no_nominations():
    game = ready_day()
    game.open_nominations()
    while game.phase == "nominations":
        game.pass_nomination(game.asked())

    assert game.phase == "night"
    summary = game.estate["last_day"]
    assert summary["day"] == 1
    assert summary["nominations"] == []
    assert summary["votes"] == []
    assert summary["executed"] is None
    assert summary["result"] == "今日无人被处决。"


def test_night_keeps_vote_results():
    game = ready_day()
    one_nomination(game)
    assert game.phase == "defense"
    game.advance()
    assert game.phase == "vote"
    for player in game.seated():
        if player.id not in game.current_nom["votes"]:
            game.vote(player.id, False)

    assert game.phase == "night"
    summary = game.estate["last_day"]
    assert len(summary["nominations"]) == 1
    assert len(summary["votes"]) == 1
    assert summary["votes"][0]["votes"] == 1  # 只有提名者自动投出的赞成票
    assert summary["executed"] is None
    assert summary["result"] == "今日无人被处决。"


def test_virgin_execution_is_recorded_and_old_night_saves_migrate():
    game = ready_day()
    nominator, _ = one_nomination(game, nominee_role="virgin")

    # 贞洁者能力直接结束白天，不经过普通投票。
    assert game.phase == "night"
    summary = game.estate["last_day"]
    assert summary["executed"] == nominator.id
    assert summary["ended_early"] is True
    assert summary["votes"] == []
    assert "立即处决" in summary["result"]

    # 升级前已经进入夜晚的存档没有 last_day，也能从公开日志恢复。
    game.estate.pop("last_day")
    assert game.migrate_last_day()
    restored = game.estate["last_day"]
    assert restored["nominations"] == summary["nominations"]
    assert restored["executed"] == nominator.id
    assert restored["ended_early"] is True
    assert restored["result"] == summary["result"]
