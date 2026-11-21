# wxexport

将本机 **Windows 微信 3.x** 聊天记录导出为 JSON/JSONL，并导出图片、语音、视频、文件和自定义表情，附带本地 HTML 预览。

当前实现已在本机 **WeChat 3.9.12.55** 上验证。

- **3.x**：完整支持，自动读取密钥并导出。
- **4.0 / 4.1**：可识别目录结构，密钥提取尚未验证。
- **4.2**：暂不支持。密钥不再以明文形式驻留进程内存，自动化读取需要动态注入，当前未启用。

## 功能

- 自动发现微信账号、数据库和客户端版本。
- 从运行中的微信进程读取数据库密钥，支持 DPAPI 本地缓存和手工密钥。
- 解密 SQLCipher 数据库，不修改微信原始数据库。
- 导出文本、图片、语音、视频、文件、表情、链接、引用、转账、红包和系统消息等。
- 图片 `.dat` 解码、SILK 语音转 WAV、视频与文件导出、自定义表情提取。
- 每个会话生成 `messages.jsonl`，并生成会话索引和导出清单。
- 内置本地 HTML 预览，支持会话切换、搜索、分页和附件查看。

## 使用前提

1. Windows 10/11，Python 3.10+（本机使用 Python 3.11 验证）。
2. 微信 3.x 已登录并保持运行；自动读取密钥时不要退出微信。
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

安装后可直接使用 `wxexport` 命令。依赖为 `pycryptodome`、`pilk` 和 `lz4`。

也可以不安装包，直接在项目根目录运行：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m pip install pycryptodome pilk lz4
python -m wxexport detect
```

以下示例均使用安装后的 `wxexport` 命令。

## 快速开始

### 1. 检测账号与数据库

```powershell
wxexport detect
```

默认扫描 `%USERPROFILE%\Documents\WeChat Files`。有多个账号时，在后续命令中添加：

```powershell
wxexport export --account wxid_xxxxxxxx
```

### 2. 全量导出

```powershell
wxexport export
```

默认产物位置：

- 工作目录：当前目录下的 `.wxexport`
- 导出目录：当前目录下的 `export`

指定其他位置：

```powershell
wxexport export --work-dir D:\wx-work --out D:\wx-backup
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

# 基于上次状态追加新消息
wxexport export --incremental
```

注意：

- 非增量导出会重建 `--out/conversations`，并使用本次筛选结果重写 `index.json` 和 `manifest.json`。试导出单个会话时，建议使用独立的 `--out`。
- 增量导出依赖 `--work-dir/state.json`，请保持工作目录和导出目录不变。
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

公共参数写在子命令之后：

| 参数 | 说明 |
| --- | --- |
| `--wechat-root PATH` | 微信数据根目录，默认 `Documents/WeChat Files` |
| `--account WXID` | 多账号时指定账号 |
| `--work-dir PATH` | 密钥缓存、明文库和增量状态目录 |
| `--out PATH` | 导出目录 |
| `--key HEX` | 手工指定数据库密钥；微信 3.x 通常为 64 位 hex |
| `--db-dir PATH` | 直接读取已解密数据库，不再获取密钥 |

`export` 额外支持 `--chat`、`--since`、`--no-media`、`--incremental`；`preview` 额外支持 `--port`、`--no-browser`。

## 密钥相关

自动模式优先按客户端版本从 `WeChatWin.dll` 读取密钥，未知版本会尝试邻域搜索。密钥验证成功后，默认以 Windows DPAPI 加密保存到 `.wxexport/key.bin`，仅当前 Windows 用户可解。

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

安全提示：`wxexport keys` 会在终端显示原始密钥；不要把密钥、`.wxexport` 或导出目录提交到 Git 或发送给他人。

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
├─ key.bin                    # DPAPI 加密的密钥缓存
├─ state.json                 # 增量导出状态
└─ plain\                     # 解密后的数据库
```

附件按内容 SHA-256 命名并去重。消息中的 `attachments[].status` 含义：

| 状态 | 含义 |
| --- | --- |
| `ok` | 附件已导出 |
| `partial` | 只找到缩略图，例如视频本体未下载 |
| `unresolved` | 本机没有对应文件或无法解析，保留已有元数据与原因；已找到的加密原始数据也会保留 |
| `skipped` | 使用了 `--no-media`，未执行附件导出 |

`unresolved` 不一定表示程序错误：微信服务器上存在但本机未下载的图片、语音、视频或表情无法离线恢复。

部分自定义表情以 `V1MMWX` 加密封装保存在本机。当前版本会将原始数据保存为 `.v1mmwx` 并标记为 `unresolved`，不会将密文误报为可查看的 GIF；预览页可下载原始数据。明文 GIF、PNG、JPEG 等表情仍正常导出并显示为 `ok`。

## 常见问题

### 找不到 WeChat.exe

请先登录微信并保持运行，再执行 `keys` 或 `export`。

### 无法读取进程内存

尝试用管理员身份打开 PowerShell 后重试；仍失败时使用 `--key`，或使用 `--db-dir` 导入已解密数据库。

### 当前版本无法自动获取密钥

版本偏移表之外的客户端会回退到邻域搜索。若仍失败，可手工提供 `--key`。微信 4.0 不在当前支持范围内。

### 预览页空白或提示读取失败

确认 `export/index.json` 存在，并使用 `wxexport preview` 访问本地地址。若端口被占用，改用 `--port 9000`。

### 如何彻底重新导出

先停止预览服务，再使用新的 `--out`，或清理旧的导出目录后执行非增量导出。删除 `.wxexport` 会同时删除密钥缓存、明文库和增量状态，下次将重新获取密钥并解密。

## 设计文档

架构、JSON 规范和版本差异见 [导出微信聊天记录为 JSON：设计方案](docs/导出微信聊天记录为JSON-设计方案.md)。
