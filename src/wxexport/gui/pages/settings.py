"""⑥ Settings page: theme, export defaults, key cache, admin restart, AV note.

All preferences are persisted via ``ctx.settings`` (see
:mod:`wxexport.gui.settings_store`) so they survive restarts, and export
defaults prefill the config page on its next load.
"""

from __future__ import annotations

import asyncio

import flet as ft

from .. import admin
from .. import theme
from ..context import GuiContext, default_export_dir

_THEME_MODE = {
    "light": ft.ThemeMode.LIGHT,
    "dark": ft.ThemeMode.DARK,
    "system": ft.ThemeMode.SYSTEM,
}

_AV_TEXT = """本工具需要读取微信进程内存中的数据库密钥，并批量解密本地数据库、导出聊天附件。这些行为与窃密木马的技术特征相似，因此 360 / Defender 等杀毒软件可能报毒或拦截——这是基于行为的启发式误报，不是病毒。

工具实际行为：
• 以只读方式扫描本机已登录微信进程的内存，用于提取数据库密钥；不注入、不修改、不结束微信进程。
• 只读解密本机微信数据库，不修改原始数据，也不写入微信安装目录。
• 不连接外部服务器，不上传聊天记录、密钥或任何用户数据。
• 预览服务只监听 127.0.0.1，不对局域网或公网开放。
• 不安装驱动或服务，不设置开机自启动；密钥缓存使用 Windows DPAPI，仅当前用户可解。

如果确认来源可信、且只在本机处理自己的数据，可以在杀毒软件中把实际运行的程序加入信任区；不建议关闭实时防护。"""


def apply_theme(ctx: GuiContext) -> None:
    ctx.page.theme_mode = _THEME_MODE.get(
        ctx.settings.get("theme", "light"), ft.ThemeMode.LIGHT
    )
    try:
        ctx.page.update()
    except Exception:  # noqa: BLE001
        pass


def _save(ctx: GuiContext) -> None:
    ctx.save_settings()


