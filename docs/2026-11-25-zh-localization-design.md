# botc-automod 中文化设计文档

日期：2026-11-25
状态：待用户批准
项目：`botc-automod`（设计时 HEAD e23acb9）

## 1. 目标

把 botc-automod 所有**玩家可见内容**改为简体中文：网页界面、角色名、技能介绍、夜晚顺序、判定结果、系统公告、旁白、AI 说书人/玩家/helper 的交流、Artist 释读。

**非目标**：不翻译代码、标识符、协议字段、规则判定逻辑、内部枚举。

## 2. 核心原则：原始值不动，显示层中文化

项目没有现成 i18n 架构，且部分英文同时是机器解析协议。因此：

### 保持不变（机器契约）
- 角色 ID、剧本 ID（`tb`/`bmr`/`snv`）、主题键（`default`/`jojo`）
- `phase`/`stage`、任务 `kind`/`key`、WebSocket `type`/`action`
- `good`/`evil`、`townsfolk`/`outsider`/`minion`/`demon` 等原始枚举
- Artist JSON 协议字段（`op`、`is_role`、`in_play`、`or`/`and`/`not`、`me`、`cw:`/`ccw:` 等）
- AI 内部 `reason` 标记、优先级后缀
- 存档元数据、状态值、base64/pickle 保存块
- 规则判定、角色执行顺序、真实状态求值逻辑

### 必须中文化（玩家可见）
- Web UI：`app.js`、`arcade.js`、`style.css` 生成文本、错误提示
- 角色：3 剧本 JSON 的 `name`/`ability`/`summary`/`how_to_run`/`flavour`/`examples`/`tips` + `chars_*.py` 显示名/tip
- 系统结果：`rules.py`、`game.py` 的夜晚任务、公告、胜负、处决、旁白、提醒
- AI：说书人输出、AI 玩家聊天、helper 回答、Artist 释读
- 旁白模板 `narrator.py`、decoy 问题 `decoys.py`
- Android（若纳入范围）

## 3. 译名标准：BWIKI 官方中文

统一采用 BWIKI（血染钟楼 WIKI）译名，接近集石官方中文版，**全项目锁定一套，不混用民间译名**。

### 剧本名映射
| 项目 ID | 英文 | 中文 |
|---|---|---|
| `tb` | Trouble Brewing | 暗流涌动 |
| `bmr` | Bad Moon Rising | 黯月初升 |
| `snv` | Sects & Violets | 梦殒春宵 |

### 已确认的 TB 角色译名（22）
- 镇民：洗衣妇、图书管理员、调查员、厨师、共情者、占卜师、送葬者、僧侣、守鸦人、贞洁者、猎手、士兵、镇长
- 外来者：管家、酒鬼、陌客、圣徒
- 爪牙：投毒者、间谍、红唇女郎、男爵
- 恶魔：小恶魔

BMR/SnV 角色译名在抓取时逐一核对，不凭记忆填写。

### 数据来源
- 主来源：BWIKI `https://wiki.biligame.com/bloodontheclocktower/<角色中文名>`
- 字段映射：BWIKI 栏目 → 项目 JSON 字段（角色能力→`ability`、背景故事→`flavour`、角色简介→`summary`、运作方式→`how_to_run`、范例→`examples`、提示与技巧→`tips`）
- 项目英文原文来自官方英文 Wiki（`wiki.bloodontheclocktower.com`），用于对照角色 ID

## 4. 风险点与对策（关键）

| 风险 | 位置 | 对策 |
|---|---|---|
| 审计器靠英文名反查 | `audit.py:51-286` | 审计改用角色 ID + 结构化字段，不再反解析中文句子 |
| AI 靠角色名比较/前缀分享 | `agents.py:136-181` | AI 存 `role_id`，私人信息加结构化类型 |
| helper 靠 `I suggest` 前缀 | `server.py:744` | 建议行加结构化类型 |
| Artist 协议字段 | `artist/query.py` | 协议保持英文，仅 `render()` 和玩家输入/释读中文化 |
| 英文测试断言 | `tests/` | 区分"更新显示断言"与"意外改协议" |
| AI 安全过滤只覆盖英文 | `agents.py:435-453`、`helper.py:159-179` | 增加中文身份泄漏/元话语/裁决过滤 |

**铁律**：对有机器消费者的消息，先加结构化字段，再翻译显示文本。不做全仓英文替换。

## 5. 分阶段实施

- **阶段 0 — 数据准备**：脚本批量抓取 BWIKI 三剧本 72 角色中文，生成独立中文数据文件 + 中英映射表，存 `temp/`（不动项目）。产出 TB 样板供用户过目。
- **阶段 1 — TB 垂直切片**：TB 角色卡 + 夜晚任务 + 系统消息中文化；解耦 audit/AI 对英文的依赖；跑通一局 TB 验证。
- **阶段 2 — BMR/SnV 推广**：同样方法覆盖另外两剧本。
- **阶段 3 — Web UI**：`app.js`/`arcade.js`/CSS/错误提示中文化。
- **阶段 4 — AI**：prompt 要求输出简体中文 + 中文安全过滤；AI 模型走 OpenAI 兼容在线中文模型（StepFun 等）。
- **阶段 5 — 周边**：旁白主题、decoy、Arcade、Archive、Android（按需）。

每阶段跑测试验证，协议不变测试先行冻结。

## 6. 验收标准

1. 协议不变：角色 ID、WebSocket、Artist JSON、原始枚举与改动前一致。
2. 中文渲染：角色卡、任务、公告、旁白、错误提示全部中文。
3. 三剧本模拟 + `test_audit` 通过（中文结果仍被准确审计）。
4. AI/helper 中英文安全过滤均有效。
5. Artist 中文自然问题集对照黄金 JSON 通过。
6. 旧存档兼容，不被全局替换破坏。
7. 逐页人工/截图检查 Web、Arcade。

## 7. 待用户确认的开放项

- 是否先做 TB 样板再推广（推荐），还是三剧本一次全做。
- AI 模型最终选型（StepFun / OpenRouter / 其他）。
- Android、Arcade、Archive 是否纳入本次范围。
