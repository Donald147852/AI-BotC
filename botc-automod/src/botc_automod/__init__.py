"""botc-automod: a self-hosted, automated storyteller for Blood on the Clocktower."""

import argparse
import os
import socket
import sys


def _unreachable(ip: str) -> bool:
    """True for an address no phone on this network could ever open."""
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() and p != "" for p in parts):
        return True
    a, b = int(parts[0]), int(parts[1])
    if a in (0, 127):                                    # "this host" and loopback
        return True
    if (a, b) == (169, 254):                             # link-local, no route off the box
        return True
    if (a, b) in ((198, 18), (198, 19)):                  # benchmark range: where TUN adapters live
        return True
    return a == 100 and 64 <= b <= 127                    # carrier-grade NAT


def _udp_address() -> str:
    """The source address this machine would use for the internet ("" if it cannot tell)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def _gateway_addresses() -> list[str]:
    """Addresses of the adapters that carry a default gateway (Windows; [] elsewhere).

    A gateway is what tells a real network card from a virtual one: VMware,
    Hyper-V and VPN tunnels sit on the host only and have no gateway, while the
    Wi-Fi or Ethernet card the phones share a router with always does. Their
    address ranges are no use as a tell - those are whatever the user set.
    """
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class AddrString(ctypes.Structure):
        _fields_ = [("Next", ctypes.c_void_p), ("IpAddress", ctypes.c_char * 16),
                    ("IpMask", ctypes.c_char * 16), ("Context", wintypes.DWORD)]

    class AdapterInfo(ctypes.Structure):
        # Layout of IP_ADAPTER_INFO; the trailing lease fields are never read but
        # must be declared so the struct is the size GetAdaptersInfo writes.
        _fields_ = [("Next", ctypes.c_void_p), ("ComboIndex", wintypes.DWORD),
                    ("AdapterName", ctypes.c_char * 260), ("Description", ctypes.c_char * 132),
                    ("AddressLength", wintypes.UINT), ("Address", ctypes.c_byte * 8),
                    ("Index", wintypes.DWORD), ("Type", wintypes.UINT), ("DhcpEnabled", wintypes.UINT),
                    ("CurrentIpAddress", ctypes.c_void_p),
                    ("IpAddressList", AddrString), ("GatewayList", AddrString), ("DhcpServer", AddrString),
                    ("HaveWins", wintypes.BOOL),
                    ("PrimaryWinsServer", AddrString), ("SecondaryWinsServer", AddrString),
                    ("LeaseObtained", ctypes.c_long), ("LeaseExpires", ctypes.c_long)]

    def chain(head, cls):
        while head:
            node = ctypes.cast(head, ctypes.POINTER(cls)).contents
            yield node
            head = node.Next

    get = ctypes.windll.iphlpapi.GetAdaptersInfo
    size = wintypes.ULONG(0)
    if get(None, ctypes.byref(size)) not in (0, 111) or not size.value:  # 111: buffer too small
        return []
    buf = ctypes.create_string_buffer(size.value)
    if get(ctypes.byref(buf), ctypes.byref(size)) != 0:
        return []
    out = []
    for adapter in chain(ctypes.cast(buf, ctypes.c_void_p), AdapterInfo):
        gateway = adapter.GatewayList.IpAddress.decode("ascii", "ignore")
        if not gateway or gateway == "0.0.0.0":
            continue
        addr = adapter.IpAddressList
        while True:
            ip = addr.IpAddress.decode("ascii", "ignore")
            if not _unreachable(ip):
                out.append(ip)
            if not addr.Next:
                break
            addr = ctypes.cast(addr.Next, ctypes.POINTER(AddrString)).contents
    return out


def lan_candidates() -> list[str]:
    """Every address a phone could open, best guess first. No packet is sent."""
    try:
        found = set(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        found = set()
    found = {ip for ip in found if not _unreachable(ip)}
    gated = _gateway_addresses()
    return gated + sorted(found - set(gated))


def lan_address() -> str:
    """Best guess at this machine's LAN address (no packet is sent).

    The UDP trick answers "which source address would I use for the internet",
    which is wrong when a VPN/TUN adapter owns the default route: it hands back
    the tunnel's address, and phones cannot reach it. So that answer is only
    trusted when a phone could open it; otherwise the address of the adapter
    that has a gateway, and failing that any address of this machine, is used.
    """
    guess = _udp_address()
    if guess and not _unreachable(guess):
        return guess
    best = lan_candidates()
    return best[0] if best else (guess or "127.0.0.1")


def setup_artist(force: bool, data_dir):
    """Settle the Artist's language model: ask on first run (or --setup), then build and test it."""
    import sys
    import time

    from .artist import config
    from .artist.query import Seat, World
    from .artist.translate import OpenAITranslator, make_translator

    cfg = config.load()
    interactive = sys.stdin.isatty() and not __import__("os").environ.get("BOTC_ARTIST")
    if (force or not cfg) and interactive:
        cfg = config.wizard()
        config.save(cfg)
    cfg = cfg or {"kind": "none"}
    print(f"  艺术家提问：{config.describe(cfg)}（用 --setup 修改）")
    if cfg.get("kind", "none") == "none":
        return None
    try:
        if cfg["kind"] == "packaged":
            from .artist.runtime import LocalServer

            server = LocalServer(data_dir / "llm", cfg.get("model", ""))
            server.start()
            # Plain decoding: forcing the schema makes the fine-tuned model guess instead of refusing.
            translator = OpenAITranslator(server.url, "packaged", compact=True, use_schema=False)
        else:
            translator = make_translator(cfg)
        world = World([Seat(n, "chef", "townsfolk", "good", True, False) for n in ("Ann", "Ben", "Cat", "Dan", "Eve")],
                      {"chef": ("Chef", "townsfolk"), "imp": ("Imp", "demon")})
        start = time.time()
        q, raw = translator.translate(world, "Ann", "Is Ben evil?")
        if not q or q.get("op") != "is_team":
            raise RuntimeError(f"自检问题返回的结果不对：{raw[:120]!r}")
        print(f"  艺术家模型自检通过，耗时 {time.time() - start:.1f} 秒。")
        return translator
    except Exception as e:  # never block the game on the Artist
        print(f"  艺术家模型不可用（{e}）。自动对局中将不包含艺术家。")
        return None