def _card(title: str, controls: list[ft.Control]) -> ft.Control:
    return ft.Card(
        content=ft.Container(
            content=ft.Column(
                [ft.Text(title, size=15, weight=ft.FontWeight.W_600,
                         color=theme.COLOR_TEXT)]
                + controls,
                spacing=theme.SPACING_MD,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_LG, top=theme.SPACING_MD,
                right=theme.SPACING_LG, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


async def _browse_out_dir(ctx: GuiContext, field: ft.TextField) -> None:
    if ctx.file_picker is None:
        ctx.toast("文件选择器不可用，请手动粘贴目录路径", theme.COLOR_ERROR)
        return
    initial = field.value or str(ctx.work_dir)
    path = await asyncio.to_thread(
        ctx.file_picker.get_directory_path,
        dialog_title="选择默认导出目录",
        initial_directory=initial,
    )
    if path:
        ctx.settings["default_out_dir"] = str(path)
        _save(ctx)
        field.value = path
        try:
            field.update()
        except RuntimeError:
            pass
        ctx.toast("已保存默认导出目录", theme.COLOR_SUCCESS)


def _on_theme(ctx: GuiContext, value: str) -> None:
    ctx.settings["theme"] = value
    _save(ctx)
    apply_theme(ctx)
    ctx.toast("已切换主题", theme.COLOR_SUCCESS)


def _on_out_dir(ctx: GuiContext, field: ft.TextField) -> None:
    ctx.settings["default_out_dir"] = field.value or ""
    _save(ctx)


def _on_format(ctx: GuiContext, value: str) -> None:
    ctx.settings["default_format"] = value
    _save(ctx)


def _toggle(ctx: GuiContext, key: str, value: bool) -> None:
    ctx.settings[key] = value
    _save(ctx)


def _on_admin_restart(ctx: GuiContext) -> None:
    if admin.relaunch_as_admin():
        ctx.toast("已请求管理员权限，正在重启…", theme.COLOR_SUCCESS)
        try:
            ctx.page.window.close()
        except Exception:  # noqa: BLE001
            pass
    else:
        ctx.toast("无法自动提权，请手动以管理员身份运行", theme.COLOR_ERROR)


def build(ctx: GuiContext) -> ft.Control:
    s = ctx.settings

    theme_card = _card(
        "外观",
        [
            ft.Text("主题", color=theme.COLOR_TEXT_MUTED),
            ft.RadioGroup(
                value=s.get("theme", "light"),
                content=ft.Row(
                    [ft.Radio(value="light", label="浅色"),
                     ft.Radio(value="dark", label="深色"),
                     ft.Radio(value="system", label="跟随系统")],
                    spacing=theme.SPACING_LG,
                ),
                on_change=lambda e: _on_theme(ctx, e.control.value),
            ),
        ],
    )

    out_field = ft.TextField(
        value=str(s.get("default_out_dir")
                  or default_export_dir(ctx.work_dir)),
        label="默认导出目录",
        on_change=lambda e: _on_out_dir(ctx, e.control),
    )
    defaults_card = _card(
        "默认导出选项",
        [
            ft.Text("新建导出配置时使用以下默认值（仍可在导出配置页修改）。",
                    color=theme.COLOR_TEXT_MUTED),
            ft.Row(
                [out_field,
                 ft.OutlinedButton(
                     "浏览", icon=ft.Icons.FOLDER_OPEN,
                     on_click=lambda _e: ctx.page.run_task(
                         _browse_out_dir(ctx, out_field)))],
                spacing=theme.SPACING_SM,
            ),
            ft.Text("导出格式", color=theme.COLOR_TEXT_MUTED),
            ft.RadioGroup(
                value=s.get("default_format", "jsonl"),
                content=ft.Row(
                    [ft.Radio(value="jsonl", label="JSONL（每会话一文件，推荐）"),
                     ft.Radio(value="json", label="JSON（打包成单文件）")],
                    spacing=theme.SPACING_LG, wrap=True,
                ),
                on_change=lambda e: _on_format(ctx, e.control.value),
            ),
            ft.Switch(
                label="默认导出媒体附件",
                value=bool(s.get("default_with_media", True)),
                on_change=lambda e: _toggle(ctx, "default_with_media",
                                            e.control.value)),
            ft.Switch(
                label="默认排除公众号会话",
                value=bool(s.get("default_no_official", False)),
                on_change=lambda e: _toggle(ctx, "default_no_official",
                                            e.control.value)),
            ft.Switch(
                label="默认全量导出（关闭则断点续跑）",
                value=bool(s.get("default_full", False)),
                on_change=lambda e: _toggle(ctx, "default_full",
                                            e.control.value)),
            ft.Switch(
                label="4.x 默认下载表情包",
                value=bool(s.get("default_download_stickers", False)),
                on_change=lambda e: _toggle(ctx, "default_download_stickers",
                                            e.control.value)),
        ],
    )

    security_card = _card(
        "密钥与安全",
        [
            ft.Switch(
                label="缓存已解析的 3.x 密钥（DPAPI，仅当前用户可解）",
                value=bool(s.get("cache_key", True)),
                on_change=lambda e: _toggle(ctx, "cache_key",
                                            e.control.value)),
            ft.Text(
                f"当前权限：{'管理员' if admin.is_admin() else '普通用户'}。"
                "读取微信内存密钥需要管理员权限。",
                color=theme.COLOR_TEXT_MUTED),
            ft.FilledButton(
                "以管理员身份重启", icon=ft.Icons.SHIELD,
                on_click=lambda _e: _on_admin_restart(ctx)),
        ],
    )

    av_card = _card(
        "关于杀毒软件误报",
        [
            ft.Text(
                "读内存 + 批量解密的行为可能被 360 / Defender 启发式拦截，"
                "属于误报。工具只读、不联网、不改原始数据。",
                color=theme.COLOR_TEXT_MUTED),
            ft.OutlinedButton(
                "查看详细说明", icon=ft.Icons.INFO_OUTLINE,
                on_click=lambda _e: ctx.show_dialog(
                    "关于杀毒软件误报", _AV_TEXT)),
        ],
    )

    footer = ft.Row(
        [ft.OutlinedButton("返回", icon=ft.Icons.ARROW_BACK,
                           on_click=lambda _e: ctx.go(ctx._last_wizard_index))],
        alignment=ft.MainAxisAlignment.START,
    )

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("设置", size=24, weight=ft.FontWeight.BOLD,
                        color=theme.COLOR_TEXT),
                ft.Text("外观、默认导出选项与安全偏好，保存后自动生效。",
                        color=theme.COLOR_TEXT_MUTED),
                theme_card, defaults_card, security_card, av_card, footer,
            ],
            spacing=theme.SPACING_SM,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )
