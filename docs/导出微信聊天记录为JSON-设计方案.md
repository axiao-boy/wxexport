# 本地微信聊天记录导出为 JSON — 设计方案与架构（v1）

> 目标：在用户本机离线完成「定位数据库 → 获取密钥 → 解密 → 解析 → 归一化 → 导出 JSON/JSONL + 附件」的完整链路，不依赖任何网络服务。

> **实现状态（0.2.4，2026-11）**：3.x 与 4.x 均已实现并跑通真实数据。4.x 通过只读扫描 `Weixin.exe` 内存中的 codec ctx 获取逐库密钥（不注入、不 hook）；支持 `--chat` 按需解密、`--json` 结构化输出、`--no-official` 跳过公众号、系统事件结构化（`raw.system_event`）与 4.x 表情缓存可选离线解密。本文其余部分保留 v1 设计，若与当前实现不一致，以 README 和源码为准。

## 1. 范围与假设

| 项 | 结论 / 假设 |
| --- | --- |
| 平台 | Windows 10/11，仅本机运行（Linux/macOS 后续可扩展） |
| 客户端 | PC 微信 3.x（SQLCipher4 + `MSG*.db`）与 4.0（`xwechat_files` 新结构）双适配 |
| 输入 | 本机已登录过的微信数据目录；密钥优先从运行中的客户端进程内存获取，支持手工输入兜底 |
| 输出 | 会话元信息 + 消息 JSONL（主格式）+ 可选单文件 JSON 包 + 解密后的媒体文件 + manifest |
| 技术栈 | Python 3.11+，纯本地依赖（pycryptodome / protobuf / sqlite3 / pywin32），打包为单文件 exe（PyInstaller） |
| 非目标 | 不做云同步、不做在线解析、不修改微信数据、不做聊天记录编辑、不做 UI 可视化（预留 HTML 预览接口） |
| 合规 | 仅处理本人账号、本人设备数据；密钥默认不落盘；输出目录需显式确认 |

## 2. 总体架构

```mermaid
flowchart TB
    subgraph L1[接入层 Source]
        A1[目录发现/版本识别]
        A2[WeChat 3.x 适配器]
        A3[WeChat 4.0 适配器]
    end
    subgraph L2[密钥层 KeyProvider]
        B1[进程内存读取密钥]
        B2[手工 Hex Key]
        B3[DPAPI 加密缓存]
    end
    subgraph L3[解密层 Crypto]
        C1[SQLCipher 页级解密 纯 Python]
        C2[sqlcipher3 只读打开 备选]
    end
    subgraph L4[解析层 Schema]
        D1[表/字段映射]
        D2[Protobuf 解码 CompressContent/BytesExtra]
        D3[内容分类器 文本/引用/卡片/系统]
    end
    subgraph L5[归一化层 Model]
        E1[Conversation / Message / Attachment]
        E2[类型枚举 + 时间/发送者标准化]
    end
    subgraph L6[媒体层 Media]
        F1[引用解析 .dat/.silk/.mp4]
        F2[图片 XOR/AES 解密]
        F3[SILK→WAV 转码]
        F4[哈希命名 + 去重]
    end
    subgraph L7[输出层 Sink]
        G1[JSONL 分会话]
        G2[JSON Bundle + manifest.json]
        G3[增量状态 state.json]
    end
    A1 --> A2 & A3
    A2 & A3 --> L2 --> L3 --> L4 --> L5
    L5 --> F1 --> F2 & F3 & F4 --> G1 & G2
    L5 --> G1 & G2
    G3 -.水位线.-> L5
```

**数据流**：发现目录 → 识别版本与账号 → 取密钥 → 解密到临时明文库（或直读页）→ 按版本映射表读出记录 → 归一化为统一模型 → 解析附件引用并落盘 → 流式写 JSONL → 生成 manifest 与校验报告 → 清理临时文件。

## 3. 关键设计决策

| 决策点 | 选择 | 理由 | 备选与取舍 |
| --- | --- | --- | --- |
| 解密方式 | 纯 Python 页级解密，产出明文 SQLite 临时文件 | Windows 免编译 SQLCipher，可控、可定位坏页 | 链接 `sqlcipher3`：依赖编译，但可省一次落盘 |
| 数据库访问 | 只读打开副本，绝不改原库 | 避免锁库/损坏风险 | 直连原库：微信运行时会锁 |
| 消息主格式 | JSONL（一会话一文件） | 十万级消息可流式写、可断点追加 | 单大 JSON：内存与容错差 |
| 附件 | 独立 `media/` 目录 + 相对路径 + sha256 | 与 JSON 解耦，可去重、可迁移 | Base64 内嵌：体积膨胀 4/3 |
| 版本差异 | 适配器 + 映射表，输出统一模型 | 3.x/4.0 差异被隔离 | 分支散落业务代码：不可维护 |
| 密钥 | 内存态优先，可选 DPAPI 加密缓存 | 降低泄露面 | 明文 key 文件：不推荐 |
| 增量 | 会话级水位线（server_id, local_id, create_time） | 重复导出幂等、速度快 | 全量覆盖：耗时且易重复 |

