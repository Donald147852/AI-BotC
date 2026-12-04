# AI 玩家主动技能接入统一模型层实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 AI 玩家的夜间结构化任务和白天 `target` / `guesses` 动作通过当前配置的模型决策，模型失败时安全回退到现有启发式。

**Architecture:** 新增纯 `player_ai.py` 负责提示词与严格校验；`agents.py` 增加可选决策请求钩子并保留现有回退；`server.py` 用异步 Task + 全局限流 Semaphore 调用现有 `CHAT.chat()`，不阻塞 ticker。规则引擎仍通过 `submit_task()` / `day_action()` 做最终校验。

**Tech Stack:** Python 3.12、asyncio、pytest、Starlette、现有 `artist.translate.OpenAITranslator` 等模型后端。

**Spec:** `docs/superpowers/specs/2026-12-04-ai-player-model-decisions.md`

## Global Constraints

- 复用现有 `server.CHAT` 与 artist/chat 配置，不新增 StepFun 专用客户端或第二套密钥。
- 不修改角色 ID、WebSocket 协议、Artist 协议、规则判定或胜负逻辑。
- 第一版只接夜间结构化任务和白天 `target` / `guesses`；`statement` / `question` 保持现状。
- 提示词只能包含公开信息、该玩家自己的笔记和合法候选，不能包含其他玩家隐藏角色或阵营。
- 模型超时、异常、空返回、非法 JSON、非法候选都必须回退到现有 `agents._answer()` / `agents._payload()`。
- 决策返回时任务已过期或动作已不可用，则丢弃迟到结果，不能提交陈旧行动。
- 测试文件与临时产物放在项目约定位置；本轮结束后清理临时脚本、日志、截图和隔离存档。
- 用户未要求提交 Git，因此实施过程中不创建提交。

## Review Focus

- 模型响应回来前夜晚已结束或任务已完成：必须丢弃，不能跨阶段提交。
- 模型返回重复目标、错误数量、未知玩家或未知角色：必须回退，不能抛异常卡死。
- 模型挂死、空返回或抛异常：必须在限时内回退，ticker 与 WebSocket 不被阻塞。
- 同一任务在模型在途期间被多个 tick 命中：只能发起一次模型调用。
- 提示词意外包含其他玩家隐藏角色或阵营：测试必须直接检查提示词文本。

---

### Task 1: 新增纯 AI 玩家提示词与决策校验模块

**Files:**
- Create: `src/botc_automod/player_ai.py`
- Test: `tests/test_player_ai.py`

**Interfaces:**
- Consumes: `Game`、`Player`、任务/动作字典、`artist.translate.extract_json()`。
- Produces:
  - `task_prompt(game: Game, p: Player, task: dict) -> tuple[str, str]`
  - `day_prompt(game: Game, p: Player, action: dict) -> tuple[str, str]`
  - `parse_choice(text: str) -> dict | None`
  - `validate_task(task: dict, data: object) -> tuple[bool, object]`
  - `validate_day(game: Game, action: dict, data: object) -> tuple[bool, dict]`

- [ ] **Step 1: 写提示词与隐藏信息测试**

```python
def test_task_prompt_lists_legal_candidates_without_hidden_roles():
    system, user = player_ai.task_prompt(game, asker, task)
    assert "只返回 JSON" in system
    assert asker.name in user and target.name in user
    assert target.id in user
    assert hidden_role_name not in user


def test_day_prompt_describes_target_and_guesses_shapes():
    system, user = player_ai.day_prompt(game, asker, target_action)
    assert '{"target":"玩家ID"}' in user
    system, user = player_ai.day_prompt(game, asker, guesses_action)
    assert '{"guesses":[' in user
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_player_ai.py -v`
Expected: FAIL，`botc_automod.player_ai` 尚不存在。

- [ ] **Step 3: 实现提示词函数**

`task_prompt()` 输出当前白天/夜晚、存活玩家姓名与 ID、`p.log[-6:]`、`public_log[-8:]`、任务 `title/text`、合法候选/选项和精确 JSON 形状。`day_prompt()` 对 `target` 输出 `{"target":"玩家ID"}`，对 `guesses` 输出恰好 3 条的 `{"guesses":[{"player":"玩家ID","character":"角色ID"}]}`。两者都要求只返回 JSON，不输出解释。

