# 白天统一辩护与被动信息交付实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将白天辩护合并为一轮，并确保被动信息技能主动进入玩家笔记。

**Architecture:** 复用现有提名队列与逐笔投票状态机，只缩短辩护状态的生命周期；被动信息沿用现有夜晚信息任务和笔记写入链路，以双模式端到端测试守住。

**Tech Stack:** Python 3.12、pytest、Starlette、原生 JavaScript。

**Spec:** `docs/superpowers/specs/2026-12-03-day-flow-passive-info-design.md`

## Global Constraints

- 保留角色 ID、WebSocket 协议和既有规则语义。
- 不恢复清晨说书人，不删除说书人闲聊/私人提问。
- 临时文件放工作区 `temp/`，测试结束清理本次临时产物。

## Review Focus

- 只有一笔提名时，统一辩护结束仍应正常进入投票。
- 多笔提名后续投票之间不得重新进入辩护。
- 同票最高时不得处决任何人。
- 送葬者在无人被处决时不得生成虚假身份信息。
- 人工说书人确认待发送信息后，玩家笔记必须实际收到内容。

---

### Task 1: 单轮统一辩护

**Files:**
- Modify: `src/botc_automod/game.py`
- Modify: `src/botc_automod/agents.py`
- Modify: `src/botc_automod/static/app.js`
- Test: `tests/test_engine_phases.py`
- Test: `tests/test_agents.py`
- Test: `tests/test_frontend_contract.py`

- [ ] 先把多提名测试改为“只经历一次 defense，随后按提名顺序连续投票”，运行并确认失败。
- [ ] 修改 `_start_defense()`：只设置一次统一辩护阶段与计时，不再为每个被提名者重复进入。
- [ ] 修改 `advance()` 的 defense 分支：直接开始第一笔投票。
- [ ] 修改 Agent 辩护逻辑：在统一辩护阶段遍历当天全部提名，每名被提名者各辩护一次。
- [ ] 修改前端：展示完整提名表，房主按钮与设置文案改为“统一讨论/辩护”。
- [ ] 运行引擎、Agent、前端契约相关测试并确认通过。

### Task 2: 投票提示不提前宣布处决

**Files:**
- Modify: `src/botc_automod/game.py`
- Test: `tests/test_engine_phases.py`

- [ ] 增加断言：临时最高票播报为“暂时领先，等待后续投票”，不是“即将被处决”。
- [ ] 将 `close_vote()` 的临时领先文案改为等待后续投票；当天最终处决文案保持不变。
- [ ] 运行白天流程测试并确认通过。

### Task 3: 被动信息主动进入笔记

**Files:**
- Modify: `tests/test_editions.py`
- Test: `tests/test_editions.py`

- [ ] 将送葬者测试参数化为自动与人工说书人两种模式。
- [ ] 增加“当天无人被处决时送葬者不获得身份信息”的断言。
- [ ] 增加“人工说书人确认夜晚信息后笔记实际收到处决身份”的断言。
- [ ] 运行送葬者与相关角色测试；若出现断链，按根因修复生产代码。

### Task 4: 全面回归与真实对局

**Files:**
- Test: 项目完整 pytest 套件
- Test: 正式服务真实对局

- [ ] 运行完整 pytest，记录通过、失败、跳过数量。
- [ ] 重启正式服务，跑至少一局覆盖多人提名、统一辩护、顺序投票与平票/处决。
- [ ] 验证送葬者被动信息在笔记中可见，说书人闲聊与私人提问仍可用。
- [ ] 删除本次新增的临时测试脚本、日志、截图和测试房间；保留正式存档与计划文档。
