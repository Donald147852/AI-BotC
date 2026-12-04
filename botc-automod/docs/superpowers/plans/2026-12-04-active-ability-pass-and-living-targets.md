# 主动技能放弃与存活目标 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 所有主动选择技能都能放弃，普通主动技能只显示存活玩家，教授保留死者复活例外。

**Architecture:** 在任务构造层统一默认允许放弃，并在各角色任务里把普通候选改为存活玩家；前端、AI 提示词与校验、规则提交共享同一套 `allow_none` 语义。

**Tech Stack:** Python 3.12、pytest、原生 JavaScript 前端。

**Spec:** `docs/superpowers/specs/2026-12-04-active-ability-pass-and-living-targets-design.md`

## Global Constraints

- 不改变角色技能结算规则。
- 不修改被动信息技能。
- 不把“放弃”加到诱饵问答或信息确认任务上。
- 教授继续可以选死者复活。
- 本计划不自动提交 Git；用户明确要求提交时再提交。

## Review Focus

- 已死亡玩家不能出现在普通主动技能候选里，包括投毒者、守鸦人、洗脑师、麻脸巫婆等。
- 教授仍能选择死者，否则复活能力失效。
- 候选人不足时，有放弃选项的任务不能被压缩成错误的选择数量。
- 三类主动任务的放弃载荷在前端、规则层和 AI 层保持一致。
- 死亡触发能力的行动者已死亡，但目标仍按规则只选存活玩家。

---

### Task 1: 规则层统一放弃与存活候选

**Files:**
- Modify: `src/botc_automod/editions/rules.py`
- Modify: `src/botc_automod/editions/chars_tb.py`
- Modify: `src/botc_automod/editions/chars_bmr.py`
- Modify: `src/botc_automod/editions/chars_snv.py`
- Modify: `src/botc_automod/game.py`
- Create: `tests/test_active_ability_choices.py`

**Interfaces:**
- Consumes: `choose()`、`choose_character()`、`choose_player_character()`、`Game._fits()`、`Game.submit_task()`。
- Produces: 三类主动任务默认 `allow_none=True`；普通候选只含存活玩家；`player_character` 支持 `None`。

- [ ] **Step 1: 写失败测试**

创建 `tests/test_active_ability_choices.py`，覆盖：

- `test_normal_active_night_choices_exclude_dead_players`：三剧本所有首夜主动任务，除教授外，候选不含死者。
- `test_professor_can_still_choose_dead_players`：教授候选仍包含死者。
- `test_active_task_builders_default_to_allow_none`：三个任务构造器默认允许放弃。
- `test_player_character_task_can_be_passed`：提交 `None` 后任务完成且答案为 `None`。
- `test_optional_choice_is_not_shrunk_when_candidates_are_few`：`allow_none=True` 时不足候选不降低 `pick`。

- [ ] **Step 2: 运行测试确认 RED**

Run: `uv run pytest -q tests/test_active_ability_choices.py`
Expected: FAIL，至少包含死者候选、`allow_none` 缺失、`player_character` 拒绝 `None`。

- [ ] **Step 3: 实现规则层修改**

- `choose`、`choose_character`、`choose_player_character` 默认 `allow_none=True`。
- `choose_player_character` 返回 `allow_none` 字段。
- 普通主动任务候选改为 `alive=True`；教授保留 `everyone(game)`。
- `Game._fits()` 不压缩允许放弃的选择任务。
- `Game.submit_task()` 与 `_auto_answer()` 支持 `player_character=None`。

- [ ] **Step 4: 运行测试确认 GREEN**

Run: `uv run pytest -q tests/test_active_ability_choices.py`
Expected: PASS。

### Task 2: 前端与 AI 同步放弃语义

**Files:**
- Modify: `src/botc_automod/static/app.js`
- Modify: `src/botc_automod/player_ai.py`
- Modify: `src/botc_automod/agents.py`
- Modify: `tests/test_frontend_contract.py`
- Modify: `tests/test_player_ai.py`
- Modify: `tests/test_player_ai_server.py`

**Interfaces:**
- Consumes: Task 1 的 `allow_none` 与 `player_character=None`。
- Produces: 三类主动任务都有放弃按钮；AI 能输出并校验放弃载荷。

- [ ] **Step 1: 写失败测试**

- 前端合同测试确认 `choose`、`character`、`player_character` 三个分支都有“放弃 / 本夜不使用”按钮。
- AI 校验测试确认 `{"player":null,"character":null}` 在 `allow_none=True` 时有效。
- AI 提示词测试确认 `player_character` 任务说明允许放弃。
- 服务端集成测试确认模型返回上述 JSON 后，任务以 `None` 完成。

- [ ] **Step 2: 运行测试确认 RED**

Run: `uv run pytest -q tests/test_frontend_contract.py tests/test_player_ai.py tests/test_player_ai_server.py`
Expected: FAIL，缺少按钮文案、提示词或 `player_character=None` 支持。

- [ ] **Step 3: 实现前端与 AI 修改**

- 前端三类主动任务统一显示放弃按钮。
- `player_ai._task_shape()`、`task_prompt()`、`validate_task()` 支持 `player_character` 放弃。
- `agents._answer()` 在 `player_character` 任务上支持返回 `None`。

- [ ] **Step 4: 运行测试确认 GREEN**

Run: `uv run pytest -q tests/test_frontend_contract.py tests/test_player_ai.py tests/test_player_ai_server.py`
Expected: PASS。

### Task 3: 全量回归与真实入口验证

**Files:**
- Modify: `.superpowers/sdd/2026-12-04-active-ability-pass-and-living-targets/progress.md`

**Interfaces:**
- Consumes: Task 1、Task 2 的完成代码。
- Produces: 全量测试证据与真实服务验证结论。

- [ ] **Step 1: 运行全量回归**

Run: `uv run pytest -q`
Expected: 全部通过，无失败。

- [ ] **Step 2: 启动真实服务并验证页面**

- 重启正式服务。
- 创建一局，确认投毒者夜晚页面有“放弃 / 本夜不使用”，候选不含死者。
- 确认其他主动技能页面也有放弃按钮。
- 测试结束后清理本轮临时脚本与产物。

- [ ] **Step 3: 记录结果**

将测试命令、结果和真实入口观察写入进度台账。
