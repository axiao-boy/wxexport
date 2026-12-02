"""Page builders for each step of the export wizard.

M1 ships placeholders; later milestones (M2–M5) replace them with real
implementations that call into the existing ``wxexport`` core library.
"""

import flet as ft

from .. import theme

# (key, title, description) — order matches the left navigation rail.
_STEPS = [
    ("detect", "① 检测账号", "自动发现本机已登录的微信 3.x / 4.x 客户端"),
    ("account", "② 账号与密钥", "从运行中的微信进程内存获取数据库密钥"),
    ("config", "③ 导出配置", "选择会话、输出目录与导出选项"),
    ("run", "④ 执行导出", "后台解密导出，实时进度、可取消、可续跑"),
    ("preview", "⑤ 预览结果", "查看导出的聊天记录"),
]


def step_keys():
    """Return the ordered list of step keys."""
    return [key for key, _, _ in _STEPS]


def step_title(key):
    """Return the display title for a step key."""
    for k, title, _ in _STEPS:
        if k == key:
            return title
    raise KeyError(key)


def build_page(key):
    """Return a placeholder Control for the given step (M1 skeleton).

    Constructs real Flet controls so the tree is validated against the
    installed Flet version; content is replaced in later milestones.
    """
    title = step_title(key)
    desc = next(d for k, _, d in _STEPS if k == key)

    return ft.Container(
        content=ft.Column(
            [
                ft.Text(title, size=24, weight=ft.FontWeight.BOLD, color=theme.COLOR_TEXT),
                ft.Text(desc, color=theme.COLOR_TEXT_MUTED),
                ft.Container(height=theme.SPACING_LG),
                ft.Card(
                    content=ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Icon(
                                            ft.Icons.CONSTRUCTION,
                                            color=theme.COLOR_PRIMARY,
                                            size=28,
                                        ),
                                        ft.Text(
                                            "此页面开发中",
                                            size=16,
                                            weight=ft.FontWeight.W_500,
                                        ),
                                    ],
                                    spacing=theme.SPACING_SM,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                                ft.Text(
                                    "M1 工程骨架已就绪：左侧导航可在五个步骤间切换，"
                                    "后续里程碑将在此页面接入真实功能。",
                                    color=theme.COLOR_TEXT_MUTED,
                                ),
                            ],
                            spacing=theme.SPACING_SM,
                        ),
                        padding=ft.Padding.only(
                            left=theme.SPACING_LG,
                            top=theme.SPACING_LG,
                            right=theme.SPACING_LG,
                            bottom=theme.SPACING_LG,
                        ),
                    ),
                    margin=ft.Margin.only(top=theme.SPACING_MD),
                ),
            ],
            spacing=theme.SPACING_XS,
            scroll=ft.ScrollMode.AUTO,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG,
            top=theme.SPACING_LG,
            right=theme.SPACING_LG,
            bottom=theme.SPACING_LG,
        ),
        expand=True,
    )
