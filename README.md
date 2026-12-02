# AI.血染钟楼

一个可以自托管的《血染钟楼》好友局工具：房主在电脑上启动服务，所有人用手机浏览器加入，在同一间屋子里完成发牌、夜晚行动、提名、辩护、投票和处决。

项目支持 **5–15 人**、三个官方剧本：

- **暗流涌动**（Trouble Brewing）
- **黯月初升**（Bad Moon Rising）
- **梦殒春宵**（Sects & Violets）

既可以由程序自动担任说书人，也可以由房主担任真人说书人。即使不配置大模型，也能完整游玩；配置模型后，AI 玩家和说书人聊天会更自然。

> 本项目是非官方粉丝工具，与 The Pandemonium Institute 无隶属或背书关系。游戏名称、角色、规则和官方文本的权利归其所有者所有。

## 功能一览

- **三种剧本完整角色**：夜晚任务、信息、死亡触发、持续状态、换角色、阵营变化和胜利判定。
- **自动／真人说书人**：自动模式负责结算；真人模式可核对发牌、修改角色、查看夜晚选择、编辑夜间消息、杀死或复活玩家。
- **新版逐人提名流程**：
  1. 从第一位存活玩家开始，依次询问每个人是否提名；
  2. 所有人回答完毕后，按提名顺序完成全部辩护；
  3. 再按同样的提名顺序逐轮投票；
  4. 提名者的赞成票由系统自动记录，不显示投票按钮；
  5. 多笔提名自动进入下一轮，最后一轮结束后自动进入夜晚或终局。
- **5–6 人邪恶互认**：恶魔与爪牙在首夜互相知道身份，不再受 7 人门槛限制。
- **死亡玩家规则**：不能提名，也不会进入提名询问名单；仍可被提名。每人保留一次亡者票，只有实际投出且被统计的处决赞成票才消耗。
- **恶魔夜间目标限制**：不能选择自己、已死亡玩家或已被处决玩家。
- **统一聊天入口**：右上角“设置”里可打开聊天弹窗；说书人聊天不限次数，完整历史保存在服务器，刷新或分页加载后仍可继续。
- **手机端设置菜单**：右上角设置展开扇形菜单，“我／城镇／角色／日志／聊天／本机设置／技能优先级／主持游戏”均以弹窗打开；主页面默认显示城镇，夜晚也能打开角色与聊天。
- **房间与座位**：首页直接点击房间列表加入，无需手动输入房间码；支持圆形、马蹄形、方形和网格，座位顺序参与邻座判定。
- **角色技能优先级**：设置中可查看当前剧本的首夜与其他夜晚结算顺序，并附有死亡后能力是否继续、占卜师与守鸦人等顺序示例。
- **存档与恢复**：自动保存对局，可暂停、继续、导出和导入 Markdown 存档。
- **浏览器语音朗读**：说书人照读和黎明故事可由设备朗读，无需音频文件。
- **可选娱乐功能**：AI 玩家、匿名聊天、惊吓音效、暗号任务等。

## 快速开始

当前仅支持 Windows、macOS、Linux 电脑作为服务器，玩家通过手机浏览器加入。

### Windows、macOS、Linux

