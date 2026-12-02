# 安卓手机做服务端 — 部署规划 v2

> 状态：**规划阶段，尚未执行任何操作**
> 更新：2026-11-28 · 基线快照：`botc-automod`（项目仍在修改中，细节可能变动，以实际代码为准）
> 对象：仓库根目录下的 `botc-automod/`

---

## 0. 四项决策的当前结论

| # | 事项 | 结论 |
|---|---|---|
| 1 | 构建环境 | **推荐 Android Studio（Windows 原生）**，备选 WSL2 走 README 原教旨路线。理由见 §3 |
| 2 | 模型打包 | **不打包** → 跳过 `fetch_llama.sh`，**NDK 也不需要**，安装量大幅下降 |
| 3 | 云模型 | **设置界面已存在，无需开发**；但发现一个真实缺口（Anthropic 选项在安卓上不可用），见 §4 |
| 4 | 目标机型 | 小米（HyperOS）→ 后台保活与安装有多个 MIUI 特有坑，见 §5 |

---

## 1. 技术路线调研：Python 程序怎么做成安卓 APK

> ⚠️ **诚实说明**：本次尝试在线检索时，`chaquo.com` 等域名被本机网络策略拦截，搜索工具也未返回带链接的真实结果。以下为基于既有知识的路线对比，**非实时网页结论**；涉及具体版本号的地方请以官网为准。

| 路线 | 原理 | 对本项目的适配度 |
|---|---|---|
| **Chaquopy** | Gradle 插件，把 CPython 交叉编译进 APK，Java/Kotlin 与 Python 互相调用 | ⭐ **本项目已在用**。`android/` 目录就是它 |
| Buildozer / python-for-android | Kivy 系工具链，`buildozer.spec` 一把梭 | 不适配。本项目是原生 Android UI（Java Activity + Service），不是 Kivy 界面 |
| BeeWare Briefcase | Toga 跨平台 UI | 不适配。UI 要重写 |
| 完全用 Kotlin/Java 重写 | 抛弃 Python 服务端 | 代价最大，不采用 |

**结论：继续用 Chaquopy，不换技术栈。** 本项目已选定且跑通设计，换栈等于重做。

### 构建产物有哪几条路

| 路线 | 做法 | 评价 |
|---|---|---|
| **R1. Android Studio（Windows 原生）** ⭐ | 装 Android Studio → 打开 `android/` 目录 → 它自带 JDK 21 + SDK Manager → 设好 `BOTC_BUILD_PYTHON` → Build APK | **推荐**。GUI 包办 JDK/SDK，省去手工 sdkmanager。README 说"Linux 或 macOS"的主因是 `fetch_llama.sh`（bash 脚本 + `llvm-strip`），而决策 2 已决定**不打包模型 → 该脚本整段跳过**，这条障碍消失 |
| R2. WSL2 + Ubuntu + CLI | `wsl --install -d Ubuntu`，在 Linux 内装 JDK 21 + cmdline-tools + Python 3.12，按 README 命令构建 | 备选。最贴合 README，但本机 WSL 目前只有 `docker-desktop` 一个发行版，需新建 Ubuntu，步骤更多 |
| R3. GitHub Actions 云端构建 | 推仓库到 GitHub，用 `ubuntu-latest` runner 构建 APK，再下载 artifact | **与你的既定偏好冲突**：你明确要求 botc-automod 纯本地、不 push、不用远端/git 工作流。仓库虽已配 `origin → Carbonpoint/botc-automod`，但未经你同意我不会推。列为"若你松口则最省事"的备选 |
| R4. Docker 内构建 | 本项目有 Dockerfile，但那是**跑服务端**的，不是构建 APK 的 | 不适用 |

---

## 2. 构建前置条件（按决策 2 裁剪后）

| 项 | 是否必需 | 说明 |
|---|---|---|
| Android Studio（较新版本） | ✅ | AGP 已锁 **9.2.1**，是很新的版本，AS 过旧会拒绝同步 |
| JDK 21 | ✅ | AS 自带；CLI 路线需自装 |
| Android SDK `platforms;android-36` | ✅ | `compileSdk = 36` |
| `platform-tools` | ✅ | adb 安装用 |
| **NDK** | ❌ **不需要** | 仅用于 strip llama.cpp 的 `.so`；不打包模型即无原生库可 strip |
| Python **3.12** | ✅ | Chaquopy `version = "3.12"`，`buildPython` 要求同版本。**本机目前只有 Python 3.13**（`C:\Program Files\Python313`），需补 3.12：`uv python install 3.12`（uv 0.11.16 已装），再用 `BOTC_BUILD_PYTHON` 指向它 |
| `fetch_llama.sh` | ❌ **跳过** | 决策 2：不打包模型 |
| 网络 | ✅ | 构建时要下 Gradle 9.8.0、AGP 9.2.1、Chaquopy 17.0.0，以及 PyPI 上的 starlette/uvicorn/wsproto/segno。国内可能慢，必要时挂代理 |

**产物预估**：`app-debug.apk` 约 30MB 量级（无 llama.cpp，比 README 写的 34MB 略小）。

---

## 3. 构建步骤（待批准后执行，R1 路线）

```
1. 安装 Android Studio（让它的 SDK Manager 装上 Android 36 + platform-tools）
2. uv python install 3.12          # 补构建机缺的 Python 3.12
3. 设环境变量 BOTC_BUILD_PYTHON = <uv python 3.12 的路径>
4. Android Studio 打开  xrzl\botc-automod\android
5. Gradle 同步 → Build → Build APK(s)
6. 产物：android\app\build\outputs\apk\debug\app-debug.apk
```

备选 R2（WSL2）命令与 README 一致，只是同样跳过 `./fetch_llama.sh`。

### 需验证的不确定项（我无法在此环境确认）

- [ ] AGP 9.2.1 要求的 Android Studio 最低版本
- [ ] Chaquopy 17.0.0 是否满足 **16 KB 页大小**要求（Android 16 时代新机型；Chaquopy 自带原生库，版本太旧可能在 16KB 页设备上装不上或崩）。这是本项目选用的版本都很新，大概率已支持，但**必须在真机上验证**
- [ ] Chaquopy 在 Windows 构建主机上的兼容性（官方文档说支持 Linux/macOS/Windows，但本项目 README 只验证过 Linux/macOS）

---

## 4. 云模型（决策 3）

### 4.1 好消息：设置界面已经有了，不用开发

`MainActivity.java` 里的 `artistSection()` 已实现完整配置：

- 4 个单选：无模型 / 打包模型 / 局域网 Ollama / 云端服务
- 云端：**provider 下拉**（Anthropic、OpenAI、Google Gemini、OpenRouter、Other OpenAI-compatible）+ **API Key 输入**（密码框）+ **模型名** + Save 按钮
- 读写走 `botc_automod.android` 的 `get_artist` / `set_artist`，落到 `<data>/config/botc-automod/config.json`

（UI 文案目前是英文，若要中文界面是后续可选项，不影响功能。）

### 4.2 ⚠️ 发现的真实缺口：Anthropic 选项在安卓上会用不了

`android/app/build.gradle.kts` 的 Chaquopy pip 只装了 **starlette / uvicorn / wsproto / segno** 四个纯 Python 包，**没有 `anthropic`**。而代码里：

- OpenAI / Gemini / OpenRouter / stepfun / custom 后端 → 用标准库 **`urllib.request`** 发请求 → **安卓上直接可用** ✅
- **Anthropic 后端 → `import anthropic`（官方 SDK）** → 安卓上缺失，选中会报错 ❌

而 App 的 provider 下拉里 **"Anthropic (Claude)" 排在第一个**，用户很可能第一个就选它然后失败。

### 4.3 三种处理方案（按推荐排序）

| 方案 | 做法 | 评价 |
|---|---|---|
| **A. 零代码改动** | 云端选 **OpenAI / Gemini / OpenRouter / custom**，都能用 urllib 直连。想用 Claude 就走 **OpenRouter 选 claude 模型** | ⭐ 推荐。立刻可用，无风险 |
| **B. 小改动（约 40-60 行）** | 给 `translate.py` 加一个基于 `urllib` 的 Anthropic Messages API 实现（就是个 JSON POST），替掉 SDK 依赖 | 干净、纯标准库、安卓可用。需要动源码，但改动小且自洽 |
| **C. 直接装 SDK** | `chaquopy { pip { install("anthropic") } }` | ❌ **不推荐**。`anthropic` 依赖 pydantic-core 和 jiter，都是 Rust 原生扩展，**没有安卓 wheel**，构建极可能失败 |

**建议先按 A 上线，B 作为后续增强**（正好你项目还在改，可以顺手做掉）。

---

## 5. 小米机型（决策 4）注意事项

> K100 Pro Max 的具体系统版本我无法核实，以下按"近年的小米旗舰 + HyperOS + Android 15/16 时代"给注意事项。请你在手机上确认：设置 → 我的设备 → 版本号/Android 版本。

### 5.1 安装环节（MIUI 特有坑）

1. 传 APK 到手机后点击安装，若被拦：**设置 → 隐私保护 → 纯净模式 → 关闭**（或"允许此次安装"）。MIUI 的纯净模式会强制要求小米账号校验，是最常见的卡点
2. 或走 USB 调试：手机开开发者选项 + USB 调试，电脑 `adb install app-debug.apk`

### 5.2 后台保活（决定服务会不会中途死掉）

代码侧已做：前台服务 + 常驻通知 + Stop 按钮 + `WifiLock(HIGH_PERF)` + WakeLock。
手机侧还需手动放权，否则 MIUI 的省电策略仍可能杀服务：

