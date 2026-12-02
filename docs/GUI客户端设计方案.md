# wxexport GUI 客户端设计方案（v1）

> 目标：在现有 CLI / 核心库之上，提供一个**现代化的桌面图形界面**，让非技术用户也能完成「检测账号 → 获取密钥 → 选择会话 → 导出 → 预览」的全流程，无需记忆命令行参数。

> **实现状态（2026-12）**：M1 工程骨架已落地（`gui/` 包 + 主窗口 + 5 步占位页，已在 Flet 1.1.4 下通过无窗口冒烟），M2 起接入真实功能。GUI 框架选定 **Flet 1.x**。本文档为 `feature/gui` 分支的设计依据；具体实现以源码和 README 为准。

---

## 1. 背景与目标

### 1.1 为什么要做 GUI

当前 wxexport 以 CLI 形态发布（`pip install wxexport` 后用 `wxexport export ...`），功能完整但存在门槛：

- 参数较多（`--wxid` / `--out` / `--key` / `--chat` / `--full` / `--no-official` 等），普通用户难以一次记对；
- 密钥获取、账号选择、导出范围这些关键决策没有可视化引导，出错后只能看终端日志；
- 导出结果要再开终端跑 `wxexport preview` 才能看，链路割裂；
- 长时间任务（内存扫描、全量解密、媒体导出）在终端里只有文本滚动，缺乏进度、剩余时间和取消能力。

GUI 的目标是**降低使用门槛**，而不是替换 CLI：CLI 仍保留给脚本化和高级用户，GUI 是同一份核心库的另一个前端。

### 1.2 目标（MVP）

| 目标 | 说明 |
| --- | --- |
| 账号可视化检测 | 自动发现本机已登录的 3.x / 4.x 账号，显示 wxid、客户端版本、数据目录 |
| 密钥获取引导 | 自动从运行中的微信进程内存取密钥；失败时引导手工输入 `--key` 或导入已解密库（`--db-dir`） |
| 会话选择 | 列出所有会话（含头像、名称、消息数、最后消息时间），支持搜索、全选/反选、按类型过滤 |
| 导出配置 | 输出目录、格式（JSONL / JSON Bundle）、媒体开关、语音转码、是否跳过公众号等选项可视化 |
| 任务执行与进度 | 后台线程执行，实时进度条、速度、已导出条数、日志流、可取消、可断点续跑 |
| 结果预览 | 导出完成后一键打开内置预览（复用现有 `preview/index.html`），或在资源管理器中打开输出目录 |

### 1.3 非目标（明确不做）

- 不重写核心解密 / 解析 / 导出逻辑——GUI 只调用现有 `wxexport` 包的公开 API；
- 不做云同步、在线解析、聊天记录编辑、数据回写微信；
- 不做跨平台（首版仅 Windows 10/11，与核心库一致）；
- 不替换 CLI，CLI 与 GUI 共用同一份核心代码。

---

## 2. 技术选型

### 2.1 候选框架对比

| 维度 | Flet 1.x（选定） | PySide6 (Qt6) | Tauri | NiceGUI | CustomTkinter |
| --- | --- | --- | --- | --- | --- |
| 渲染方式 | Flutter（桌面端 Impeller） | 原生 Qt 控件 | 系统 WebView | 本地 Web 服务 | Tkinter 主题 |
| 视觉美观度 | 高（Material 3；1.1 起可选 shadcn/ui 风格与中性主题） | 中（原生控件，需自行美化） | 高（前端自由） | 中 | 中低 |
| Python 纯写 | 是 | 是（官方绑定） | 需 Rust 后端或 Python sidecar | 是 | 是 |
| 原生 Windows 集成 | 中（窗口/对话框够用，托盘、任务栏进度较弱） | 强（任务栏、托盘、原生对话框） | 强 | 弱（浏览器内） | 中 |
| 复杂表格/大数据量 | 中（`ft.ListView` 懒加载 / 分页，超大数据需优化） | 强（QTableView 虚拟化） | 中（前端实现） | 中 | 弱 |
| 线程/异步模型 | 成熟（`async` + `page.run_task()` + `asyncio.to_thread`） | 成熟（QThread + 信号槽） | 前端异步 | asyncio | 弱 |
| 复用现有 HTML 预览 | `ft.UrlLauncher` 系统浏览器（兜底）/ `ft.WebView` 内嵌（桌面端需验证） | `QWebEngineView` 直接嵌入 | 天然 webview | 天然 | 难 |
| 打包方式 | `flet build`（Flutter SDK，Python 运行时内嵌进程内）/ `flet pack`（PyInstaller） | PyInstaller onedir | 自有构建链 | 需带 Python 运行时 | PyInstaller |
| 打包体积 (exe) | ~50–80 MB | ~80–150 MB | ~10–20 MB（+ Python sidecar 则变大） | 需带 Python 运行时 | ~30–50 MB |
| 成熟度 / 生态 | 中高（1.x，活跃迭代，shadcn/ui + Impeller） | 高（Qt 数十年） | 高（Rust 侧） | 中 | 中 |
| 许可 | Apache-2.0 | LGPL（动态链接可闭源） | Apache-2.0 / MIT | MIT | MIT |