## 4. 模块结构

```
vx_decypt/
├─ pyproject.toml
├─ src/wxexport/
│  ├─ cli.py                  # 命令入口（detect/keys/decrypt/export/verify）
│  ├─ config.py               # 配置与路径约定
│  ├─ source/
│  │  ├─ discovery.py         # 数据目录扫描、账号识别、版本判定
│  │  ├─ base.py              # SourceAdapter 抽象
│  │  ├─ wechat3.py           # 3.x 路径与库清单
│  │  └─ wechat4.py           # 4.0 路径与分片库清单
│  ├─ key/
│  │  ├─ base.py              # KeyProvider 抽象
│  │  ├─ memory.py            # 进程内存读取密钥（偏移法 + 邻域搜索）
│  │  ├─ manual.py            # 手工 hex 输入
│  │  └─ dpapi_store.py       # Windows DPAPI 加密缓存
│  ├─ crypto/
│  │  ├─ page_decrypt.py      # SQLCipher4 页解密（PBKDF2/AES-CBC/HMAC）
│  │  ├─ reader.py            # 明文库只读连接与坏页恢复
│  │  └─ hmac_verify.py       # 完整性校验（可关）
│  ├─ schema/
│  │  ├─ base.py              # SchemaMapper 抽象
│  │  ├─ wechat3/{msg.py, contact.py, media.py}
│  │  ├─ wechat4/{msg.py, contact.py, media.py}
│  │  └─ codec/{compress_content.py, bytes_extra.py, xml_card.py}
│  ├─ model/
│  │  ├─ enums.py             # MessageType / SenderRole / Platform
│  │  ├─ entities.py          # dataclass：Conversation/Message/Attachment
│  │  └─ normalizer.py        # 原始行 → 统一模型
│  ├─ media/
│  │  ├─ resolver.py          # 引用 → 物理文件
│  │  ├─ image_dat.py         # .dat v1/v2 解密
│  │  ├─ silk.py              # SILK → WAV
│  │  ├─ video.py             # 4.0 视频解密
│  │  └─ store.py             # 哈希命名/去重/相对路径
│  ├─ export/
│  │  ├─ jsonl.py             # 分会话流式写
│  │  ├─ bundle.py            # 单文件 JSON 包
│  │  ├─ manifest.py          # 校验与统计
│  │  └─ state.py             # 水位线与幂等键
│  └─ ops/
│     ├─ pipeline.py          # 编排
│     ├─ reconcile.py         # 条数/附件对账
│     └─ logging.py           # 结构化日志，脱敏
└─ tests/
   ├─ fixtures/               # 脱敏样本库
   └─ test_{crypto,normalize,export}.py
```

## 5. 核心接口

```python
class KeyProvider(Protocol):
    def get_key(self, db_path: Path) -> bytes: ...      # 32 字节原始密钥
    def describe(self) -> dict: ...                      # 来源、是否命中、耗时（不含密钥）

class SourceAdapter(Protocol):
    def detect(self, root: Path) -> AccountInfo | None:  # account_id / version / 库清单
    def databases(self, info: AccountInfo) -> list[DbSpec]: ...

class Decryptor(Protocol):
    def decrypt(self, src: Path, dst: Path, key: bytes) -> DecryptReport: ...

class SchemaMapper(Protocol):
    def conversations(self, conn: sqlite3.Connection) -> Iterable[RawConversation]: ...
    def messages(self, conn, conv_id: str, watermark=None) -> Iterable[RawMessage]: ...
    def contacts(self, conn) -> dict[str, Contact]: ...

class MediaResolver(Protocol):
    def resolve(self, ref: AttachmentRef) -> ResolvedMedia | None: ...  # 解密+转码+落盘

class Sink(Protocol):
    def open_conversation(self, conv: Conversation) -> None: ...
    def write(self, msg: Message) -> None: ...
    def close(self, stats: Stats) -> None: ...
```

## 6. 输出规范

### 6.1 目录布局

```
export/
├─ manifest.json                       # 版本、账号、统计、文件清单、sha256
├─ conversations/
│  └─ <conv_id>/
│     ├─ conversation.json             # 会话元信息（名称/类型/成员/消息数/时间范围）
│     ├─ messages.jsonl                # 一行一条消息
│     └─ media/
│        ├─ 3f2a...e1.jpg
│        └─ 8c90...4b.wav
└─ state.json                          # 增量水位线（可选）
```

### 6.2 消息 JSON 示例

