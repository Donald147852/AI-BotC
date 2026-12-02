"""Text files must name their encoding: Windows defaults to cp1252, not UTF-8."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALL = re.compile(r"\.(read_text|write_text)\(([^()]|\([^()]*\))*\)|(?<![.\w])open\(([^()]|\([^()]*\))*\)")


def test_text_io_names_encoding():
    bad = []
    for f in [*ROOT.glob("src/**/*.py"), *ROOT.glob("scripts/*.py"), *ROOT.glob("tests/*.py")]:
        for m in CALL.finditer(f.read_text(encoding="utf-8")):
            call = m.group(0)
            if "urlopen" in call or "encoding=" in call or re.search(r"['\"][rwa]?b['\"]", call):
                continue
            bad.append(f"{f.relative_to(ROOT)}: {call[:60]}")
    assert not bad, "text I/O without encoding=:\n" + "\n".join(bad)


def test_wiki_data_loads_as_utf8():
    from botc_automod.editions import EDITIONS

    for e in EDITIONS.values():
        assert all(r.ability for r in e.roles.values()), e.id


def test_unreachable_filters_out_addresses_a_phone_cannot_open():
    from botc_automod import _unreachable

    for ip in ("127.0.0.1", "0.0.0.0", "169.254.12.5", "198.18.0.1", "198.19.7.7", "100.64.0.1", "100.127.9.9", "not-an-ip"):
        assert _unreachable(ip), ip


def test_reachable_addresses_survive_the_filter():
    from botc_automod import _unreachable

    for ip in ("192.168.1.29", "10.0.0.5", "172.16.9.9", "172.31.255.1", "198.17.0.1", "100.63.0.1", "100.128.0.1"):
        assert not _unreachable(ip), ip


def test_lan_candidates_put_the_adapter_with_a_gateway_first(monkeypatch):
    """A VPN/TUN adapter owning the default route must not win the guess."""
    from botc_automod import lan_candidates

    monkeypatch.setattr("botc_automod._gateway_addresses", lambda: ["192.168.1.29"])
    monkeypatch.setattr("socket.gethostbyname_ex",
                        lambda name: (name, [], ["192.168.94.1", "198.18.0.1", "192.168.1.29", "172.22.0.1"]))
    assert lan_candidates() == ["192.168.1.29", "172.22.0.1", "192.168.94.1"]


def test_lan_candidates_drop_loopback_and_link_local(monkeypatch):
    from botc_automod import lan_candidates

    monkeypatch.setattr("botc_automod._gateway_addresses", lambda: [])
    monkeypatch.setattr("socket.gethostbyname_ex", lambda name: (name, [], ["127.0.0.1", "169.254.4.4", "10.0.0.5"]))
    assert lan_candidates() == ["10.0.0.5"]


def test_gateway_addresses_are_only_ever_reachable_ones():
    """Reads the real adapter table on Windows: the struct offsets must be right,
    or this returns garbage rather than an address."""
    from botc_automod import _gateway_addresses, _unreachable

    found = _gateway_addresses()
    assert isinstance(found, list)
    assert not [ip for ip in found if _unreachable(ip)], found


def test_lan_address_falls_back_when_the_udp_answer_is_a_tunnel(monkeypatch):
    from botc_automod import lan_address

    monkeypatch.setattr("botc_automod._udp_address", lambda: "198.18.0.1")
    monkeypatch.setattr("botc_automod.lan_candidates", lambda: ["192.168.1.29"])
    assert lan_address() == "192.168.1.29"


def test_lan_address_keeps_the_udp_answer_when_a_phone_could_open_it(monkeypatch):
    from botc_automod import lan_address

    monkeypatch.setattr("botc_automod._udp_address", lambda: "192.168.1.29")
    monkeypatch.setattr("botc_automod.lan_candidates", lambda: ["10.0.0.7"])
    assert lan_address() == "192.168.1.29"


def test_lan_address_with_nothing_usable_falls_back_to_loopback(monkeypatch):
    from botc_automod import lan_address

    monkeypatch.setattr("botc_automod._udp_address", lambda: "")
    monkeypatch.setattr("botc_automod.lan_candidates", lambda: [])
    assert lan_address() == "127.0.0.1"


def test_qr_survives_a_gbk_stdout():
    """Windows 上把输出重定向到文件/管道时，stdout 编码是 GBK，画二维码会把服务器
    崩在启动前（UnicodeEncodeError: 'gbk' codec can't encode '\u2588'）。
    交互式窗口有 chcp 65001 护着，所以只有非交互时才炸——正是脚本和日志的场景。"""
    import io
    import sys

    from botc_automod import print_qr

    buf = io.BytesIO()
    old = sys.stdout
    # 复现崩溃现场。包装器要一直持有引用：它被回收时会顺手关掉底层 buf，
    # 那时候再 getvalue 就是「I/O operation on closed file」，假的失败。
    w = io.TextIOWrapper(buf, encoding="gbk")
    sys.stdout = w
    try:
        print_qr("http://192.168.1.5:8000/")             # 不许抛
        w.flush()          # TextIOWrapper 有缓冲，不刷就读不到（真实 stdout 会正常刷）
        out = buf.getvalue()
    finally:
        sys.stdout = old
    assert out, "GBK 输出下也该留下点什么：二维码本身，或那句退化提示"