### 2.2 结论：首选 Flet 1.x

理由：

1. **视觉美观，开发效率高**：用户明确偏好更美观的 UI。Flet 基于 Flutter 渲染，1.1 起支持 shadcn/ui 风格控件与更干净的中性主题，桌面端用 Impeller 渲染器，开箱即得现代化观感；纯 Python 写界面，无需 HTML/CSS/JS，迭代速度快。
2. **异步模型够用且简单**：内存扫描、解密、媒体导出是长时间任务。Flet 原生支持 `async` 事件处理器，后台任务用 `page.run_task()` 调度协程，CPU 密集部分用 `asyncio.to_thread()` 卸到线程池，UI 通过 `page.update()` / 控件 `update()` 刷新——比 Qt 信号槽的样板代码更少，足够覆盖本项目需求。
3. **跨端一致，后续可扩展**：同一套 Flet 代码可跑桌面、Web、移动端；首版只做 Windows 桌面，但保留了未来出 Web 版（内网预览）的可能。
4. **打包链路现代化**：`flet build` 基于 Flutter SDK，把 Python 运行时内嵌进可执行文件进程内运行，启动快、产物干净；旧的 `flet pack`（PyInstaller）仍可用作兜底。
5. **许可宽松**：Apache-2.0，无 LGPL 动态链接的合规顾虑。

**代价与对冲**：
- Flet 的原生 Windows 集成（托盘、任务栏进度）弱于 Qt——首版不依赖这些能力，需要时可用 `pywin32` 补齐。
- 会话列表超大数据量（数千条）需用 `ft.ListView` 懒加载或分页，不能无脑全量渲染——在 M3 专项验证。
- `ft.WebView` 在 Windows 桌面端内嵌网页的支持需实测，首版预览先用 `ft.UrlLauncher` 打开系统浏览器兜底，内嵌作为 M5 增强项。

### 2.3 依赖与引入方式

- GUI 依赖作为**可选 extra** 引入，不污染默认安装（保持 CLI 用户的轻量依赖）：
  ```toml
  [project.optional-dependencies]
  gui = ["flet>=1.0,<2"]
  voice = ["pilk>=0.2; python_version < '3.14'"]
  ```
- 安装：`pip install "wxexport[gui]"`；启动入口新增 `wxexport-gui`（或 `wxexport gui` 子命令）。
- 核心依赖（`pycryptodome` / `lz4` / `zstandard` / `pywin32`）不变。

### 2.4 已验证的 Flet 1.1.4 API 备忘（M1 实测确认）

Flet 1.x 跨版本存在不兼容变更，UI 代码**只许使用下方已在当前安装版本（1.1.4）下实测通过的 API**；升级 `flet` 依赖前必须重跑无窗口冒烟校验。

