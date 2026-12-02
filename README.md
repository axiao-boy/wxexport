# wxexport

将本机 **Windows 微信 3.x / 4.x** 聊天记录导出为 JSON/JSONL，并导出图片、语音、视频、文件和自定义表情，附带本地 HTML 预览。

当前实现已在本机 **WeChat 3.9.12.55** 和 **Weixin 4.2.0.53** 上验证。

- **3.x**：完整支持，自动读取密钥并导出。
- **4.x（4.2 已实测）**：支持逐库解密，以及文本、图片（含 V2 新格式）、语音、视频、文件导出；需保持目标账号登录在微信中才能从内存取密钥。
- **4.x 表情**：会从 `business/emoticon/Persist`、`cache/*/Emoticon`、`business/emoticon/Thumb` 按 md5 查找缓存；明文表情直接导出，仅缩略图标记 `partial`。加密缓存默认无法离线解密，会保留原始数据、标记 `unresolved`，并在 `status_reason` 中写明原因（如 `encrypted_cache`）；若已获得缓存密钥，可用 `--emoticon-key`（或环境变量 `WXEXPORT_EMOTICON_KEY`）离线解密，结果需通过 PKCS#7、图片魔数与明文 MD5 校验。
- **4.0 / 4.1**：目录结构相近，但未实测。

## 功能

- 自动发现微信账号、数据库和客户端版本；多账号可交互选择。
- 从运行中的微信进程读取数据库密钥，支持 DPAPI 本地缓存和手工密钥。
- 解密 SQLCipher 数据库，不修改微信原始数据库。
- 导出文本、图片、语音、视频、文件、表情、链接、引用、转账、红包和系统消息等。
- 图片 `.dat` 解码（3.x 旧格式、4.x V2 格式）、SILK 语音转 WAV、视频与文件导出、自定义表情提取。
- 4.x 转发聊天记录中的图片、文件、视频（`msg/attach/.../Rec`）会按记录时间和条目数匹配并导出。
- 命令行显示库级/页级解密进度和会话内消息进度。
- 支持 `--chat` 按需解密（只解密命中会话所在分片）、`--json` 结构化输出和 `--no-official` 跳过公众号。
- 每个会话生成 `messages.jsonl`，并生成会话索引和导出清单。
- 内置本地 HTML 预览，支持会话切换、搜索、分页和附件查看。

## 使用前提

1. Windows 10/11，Python 3.10+（本机使用 Python 3.11 / 3.14 验证）。
2. 微信 3.x 或 4.x 已登录并保持运行；自动读取密钥时不要退出微信。4.x 需登录到要导出的那个账号。
3. 仅导出本人本机账号数据。请妥善保管导出的明文消息、附件和密钥缓存。
4. 首次全量导出需要足够磁盘空间：工作目录会保存明文数据库，导出目录会保存 JSON 与附件。

## 安装

已发布到 PyPI，可直接安装：

```powershell
pip install wxexport
```

也可以从源码开发安装，在项目根目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\Activate.ps1
```

安装后可直接使用 `wxexport` 命令。核心依赖为 `pycryptodome`、`lz4` 和 `zstandard`。SILK 语音转 WAV 需要可选的 `pilk`，可执行 `pip install "wxexport[voice]"` 安装；它目前在 Python 3.14 及以上暂无可用轮子，未安装时会自动导出原始 `.silk`。

也可以不安装包，直接在项目根目录运行：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m pip install pycryptodome lz4 zstandard
python -m wxexport detect
```

以下示例均使用安装后的 `wxexport` 命令。

## 图形界面（GUI）

