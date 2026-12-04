# AI 玩家主动技能决策接入统一模型层

> 状态：已确认。用户选择复用现有模型配置；以下为实施边界。

## 目标

让 AI 玩家的**结构化主动技能选择**使用当前配置的模型，而不是写死 StepFun。换模型时只改现有模型配置，不改角色或规则代码。

## 已确认决定

- AI 玩家主动技能**复用现有模型配置**，与 Agent 聊天、艺术家问答共用 `server.CHAT`。
- 不新增第二套 provider 或密钥配置。
- 不动角色 ID、WebSocket 协议、Artist 协议和规则判定逻辑。

## 范围

第一版接入：

- 夜间任务：`choose`、`character`、`player_character`、`decoy`、布尔任务。
- 白天结构化动作：`target`、`guesses`（猎手、杂耍艺人、月之子、呆瓜等）。

暂不接入：

- 造谣者自由文本声明、艺术家自由文本提问。
- 提名、投票、辩护等策略选择。
- 新增模型服务商或单独模型配置。

## 方案选择

- **在 `agents.act()` 里同步调用模型**：实现最短，但会阻塞异步 ticker 和 WebSocket，已排除。
- **在 Agent 中写 StepFun 专用客户端**：换模型要改多处代码，违背“以后可换模型”的目标，已排除。
- **统一模型接口 + 纯决策模块 + 服务端异步调度 + 启发式回退**：采用。Agent 与规则引擎不依赖供应商，模型失败也不会卡住对局。

## 架构

### 1. 新增纯决策模块 `player_ai.py`

只负责提示词、JSON 解析和合法性校验，不直接调用具体供应商：

- `task_prompt(game, p, task) -> (system, user)`
- `day_prompt(game, p, action) -> (system, user)`
- `validate_task(task, raw) -> (bool, response | None)`
- `validate_day(game, action, raw) -> (bool, payload | None)`

提示词只包含：

- 公开局面、玩家名字与 ID。
- 该玩家自己的笔记和公开事件。
- 当前技能说明、合法候选、选择数量与限制。

不得把其他玩家的隐藏角色、阵营或未公开信息塞进提示词。

### 2. 复用现有模型接口

`player_ai` 只依赖现有 `chat(system, user, history=None) -> str` 接口。

模型返回严格 JSON；解析失败、空返回或字段不合法都视为失败。现有 `artist.translate` 已支持 Anthropic、OpenAI、Gemini、OpenRouter、StepFun、Ollama 和自定义兼容接口，因此不需要新增 StepFun 专用代码。

### 3. Agent 保留启发式回退

`agents._answer()` 与 `agents._payload()` 保留为 fallback：

- 未配置模型。
- 模型超时、异常、空返回。
- JSON 非法或候选不合法。
- 决策返回时任务已经过期则丢弃迟到结果，不再提交回退行动。

规则引擎仍通过 `submit_task()` / `day_action()` 做最终校验；AI 模块的校验只是提前拒绝明显非法输出。

### 4. 服务端异步决策队列

仿照现有 Agent 聊天队列，新增一个独立队列：

- 不阻塞 `ticker()` 和 WebSocket。
- 同一 `(game, player, task/action)` 只允许一个在途请求。
- 全局限流，避免夜晚同时唤醒大量 Agent 时打爆模型。
- 单次请求超时后回退到现有启发式。
- 对局结束、阶段变化或任务已完成后，丢弃迟到结果。

### 5. 配置与换模型

继续使用现有：

- `--setup`
- `BOTC_ARTIST` / `BOTC_ARTIST_URL` / `BOTC_ARTIST_MODEL` / `BOTC_ARTIST_KEY`
- 已保存的 artist/chat 配置

换模型后，Agent 发言与主动技能决策一起切换，无需改代码。

## 验证标准

- 假模型返回合法选择时，Agent 提交该选择。
- 非法候选、错误数量、重复目标被拒绝并回退。
- 超时、空返回、异常均回退，游戏不卡死。
- 同一任务不会重复调用模型。
- 提示词不包含其他玩家隐藏信息。
- 现有 933 条测试保持通过。
- 用真实 StepFun 至少验证一次夜间主动任务和一次白天结构化动作，确认模型确实参与且提交合法。

## 非目标

- 不把 AI 玩家升级成真人级完整策略玩家。
- 不修改官方规则、角色技能或胜负判定。
- 不在本单中重写模型配置系统。