| 事项 | 正确写法（1.1.4） | 备注 / 易踩坑 |
| --- | --- | --- |
| 图标常量 | `ft.Icons.SEARCH` | 必须用大写 `Icons` 命名空间；`ft.icons` 只是模块壳，取不到常量 |
| 内边距 | `ft.Padding.only(left=, top=, right=, bottom=)` | 关键字参数形式，无位置参数 |
| 外边距 | `ft.Margin.only(left=, top=, right=, bottom=)` | 同上 |
| 按钮 | `ft.FilledButton` / `ft.OutlinedButton` / `ft.TextButton` | `ft.ElevatedButton` 已移除 |
| 启动入口 | `ft.run(main, name=..., view=ft.AppView.FLET_APP)` | `ft.app` 现为模块，不可调用 |
| 窗口属性 | `page.window.width` 等 | `page.window` 是运行时实例属性，在 `main(page)` 内设置，不是类属性 |
| 后台任务 | `page.run_task(coro)` | 调度协程到事件循环；CPU 密集部分再套 `asyncio.to_thread` |

无窗口冒烟方法（沙箱无显示器时）：导入各模块并对每步调用 `pages.build_page(key)` 构造真实控件树，可在不弹窗的前提下捕获绝大多数 API 错误。

---

## 3. 总体架构

核心原则：**GUI 是薄表现层，所有业务逻辑复用现有 `wxexport` 包**，不复制、不旁路。

```mermaid
flowchart TB
    subgraph GUI[GUI 表现层 feature/gui]
        direction TB
        G1[主页面 Page / ft.View]
        G2[页面: 检测/账号/配置/执行/预览]
        G3[预览 WebView / 系统浏览器]
    end
    subgraph TASK[异步任务层]
        T1[page.run_task 后台协程]
        T2[asyncio.to_thread CPU 密集卸载]
        T3[取消标志 CancellationToken]
    end
    subgraph CORE[现有核心库 wxexport 已实现]
        C1[source.discovery  账号发现/版本识别]
        C2[key.memory/memory4  内存取密钥]
        C3[key.store  DPAPI 密钥缓存]
        C4[crypto  解密]
        C5[schema/model  解析归一化]
        C6[export.exporter  导出]
        C7[media  媒体处理]
        C8[preview  HTML 预览]
    end
    G1 --> G2 --> T1
    T1 --> C1 & C2 & C3 & C4 & C5 & C6 & C7
    T1 --> G1
    C8 --> G3
```

分层说明：

| 层 | 职责 | 复用情况 |
| --- | --- | --- |
| GUI 表现层 | 窗口、页面、控件、用户交互；只做数据展示与参数收集 | 新增（`src/wxexport/gui/`） |
| 异步任务层 | 把核心库的同步/长任务搬到后台协程/线程池，结果回写 UI 状态 | 新增（薄封装） |
| 核心库 | 账号发现、密钥、解密、解析、导出、媒体、预览 | **完全复用**，不改 |

---

## 4. 界面与交互设计

### 4.1 主窗口结构

单窗口 + 左侧导航 / 顶部步骤条，右侧主内容区。整体采用**向导式 + 可回退**的流程，但每一步都可独立访问。

```
┌──────────────────────────────────────────────────────────────┐
│  wxexport  导出微信聊天记录                          [设置][_][□][×] │
├──────────┬───────────────────────────────────────────────────┤
│          │                                                   │
│ ① 检测   │   主内容区（按当前步骤切换页面）                   │
│ ② 账号   │                                                   │
│ ③ 配置   │                                                   │
│ ④ 导出   │                                                   │
│ ⑤ 预览   │                                                   │
│          │                                                   │
└──────────┴───────────────────────────────────────────────────┘
```

### 4.2 各页面说明

**① 检测页（Detect）**

- 启动时自动调用 `source.discovery` 扫描本机微信；
- 显示卡片列表：客户端图标（3.x/4.x）、wxid、备注（若可读）、客户端版本、数据目录路径、是否正在运行；
- 「刷新」按钮重新扫描；底部「下一步」进入账号选择。
- 未检测到账号时：明确提示「请先登录 PC 微信并保持运行」，并给出 `--db-dir` 导入模式入口。

**② 账号与密钥页（Account & Key）**