```json
{
  "schema": "wxexport/1.0",
  "id": "c_9f1a:1024",
  "conversation_id": "c_9f1a",
  "seq": 1024,
  "server_id": "7412236698123456789",
  "sender": {"id": "wxid_abc", "name": "张三", "is_self": false},
  "type": "text",
  "raw_type": 1,
  "created_at": "2026-03-01T21:04:11+08:00",
  "text": "晚点到，先吃",
  "quoted": {"id": "c_9f1a:1020", "sender_name": "李四", "text": "六点集合"},
  "attachments": [],
  "reactions": [{"emoji": "[强]", "sender_id": "wxid_xyz"}],
  "raw": {"talker_id": 12, "sub_type": 0}
}
```

| 字段 | 说明 |
| --- | --- |
| `id` | `会话ID:序号`，稳定主键，用于幂等与引用 |
| `type` | 统一枚举：`text/image/voice/video/file/sticker/emoji/location/link/miniprogram/call/redpacket/transfer/system/quote/pat/other` |
| `created_at` | 本地时区 ISO8601，同时保留原始秒级时间戳在 `raw` |
| `text` / `title` / `desc` | 展示文本；非文本消息填标题/描述 |
| `attachments[]` | `{kind, path, mime, size, sha256, duration_ms?, width?, height?}`，`path` 相对导出根 |
| `quoted` | 引用/回复消息摘要（解析 `CompressContent` 得到） |
| `raw` | 版本相关原字段，默认开启调试时保留 |

### 6.3 附件命名

`sha256(原始字节)[:16] + ext`，同内容自动去重；`manifest.json` 记录 `original_ref`（库内引用路径）与解密方式的映射，便于溯源。

## 7. 版本适配要点

| 维度 | WeChat 3.x | WeChat 4.0 | 处理方式 |
| --- | --- | --- | --- |
| 数据根 | `Documents\WeChat Files\<wxid>` | `Documents\xwechat_files\<wxid>_<rand>` | 目录扫描 + 账号目录正则 |
| 消息库 | `Msg\Multi\MSG0..3.db`，表 `MSG` | `db_storage\message\message_0..N.db`，表名含 hash | 每版本独立 SQL 映射 |
| 会话/联系人 | `Msg\MicroMsg.db`：`Contact`、`ChatRoom`、`Session` | `contact\contact.db`、`session\session.db` | 统一联系人抽取器 |
| 消息 ID 映射 | `Name2ID`（rowid ↔ wxid） | `Name2Id`（字段名差异） | 适配层内解析 |
| 富文本 | `CompressContent` protobuf（XML/引用/文件） | 结构变化，需实测字段 | `codec/` 按版本注册解码器 |
| 图片 | `FileStorage\MsgAttach\..\Image\*.dat`（v1 XOR / v2 AES） | 新 `.dat` 结构，密钥可能入库 | `image_dat.py` 策略表 |
| 语音 | `MediaMSG*.db` 存 SILK blob | `media_0.db` 存 SILK | 统一 SILK→WAV |
| 视频 | `FileStorage\Video\*.mp4` | 分片加密，密钥在库 | `video.py` 按版本解密 |

> 说明：4.0 的表名与分片规则随版本变化，`schema/wechat4` 需以实测库为准维护「版本指纹 → 映射表」，并在 `detect` 阶段做 grep 校验，缺失即快速失败并输出诊断报告。

## 8. 解密算法要点（SQLCipher 页级）

### 8.1 WeChat 3.x（当前实现）

| 参数 | 取值 |
| --- | --- |
| 页大小 | 4096 |
| 口令 | 运行时从 `WeChatWin.dll` 内存读取的 **32 字节二进制**（不是 hex 字符串） |
| KDF | PBKDF2-HMAC-SHA1，64000 轮，派生 32 字节 `enc_key` |
| MAC 密钥 | `PBKDF2-HMAC-SHA1(enc_key, salt ^ 0x3A, 2, 32)` |
| 加密 | AES-256-CBC |
| 保留区 | 页尾 48 字节（16 IV + 20 HMAC-SHA1 + 12 padding） |
| 首页 | 前 16 字节为 salt（明文），明文头从 SQLite 头第 16 字节开始 |
| 单页 MAC | `HMAC-SHA1(mac_key, 密文 || IV || 页码小端 4 字节)`，页码从 1 开始 |

流程：读首页 salt → 派生密钥 → 逐页取 `IV = page[4048:4064]`、密文 `page[16:4048]`（首页）/ `page[0:4048]`（其余页）→ CBC 解密 → 校验 HMAC（可选跳过以提速）→ 首页补回 `SQLite format 3\0`、页尾补零到 4096 字节。坏页记入 `DecryptReport.bad_pages`，其余页继续导出。