| 设置项 | 路径（不同 HyperOS 版本措辞略不同） |
|---|---|
| 省电策略改"无限制" | 设置 → 应用设置 → 应用管理 → Clocktower Host → 省电策略 → **无限制** |
| 锁定后台 | 最近任务卡片 → 长按/下拉该卡片 → **加锁** |
| 允许后台联网 | 应用管理 → 权限管理 → 后台联网（部分版本在"省电策略"附近）→ 允许。**关掉会导致玩家连不上** |
| 关闭神隐/智能省电限制 | 设置 → 电池与性能 → 关掉对该应用的神隐模式限制 |
| **通知权限必须给** | Android 13+ 需要 `POST_NOTIFICATIONS`。不给的话服务仍在跑，但**看不到常驻通知和 Stop 按钮** |

### 5.3 网络

- 玩家与手机连**同一 Wi-Fi**，或**手机开热点**、玩家连热点（App 能识别热点 IP）
- 端口固定 **8000**，不可配置
- 若玩家连不上：查是否同网段、路由器是否开了 AP 隔离

### 5.4 数据与卸载

- 存档在 App 内部存储 `files/data/games/`（running / paused / completed）
- **卸载 App = 删存档**。卸载前先用游戏内 Archive 页导出 `.md`
- 存档 `.md` 可与电脑端互相拷贝迁移

---

## 6. 端到端验证清单（构建安装后逐项过）

- [ ] APK 能安装、能启动；无 16KB 页大小报错（§3 待验证项）
- [ ] 点「Turn the server on」→ 通知栏出现常驻通知（验证通知权限已授）
- [ ] App 显示二维码，另一台手机扫码能打开加入页
- [ ] 建房间 → 选剧本 → 玩家加入 → 走完一夜+一日投票，无掉线
- [ ] 切后台 / 锁屏 5 分钟，服务仍存活（验证省电策略与加锁生效）
- [ ] 存档落盘，杀进程重启后能恢复
- [ ] 云端模型：按 §4.3 方案 A 选一个 provider，保存后**关服务再开**，Artist 提问能被正确理解并确认
- [ ] 通知栏 Stop 能干净停止服务
- [ ] 走热点场景：玩家连热点能加入

---

## 7. 风险与回退

| 风险 | 影响 | 缓解 |
|---|---|---|
| Windows 上构建失败（README 未验证 Windows） | 阻塞 | 退 R2（WSL2）；仍不行再议 R3（需你授权 push） |
| 16KB 页大小不兼容（新机型） | 装不上/崩溃 | 升级 Chaquopy 版本；已在 §3 列为待验证 |
| MIUI 杀后台 | 服务中断 | §5.2 五项设置逐一放权 |
| 选了 Anthropic 但 SDK 缺失 | Artist 失效 | 按 §4.3 改用 A 或做 B |
| 误卸载丢存档 | 数据丢失 | 定期导出 `.md` |
| 端口 8000 被占 | 起不来 | 重启手机 |

**回退**：电脑端 `uv run botc-automod` 继续可用，两边 `.md` 存档互通。

---

## 8. 待你确认 / 授权的事项

1. **构建路线**：R1（Android Studio，推荐）还是 R2（WSL2）？（R3 需你授权 push，我不会擅自推）
2. **云模型 provider**：先用 §4.3 方案 A（OpenAI/Gemini/OpenRouter 零改动）？是否要我做方案 B（urllib 版 Anthropic）？
3. **界面语言**：App 内文案目前是英文，要不要中文化？（纯增量，不影响功能）
4. **真机信息**：K100 Pro Max 的 Android 版本号，以及是否愿意按 §5.2 放权
5. **何时进入执行**：我会等你明确说"开始"再动手；项目修改期间如需同步，告诉我基线 commit/时间点

---

## 附：本次核实记录（未改动任何文件）

| 文件 | 核实到的内容 |
|---|---|
| `android/build.gradle.kts` | AGP **9.2.1**、Chaquopy **17.0.0**（版本均很新） |
| `android/settings.gradle.kts` | 仓库源 google / mavenCentral / gradlePluginPortal |
| `android/app/build.gradle.kts` | Chaquopy Python **3.12**；pip 仅 4 个纯 Python 包；**无 anthropic** |
| `android/gradle/wrapper/gradle-wrapper.properties` | Gradle **9.8.0** |
| `android/app/src/main/AndroidManifest.xml` | 权限齐全（含 FOREGROUND_SERVICE_SPECIAL_USE、POST_NOTIFICATIONS） |
| `android/.../MainActivity.java` | **Artist 设置界面已实现**（4 选项 + provider 下拉 + Key + 模型名 + Save） |
| `android/.../ServerService.java` | 端口固定 8000；WifiLock + WakeLock；数据目录 `files/data` |
| `src/botc_automod/android.py` | `start/stop/get_artist/set_artist/qr_png`；非交互，无配置默认 `none` |
| `src/botc_automod/artist/translate.py` | OpenAI 系走 **urllib**；Anthropic 走 **SDK**（缺口根因） |
| `src/botc_automod/__init__.py:121` | `setup_artist` 非交互分支 |
| 本机环境 | uv 0.11.16 ✅ / Python **3.13 only** ❌ / JDK ❌ / Android SDK ❌ / WSL 仅 docker-desktop / C 盘余 228G ✅ |