- 选中账号后显示：数据目录、需要的权限（若读内存失败，提示「以管理员身份重启」）；
- 密钥状态：自动尝试从内存获取 → 成功显示「✓ 已获取（来自进程内存，已用 DPAPI 缓存）」；失败显示原因 + 两个兜底入口：
  - 手工粘贴 Hex Key（`--key`）；
  - 选择已解密数据库目录（`--db-dir`）；
- 「测试密钥」按钮：用该密钥尝试解密首页，给出成功/失败反馈。

**③ 导出配置页（Export Config）**

| 配置项 | 控件 | 对应 CLI 参数 |
| --- | --- | --- |
| 输出目录 | 目录选择对话框（默认 `~/wxexport_out/<wxid>`） | `--out` |
| 导出格式 | 单选：JSONL（默认）/ JSON Bundle | `--json` |
| 导出范围 | 会话列表（见下） | `--chat` |
| 导出媒体 | 复选框（图片/语音/视频/表情/文件） | 媒体开关 |
| 语音转 WAV | 复选框（需 `pilk`） | voice extra |
| 跳过公众号 | 复选框 | `--no-official` |
| 全量重导 | 复选框（默认关，走增量） | `--full` |

**会话列表**：表格展示会话（头像、名称/备注、类型、消息数、最后消息时间），支持：
- 顶部搜索框过滤名称/wxid；
- 表头排序（消息数、时间）；
- 全选 / 反选 / 按类型批量选择；
- `ft.ListView` 懒加载或分页，承载数千会话不卡（M3 验证性能）。

**④ 执行页（Run）**

- 开始导出后进入此页：
  - 总体进度条 + 当前阶段文字（正在扫描 / 正在解密数据库 / 正在导出会话 X / 正在处理媒体）；
  - 当前会话进度（已导出 / 总数、速度 msg/s、预计剩余时间）；
  - 实时日志面板（可滚动、可复制、可导出为文件），区分 info/warn/error 颜色；
  - 「取消」按钮：安全中断，已完成的会话保留，支持下次续跑；
  - 错误摘要：失败的会话/文件列表 + 原因，可展开查看。
- 完成后：汇总卡片（导出会话数、消息数、媒体数、未解析数、耗时）+「打开预览」「打开输出目录」按钮。

**⑤ 预览页（Preview）**

- 首版用 `ft.UrlLauncher` 打开系统默认浏览器，加载 `127.0.0.1` 上由 `wxexport.preview` 启动的本地服务（与 CLI 的 `wxexport preview` 同源）；
- M5 增强：评估用 `ft.WebView` 在窗口内直接内嵌预览（Windows 桌面端支持需实测，不通过则保持浏览器方案）；
- 预览服务生命周期与 GUI 绑定，关闭窗口时停止。

### 4.3 全局交互

- **设置**：主题（浅色/深色/跟随系统）、语言（中文/英文预留）、默认输出目录、是否缓存密钥、日志级别；
- **管理员权限**：若检测到需要读内存但当前非管理员，提示并提供「以管理员重启」（UAC 提权）入口；
- **首次启动向导**：首次运行弹出简短引导（数据来源说明、安全声明、杀软误报说明 + 白名单指引）。

---

## 5. 异步与并发模型（关键）

GUI 最容易出问题的地方是「长任务卡住界面」。Flet 的事件循环跑在单线程，所有耗时操作必须卸到后台，设计如下：

### 5.1 后台任务模式

每个耗时操作封装为一个 `async` 协程，通过 `page.run_task()` 调度到后台运行；其中 CPU 密集的纯计算（解密、媒体转码）用 `asyncio.to_thread()` 卸到线程池，避免阻塞事件循环：

```python
class ExportTask:
    def __init__(self, page, config, cancel_token):
        self.page = page
        self.config = config
        self.cancel_token = cancel_token

    async def run(self):
        # IO 等待（读内存、文件）直接 await；CPU 密集用 to_thread
        await self.page.run_task(self._export_worker)

    async def _export_worker(self):
        for session in sessions:
            if self.cancel_token.is_set():
                break
            await asyncio.to_thread(self._decrypt_one, session)
            self._on_progress(stage, current, total)

    def _on_progress(self, stage, current, total):
        # 在协程内直接更新控件状态，最后调用 update()
        self.progress_bar.value = current / total
        self.stage_text.value = stage
        self.progress_bar.update()
```

- 事件处理器（`async def on_click`）里**只触发任务、不直接调用**耗时的核心库函数；
- UI 更新统一走控件 `.value` / `.controls` 赋值后 `.update()`，由 Flet 自动在事件循环线程刷新，天然线程安全；
- 从 `asyncio.to_thread()` 的工作线程回写 UI 时，把更新逻辑包成一个协程再 `page.run_task()` 调度回主线程，避免跨线程直接改控件。

### 5.2 取消机制

- GUI 持有一个 `CancellationToken`（线程安全的 `threading.Event` 或 `asyncio.Event`）；
- 核心库的导出循环在每个会话/每批消息后检查该标志，收到取消则**优雅停止**（写完当前会话的合法 JSONL，更新 `state.json`），保证下次可续跑；
- 协程侧可配合 `task.cancel()` 中止等待，但核心库侧的取消仍是「协作式」，不强制 kill 线程，避免文件损坏。

### 5.3 日志与进度节流

- 日志/进度更新可高频触发，UI 端用**节流**（如每 100ms 批量 `update()` 一次）防止频繁重绘拖慢界面；
- 大批量日志追加到列表后，只在节流窗口结束时统一 `update()`，而不是每条都刷新。

---

## 6. 与现有 CLI/库的集成边界

- **不修改** `src/wxexport/` 下的核心模块（`crypto/`、`key/`、`schema/`、`model/`、`export/`、`media/`、`source/`）；
- GUI 新增代码放在 `src/wxexport/gui/`，作为包的子模块：
  ```
  src/wxexport/gui/
      __init__.py
      app.py            # ft.run(main) 入口
      main_page.py      # 主页面 + 页面切换（ft.View / 路由）
      pages/            # 各页面
      tasks/            # 后台异步任务封装（run_task / to_thread）
      widgets/          # 复用控件（会话列表、日志面板等）
  ```
- 核心库若缺少 GUI 需要的细粒度回调（如逐会话进度），以**最小增量**方式在核心库暴露可选的回调参数（向后兼容，CLI 不受影响），不在 GUI 里复制逻辑；
- CLI 与 GUI 共用同一份配置解析与默认值，避免两套参数定义漂移。

---

## 7. 设置与数据持久化

| 数据 | 存储位置 | 说明 |
| --- | --- | --- |
| GUI 设置（主题、默认目录等） | `%APPDATA%/wxexport/gui_config.json` | 普通明文 |
| 密钥缓存 | 现有 `.wxexport/`（Windows DPAPI，当前用户可解） | 复用，GUI 不另存 |
| 导出状态 | 现有 `state.json` / `state4.json` | 复用，支持续跑 |
| 最近导出记录 | GUI 配置里存最近 5 个输出目录 | 方便快速重导 |

---

## 8. 安全与杀软误报的 GUI 侧应对

GUI 不会让工具「绕过」杀软，但可以把误报的影响降到最低：

1. **首次启动安全声明**：明确告知用户工具行为（只读、不联网、不改原始数据），与 README 一致；
2. **白名单引导**：检测到 360/Defender 拦截（如读内存失败且错误码指向权限/拦截）时，弹窗给出「如何加入信任区」的指引，而不是静默失败；
3. **行为可解释**：GUI 上每一步都显示「正在做什么」，日志可导出，便于用户自证清白或向杀软厂商申诉；
4. **打包形态**：优先 `flet build`（Python 运行时内嵌进程内，无 `onefile` 自解压到临时目录的高风险特征），并对 exe 做代码签名以降低未知程序评分；
5. **不做免杀**：明确不做加壳、混淆特征码、API unhook 等规避检测行为。

---

## 9. 打包与分发