def setup_chat(force: bool, data_dir, artist=None):
    """确定 Agent 发言与说书人闲聊使用的聊天模型：首次运行或 --setup 时询问，然后启动并自检。

    没有本地聊天模型时，可以使用支持聊天的艺术家模型（Ollama 或云端）。
    """
    import os
    import sys
    import time

    from .artist import config
    from .artist.translate import local_chat

    cfg = config.load_chat()
    interactive = sys.stdin.isatty() and not os.environ.get("BOTC_CHAT") and not os.environ.get("BOTC_ARTIST")
    if (force or not cfg) and interactive:
        cfg = config.wizard_chat(config.load() or {"kind": "none"})
        config.save(cfg, "chat")
    fallback = artist if artist is not None and artist.can_chat else None
    if (cfg or {}).get("kind") != "packaged":
        print(f"  Agent 发言：{'艺术家模型' if fallback else '固定台词（无聊天模型）'}（用 --setup 修改）")
        return fallback
    print(f"  Agent 发言：{config.describe_chat(cfg)}（用 --setup 修改）")
    try:
        from .artist.runtime import LocalServer

        server = LocalServer.chat(data_dir / "llm")
        server.start(timeout=180)
        talker = local_chat(server.url)
        start = time.time()
        if not talker.chat("Reply with one short sentence.", "Say hello to the town."):
            raise RuntimeError("自检消息返回为空")
        print(f"  聊天模型自检通过，耗时 {time.time() - start:.1f} 秒。")
        return talker
    except Exception as e:  # never block the game on the chat model
        print(f"  聊天模型不可用（{e}）。Agent 将使用固定台词。")
        return fallback


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser(description="运行《血染钟楼》自动说书人服务器。")
    ap.add_argument("--host", default="0.0.0.0", help="监听地址（默认全部网卡）")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-qr", action="store_true", help="不打印加入游戏的二维码")
    ap.add_argument("--setup", action="store_true", help="重新选择回答艺术家提问、以及替 Agent 发言的模型")
    args = ap.parse_args()

    from . import server

    server.ARTIST = setup_artist(args.setup, server.DATA)
    server.CHAT = setup_chat(args.setup, server.DATA, server.ARTIST)
    url = public_url(args.port)
    print(f"\n  botc-automod 已启动。玩家扫码加入，或打开 {url}\n  （手机必须与这台电脑在同一个网络下）\n")
    if not args.no_qr:
        print_qr(url)
    uvicorn.run(server.app, host=args.host, port=args.port, log_level="warning")


def print_qr(url: str) -> None:
    """画出加入用的二维码。

    Windows 上把输出重定向到文件或管道时（脚本、日志、CI 都这么干），stdout 的编码是
    ANSI 代码页（中文系统是 GBK），画不了 ▄▀█ 这些方块，会直接 UnicodeEncodeError 把
    服务器崩在启动前——服务根本没起来，而日志里只看得到一行 traceback。交互式窗口因为
    start-botc.bat 做了 chcp 65001 才没事，所以这个坑只在「非交互」时出现。

    先按 UTF-8 重配；重配不动的（管道那头不吃 UTF-8）就退化成只给地址。二维码可以没有，
    服务不能没有。
    """
    import segno
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        segno.make(url, error="l").terminal(compact=True)
    except (UnicodeError, OSError, ValueError, AttributeError):
        print("  （当前输出画不出二维码，用上面的地址加入即可）")
    print()


def public_url(port: int) -> str:
    """The address players open. BOTC_PUBLIC_URL overrides it (Docker, reverse proxies)."""
    if os.environ.get("BOTC_PUBLIC_URL"):
        return os.environ["BOTC_PUBLIC_URL"]
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        print("  正在容器中运行：请把 BOTC_PUBLIC_URL 设为 http://<本机局域网地址>:<端口>/，"
              "这样二维码才会把玩家带到正确的地址。")
    return f"http://{lan_address()}:{port}/"