除命令行外，wxexport 还提供基于 [Flet](https://flet.dev/) 的桌面图形界面（`feature/gui` 分支），把检测、账号选择、导出选项、进度与预览串成向导式流程，适合不熟悉命令行的用户。

两种使用方式：

1. **pip 安装**（需已装 Python）：

   ```powershell
   pip install "wxexport[gui]"
   wxexport-gui
   ```

2. **独立安装包**（无需系统 Python，内嵌运行时）：从 GitHub Release 下载 MSIX 安装包。

读取微信内存中的数据库密钥需要**管理员权限**，请以管理员身份运行 `wxexport-gui`（GUI 设置页内也可一键提权重启）。GUI 形态下「读内存 + 批量解密」更易触发杀软启发式误报，相关说明与自证方法见下方「关于杀毒软件误报」以及 GUI 内「设置 → 查看完整引导页」。

构建独立安装包与 CI 发版流程见 [`docs/打包与分发.md`](docs/打包与分发.md)。

## 快速开始

### 1. 检测账号与数据库

```powershell
wxexport detect
```

默认根据正在运行的客户端选择数据目录：`Weixin.exe` 在运行且存在 `xwechat_files` 时用 4.x，否则用 3.x 的 `WeChat Files`。也可以显式指定：

```powershell
wxexport detect --wechat-root "$env:USERPROFILE\xwechat_files"
```

有多个账号时，`export`、`keys`、`decrypt` 会先用进程内存中的逐库密钥自动识别当前登录的 4.x 账号，识别不到再提示按序号选择；`detect` 始终列出账号供选择。也可以直接指定：

```powershell
wxexport export --account wxid_xxxxxxxx
```

### 2. 导出（首次全量，之后断点续导）

```powershell
wxexport export
```

省略 `--account` 时会自动使用当前登录的账号，无需手动输入目录。

默认产物位置：

- 工作目录：当前目录下的 `.wxexport`
- 导出目录：当前目录下的 `export`

指定其他位置：

```powershell
wxexport export --work-dir D:\wx-work --out D:\wx-backup
```

4.x 示例（先在微信中登录目标账号）：

```powershell
wxexport export `
  --wechat-root "$env:USERPROFILE\xwechat_files" `
  --account wxid_xxxxxxxx `
  --work-dir D:\wx-work-4x `
  --out D:\wx-backup-4x
```

### 3. 打开 HTML 预览

```powershell
wxexport preview
```

浏览器会打开 `http://127.0.0.1:8765/index.html`。按 `Ctrl+C` 停止服务。

```powershell
# 指定导出目录和端口，不自动打开浏览器
wxexport preview --out D:\wx-backup --port 9000 --no-browser
```

请通过本地 HTTP 服务打开预览，不要直接双击 `index.html`，否则浏览器可能阻止读取 JSONL。

## 常用导出方式

```powershell
# 只导出指定会话：名称、wxid 或会话 ID 需精确匹配
wxexport export --chat "文件传输助手"

# 只导出指定时间之后的消息
wxexport export --since 2025-01-01

# 不导出附件，只导出消息与附件元数据
wxexport export --no-media

# 忽略已有进度，强制全量重导
wxexport export --full
```

注意：

- 默认就是续导：再次执行会读取每个会话已有的 `messages.jsonl`，只追加新消息；中断或崩溃后重新执行即可继续，不会重复追加。
- 崩溃留下的不完整尾行会自动截断；进度以实际文件为准，不依赖状态文件是否及时写入。
- `--full` 会清理 `--out/conversations` 和状态后重新全量导出，并使用本次筛选结果重写 `index.json` 和 `manifest.json`。试导出单个会话时，仍建议使用独立的 `--out`。
- `--incremental` 仍可传入，仅用于兼容旧脚本，现在等同于默认行为。
- 已解密数据库按源文件大小和修改时间复用；源库变化后会重新解密。
- 导出期间微信仍在写入数据。若遇到坏页或结果不完整，可在消息同步较少时重新导出。

## 命令与参数

| 命令 | 用途 |
| --- | --- |
| `wxexport detect` | 发现账号、客户端版本与数据库 |
| `wxexport keys` | 获取并验证密钥，默认写入 DPAPI 缓存 |
| `wxexport decrypt` | 只解密数据库，不导出消息 |
| `wxexport export` | 导出 JSON/JSONL、附件和 HTML 预览页 |
| `wxexport preview` | 启动本地 HTML 预览服务 |
| `wxexport clean` | 删除明文库与临时索引，可用 `--keys` 清理密钥缓存、`--export` 清理导出目录 |

公共参数写在子命令之后：

| 参数 | 说明 |
| --- | --- |
| `--wechat-root PATH` | 微信数据根目录；3.x 为 `WeChat Files`，4.x 为 `xwechat_files` |
| `--account WXID` | 指定账号；省略时多账号会交互选择 |
| `--work-dir PATH` | 密钥缓存、明文库和增量状态目录 |
| `--out PATH` | 导出目录 |
| `--key HEX` | 手工指定数据库密钥；微信 3.x 通常为 64 位 hex |
| `--db-dir PATH` | 直接读取已解密数据库，不再获取密钥 |

`export` 额外支持 `--chat`、`--since`、`--no-media`、`--no-official`、`--json`、`--full`（以及兼容参数 `--incremental`）；`--chat` 会按需解密，只解密命中会话所在的消息分片，定位失败时自动回退全量；`--no-official` 跳过公众号/服务号。`--json` 让 stdout 只输出一个 JSON 结果（进度与提示转到 stderr），结果包含会话/消息数、附件成功/失败数及按原因汇总，便于脚本消费。系统消息会额外输出 `raw.system_event`（群名/群昵称变更、撤回、编辑），撤回与编辑因本地不留存原文会标记 `original_available: false`。`preview` 额外支持 `--port`、`--no-browser`；`clean` 额外支持 `--keys`、`--export`、`--yes`。`clean` 默认只删除 `.wxexport` 下的明文库和媒体索引，不会动导出结果。

## 密钥相关

3.x：自动模式优先按客户端版本从 `WeChatWin.dll` 读取密钥，未知版本会尝试邻域搜索。密钥验证成功后，默认以 Windows DPAPI 加密保存到 `.wxexport/key.bin`，仅当前 Windows 用户可解。

4.x：每个库使用独立密钥，从当前登录的 `Weixin.exe` 进程内存采集，按库验证后以 DPAPI 保存到 `.wxexport/key4.<wxid>.bin`（旧 `key4.bin` 会自动迁移）。切换账号后需要先在微信里登录目标账号，再重新运行；4.x 不支持 3.x 的 64 位 hex `--key`。首次导出 V2 格式图片时会根据账号目录后缀反推图片密钥（约 20 秒），之后缓存在 `.wxexport/image_key4.bin`。

```powershell
# 获取密钥但不写入缓存
wxexport keys --no-persist

# 使用已有密钥
wxexport export --key <64位hex密钥>

# 使用其他工具解密后的数据库
wxexport export --db-dir D:\plain-db
```

`--db-dir` 需要保持账号相对目录结构，例如：

```text
D:\plain-db\
└─ Msg\
   ├─ MicroMsg.db
   └─ Multi\
      ├─ MSG0.db
      ├─ MediaMSG0.db
      └─ ...
```

安全提示：`wxexport keys` 会在终端显示原始密钥；不要把密钥、`.wxexport` 或导出目录提交到 Git 或发送给他人。明文库和导出 JSON 都未加密，导出完成或不再需要时可以运行 `wxexport clean --keys` 删除明文库与密钥缓存。

## 导出目录结构

```text
export\
├─ index.html                 # 本地预览页
├─ index.json                 # 会话索引
├─ manifest.json              # 导出清单与统计
└─ conversations\
   └─ <conversation_id>\
      ├─ conversation.json    # 会话信息、成员与时间范围
      ├─ messages.jsonl       # 每行一条消息
      └─ media\               # 图片、语音、视频、文件、表情

.wxexport\
├─ key.bin                    # 3.x DPAPI 密钥缓存
├─ key4.<wxid>.bin            # 4.x 逐库 DPAPI 密钥缓存
├─ image_key4.bin             # 4.x V2 图片密钥缓存
├─ emoticon_key4.bin          # 4.x 表情缓存密钥（--emoticon-key 注入后）
├─ state.json                 # 3.x 增量导出状态
├─ state4.json                # 4.x 增量导出状态
├─ plain\                     # 3.x 解密后的数据库
└─ plain4\                    # 4.x 解密后的数据库
```

3.x 与 4.x 的密钥、明文库和状态文件完全分开；多账号建议为每个账号单独指定 `--work-dir` 和 `--out`。

附件按内容 SHA-256 命名并去重。消息中的 `attachments[].status` 含义：

| 状态 | 含义 |
| --- | --- |
| `ok` | 附件已导出 |
| `partial` | 只找到缩略图，例如视频本体未下载 |
| `unresolved` | 本机没有对应文件或无法解析，保留已有元数据与原因；已找到的加密原始数据也会保留 |
| `skipped` | 使用了 `--no-media`，未执行附件导出 |

需要机器可读的失败原因时读取 `attachments[].status_reason`：

| `status_reason` | 场景 |
| --- | --- |
| `encrypted_cache` | 找到 4.x 本地表情缓存，但为专用加密格式；未提供 `--emoticon-key` 或密钥校验失败 |
| `thumb_only` | 只找到表情缩略图，原图未缓存 |
| `not_downloaded` | 本地没有缓存，且未启用 `--download-stickers` |
| `download_failed` | 启用了 `--download-stickers`，但 CDN 地址不可用或校验失败 |
| `error` | 解析单个附件时发生异常 |
| `other` | 3.x 等其他未分类原因 |

`manifest.json` 的 `stats` 会汇总这些原因：

```json
{
  "attachments_ok": 120,
  "attachments_unresolved": 8,
  "attachments_unresolved_by_reason": {"encrypted_cache": 5, "not_downloaded": 3},
  "attachments_partial_by_reason": {"thumb_only": 2}
}
```

`unresolved` 不一定表示程序错误：微信服务器上存在但本机未下载的图片、语音、视频或表情无法离线恢复。

语音默认导出为 WAV，预览页可直接播放。若当前 Python 无法安装 `pilk`，可设置环境变量 `WXEXPORT_SILK_CMD` 指定外部转码命令，命令中用 `{in}` 和 `{out}` 表示输入 SILK 与输出 WAV 路径，例如 `silk_v3_decoder.exe {in} {out}`；未设置或执行失败时导出原始 `.silk`。

部分自定义表情以 `V1MMWX` 加密封装保存在本机。当前版本会将原始数据保存为 `.v1mmwx` 并标记为 `unresolved`，不会将密文误报为可查看的 GIF；预览页可下载原始数据。明文 GIF、PNG、JPEG 等表情仍正常导出并显示为 `ok`。

## 关于杀毒软件误报

本工具需要读取微信进程内存中的数据库密钥，并批量解密本地数据库、导出聊天附件。这些行为与窃密木马的技术特征相似，因此 360 等杀毒软件可能报毒或拦截。**这是基于行为的启发式误报，不是病毒。**

工具实际行为：

- 以只读方式扫描本机已登录微信进程的内存，用于提取数据库密钥；不注入、不修改、不结束微信进程。
- 只读解密本机微信数据库，不修改原始数据，也不写入微信安装目录。
- 不连接外部服务器，不上传聊天记录、密钥或任何用户数据。
- 预览服务只监听 `127.0.0.1`，不对局域网或公网开放。
- 不安装驱动或服务，不设置开机自启动；密钥缓存使用 Windows DPAPI，仅当前用户可解。
- 全部代码开源，可自行审计。

可以这样验证：

1. 断网后运行 `wxexport export`，导出功能仍然完整。
2. 对比导出前后微信数据库的修改时间和哈希，应保持不变。
3. 用资源监视器观察运行期间没有外部网络连接。
4. 审计 `src/wxexport/key/memory4.py`、`src/wxexport/crypto/sqlcipher4.py`、`src/wxexport/media/resolver4.py`。

如果你确认来源可信、且只在本机处理自己的数据，可以在杀毒软件中把**实际运行的程序**加入信任区；不建议关闭实时防护，也不建议把来源不明的打包版加入白名单。如需向杀毒厂商申诉，可直接使用本节的说明和上述验证方法。

## 常见问题

### 为什么 360 会提示病毒？

见上方「关于杀毒软件误报」。这是读取进程内存、解密数据库等备份行为触发的启发式误报，工具不会上传数据或修改微信原始数据。

### 找不到 WeChat.exe / Weixin.exe

请先登录微信并保持运行，再执行 `keys` 或 `export`。4.x 请确认传入的是 `xwechat_files` 根目录，并且目标账号处于登录状态。

### 无法读取进程内存

尝试用管理员身份打开 PowerShell 后重试；仍失败时使用 `--key`，或使用 `--db-dir` 导入已解密数据库。

### 当前版本无法自动获取密钥

版本偏移表之外的 3.x 客户端会回退到邻域搜索，仍失败时可手工提供 `--key`。4.x 需要目标账号正在登录；若刚切换账号，请等待微信完成登录后再运行。4.x 内存扫描目前只在微信 **4.2.0.53** 验证；客户端升级后若提示“未能在任何数据库首页匹配到密钥”，通常是内存结构变化，`detect` 会显示当前客户端版本，便于反馈。

### 4.x 的表情或刚发送的图片没有导出

4.x 表情只导出本机已缓存的原图，`gameext` 等未落盘的表情无法离线恢复。刚发送的数据可能还在 WAL 中，可稍后重试或重新登录后再导出。

### 预览页空白或提示读取失败

确认 `export/index.json` 存在，并使用 `wxexport preview` 访问本地地址。若端口被占用，改用 `--port 9000`。

### 如何彻底重新导出

先停止预览服务，再使用新的 `--out`，或直接执行 `wxexport export --full`。删除 `.wxexport` 会同时删除密钥缓存、明文库和导出状态，下次将重新获取密钥并解密。