需要安装 [uv](https://docs.astral.sh/uv/) 和 Git。uv 会自动管理合适的 Python 版本，通常不需要单独安装 Python。

```bash
git clone "https://github.com/Donald147852/AI-BotC.git"
cd "AI.血染钟楼/botc-automod"
uv run botc-automod
```

启动后，终端会打印实际可用的加入地址和二维码。手机与电脑连接同一网络，用手机浏览器打开该地址即可。

常用参数：

```bash
uv run botc-automod --port 8080       # 更换端口
uv run botc-automod --no-qr           # 不在终端打印二维码
uv run botc-automod --setup           # 重新配置说书人／Artist 模型
uv run botc-automod --host 127.0.0.1  # 仅允许本机访问
```

Windows 也可以双击项目目录中的 `start-botc.bat`。

#### Windows 防火墙

第一次启动时，允许 Python／uv 在**专用网络**接收连接。如果手机无法打开：

- 确认手机和电脑在同一个 Wi-Fi；
- 确认打开的是终端打印的局域网地址，而不是 `localhost` 或 `127.0.0.1`；
- 在管理员 PowerShell 中放行端口：

```powershell
New-NetFirewallRule -DisplayName "botc-automod" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

#### macOS

安装 uv 和 Git 后，按上面的命令运行。如果 macOS 询问是否允许传入连接，请选择“允许”。

#### Linux

以 Ubuntu 为例：

```bash
sudo apt update
sudo apt install -y git
curl -LsSf https://astral.sh/uv/install.sh | sh
```

重新打开终端后，按“快速开始”克隆并运行。如果手机连不上，可放行端口：

```bash
sudo ufw allow 8000/tcp
```

Fedora 可使用：

```bash
sudo firewall-cmd --add-port=8000/tcp --permanent
sudo firewall-cmd --reload
```

## 如何游玩

1. **创建房间**：房主选择“开一局新的”，选择剧本、说书人模式和房间形状。
2. **加入玩家**：其他人用手机浏览器打开同一地址，在首页直接点击对应房间；进行中的对局用当初的名字点击“重新加入”。
3. **入座**：每位玩家点击自己的座位。座位顺序会影响邻座角色。
4. **选择偏好**：可以选择善良／邪恶／无偏好，以及轻松／思考／无偏好。系统会尽量满足。
5. **开始游戏**：
   - 自动模式：房主也参与游戏；
   - 真人模式：房主担任说书人，不占玩家座位。
6. **夜晚**：查看身份后完成手机上的夜晚任务；右上角设置和夜晚快捷入口仍可打开角色、聊天，群聊和私聊在夜晚都可使用。所有人完成后进入黎明。
7. **白天提名**：系统逐人询问。被问到的人选择提名或“不提名”。
8. **辩护与投票**：全部问完后按提名顺序辩护，再按同一顺序投票。
9. **处决与终局**：票数最高且达到存活人数一半的玩家被处决；最高票平票则无人被处决。胜负条件满足时展示完整魔典。

### 死亡后还能做什么

- 不能发起提名，也不会被询问是否提名；
- 仍然可以被其他玩家提名；
- 保留一次亡者票；
- 投“处决”且票被统计后，亡者票消耗；
- 弃权不会消耗亡者票。

## 大模型配置与安全

大模型配置**不在项目目录中**，默认保存在当前用户的配置目录：

| 系统 | 默认位置 |
|---|---|
| Windows | `%APPDATA%\botc-automod\config.json` |
| macOS | `~/Library/Application Support/botc-automod/config.json` |
| Linux | `~/.config/botc-automod/config.json` |

如果设置了 `XDG_CONFIG_HOME`，则优先使用该目录。可用以下命令重新配置：

```bash
uv run botc-automod --setup
```

可配置本地模型、Ollama 或兼容的云端服务。API key 只应保存在本机配置或部署平台的环境变量中，**不要写进源码、README、`.env` 示例或提交记录**。

仓库已通过 `.gitignore` 排除真实配置、密钥、`.env`、模型权重、存档、日志、截图、虚拟环境和本地构建产物。上传前还会对 Git 实际暂存清单做密钥扫描。

### 存档说明

默认数据目录：

- Windows：`%USERPROFILE%\.local\share\botc-automod`
- macOS／Linux：`~/.local/share/botc-automod`

可通过 `BOTC_DATA` 修改。对局以 Markdown 文件保存在 `games/` 下。存档包含完整局面，压缩后**不是加密存储**，只应保存在可信设备上。不要在正式对局中开启 `BOTC_DEBUG=1`。

## 说书人聊天与 AI 玩家

- 玩家聊天和说书人聊天都从右上角“设置”打开，不限制次数；两者分别显示在聊天弹窗和“我”弹窗中；
- 说书人对话历史完整保存在服务器，不会因为刷新而丢失；历史较多时可点击“加载更早”继续向前查看；
- 可仅向房主标记的新手开放说书人聊天；
- AI 玩家会完成夜晚任务、提名、投票和聊天；
- 未配置聊天模型时，AI 玩家使用固定台词，游戏仍可完整进行；
- 说书人聊天不会点名玩家真实身份，也不会直接泄露谁是邪恶方。

## 数据与备份

需要备份时，复制整个数据目录，尤其是：

```text
games/running/
games/paused/
games/completed/
karma.json
config.json
```

其中 `config.json` 可能包含 API key，备份文件不要上传到 Git 或公开网盘。更换服务器时，可把 `games/` 下的 Markdown 文件复制到新服务器的相同目录。

## 测试

在 `botc-automod` 目录中运行：

```bash
uv run pytest -q
```

测试覆盖三个剧本的角色与规则、随机完整对局、首夜邪恶互认、提名／辩护／投票阶段、死亡玩家与亡者票、聊天安全过滤、信息审计等。

浏览器端到端检查需要先启动服务，并建议使用独立的数据目录：

```bash
export BOTC_DATA=/tmp/botc-e2e
export XDG_CONFIG_HOME=/tmp/botc-e2e-config
uv run botc-automod --port 8000 --no-qr
```

另开终端：

```bash
uv run python scripts/ui_check.py temp/ui-check http://127.0.0.1:8000 auto
```

## 目录结构

```text
xrzl/
├─ README.md                         # 仓库首页与完整中文说明
├─ 血染钟楼_三大官方剧本_中文官方全集.md  # 官方资料整理
├─ DEPLOY-WINDOWS.md                 # Windows 部署补充
└─ botc-automod/
   ├─ src/botc_automod/              # 游戏引擎、规则、服务器
   ├─ src/botc_automod/static/       # 手机浏览器前端
   ├─ src/botc_automod/editions/data/# 三个剧本的角色数据
   ├─ tests/                         # 规则、随机对局与审计测试
   ├─ scripts/                       # 审计、浏览器检查等工具
   └─ pyproject.toml
```

## 常见问题

### 手机打不开页面

依次检查：

1. 手机和服务器是否在同一网络；
2. 是否打开了终端打印的实际局域网地址；
3. 防火墙是否允许 8000 端口；
4. 是否使用了会隔离客户端的访客 Wi-Fi；
5. 服务器是否仍在运行。

### 不配置大模型能玩吗？

可以。自动说书人的规则结算不依赖大模型；AI 玩家会使用固定台词，说书人聊天功能是否可用取决于是否配置了聊天模型。

### 如何修改端口？

```bash
uv run botc-automod --port 8080
```

同时让手机访问 `http://服务器地址:8080`。

### 如何更新？

在仓库目录执行：

```bash
git pull
cd botc-automod
uv run botc-automod
```

## 许可证

项目代码采用 MIT License，详见 `botc-automod/LICENSE`。

《血染钟楼》是 The Pandemonium Institute 的游戏。游戏名称、角色名称、能力、规则和官方 Wiki 文本不属于 MIT 许可证的覆盖范围。本项目不授予对这些内容的额外权利，仅作为好友线下游玩的自托管工具。