- [ ] **Step 4: 写所有任务类型的校验测试**

```python
@pytest.mark.parametrize("task,data,expected", [
    (choose_task, {"picks": ["p2"]}, (True, ["p2"])),
    (choose_task, {"picks": ["p2", "p2"]}, (False, None)),
    (choose_task, {"picks": ["outsider"]}, (False, None)),
    (character_task, {"character": "chef"}, (True, "chef")),
    (character_task, {"character": None}, (True, None)),
    (player_character_task, {"player": "p2", "character": "chef"}, (True, {"player": "p2", "character": "chef"})),
    (decoy_task, {"answer": "是"}, (True, "是")),
    (boolean_task, {"answer": True}, (True, True)),
])
def test_validate_task(task, data, expected):
    assert player_ai.validate_task(task, data) == expected
```

同时覆盖：`choose` 数量不等于 `pick`、`allow_none=False` 时空列表、未知角色、`player_character` 未知玩家、非布尔答案。

- [ ] **Step 5: 写白天动作校验测试**

```python
def test_validate_day_accepts_legal_target_and_three_guesses():
    assert player_ai.validate_day(game, target_action, {"target": "p2"}) == (True, {"target": "p2"})
    data = {"guesses": [{"player": "p2", "character": "chef"}] * 3}
    assert player_ai.validate_day(game, guesses_action, data) == (True, data)


def test_validate_day_rejects_unknown_player_role_and_wrong_count():
    assert player_ai.validate_day(game, target_action, {"target": "outsider"})[0] is False
    assert player_ai.validate_day(game, guesses_action, {"guesses": []})[0] is False
    bad = {"guesses": [{"player": "p2", "character": "not-a-role"}] * 3}
    assert player_ai.validate_day(game, guesses_action, bad)[0] is False
```

- [ ] **Step 6: 运行测试确认失败**

Run: `uv run pytest tests/test_player_ai.py -v`
Expected: FAIL，校验函数尚不存在。

- [ ] **Step 7: 实现 `parse_choice()` 与校验函数**

`parse_choice()` 调用 `extract_json()` 并只接受字典。`validate_task()` 严格按任务类型检查 `picks`、`character`、`player`、`answer`，所有候选必须来自任务本身；合法时返回规则引擎需要的响应形状，非法时返回 `(False, None)`。`validate_day()` 对 `target` 检查候选，对 `guesses` 检查恰好 3 条、玩家合法、角色 ID 存在于剧本。

- [ ] **Step 8: 运行模块测试与全量回归**

Run: `uv run pytest tests/test_player_ai.py -v`
Expected: PASS。

Run: `uv run pytest -q`
Expected: 全量通过。

### Task 2: 给 Agent 增加可选模型决策钩子

**Files:**
- Modify: `src/botc_automod/agents.py:60`
- Modify: `src/botc_automod/agents.py:124-131`
- Modify: `src/botc_automod/agents.py:187-218`
- Modify: `src/botc_automod/agents.py:397-411`
- Test: `tests/test_agents.py`

**Interfaces:**
- Consumes: Task 1 的提示词/校验由服务端调用，本任务不直接依赖 `player_ai`。
- Produces:
  - `RequestDecision = Callable[[Game, Player, str, dict], bool]`
  - `_night(game, now, rng, request_decision=None) -> bool`
  - `_day(game, now, rng, speak, request_decision=None) -> bool`
  - `act(game, now, rng=None, speak=None, request_decision=None) -> bool`

- [ ] **Step 1: 写夜间钩子测试**

```python
def test_night_decision_hook_defers_submission(monkeypatch):
    g, _ = table()
    p = agents.agents(g)[0]
    task = {"id": "t1", "kind": "choose", "candidates": [x.id for x in g.seated()], "pick": 1}
    p.tasks = [task | {"done": False}]
    g.phase = "night"
    calls = []
    monkeypatch.setattr(agents, "ACT_CHANCE", 1)

    assert agents._night(g, 1, random.Random(1), lambda *args: calls.append(args) or True)
    assert calls and calls[0][2:] == ("task", task)
    assert not task["done"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_agents.py::test_night_decision_hook_defers_submission -v`
