"""The Android app's Python entry points, run on a desktop in the same mode (h11 + wsproto)."""

import json
import socket
import urllib.request
from pathlib import Path

from botc_automod import android


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_start_serve_stop(tmp_path):
    port = free_port()
    url = android.start(str(tmp_path / "data"), port, f"http://192.168.43.1:{port}/", str(tmp_path / "nolibs"))
    try:
        assert url == f"http://192.168.43.1:{port}/" and android.running()
        info = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=5))
        assert info["join_url"] == url
        assert android.qr_png(url)[:4] == b"\x89PNG"
    finally:
        android.stop()
    assert not android.running()


def test_artist_settings_round_trip(tmp_path):
    d = str(tmp_path / "data")
    assert json.loads(android.get_artist(d))["kind"] == "none"
    android.set_artist(d, json.dumps({"kind": "ollama", "url": "http://h:11434", "model": "m"}))
    got = json.loads(android.get_artist(d))
    assert got == {"kind": "ollama", "url": "http://h:11434", "model": "m", "has_key": False}


def test_env_isolation_reaches_artist_config(tmp_path):
    """_env() 设的 XDG_CONFIG_HOME 必须在所有平台上优先。

    原来 config_dir() 只在 Linux 分支认 XDG_CONFIG_HOME，macOS/Windows 上硬编码
    ~/Library/Application Support/botc-automod —— 于是 get_artist(data_dir) 收了
    data_dir 参数却读真机全局配置：手机上改模型读写的是 Mac 的共享配置，
    测试也无法 hermetic（本机 config.json 里有 stepfun 就把测试带红）。
    """
    from botc_automod.artist import config

    d = str(tmp_path / "data")
    android._env(d)
    inside = config.config_dir()
    assert inside == Path(tmp_path / "data" / "config" / "botc-automod"), (
        f"artist 配置没被隔离到 data_dir 下，而是落在 {inside}")
    # 隔离目录里没有存档 → 必须回落到 none，而不是真机配置
    assert config.load() == {} or config.load().get("kind") == "none"