- **形态**：优先用 `flet build windows` 打包——基于 Flutter SDK，把 Python 运行时与依赖内嵌进 exe 进程内运行，启动快、产物干净（不依赖系统 Python）；旧的 `flet pack`（PyInstaller 封装）作为兜底；产出安装包（可选 Inno Setup 或直接 zip）；
- **体积**：预计 50–80 MB（Flutter 引擎 + Python 运行时；首版预览走系统浏览器，不内嵌 WebEngine 可控制在下限）；
- **入口**：`wxexport-gui.exe`（对应 `project.gui-scripts`，内部调用 `ft.run(main)`）；
- **签名**：发布版用代码签名证书签名（OV/EV），降低 SmartScreen 与杀软的未知评分；
- **更新**：首版不做自动更新，通过 GitHub Release 分发新版本；
- **CLI 仍可用**：同一安装包内也保留 `wxexport.exe`（CLI），高级用户可选；`flet build` 默认只打 GUI 入口，CLI 可单独提供 pip 安装或一并打包。

---

## 10. 里程碑 / 迭代计划

| 阶段 | 内容 | 产出 |
| --- | --- | --- |
| M0 | 本文档评审通过，`feature/gui` 分支建立 | 设计方案 |
| M1 | 工程骨架：`gui/` 包结构、`flet` extra、主页面 + 页面切换、`ft.run` 入口 | 可启动的空壳窗口 |
| M2 | 检测页 + 账号/密钥页：接入 `source.discovery` 与 `key.memory*`，密钥状态可视化 | 能检测账号并显示密钥状态 |
| M3 | 导出配置页：会话列表（`ft.ListView` 懒加载/分页）、搜索、批量选择、配置项控件 | 能生成导出配置 |
| M4 | 执行页：后台任务（`run_task`/`to_thread`）、进度/日志/取消、断点续跑对接、完成汇总 | 能完整跑一次导出 |
| M5 | 预览页：系统浏览器打开预览；评估 `ft.WebView` 内嵌可行性 | 端到端可用 |
| M6 | 设置、首次向导、杀软误报引导、主题美化（shadcn/ui 风格） | 体验完善 |
| M7 | `flet build` 打包、签名、分发文档、首个 GUI 预发布版 | 可分发的 GUI 安装包 |

每个阶段结束合入 `feature/gui`，成熟后再合并回 `main` 并发布带 GUI extra 的新版本。

---

## 11. 风险与待定项

| 风险 | 说明 | 应对 |
| --- | --- | --- |
| Flet 1.x API 仍在演进 | 版本升级可能引入控件/属性变更（历史上有过不兼容） | 固定主版本 `flet>=1.0,<2`，升级前跑回归；写 UI 时只用当前版本文档确认过的属性 |
| `ft.WebView` 桌面端内嵌支持不确定 | Windows 桌面内嵌网页可能受限 | 首版预览走 `ft.UrlLauncher` 系统浏览器兜底；内嵌仅作 M5 可选增强 |
| 会话列表大数据量性能 | 数千条全量渲染可能卡 | `ft.ListView` 懒加载或分页，M3 专项压测 |
| 核心库缺少细粒度进度回调 | 现有导出 API 可能不够「可观测」 | 以向后兼容方式暴露可选回调，CLI 不受影响 |
| 杀软误报在 GUI 下更敏感 | GUI + 读内存更易触发启发式 | `flet build` 无 onefile 自解压 + 签名 + 白名单引导 + 行为可解释；不做免杀 |
| 后台任务回写 UI 易出错 | 跨线程直接改控件会异常 | 统一用 `page.run_task()` 把更新调度回事件循环线程，代码评审把关 |
| 4.x 内存读取依赖管理员 | 非管理员下取密钥失败 | GUI 检测到后引导 UAC 提权重启 |

---

## 12. 与现有文档的关系

- 本方案是对 [导出微信聊天记录为JSON-设计方案.md](file:///D:/trae_project/vx_decypt/docs/导出微信聊天记录为JSON-设计方案.md) 的**前端扩展**，不改变其核心链路设计；
- 功能范围对齐 [功能特性清单.md](file:///D:/trae_project/vx_decypt/docs/功能特性清单.md)；
- 杀软误报部分对齐 README「关于杀毒软件误报」一节。