Expected: FAIL，`_night()` 不接受第四个参数。

- [ ] **Step 3: 实现夜间钩子**

`_night()` 在原有随机触发后调用 `request_decision(game, p, "task", task)`；返回 `True` 表示已异步接管，不提交启发式答案；返回 `False` 或未提供钩子时走原 `_answer()`。

- [ ] **Step 4: 写白天钩子与回退测试**

```python
def test_day_decision_hook_defers_target_action(monkeypatch):
    # 构造真实猎手动作，hook 返回 True 时不调用 day_action
    ...
    assert calls == [(p.id, "day", action)]
    assert not submitted


def test_day_decision_hook_false_uses_existing_payload(monkeypatch):
    # hook 返回 False 时仍按原 _payload() 提交
    ...
    assert submitted
```

- [ ] **Step 5: 运行测试确认失败**

Run: `uv run pytest tests/test_agents.py -k decision_hook -v`
Expected: FAIL，`_day()` 尚不接受决策钩子。

- [ ] **Step 6: 实现白天钩子并接入 `act()`**

`_day()` 对结构化动作调用 `request_decision(game, p, "day", action)`；`statement` / `question` 仍直接跳过。`act()` 增加同名可选参数并传给 `_night()` / `_day()`，旧调用保持兼容。

- [ ] **Step 7: 运行 Agent 测试与全量回归**

Run: `uv run pytest tests/test_agents.py -v`
Expected: PASS。

Run: `uv run pytest -q`
Expected: 全量通过。

### Task 3: 服务端异步模型决策调度与安全提交

**Files:**
- Modify: `src/botc_automod/server.py:32`
- Modify: `src/botc_automod/server.py:252-260`
- Create: `tests/test_player_ai_server.py`

**Interfaces:**
- Consumes: Task 1 的 `task_prompt()` / `day_prompt()` / `parse_choice()` / `validate_task()` / `validate_day()`；Task 2 的 `RequestDecision` 钩子；现有 `CHAT.chat()`。
- Produces:
  - `request_decision(g: Game, p: Player, kind: str, item: dict) -> bool`
  - `_decision_key(g: Game, p: Player, kind: str, item: dict) -> tuple`
  - `_run_decision(g: Game, p: Player, kind: str, item: dict, key: tuple, model, since: float) -> None`
  - `_apply_decision(g: Game, p: Player, kind: str, item: dict, data: object) -> bool`

- [ ] **Step 1: 写合法夜间决策测试**

```python
class FakeChat:
    def __init__(self, text):
        self.text = text
        self.calls = 0
    def chat(self, system, user, history=None):
        self.calls += 1
        return self.text


def test_valid_model_choice_submits_night_task(monkeypatch):
    g, p, task = night_game_with_choose_task()
    monkeypatch.setitem(server.games, g.code, g)
    monkeypatch.setattr(server, "CHAT", FakeChat('{"picks":["p2"]}'))
    monkeypatch.setattr(server, "broadcast", noop_async)
    server.request_decision(g, p, "task", task)
    wait_for_pending_empty()
    assert task["done"] and task["response"] == ["p2"]
    assert server.CHAT.calls == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_player_ai_server.py -v`
Expected: FAIL，`request_decision` 尚不存在。

- [ ] **Step 3: 实现异步调度器**

新增 `DECISION_TIMEOUT = 12.0`、`DECISION_CONCURRENCY = 2` 和 `_decisions` 状态。`request_decision()` 在无 `CHAT` 时返回 `False`；同一 key 已在途时返回 `True`；否则记录 key 并创建 Task。`_run_decision()` 用 `asyncio.wait_for()` 包住 Semaphore 等待与 `asyncio.to_thread(model.chat, system, user)`，确保排队和调用总时长受限。

- [ ] **Step 4: 写非法输出与超时回退测试**

```python
@pytest.mark.parametrize("reply", ["", "not json", '{"picks":["outsider"]}'])
def test_invalid_model_reply_falls_back(reply, monkeypatch):
    ...
    assert task["done"]
    assert task["response"] in task["candidates"]


def test_hung_model_falls_back_without_blocking(monkeypatch):
    class HungChat:
        def chat(self, *args, **kwargs):
            time.sleep(0.2)
            return '{"picks":["p2"]}'
    monkeypatch.setattr(server, "DECISION_TIMEOUT", 0.01)
    ...
    assert task["done"]
```

同时覆盖模型抛异常。

- [ ] **Step 5: 运行测试确认失败**

Run: `uv run pytest tests/test_player_ai_server.py -k 'invalid or hung' -v`
Expected: FAIL，回退路径尚不存在。

- [ ] **Step 6: 实现校验、回退与过期丢弃**

`_run_decision()` 调用对应 prompt，`parse_choice()` 后交给 `validate_task()` / `validate_day()`。非法结果使用 `agents._answer()` / `agents._payload()`；合法结果也重新确认任务仍属于当前夜晚且未完成，或动作仍在 `day_actions()` 中，再调用 `submit_task()` / `day_action()`。任何异常记录日志并走回退；`finally` 移除在途 key。

- [ ] **Step 7: 写重复请求与迟到响应测试**

```python
def test_same_task_only_calls_model_once(monkeypatch):
    ...
    assert server.request_decision(g, p, "task", task) is True
    assert server.request_decision(g, p, "task", task) is True
    wait_for_pending_empty()
    assert server.CHAT.calls == 1


def test_late_response_is_dropped_after_task_completed(monkeypatch):
    ...
    server.request_decision(g, p, "task", task)
    task["done"] = True
    wait_for_pending_empty()
    assert server.CHAT.calls == 1
    assert task["response"] is None
```

- [ ] **Step 8: 运行测试确认失败**

Run: `uv run pytest tests/test_player_ai_server.py -k 'once or late' -v`
Expected: FAIL，去重或过期检查尚不存在。

- [ ] **Step 9: 实现去重与过期检查**

key 使用 `(g.code, kind, p.id, item["id"] 或 item["key"])`。提交前再次读取最新任务/动作状态；任务已完成、阶段变化、动作消失或游戏已移出 `server.games` 时直接返回，不调用回退。

- [ ] **Step 10: 接入 ticker 并写白天动作测试**

将 `server.py:ticker()` 改为：

```python
changed |= agents.act(
    g, time.time(),
    speak=lambda pid, reason, text, to=None, g=g: agent_speak(g, pid, reason, text, to),
    request_decision=request_decision,
)
```

新增真实猎手或杂耍艺人夹具，验证合法模型输出通过 `day_action()` 提交，非法输出回退。

- [ ] **Step 11: 运行服务端测试与全量回归**

Run: `uv run pytest tests/test_player_ai_server.py tests/test_server_live.py -v`
Expected: PASS。

Run: `uv run pytest -q`
Expected: 全量通过。

### Task 4: 真实 StepFun 验证与清理

**Files:**
- 不修改生产文件。
- 临时验证脚本放 `temp/`，验证后删除。

- [ ] **Step 1: 启动隔离数据目录的正式服务**

使用现有正式入口和当前 artist/chat 配置，`BOTC_DATA` 指向 `temp/` 下的新目录，端口使用未占用端口。

- [ ] **Step 2: 跑一局真实 StepFun 对局**

至少观察并记录：
- 一次夜间 `choose` / `character` / `player_character` 决策由模型返回并合法提交。
- 一次白天 `target` 或 `guesses` 动作由模型返回并合法提交。
- 模型调用没有阻塞 WebSocket 或 ticker。
- 没有非法候选、重复目标或跨阶段提交。

- [ ] **Step 3: 清理本轮临时产物**

删除本轮创建的脚本、日志、截图、隔离存档和测试房；确认服务进程已停止，不改动用户既有数据。

- [ ] **Step 4: 最终验证**

Run: `uv run pytest -q`
Expected: 全量通过。

Run: `git status --short`
Expected: 只包含本轮生产代码、测试和设计/计划文档；无临时产物、无秘密文件。
