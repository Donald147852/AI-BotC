"""Artist settings and translator backends, against a local stand-in server."""

import http.server
import json
import os
import threading

import pytest

from botc_automod.artist import config, translate
from botc_automod.artist.query import Seat, World
from botc_automod.artist.translate import (OllamaTranslator, OpenAITranslator, extract_json, make_translator,
                                           user_message, wrapped_schema)

WORLD = World([Seat(n, "chef", "townsfolk", "good", True, False) for n in ("Ann", "Ben", "Cat", "Dan", "Eve")],
              {"chef": ("Chef", "townsfolk"), "imp": ("Imp", "demon")})
REPLY = {"query": {"op": "is_team", "player": "Ben", "team": "evil"}}


class Stub(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Stub.seen.append((self.path, body, self.headers.get("Authorization")))
        text = json.dumps(REPLY)
        if self.path.endswith("/api/chat"):
            out = {"message": {"content": text}}
        else:
            out = {"choices": [{"message": {"content": "```json\n" + text + "\n```"}}]}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def stub():
    srv = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_ollama_backend(stub):
    q, _ = OllamaTranslator(stub, "tiny").translate(WORLD, "Ann", "Is Ben evil?")
    assert q == REPLY["query"]
    path, body, _ = Stub.seen[-1]
    assert path == "/api/chat" and body["format"]["type"] == "object" and body["options"]["temperature"] == 0


def test_openai_backend_sends_key_and_schema(stub):
    q, _ = OpenAITranslator(stub + "/v1", "m", api_key="sk-test").translate(WORLD, "Ann", "Is Ben evil?")
    assert q == REPLY["query"]
    path, body, auth = Stub.seen[-1]
    assert path == "/v1/chat/completions" and auth == "Bearer sk-test"
    assert body["response_format"]["type"] == "json_schema"


def test_invalid_model_output_means_ask_again(stub):
    global REPLY
    old, REPLY = REPLY, {"query": {"op": "is_team", "player": "Zed", "team": "evil"}}
    try:
        q, _ = OllamaTranslator(stub, "tiny").translate(WORLD, "Ann", "Is Zed evil?")
        assert q is None
    finally:
        REPLY = old


def test_prompt_lists_players_in_order_and_characters():
    m = user_message(WORLD, "Ann", "hi")
    assert "Players (clockwise): Ann, Ben, Cat, Dan, Eve" in m and "imp=Imp" in m and m.endswith("Question: hi")
    assert wrapped_schema(WORLD)["required"] == ["query"]


def test_extract_json_unwraps_query():
    assert extract_json('noise {"query": {"op": "unanswerable"}} more') == {"query": {"op": "unanswerable"}}


def test_config_env_overrides_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(config.sys, "platform", "linux")
    config.save({"kind": "ollama", "url": "http://x:11434", "model": "a"})
    assert config.load()["kind"] == "ollama"
    if os.name == "posix":  # Windows has no group/other permission bits to check
        assert (config.config_file().stat().st_mode & 0o777) == 0o600
    monkeypatch.setenv("BOTC_ARTIST", "openai")
    monkeypatch.setenv("BOTC_ARTIST_KEY", "k")
    assert config.load() == {"kind": "openai", "url": "", "model": "", "api_key": "k"}


def test_ask_takes_the_default_when_stdin_is_gone():
    """A background run or a service has no stdin: the first start must not die."""
    import builtins

    def no_stdin(prompt=""):
        raise EOFError

    real = builtins.input
    builtins.input = no_stdin
    try:
        assert config.ask("请选择", ["1", "2", "3"], "1") == "1"
    finally:
        builtins.input = real


def test_make_translator_kinds():
    assert make_translator({"kind": "none"}) is None
    t = make_translator({"kind": "gemini", "api_key": "k"})
    assert isinstance(t, OpenAITranslator) and "generativelanguage" in t.base
    t = make_translator({"kind": "ollama", "url": "http://h:11434/", "model": "m"})
    assert isinstance(t, OllamaTranslator) and t.url == "http://h:11434"


def test_stepfun_provider_defaults():
    """StepFun 是云端服务商：填 kind 就能用，base/model/api_key 都有默认值。

    默认模型是 step-3.7-flash 而不是 step-5-preview：实测（step_plan 端点 +
    完整 SYSTEM_FULL + 25 角色）step-5-preview 在 max_tokens 300/600/1200/2000/4000
    全部返回空 content + finish_reason=length，重试也救不回来，艺术家核心活儿直接
    干不了；step-3.7-flash 在原始的 300 预算下就稳定出 JSON。
    can_chat 必须为真——自动说书人和 Agent 的自由发言复用它，若为假就会
    退化成固定台词，等于这个云模型只够艺术家问问题。
    """
    t = make_translator({"kind": "stepfun", "api_key": "k"})
    assert isinstance(t, OpenAITranslator)
    assert t.base == "https://api.stepfun.com/v1"
    assert t.model == "step-3.7-flash"
    assert t.key == "k"
    assert t.can_chat


def test_stepfun_provider_accepts_model_and_url_overrides():
    t = make_translator({"kind": "stepfun", "model": "step-5-preview", "url": "http://h:1/v1"})
    assert isinstance(t, OpenAITranslator)
    assert t.model == "step-5-preview" and t.base == "http://h:1/v1"


def _truncated_then_answer(monkeypatch, first, second, method="translate"):
    """第一次回复被思考吃光（空 + length），第二次正常。返回记录 max_tokens 的列表。"""
    seen = []

    def fake_post(url, body, headers=None, timeout=60):
        seen.append(body["max_tokens"])
        out = first if len(seen) == 1 else second
        return out
    monkeypatch.setattr(translate, "_post", fake_post)
    return seen


def test_truncated_thinking_retries_with_a_bigger_budget(monkeypatch):
    """StepFun 的 flash 是推理模型：会把整个 max_tokens 花在思考上，返回空 +
    finish_reason=length。只按现在的 300 预算发一次，艺术家每次都问不出问题，
    夜里那一栏看着就像坏了。必须加大预算重试一次。

    这条判据的判别力在于：不重试就会走到 validate(None) 返回 None，
    translate() 仍返回 (None, raw)，测试红；而正确实现返回真查询，测试绿。
    """
    seen = _truncated_then_answer(
        monkeypatch,
        {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]},
        {"choices": [{"message": {"content": '{"query":{"op":"unanswerable"}}'},
                      "finish_reason": "stop"}]})
    q, _ = OpenAITranslator("http://h/v1", "step-3.7-flash").translate(WORLD, "Ann", "who is the demon?")
    assert q == {"op": "unanswerable"}
    assert seen == [300, 1200], f"预算没有按预期重试：{seen}"


