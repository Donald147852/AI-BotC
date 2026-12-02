"""Keep every test out of the real data folder.

`server.DATA` is resolved from BOTC_DATA (or the home folder) at import time,
so any test that reaches the server writes there. test_agents calls
`server.agent_speak`, which saves the game: a plain `pytest` run left
`games/running/TEST.md` and `karma.json` in
`~/.local/share/botc-automod`, where TEST.md then showed up in the Archive of
every real game on that machine. test_server_live already isolated DATA by
hand; this does it for all of them, present and future.
"""
import pytest


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    from botc_automod import server

    data = tmp_path / "botc-data"
    monkeypatch.setattr(server, "DATA", data)
    return data
