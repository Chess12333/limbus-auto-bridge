# Limbus Auto Bridge

> ## ⚠️ 未完工 / WORK IN PROGRESS
>
> 这是个**半成品**，不是能直接用的成品工具。
>
> - 完整循环（抽人 → 生成遭遇 → 进关 → 选队 → 打 → 结算）**从来没有一次跑通过**
> - 每一步单独验证过，串起来没验证过
> - 坐标全是 1920×1080 量出来的，换分辨率要重调
> - 只有 Windows 能用
>
> 放上来是因为零件本身有价值（尤其 BepInEx 插件那部分），不是因为它能开箱即用。
> 想接手的话，看下面的「现状」表，从 ❌ 那几行开始。

把 **OBS + HTML 叠层 + Lethe/BepInEx 游戏** 串成一条自动化链的尝试。
目标：抽人 → 自动配 B 队 → 进关 → 配 A 队 → 自动打 → 自动结算 → 回到抽人。

---

## 组成

    Python 桥 (bridge/, HTTP 8787)
      ├─ SSE / 轮询  ──►  浏览器页面 (pages/)
      ├─ HTTP 8790   ──►  BepInEx 插件 (plugin-src/)  ──►  Lethe + 游戏内存
      └─ /site/      ──►  静态托管页面

| 目录 | 内容 |
|---|---|
| `bridge/` | Python 桥：感知、决策、动作、HTTP 服务、看门狗 |
| `plugin-src/LimbusAutoBridge/` | BepInEx IL2CPP 插件，直接读游戏内存 |
| `plugin-src/ApiDump/` | 挖游戏 API 签名的小工具（MetadataLoadContext） |
| `pages/` | 控制台 / 显示页 / 浮窗 / 战报（含桥联动补丁） |
| `server/` | 云端小服务（排行榜 / 战报 / 命令队列） |

---

## 现状

### ✅ 能用

| 模块 | 说明 |
|---|---|
| BepInEx 插件读内存 | `StageController.Phase / GetCurrentRound() / IsWin`、`BattleObjectManager` 全部单位、每个技能槽的技能 |
| 插件 HTTP 接口 | `/state` `/team` `/health` `/probe` `/dump` `/dumpobj` `/team/pick` |
| 桥的 HTTP | 面板、SSE 事件流、命令队列 + 轮询、静态托管 `/site/` |
| 看门狗 | `run.py` 挂了 4 秒内自动拉起（实测） |
| 抓帧 | PrintWindow，被遮挡/后台也能抓；ImageGrab 对 Unity 只会返回黑图 |
| 模板匹配 | 纯 numpy FFT 归一化互相关，帧级缓存 |
| 输入注入 | 点击 / 按键 / 滚轮 / 抢前台（AttachThreadInput） |
| 叠层显隐 | 按 `STAGE_PHASE` 切：加载实心、开打透明、结算淡回 |
| 遭遇生成 | 调 LimbusLoadEncounter CLI，把 B 队人格写成 Lethe 自定义遭遇 |
| 自动判定 | 读内存 `isWin` → 点 A胜/B胜 |

### ❌ 没做完

| 缺的 | 卡在哪 |
|---|---|
| 完整循环 | 从没端到端跑过一遍 |
| A 队选人 | 编队界面能读（`/team`），换人逻辑没写完也没验证 |
| 模板校准 | 仓库里的模板是别处抓的，实测 0.4–0.57，低于阈值 0.86 |
| 开战 | 还是点「To Battle」，没走游戏 API |
| 敌方行动配置 | 只摸到 `EnemyActionConfigurator.json` 结构，没做自动写入 |
| OBS 联动 | `obs.py` 写完了，但没在真实 OBS 上验证过（需要开 WebSocket） |
| 录制回放 | `record.py` 能录，但没录到过有效操作 |
| 分辨率 | 坐标写死 1920×1080 |

---

## 快速开始（能跑起来的部分）

### 1. 插件

需要 .NET SDK 8 和一份已装好 BepInEx(IL2CPP) 的 Limbus Company（Lethe 版）。

    cd plugin-src/LimbusAutoBridge
    # 改 csproj 里的 GameDir
    dotnet build
    copy bin\Debug\LimbusAutoBridge.dll <游戏目录>\BepInEx\plugins\

重启游戏后：

    curl http://127.0.0.1:8790/state
    {"ok":true,"inStage":true,"phase":"NONE","round":0,"running":false,"hasBattle":false}

### 2. 桥

只要 Python 3.10+ 和 `numpy`、`Pillow`。没有 opencv、没有 websocket-client、没有 pywin32。

    cd bridge
    copy config.example.json config.json     # 改里面的路径
    python start_bridge.py                   # 后台常驻 + 看门狗
    python start_bridge.py --status
    python start_bridge.py --stop

面板：http://127.0.0.1:8787/

### 3. 页面

桥把 `pages/` 挂到 `/site/`：

    http://127.0.0.1:8787/site/limbus-control.html

页面里 `const TOKEN=""` 要填你自己的，否则只有读权限。

---

## 插件接口

| 路径 | 用途 |
|---|---|
| `GET /state` | 阶段、回合、胜负、双方单位与技能槽 |
| `GET /team` | 编队界面状态：选了几人、都是谁、12 张卡分别是谁 |
| `GET /team/pick?ids=10101,10202` | 按人格 id 换人（走 `OnClickPortrait`，等价手点） |
| `GET /probe?q=类名` | 运行时反射搜类型 |
| `GET /dump?type=X` | 列 X 的属性和方法 |
| `GET /dumpobj?type=X` | 读单例对象当前值 |

⚠️ 游戏对象只能在主线程碰。插件用 MonoBehaviour 的 `Update` 每 250ms 采样，
HTTP 线程只读字符串快照——早期版本在后台线程直接读 `Instance`，会让游戏在加载阶段闪退。

## 桥接口

| 路径 | 用途 |
|---|---|
| `GET /` | 面板 |
| `GET /state` | 引擎状态 + 事件 + 页面清单 |
| `GET /events` | SSE 事件流 |
| `GET /cmd/poll?since=N` | 命令轮询（file:// 下 SSE 被拦时的兜底） |
| `POST /cmd` | 发命令：`start` `stop` `battleStart` `draw` `judge` `overlay` `flow` `key` `setConfig` |
| `GET /hello?page=名字` | 页面注册（用 Image 探针发，避免 CORS 预检） |
| `GET /site/...` | 静态托管 |

---

## 踩过的坑（留给后来人）

1. **`ImageGrab` 抓 Unity 窗口是纯黑**（std=0）。必须 `PrintWindow(PW_RENDERFULLCONTENT)` + GDI。
2. **IL2CPP 对象不能从后台线程读**。第一版直接开线程读 `Instance`，游戏加载阶段直接闪退。
3. **`SetForegroundWindow` 会被前台锁拒绝**。要先 `AttachThreadInput` 到当前前台线程，
   否则按键全打进别的窗口。
4. **`HttpListener` 绑 localhost 需要 URL ACL**，非管理员会被拒。改用 `TcpListener` 手写 HTTP。
5. **file:// 页面的 `location.origin` 是字符串 `"null"`**，拿它拼 URL 就是 `null/events`。
6. **中文 Windows 下 `tasklist` 输出是 GBK**，`subprocess(text=True)` 会解码崩。
   改用 `QueryFullProcessImageNameW`。
7. **`PRIMARY` 实例 id 会失效**：显示页重载后 `INST` 变了，控制台还记着旧的，
   命令被 `syncApply` 直接丢弃。用 `target: null` 广播。
8. **按钮可能被 disable**（轮盘在转时 `drawBtn.disabled`），`.click()` 静默无效，
   所以改成直接发命令而不是点按钮。
9. **`PlayerUnitFormationWithUISettings` 是 struct**，`GetCurrentFormation()` 返回副本，
   改它没用——要改里面的 `Formation` 引用。

---

## 隐私 / 你自己的配置

仓库里本机相关的信息全清掉了：

- **令牌**：页面里是 `const TOKEN=""`；`server.py` 从环境变量 `LIMBUS_TOKEN` 读，**为空直接拒绝写操作**
- **云端地址**：一律换成 `127.0.0.1:8080`
- **本机路径**：不写死，走 `LIMBUS_GAME_DIR` 环境变量或 `config.json`
- **构建产物**：`bin/` `obj/` `dist/` 已忽略

要自己填的：

| 要填的 | 在哪 |
|---|---|
| 游戏目录 | 环境变量 `LIMBUS_GAME_DIR`（编译插件 / ApiDump 用） |
| 桥的配置 | 复制 `bridge/config.example.json` 为 `config.json` |
| Lethe 目录 | `config.json` 的 `pvp.letheRoot` |
| LimbusLoadEncounter 路径 | `config.json` 的 `pvp.tool` |
| 云端令牌 | 页面里的 `TOKEN` + 服务端 `LIMBUS_TOKEN` |

---

## 致谢

- AALC — 战斗驱动（P+Enter / 守备）的思路来源
- Lethe / LimiNex — BepInEx IL2CPP 加载器
- LimbusLoadEncounter — 遭遇生成
- LimbusPvP / MirrorPvP / EnemyActionConfigurator — 各管一块

## License

MIT。游戏资源、第三方 mod 不属于本仓库范围。
