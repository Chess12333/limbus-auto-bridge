# LIMBUS 自动化桥（OBS + HTML + Lethe）

一条本地服务，把 OBS、HTML 控制台和 Lethe 里的游戏串起来。

    OBS（画面源 / 场景切换）
      |
    这个桥（感知 -> 决策 -> 动作）
      |
    HTML（控制台 / 显示页）  <->  Lethe 里的游戏

## 战斗怎么打：抄 AALC 的路子

主战绩参考 AALC（AhabAssistantLimbusCompany，github.com/KIYI671/AhabAssistantLimbusCompany）
的 `tasks/battle/battle.py`，核心就两条：

1. **常规回合 = P + Enter**。P 自动指派技能，Enter 开打。不依赖图像识别，最稳，
   也是 AALC 自己在高级策略失败时的兜底路径。
2. **策略需要时才切守备**。AALC 的做法是找技能栏左右边界、逐个罪人点技能、
   最后把整排连起来拖成"守备"。这里做的是简化版：按窗口比例点每个罪人的技能位，
   再点技能栏里的守备卡。

    常规回合   ->  p -> enter
    策略回合   ->  逐个罪人点技能位 -> 选守备卡 -> p -> enter

## 分工

| 环节 | 谁做 | 说明 |
|---|---|---|
| 抽人 | HTML 控制台（已有） | 桥只发命令，不碰抽签逻辑 |
| 开关战 | 这个桥 | P + Enter |
| 我方守备 | 这个桥 | 首回合 / 每 N 回合 / 手动触发 |
| **敌方行动方式** | **EnemyActionConfigurator mod** | 游戏内面板调敌人技能槽 |
| 结算 | 这个桥 | 模板命中或超时 |
| 循环 | 这个桥 | 抽人 -> 战斗 -> 结算 -> 抽人 |

敌方攻击方式归 mod 管，桥只负责在我方需要时把对应按键发过去
（`POST /cmd {"type":"key","payload":{"key":"F7"}}`），不重复实现 mod 已经做好的事。

## 启动

    cd limbus/auto
    python run.py                # 桥 + 面板
    python run.py --autostart    # 起来就跑

面板：http://127.0.0.1:8787/

## 依赖

Python 3.10+ 和 numpy、Pillow。没有 opencv、没有 websocket-client、没有 pywin32——
WebSocket、FFT 相关、SendInput 都是标准库 + ctypes 自己实现的。

## 安全阀

* `loop.dryRun = true`：只打日志不真的敲键。**默认开着**，确认无误后再关。
* `loop.maxTurns = 20`：打满这么多回合自动停手，避免战斗结束后还在菜单里狂按 Enter。
* 引擎只有收到 `battleStart` 才会动键盘；停止按钮立刻失效。

## 命令（POST /cmd）

| type | payload | 作用 |
|---|---|---|
| `start` / `stop` | — | 起停引擎主循环 |
| `battleStart` / `battleStop` | — | 起停战斗驱动 |
| `defend` | — | 下一回合全员守备 |
| `defendAll` | — | 切换"一直守备"模式 |
| `key` | `{"key":"F7"}` | 发任意按键（开 mod 面板等） |
| `setConfig` | `{"loop.turnIntervalMs":2500}` | 改配置并落盘 |
| `detectAll` | — | 把 templates/ 全部对一遍当前画面 |
| `scene` | `{"scene":"战斗"}` | 切 OBS 场景 |
| `draw` / `judge` / `abandon` ... | — | 转发给页面（控制台执行） |

## 策略配置

    "strategy": {
      "firstTurnDefend": false,      // 第一回合全员守备
      "defendTurns": [],             // 指定回合守备，如 [3, 7]
      "defendEveryNTurns": 0         // 每 N 回合守备一次，0 = 关
    }

## 抓画面为什么不截屏

游戏是 Unity/DirectX 窗口，`ImageGrab` 抓出来是全黑。
这里走 `PrintWindow(PW_RENDERFULLCONTENT)`，被遮挡、在后台都能拿到真实画面。
接上 OBS 之后可以改成 `GetSourceScreenshot`（`config.json` 里 `obs.useForCapture`）。

## 校准（模板部分才需要）

P+Enter 不需要任何模板。只有"识别到某画面才动手"的行为才需要：

    python calibrate.py --shot now.png
    python calibrate.py --find
    python calibrate.py --crop 开始战斗.png 900 820 354 156
    python calibrate.py --test

`--crop` 存完立刻回测，正常应该 score 接近 1.0；低于 0.86 说明分辨率/UI 缩放对不上，重裁。
守备坐标（`defend` 段）也是按比例给的，换分辨率要微调。

