# Windows 部署说明

本文件补充 `AI.血染钟楼` 在 Windows 10／11 上的部署步骤。完整介绍见仓库根目录 [`README.md`](README.md)。

## 1. 安装 Git 和 uv

打开 PowerShell，执行：

```powershell
winget install --id=Git.Git -e
winget install --id=astral-sh.uv -e
```

安装完成后关闭并重新打开 PowerShell，确认：

```powershell
git --version
uv --version
```

uv 会自动准备 Python 3.12 或更高版本，通常无需单独安装 Python。

## 2. 下载项目

```powershell
git clone "https://github.com/Donald147852/AI-BotC.git"
cd "AI.血染钟楼\botc-automod"
```

也可以直接下载仓库 ZIP 并解压，但使用 Git 更方便后续更新。

## 3. 启动

```powershell
uv run botc-automod
```

或双击 `botc-automod\start-botc.bat`。

终端会打印实际可用的局域网地址和二维码。手机与 Windows 电脑连接同一个 Wi-Fi，用浏览器打开该地址即可。

首页直接点击房间列表中的“加入”或“重新加入”，不需要手动输入房间码。进入对局后，右上角“设置”展开扇形菜单；角色、聊天、日志、技能优先级和主持游戏等功能都在弹窗中打开。夜晚仍可使用设置，并能打开角色或发送群聊。

如果 8000 端口被占用：

```powershell
uv run botc-automod --port 8080
```

如果终端二维码显示混乱，可以关闭二维码，只保留地址：

```powershell
uv run botc-automod --no-qr
```

## 4. 放行防火墙

首次启动时，在 Windows Defender 防火墙提示中选择“专用网络”允许访问。如果手机连不上，可在管理员 PowerShell 中执行：

```powershell
New-NetFirewallRule -DisplayName "botc-automod" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

如果改用了其他端口，请把 `8000` 改成实际端口。

## 5. 配置大模型（可选）

不配置模型也能完整游玩。需要 AI 玩家自由对话或说书人聊天时，执行：

```powershell
uv run botc-automod --setup
```

配置默认保存到：

```text
%APPDATA%\botc-automod\config.json
```

该文件可能包含 API key，属于本机私有配置，不要提交到 Git，也不要在截图中展示。

## 6. 存档位置

默认数据目录：

```text
%USERPROFILE%\.local\share\botc-automod
```

可以通过环境变量 `BOTC_DATA` 修改。备份时复制整个数据目录；存档包含完整局面，但未加密，请妥善保管。

## 7. 更新

```powershell
cd "AI.血染钟楼"
git pull
cd botc-automod
uv run botc-automod
```

## 8. 常见问题

### 手机打不开

- 确认手机和电脑在同一 Wi-Fi，而不是隔离的访客网络；
- 打开终端打印的局域网地址，不要使用 `localhost` 或 `127.0.0.1`；
- 检查防火墙和端口；
- 确认服务器进程仍在运行。

### 中文乱码

PowerShell 可先切换 UTF-8：

```powershell
chcp 65001
uv run botc-automod
```

### 启动时模型请求失败

游戏会自动使用无模型或固定台词兜底。可检查网络、模型地址、API key 和额度，或重新运行：

```powershell
uv run botc-automod --setup
```
