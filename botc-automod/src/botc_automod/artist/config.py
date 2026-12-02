"""Where the Artist's language model comes from: saved settings and the first-run questions.

Settings live in a JSON file in the user's config folder (chmod 600, since
it may hold an API key). Environment variables override the file, which
suits Docker:

    BOTC_ARTIST        none | packaged | ollama | anthropic | openai | gemini | openrouter | stepfun | custom
    BOTC_ARTIST_URL    server address (ollama, custom, packaged)
    BOTC_ARTIST_MODEL  model name
    BOTC_ARTIST_KEY    API key (cloud)
    BOTC_CHAT          none | packaged：供 Agent 发言和说书人闲聊使用的小型本地聊天模型
"""

from __future__ import annotations

import getpass
import json
import os
import sys
import urllib.request
from pathlib import Path

PROVIDERS = [
    ("anthropic", "Anthropic (Claude)", "claude-opus-5"),
    ("openai", "OpenAI", "gpt-5-mini"),
    ("gemini", "Google Gemini", "gemini-2.5-flash"),
    ("openrouter", "OpenRouter", "qwen/qwen3-8b"),
    ("stepfun", "StepFun", "step-3.7-flash"),
    ("custom", "另一个兼容 OpenAI 接口的服务器", ""),
]


def config_dir() -> Path:
    # XDG_CONFIG_HOME 是显式设置的隔离目录（android._env() 和测试都用它把配置
    # 逼到 data_dir 下），必须在所有平台上优先。原来只有 Linux 分支认它，
    # macOS/Windows 上硬编码 Application Support，于是 get_artist(data_dir)
    # 收了 data_dir 却读真机全局配置：手机入口改模型读写的是 Mac 共享配置，
    # 测试也被开发机上的存档带红。
    if os.environ.get("XDG_CONFIG_HOME"):
        return Path(os.environ["XDG_CONFIG_HOME"]) / "botc-automod"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".config"
    return base / "botc-automod"


def config_file() -> Path:
    return config_dir() / "config.json"


def load() -> dict:
    """The Artist settings: environment first, then the saved file, else none."""
    if os.environ.get("BOTC_ARTIST"):
        return {"kind": os.environ["BOTC_ARTIST"], "url": os.environ.get("BOTC_ARTIST_URL", ""),
                "model": os.environ.get("BOTC_ARTIST_MODEL", ""), "api_key": os.environ.get("BOTC_ARTIST_KEY", "")}
    try:
        return json.loads(config_file().read_text(encoding="utf-8")).get("artist", {"kind": "none"})
    except (OSError, ValueError):
        return {}


def load_chat() -> dict:
    """The chat model settings ({"kind": "none" | "packaged"}), or {} if never asked."""
    if os.environ.get("BOTC_CHAT"):
        return {"kind": os.environ["BOTC_CHAT"]}
    try:
        return json.loads(config_file().read_text(encoding="utf-8")).get("chat", {})
    except (OSError, ValueError):
        return {}


def save(artist: dict, key: str = "artist") -> None:
    f = config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[key] = artist
    f.write_text(json.dumps(data, indent=1), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass


def describe(cfg: dict) -> str:
    kind = cfg.get("kind", "none")
    if kind == "none" or not kind:
        return "不使用模型（自动对局中将不包含艺术家）"
    if kind == "packaged":
        return "内置本地模型"
    if kind == "ollama":
        return f"Ollama 模型 {cfg.get('model')}，地址 {cfg.get('url')}"
    name = dict((k, n) for k, n, _ in PROVIDERS).get(kind, kind)
    return f"{name}，模型 {cfg.get('model') or '默认'}"


def describe_chat(cfg: dict) -> str:
    return "本地聊天模型（Qwen3 1.7B）" if cfg.get("kind") == "packaged" else "关闭"


# Questions ------------------------------------------------------------------------

def ask(prompt: str, choices: list[str] | None = None, default: str = "") -> str:
    while True:
        shown = f" [{default}]" if default else ""
        try:
            ans = input(f"{prompt}{shown}: ").strip() or default
        except EOFError:
            # No stdin to answer on (background run, service, piped): take the
            # default rather than dying on the first start.
            print(f"  （无法读取输入，使用默认值 {default!r}）")
            return default
        if not choices or ans in choices:
            return ans
        print(f"  请输入以下之一：{'，'.join(choices)}")


def ollama_models(url: str) -> list[str]:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=5) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except (OSError, ValueError):
        return []


def wizard() -> dict:
    """Ask how the automated storyteller should answer the Artist. Returns the settings."""
    print("""
艺术家可以向说书人提出一个是非问题。自动说书人需要一个语言模型来理解问题。
（答案由游戏引擎而不是模型决定，所以模型无法说谎。）

  1  不使用模型——自动对局中将不包含艺术家
  2  本地模型——运行在这台电脑或你自己的网络上
  3  云端模型——在线 AI 服务（需要 API key）""")
    choice = ask("请选择", ["1", "2", "3"], "1")
    if choice == "1":
        return {"kind": "none"}
    if choice == "2":
        print("""
  a  botc-automod 内置模型（下载一次，之后就在本机 CPU 上运行）
  b  你已经在运行的 Ollama 服务器""")
        if ask("请选择", ["a", "b"], "a") == "a":
            return {"kind": "packaged"}
        url = ask("Ollama 地址", default="http://localhost:11434")
        models = ollama_models(url)
        if models:
            print("  该服务器上的模型：")
            for i, m in enumerate(models, 1):
                print(f"   {i:2}  {m}")
            pick = ask("模型序号或名称", default="1")
            model = models[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(models) else pick
        else:
            print("  （无法列出该服务器上的模型，请直接输入模型名称。）")
            model = ask("模型名称", default="qwen3:4b")
        return {"kind": "ollama", "url": url, "model": model}
    print()
    for i, (_, name, _) in enumerate(PROVIDERS, 1):
        print(f"  {i}  {name}")
    k, name, default_model = PROVIDERS[int(ask("服务商", [str(i) for i in range(1, len(PROVIDERS) + 1)], "1")) - 1]
    cfg = {"kind": k}
    if k == "custom":
        cfg["url"] = ask("服务器地址（以 /v1 结尾）", default="http://localhost:1234/v1")
    key = getpass.getpass(f"{name} 的 API key（输入时不显示；留空则使用环境变量）：").strip()
    cfg["api_key"] = key
    cfg["model"] = ask("模型", default=default_model)
    return cfg


def wizard_chat(artist: dict) -> dict:
    """Ask whether to run the small chat model. Not needed when the Artist's model can chat."""
    if artist.get("kind") not in ("none", "packaged", None, ""):
        return {"kind": "none"}
    print("""
Agent（电脑玩家）和说书人助手可以用一个小聊天模型，用自己的话发言。
不用它的话，Agent 只会说固定台词。

  1  不使用聊天模型
  2  本地聊天模型（Qwen3 1.7B：下载一次，1.1 GB；与艺术家模型一起在本机
     CPU 上运行，约需 2.5 GB 内存）""")
    return {"kind": "packaged" if ask("请选择", ["1", "2"], "1") == "2" else "none"}