## 注意

* 游戏必须用 **Lethe Launcher** 启动的那个（`E:\lethe company`），mod 才生效。
* LimbusPvP 排位只允许 Lethe + LimbusPvP；打排位前把
  EnemyActionConfigurator / MirrorPvp / Execution 挪出 `BepInEx\plugins`。
* 装完新插件要重启游戏才会加载。
---

## 叠层显隐（OBS 浏览器源）

页面里加一行就能受桥控制：

    <script src="http://127.0.0.1:8787/overlay.js"></script>

已经加好的：`浮窗.html`、`limbus-lottery.html`。

行为：

| 时机 | 叠层 |
|---|---|
| 平时 / 抽人 | 显示 |
| 进入战斗（loading 淡出后） | 整页淡到全透明，只剩游戏画面 |
| 胜负判定出来 | 淡回显示 |

淡入淡出 850ms（`config.json` 的 `overlay.fadeMs`，改 overlay.js 里的 `FADE` 同步）。
手动控制：面板上的「显示 / 淡出」，或 `POST /cmd {"type":"overlay","payload":{"mode":"hide"}}`。

`overlay.enabled = false` 可以整块关掉。

## 常驻运行

`python run.py` 会占着终端。要后台常驻：

    python start_bridge.py           # 启动（关掉终端也不会停）
    python start_bridge.py --status  # 看状态
    python start_bridge.py --stop    # 停

也可以双击 `start_bridge.bat`。日志写在 `bridge.log`。

## OBS 接入

`obs.py` 是完整的 WebSocket v5 客户端（含认证），但 OBS 那侧要先开：

**OBS → 工具 → WebSocket 服务器设置 → 启用**，记下端口和密码，填进 `config.json`：

    "obs": {
      "host": "127.0.0.1", "port": 4455, "password": "你的密码",
      "source": "游戏采集源名",
      "useForCapture": false,      // true = 用 OBS 截图代替窗口抓帧
      "switchScenes": false        // true = 战斗/抽人自动切场景
    }

现在 4455 端口连不上，说明 OBS 里还没启用 WebSocket。
---

## 直接读游戏内存（BepInEx 插件）

模板识别只是兜底。真正的主路径是插件：它在游戏进程里直接读
`StageController` / `BattleObjectManager`，不需要认图。

**插件源码**：`cs/LimbusAutoBridge/`（C#，net6.0，BepInEx 6 IL2CPP）

    cs/LimbusAutoBridge/Plugin.cs
    cs/LimbusAutoBridge/LimbusAutoBridge.csproj

**编译**（需要 .NET SDK 8）：

    cd cs/LimbusAutoBridge
    dotnet build

**部署**：把 `bin/Debug/LimbusAutoBridge.dll` 复制到
`E:\lethe company\BepInEx\plugins\`，重启游戏。

**取数据**：

    curl http://127.0.0.1:8790/state

    {"ok":true,"inStage":true,"phase":"NONE","round":0,"running":false,"hasBattle":false}

进战斗后 `hasBattle` 变 true、`phase` 不再是 NONE，`units` 里是双方单位：

    {"id":101,"side":"PLAYER","hp":42,"maxHp":42,"mp":5,"pos":"DEFAULT",
     "actions":[{"slot":0,"done":false,"skillId":1010101}]}

给 Python 用：`gamestate.py` 的 `GameState`。

**调试接口**（运行时反射，不用重新编译）：

    /probe?q=ClassName      列出类型名
    /dump?type=X            列 X 的属性和方法
    /dumpobj?type=X         读单例对象当前的属性值

**注意**：游戏对象只能在主线程碰。插件里用一个 MonoBehaviour 的 Update
每 250ms 采样，HTTP 线程只读字符串快照——早期版本在后台线程直接读
`Instance`，会让游戏在加载阶段直接闪退。
## 看门狗（服务不会自己没了）

`start_bridge.py` 现在启动的是 `supervisor.py`，它守着 `run.py`：

    python start_bridge.py          # 启动（supervisor + run.py）
    python start_bridge.py --status # 看状态
    python start_bridge.py --stop   # 全停

实测：杀掉 run.py 后 4 秒自动拉起新进程，端口恢复。

日志：`bridge.log`（run.py 输出）、`supervisor.log`（启停记录）。

**开机自启**（可选，要的话执行一次）：

    powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\limbus-auto.lnk\"); $s.TargetPath='$(where python)'; $s.Arguments='<path>\auto\start_bridge.py'; $s.WorkingDirectory='<path>\auto'; $s.Save()"
---

## 谁执行命令（重要）

页面分工按实际布局定：

| 页面 | 谁打开 | 角色 |
|---|---|---|
| `limbus-control.html` | 你本地浏览器 | **执行者**：收到 draw/judge 就去点按钮 |
| `limbus-lottery.html` | OBS 浏览器源 | 显示轮盘，不执行桥命令 |
| `浮窗.html` / `战报.html` | OBS | 纯显示 |
| `limbus-auto.html` | 本地 | 自动化面板 |

`config.json` 里 `exec.executor` 默认 `control`。

**控制台用两条通道收命令**，任意一条通就行：

1. SSE：`GET /events`
2. 轮询：`GET /cmd/poll?since=N`（file:// 打开时 SSE 可能被拦，这条兜底，600ms 一次）

两条都按命令 id 去重，不会重复抽。

## OBS 浏览器源建议改成 http

现在 OBS 里是 `file://` 打开本地 html。file:// 页面加载 `http://127.0.0.1` 的脚本，
新版 CEF 可能按混合内容拦掉（`overlay.js` 就不生效）。

