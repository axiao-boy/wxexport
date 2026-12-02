"""Shared long-form informational text: security declaration + AV guidance.

Centralized so the first-run wizard, the settings dialog and the dedicated
AV guide page (M6-3) all render the exact same wording — no copy drift. The
text mirrors README's "关于杀毒软件误报" section; keep them in sync.
"""

from __future__ import annotations

# Full AV false-positive explanation, reused in settings, the welcome page
# and the dedicated guide page.
AV_GUIDE_TEXT = """本工具需要读取微信进程内存中的数据库密钥，并批量解密本地数据库、导出聊天附件。这些行为与窃密木马的技术特征相似，因此 360 / Defender 等杀毒软件可能报毒或拦截——这是基于行为的启发式误报，不是病毒。

工具实际行为：
• 以只读方式扫描本机已登录微信进程的内存，用于提取数据库密钥；不注入、不修改、不结束微信进程。
• 只读解密本机微信数据库，不修改原始数据，也不写入微信安装目录。
• 不连接外部服务器，不上传聊天记录、密钥或任何用户数据。
• 预览服务只监听 127.0.0.1，不对局域网或公网开放。
• 不安装驱动或服务，不设置开机自启动；密钥缓存使用 Windows DPAPI，仅当前用户可解。

如果确认来源可信、且只在本机处理自己的数据，可以在杀毒软件中把实际运行的程序加入信任区；不建议关闭实时防护。"""

# Concise security promise rendered as a bulleted list on the welcome page.
SECURITY_BULLETS = [
    ("只读不写", "不修改微信原始数据库，不写入微信安装目录，不注入、不结束微信进程。"),
    ("全程本地、不联网", "不连接任何外部服务器，不上传聊天记录、密钥或任何用户数据。"),
    ("预览仅本机", "预览服务只监听 127.0.0.1，不对局域网或公网开放。"),
    ("密钥受保护", "可选的密钥缓存使用 Windows DPAPI 加密，仅当前 Windows 用户可解密。"),
]

# Structured content for the dedicated AV guide page (M6-3), aligned with
# README §"关于杀毒软件误报". Keep wording in sync with that section.
AV_BEHAVIOR = [
    "以只读方式扫描本机已登录微信进程的内存，用于提取数据库密钥；不注入、不修改、不结束微信进程。",
    "只读解密本机微信数据库，不修改原始数据，也不写入微信安装目录。",
    "不连接外部服务器，不上传聊天记录、密钥或任何用户数据。",
    "预览服务只监听 127.0.0.1，不对局域网或公网开放。",
    "不安装驱动或服务，不设置开机自启动；密钥缓存使用 Windows DPAPI，仅当前用户可解。",
    "全部代码开源，可自行审计。",
]

AV_VERIFY_STEPS = [
    "断网后运行导出，导出功能仍然完整（证明不依赖网络）。",
    "对比导出前后微信数据库的修改时间和哈希，应保持不变（证明不修改原始数据）。",
    "用资源监视器观察运行期间没有外部网络连接。",
    "审计源码：src/wxexport/key/memory4.py、crypto、media/resolver4.py。",
]

AV_WHITELIST_NOTE = (
    "如果确认来源可信、且只在本机处理自己的数据，可以在杀毒软件中把"
    "实际运行的程序加入信任区；不建议关闭实时防护，也不建议把来源不明的"
    "打包版加入白名单。如需向杀毒厂商申诉，可直接使用本页说明和上述验证方法。"
)