def test_chat_retries_when_thinking_ate_the_budget(monkeypatch):
    """自由发言走同一条路：max_tokens 只有 200，更容易被思考吃光。
    说书人助手静默比答错更难看，所以这里也要重试。"""
    seen = _truncated_then_answer(
        monkeypatch,
        {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]},
        {"choices": [{"message": {"content": "调查员每晚可以查看一名玩家的角色。"},
                      "finish_reason": "stop"}]})
    t = OpenAITranslator("http://h/v1", "step-3.7-flash")
    assert t.chat("sys", "hi") == "调查员每晚可以查看一名玩家的角色。"
    assert seen == [200, 800], f"预算没有按预期重试：{seen}"


def test_complete_answer_is_not_retried(monkeypatch):
    """反面：正常答完就一条请求。少了这条，重试会在每次调用上都翻倍计费。"""
    seen = []

    def fake_post(url, body, headers=None, timeout=60):
        seen.append(body["max_tokens"])
        return {"choices": [{"message": {"content": '{"query":{"op":"unanswerable"}}'},
                            "finish_reason": "stop"}]}
    monkeypatch.setattr(translate, "_post", fake_post)
    q, _ = OpenAITranslator("http://h/v1", "m").translate(WORLD, "Ann", "who is the demon?")
    assert q == {"op": "unanswerable"}
    assert seen == [300]


def test_truncation_retry_keeps_the_schema(monkeypatch):
    """重试必须仍带 response_format，且沿用「这个服务商不收 schema」的降级决定。

    不带 schema 重试，等于把已经发现的降级状态丢掉，第二次又会被 400 打回来。
    """
    seen = []

    def fake_post(url, body, headers=None, timeout=60):
        seen.append(body.get("response_format", {}).get("type"))
        if len(seen) == 1:
            return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        return {"choices": [{"message": {"content": '{"query":{"op":"unanswerable"}}'},
                            "finish_reason": "stop"}]}
    monkeypatch.setattr(translate, "_post", fake_post)
    q, _ = OpenAITranslator("http://h/v1", "m").translate(WORLD, "Ann", "who is the demon?")
    assert q == {"op": "unanswerable"}
    assert seen == ["json_schema", "json_schema"], f"重试丢了 schema：{seen}"


def test_chat_settings_and_local_chat(monkeypatch, tmp_path):
    from botc_automod.artist import config, translate

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("BOTC_CHAT", raising=False)
    assert config.load_chat() == {}                       # never asked
    config.save({"kind": "packaged"}, "artist")
    config.save({"kind": "packaged"}, "chat")
    assert config.load()["kind"] == "packaged" and config.load_chat() == {"kind": "packaged"}
    monkeypatch.setenv("BOTC_CHAT", "none")
    assert config.load_chat() == {"kind": "none"}
    sent = {}

    def fake_post(url, body, headers=None, timeout=60):
        sent.update(body)
        return {"choices": [{"message": {"content": "<think>\n\n</think>\n\nHello, town!"}}]}
    monkeypatch.setattr(translate, "_post", fake_post)
    t = translate.local_chat("http://127.0.0.1:8780/v1")
    assert t.can_chat and t.chat("sys", "hi") == "Hello, town!"
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}


def test_chat_retries_when_the_answer_was_cut_mid_sentence(monkeypatch):
    """真实对局实测（tb 10人 房间DRAA）：Basil 的发言是
    「我是图书管理员，昨晚得知Clover和Dorian里有个是」——半句话，句号都没有。

    机理：思考吃掉 200 预算的一部分，内容非空但 finish_reason=length。
    原 _spent_on_thinking 只在「内容全空」时为真，于是这条半句话被原样发进聊天，
    全桌玩家看到一句没说完的claim。重试加大预算后应拿到完整句子。
    """
    seen = _truncated_then_answer(
        monkeypatch,
        {"choices": [{"message": {"content": "我是图书管理员，昨晚得知Clover和Dorian里有个是"},
                      "finish_reason": "length"}]},
        {"choices": [{"message": {"content": "我是图书管理员，昨晚得知Clover和Dorian里有个是洗衣妇。"},
                      "finish_reason": "stop"}]})
    t = OpenAITranslator("http://h/v1", "step-3.7-flash")
    got = t.chat("sys", "hi")
    assert got == "我是图书管理员，昨晚得知Clover和Dorian里有个是洗衣妇。", \
        f"半句话被原样返回给玩家：{got!r}"
    assert seen == [200, 800], f"截断后没有按预期加大预算重试：{seen}"