OBS 和桥在同一台机器时，把源的 URL 换成：

    http://127.0.0.1:8787/site/limbus-lottery.html

同源、无 CORS、无混合内容，叠层显隐也能正常淡入淡出。
`浮窗.html` / `战报.html` 同理：`/site/浮窗.html`、`/site/战报.html`。

## 排错

面板右上角「页面」标签显示当前接入的页面：

- 显示 `无`（黄色）→ 控制台没连上，Ctrl+F5 刷新，或直接开 `http://127.0.0.1:8787/site/limbus-control.html`
- 显示 `control` → 正常，可以点启动引擎

控制台 F12 里会打印 `[auto] cmd draw executed` / `skipped`。
---

## 各页面要不要接桥

| 页面 | 接什么 | 为什么 |
|---|---|---|
| `limbus-control.html` | 命令（SSE + 轮询） | **唯一执行者**：收到 draw/judge 去点按钮 |
| `limbus-lottery.html` | 只接 `overlay.js` | 显示轮盘，命令走它自己那套云端通道 |
| `战报.html` | 只接 `overlay.js` | 纯显示，读 `battles.json`，不用收命令 |
| `浮窗.html` | 只接 `overlay.js` | 纯显示 |
| `limbus-auto.html` | 面板本体 | — |

显示型页面**不需要**接命令通道：它们的数据从云端 `battles.json` / `state.json` 拉，
接了反而会和控制台重复执行（抽两次、判两次）。

## 自动结算怎么落地

引擎不直接写战报，而是**替你点「A 胜 / B 胜」**，剩下的记录链路原样复用：

    战斗结束 ──内存插件 isWin──> 引擎 ──cmd{judge, side:"A"}──> 控制台点判定按钮
                                                                    └─> 战报页记录

判据只认内存：

* 战斗中 `isWin` 变 `true` → 我方赢，判 `settle.playerWinSide`（默认 A）
* `in_battle` 由 true 变 false 却没等到 `isWin` → 我方输，判 `settle.playerLoseSide`（默认 B）
* 内存不可用 → 什么都不做，日志提示手动点

配置在 `config.json` 的 `settle` 段，面板上也有开关和「我方赢算 A/B」下拉。
## 叠层什么时候透明：按游戏阶段，不按命令

之前是「一开打就透明」，结果加载界面也被切走了。现在只认 `StageController.Phase`：

| 阶段 | 叠层 | 画面 |
|---|---|---|
| `NONE` / `WAIT` | 显示 | 主菜单 |
| `START_STAGE` / `START_WAVE` / `BEFORE_START_*` | **显示（实心）** | 加载 / VS |
| `WAIT_COMMAND` / `START_BATTLE` / `RUN_BATTLE` / `ROUND_END` … | **透明** | 真正在打 |
| `END_STAGE` / `BEFORE_END_STAGE` / `END_WAVE` | **显示（实心）** | 结算 / 胜负 |

名单在 `config.json` 的 `overlay.showPhases` / `overlay.hidePhases`，改名单就能改行为。

实测映射：

    NONE            -> show
    START_STAGE     -> show
    START_WAVE      -> show
    WAIT_COMMAND    -> hide
    RUN_BATTLE      -> hide
    ROUND_END       -> hide
    END_STAGE       -> show

页面本身也做了兜底：`html` 和 `body` 都有实心背景，透明**只**由 `overlay.js` 控制。
如果 OBS 浏览器源里填了「自定义 CSS」把背景设成透明，把它删掉，否则会盖过页面自己的背景。

引擎停止时会自动把叠层放回显示，不会留在透明状态。