密钥获取：优先按 `WeChatWin.dll` 基址 + 版本偏移解引用取 32 字节（版本表见 `src/wxexport/key/offsets.json`）；未知版本回退到 `iphone\0`/`android\0`/`ipad\0` 邻域回溯搜索；均失败时用 `--key` 手工输入 64 位 hex。

### 8.2 WeChat 4.0（预留）

| 参数 | 取值 |
| --- | --- |
| KDF | PBKDF2-HMAC-SHA512，256000 轮，派生 64 字节 |
| 主密钥 | `mac_key[0:32]` + `enc_key[32:64]` |
| 保留区 | 页尾 80 字节（16 IV + 64 HMAC） |

## 9. 全链路时序

```
detect → 选择账号/版本 → key(内存读取 | 手工) → 复制库到 temp
  → decrypt(逐库) → 打开明文库
  → 读 Contact/ChatRoom → 读会话列表
  → for 会话: 读消息(可增量) → 归一化 → 解析引用 → 附件解密/转码落盘
  → 流式写 messages.jsonl → 汇总 conversation.json
  → reconcile(条数/附件/空文本) → manifest.json → 清理 temp
```

## 10. 性能与可靠性

| 关注点 | 方案 |
| --- | --- |
| 大库（GB 级） | 复制到 SSD 临时目录；分页读取（`LIMIT/OFFSET` 改为按 `localId` 游标）；JSONL 流式写 |
| 并发 | 库级串行、会话级进程池（I/O 主体），媒体转码限 2-4 并发 |
| 断点续跑 | `state.json` 存 `(conv_id, last_local_id, last_create_time)`，重跑跳过已完成 |
| 幂等 | 消息主键 `conv_id:seq`（seq 缺失时用 `sha1(svr_id|create_time|text)`），导出时去重 |
| 数据完整性 | 对账：SQL 计数 vs 导出条数；附件引用数 vs 解析成功数；失败清单单列 |
| 异常 | 微信运行中锁库 → 先复制再解；版本未知/密钥错误 → 立即失败并给诊断码，不静默跳过 |
| 资源清理 | `finally` 删除明文临时库；可选 `--shred` 覆写 |

## 11. 安全与合规

- 全流程仅本机，无任何网络调用（`--offline` 默认真，代码层禁止出网）。
- 密钥默认仅内存持有；`keys --persist` 时用 DPAPI（`CryptProtectData`，绑定当前用户）加密保存。
- 日志统一脱敏：不打印密钥、不打印完整消息正文，只记数量与 ID。
- 导出目录首次使用需 `--yes` 二次确认，并生成 `README` 提示该目录含敏感信息。
- 仅支持本人账号、本人设备；不提供绕过登录、不需要二次验证的能力。

## 12. 测试与验收

| 层级 | 用例 |
| --- | --- |
| 单元 | 页解密（构造已知 salt/key 的样本库）、protobuf 解码、XML 卡片解析、SILK 头解析 |
| 集成 | 3.x/4.0 脱敏样本库端到端导出，比对条数与关键字段 |
| 回归 | 同一输入两次导出结果字节一致（除时间戳）；增量导出结果等于全量 |
| 验收 | 文本/图片/语音/视频/文件/引用/群聊七类场景全部可导出；无 0 字节附件；manifest 校验通过 |

## 13. 里程碑

| 阶段 | 交付 |
| --- | --- |
| M1 | 目录发现 + 版本识别 + 3.x 文本库解密 + 文本消息 JSONL |
| M2 | 联系人/群成员/引用/卡片解析，统一模型与 schema 校验 |
| M3 | 图片/语音/视频/文件附件管线 + manifest 对账 |
| M4 | WeChat 4.0 适配（映射表 + 分片库 + 新密钥获取） |
| M5 | 增量导出、断点续跑、PyInstaller 单文件、HTML 预览（可选） |

## 14. 风险与待验证

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| 客户端版本升级导致表结构/加密参数变化 | 解析失败 | 版本指纹表 + 启动自检 + 诊断报告；映射表外置为配置 |
| 内存密钥特征随版本变化 | 取不到密钥 | 版本偏移表 + 邻域回溯 + 手工 hex 兜底 |
| 4.0 媒体加密细节未完全公开 | 附件缺失 | 先保证引用与元数据完整，附件标记 `unresolved` 并留原始路径 |
| 大库导出耗时/磁盘占用 | 体验差 | 临时目录可配置、按会话选择性导出、媒体可选 `--no-media` |
| 保护模式/杀软拦截进程读取 | 无法取密钥 | 明确权限提示，提供已解密库导入模式（`--db-dir`） |

## 15. 待确认

1. 优先级：先做 3.x 还是直接面向 4.0？
2. 附件范围：仅文本，还是含图片/语音/视频/文件全量？
3. 交付形态：CLI 工具，还是 CLI + 本地 Web 预览？
