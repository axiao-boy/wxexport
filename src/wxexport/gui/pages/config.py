"""③ Export Config page: choose conversations and set export options."""

from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from .. import theme
from ..context import ExportConfig, GuiContext, default_export_dir
from ..tasks import core as tasks
from ..widgets import common
from . import KIND_LABEL, format_ts, step_title


_DESC = "选择要导出的会话并设置导出选项；解密后的明文库会在此步准备好并复用于执行导出"


# ---- async actions -------------------------------------------------------
async def _load(ctx: GuiContext) -> None:
    """Decrypt (incremental) and enumerate conversations; store into ctx."""
    ctx.config_busy = True
    ctx.config_error = ""
    ctx.config_logs = []
    ctx.rerender()
    try:
        conversations, plain_root, schema, logs = \
            await tasks.prepare_conversations(ctx)
        ctx.conversations = conversations
        ctx.plain_root = plain_root
        ctx.schema = schema
        ctx.config_logs = logs
        cfg = ctx.config
        ctx.selected_ids = {
            c.id for c in conversations
            if not (cfg is not None and cfg.no_official
                    and c.kind == "official")
        }
        ctx.config_loaded = True
        ctx.toast(f"已读取 {len(conversations)} 个会话",
                  theme.COLOR_SUCCESS)
    except Exception as exc:  # noqa: BLE001
        ctx.config_error = str(exc)
    finally:
        ctx.config_busy = False
        ctx.rerender()


async def _browse_out(ctx: GuiContext, field: ft.TextField) -> None:
    if ctx.file_picker is None:
        ctx.toast("文件选择器不可用，请手动粘贴目录路径", theme.COLOR_ERROR)
        return
    cfg = ctx.config
    initial = (str(cfg.out_dir) if cfg.out_dir.exists()
               else str(ctx.work_dir))
    path = await asyncio.to_thread(
        ctx.file_picker.get_directory_path,
        dialog_title="选择导出目录",
        initial_directory=initial,
    )
    if path and cfg is not None:
        cfg.out_dir = Path(path)
        field.value = path
        field.update()


def _start(ctx: GuiContext) -> None:
    if not ctx.selected_ids:
        ctx.toast("请至少选择一个会话", theme.COLOR_WARNING)
        return
    ctx.reset_run_state()
    ctx.go(3)


# ---- row / card builders -------------------------------------------------
def _conv_row(ctx: GuiContext, conv, refresh) -> ft.Control:
    checked = conv.id in ctx.selected_ids
    kind_color = {
        "private": theme.COLOR_TEXT_MUTED,
        "group": theme.COLOR_PRIMARY,
        "official": theme.COLOR_WARNING,
    }.get(conv.kind, theme.COLOR_TEXT_MUTED)

    def toggle(_e=None) -> None:
        if conv.id in ctx.selected_ids:
            ctx.selected_ids.discard(conv.id)
        else:
            ctx.selected_ids.add(conv.id)
        refresh()

    return ft.Container(
        content=ft.ListTile(
            leading=ft.Checkbox(value=checked, on_change=toggle),
            title=ft.Text(conv.name, color=theme.COLOR_TEXT, expand=True),
            subtitle=ft.Row(
                [
                    ft.Container(
                        content=ft.Text(
                            KIND_LABEL.get(conv.kind, conv.kind),
                            size=10, color=ft.Colors.WHITE),
                        bgcolor=kind_color,
                        padding=ft.Padding.only(left=5, top=1, right=5, bottom=1),
                        border_radius=theme.RADIUS_SM),
                    ft.Text(f"{conv.message_count:,} 条", size=12,
                            color=theme.COLOR_TEXT_MUTED),
                    ft.Text(format_ts(conv.last_time), size=12,
                            color=theme.COLOR_TEXT_MUTED),
                ],
                spacing=theme.SPACING_SM,
            ),
            on_click=toggle,
        ),
        border=ft.Border(
            bottom=ft.BorderSide(width=1, color=theme.COLOR_BORDER)),
    )


def _header() -> ft.Control:
    return ft.Column(
        [
            ft.Text(step_title("config"), size=24, weight=ft.FontWeight.BOLD,
                    color=theme.COLOR_TEXT),
            ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
        ],
        spacing=theme.SPACING_XS,
    )


def _guard(ctx: GuiContext) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [
                _header(),
                ft.Container(height=theme.SPACING_XL),
                ft.Card(
                    content=ft.Container(
                        content=ft.Column(
                            [
                                ft.Icon(ft.Icons.KEY_OFF, size=36,
                                        color=theme.COLOR_TEXT_MUTED),
                                ft.Text("尚未获取密钥",
                                        weight=ft.FontWeight.W_600),
                                ft.Text("请先在「账号与密钥」页完成密钥获取。",
                                        color=theme.COLOR_TEXT_MUTED),
                                ft.FilledButton(
                                    "返回账号密钥",
                                    icon=ft.Icons.ARROW_BACK,
                                    on_click=lambda _e: ctx.go(1)),
                            ],
                            spacing=theme.SPACING_SM,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        padding=ft.Padding.only(
                            left=theme.SPACING_LG, top=theme.SPACING_XL,
                            right=theme.SPACING_LG, bottom=theme.SPACING_XL),
                        alignment=common.ALIGN_CENTER,
                    )),
            ],
            spacing=theme.SPACING_XS,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )


def _busy_card(ctx: GuiContext) -> ft.Control:
    log_lines = ctx.config_logs[-15:]
    return ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [ft.ProgressRing(width=22, height=22, stroke_width=2),
                         ft.Text("正在解密数据库并读取会话列表…",
                                 color=theme.COLOR_TEXT_MUTED)],
                        spacing=theme.SPACING_SM,
                    ),
                    ft.Container(
                        content=ft.ListView(
                            controls=[ft.Text(l, size=11,
                                              color=theme.COLOR_TEXT_MUTED,
                                              selectable=True)
                                      for l in log_lines],
                            height=140,
                        ),
                        bgcolor="#f3f4f6",
                        border_radius=theme.RADIUS_SM,
                        margin=ft.Margin.only(top=theme.SPACING_SM),
                    ) if log_lines else ft.Container(height=0),
                ],
                spacing=theme.SPACING_SM,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def _error_card(ctx: GuiContext) -> ft.Control:
    return ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [ft.Icon(ft.Icons.ERROR_OUTLINE,
                                 color=theme.COLOR_ERROR),
                         ft.Text("读取会话失败",
                                 weight=ft.FontWeight.W_600,
                                 color=theme.COLOR_ERROR)],
                        spacing=theme.SPACING_SM,
                    ),
                    ft.Text(ctx.config_error, color=theme.COLOR_TEXT,
                            selectable=True),
                    ft.Row(
                        [
                            ft.FilledButton(
                                "重试", icon=ft.Icons.REFRESH,
                                on_click=lambda _e:
                                    ctx.page.run_task(_load(ctx))),
                        ],
                    ),
                ],
                spacing=theme.SPACING_SM,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def _config_card(ctx: GuiContext, cfg: ExportConfig, refresh) -> ft.Control:
    out_field = ft.TextField(
        value=str(cfg.out_dir), label="输出目录", expand=True,
        on_change=lambda e: setattr(cfg, "out_dir",
                                    Path(e.control.value or ".")),
    )

    def _toggle_no_official(value: bool) -> None:
        cfg.no_official = value
        if value:
            for c in list(ctx.selected_ids):
                conv = next((x for x in ctx.conversations if x.id == c), None)
                if conv is not None and conv.kind == "official":
                    ctx.selected_ids.discard(c)
        refresh()

    def _on_since(value: str) -> None:
        cfg.since = value
        if value.strip() and tasks._parse_since(value) is None:
            ctx.toast("日期格式应为 YYYY-MM-DD（不影响当前列表）",
                      theme.COLOR_WARNING)

    switches = [
        ft.Switch(label="包含媒体附件", value=cfg.with_media,
                  on_change=lambda e: setattr(cfg, "with_media",
                                              e.control.value)),
        ft.Switch(label="跳过公众号", value=cfg.no_official,
                  on_change=lambda e: _toggle_no_official(e.control.value)),
        ft.Switch(label="全量重新导出（关闭=增量续跑）", value=cfg.full,
                  on_change=lambda e: setattr(cfg, "full", e.control.value)),
    ]
    acc = ctx.selected
    if acc is not None and acc.version == "4.x":
        switches.insert(
            1,
            ft.Switch(label="下载表情贴纸（4.x）", value=cfg.download_stickers,
                      on_change=lambda e: setattr(cfg, "download_stickers",
                                                  e.control.value)),
        )

    children: list[ft.Control] = [
        ft.Text("导出配置", weight=ft.FontWeight.W_600,
                color=theme.COLOR_TEXT),
        ft.Row(
            [out_field,
             ft.OutlinedButton(
                 "浏览", icon=ft.Icons.FOLDER_OPEN,
                 on_click=lambda _e:
                     ctx.page.run_task(_browse_out(ctx, out_field)))],
            spacing=theme.SPACING_SM,
        ),
        ft.Text("导出格式", size=13, weight=ft.FontWeight.W_500),
        ft.RadioGroup(
            content=ft.Row(
                [
                    ft.Radio(value="jsonl",
                             label="JSONL（默认 · 流式，支持增量）"),
                    ft.Radio(value="json", label="JSON 打包（单文件 bundle）"),
                ],
                spacing=theme.SPACING_LG,
            ),
            value=cfg.format,
            on_change=lambda e: setattr(cfg, "format", e.control.value),
        ),
        ft.Row(switches, wrap=True, spacing=theme.SPACING_LG),
        ft.Row(
            [
                ft.Text("起始日期", size=13, weight=ft.FontWeight.W_500),
                ft.TextField(
                    value=cfg.since, hint_text="YYYY-MM-DD（可选）",
                    width=180,
                    on_change=lambda e: _on_since(e.control.value),
                    on_submit=lambda _e: ctx.page.run_task(_load(ctx))),
                ft.Text("回车后重新加载列表生效", size=11,
                        color=theme.COLOR_TEXT_MUTED),
            ],
            spacing=theme.SPACING_SM,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    ]
    return ft.Card(
        content=ft.Container(
            content=ft.Column(children, spacing=theme.SPACING_SM),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(top=theme.SPACING_SM),
    )


def build(ctx: GuiContext) -> ft.Control:
    if ctx.key is None or not ctx.key.ok:
        return _guard(ctx)

    if ctx.config is None:
        ctx.config = ExportConfig(out_dir=default_export_dir(ctx.work_dir))
    cfg = ctx.config

    list_container = ft.Container(expand=True)
    count_label = ft.Text("", size=12, color=theme.COLOR_TEXT_MUTED)

    def visible() -> list:
        q = (ctx.search_text or "").strip().lower()
        out = []
        for c in ctx.conversations:
            if cfg.no_official and c.kind == "official":
                continue
            if q and q not in c.name.lower() and q not in c.username.lower():
                continue
            out.append(c)
        return out

    def refresh_list() -> None:
        vis = visible()
        rows = [_conv_row(ctx, c, refresh_list) for c in vis]
        list_container.content = ft.ListView(
            controls=rows, expand=True, spacing=0,
            padding=ft.Padding.only(top=2))
        sel = sum(1 for c in vis if c.id in ctx.selected_ids)
        count_label.value = (f"已选 {sel} / 当前 {len(vis)}"
                             f"（共 {len(ctx.conversations)}）")
        # On the initial render (inside build()) the tree is not yet attached
        # to a page, so update() would raise; it paints when main_page adds
        # it. Interaction-triggered refreshes run attached and push normally.
        for ctl in (list_container, count_label):
            try:
                ctl.update()
            except RuntimeError:
                pass

    def select_all() -> None:
        for c in visible():
            ctx.selected_ids.add(c.id)
        refresh_list()

    def select_none() -> None:
        for c in visible():
            ctx.selected_ids.discard(c.id)
        refresh_list()

    def invert() -> None:
        for c in visible():
            if c.id in ctx.selected_ids:
                ctx.selected_ids.discard(c.id)
            else:
                ctx.selected_ids.add(c.id)
        refresh_list()

    def on_search(e) -> None:
        ctx.search_text = e.control.value
        refresh_list()

    search_field = ft.TextField(
        value=ctx.search_text, hint_text="搜索会话名称或 wxid…",
        expand=True, on_change=on_search)

    if ctx.config_busy:
        body: ft.Control = _busy_card(ctx)
    elif ctx.config_error:
        body = _error_card(ctx)
    elif not ctx.config_loaded:
        body = ft.Card(
            content=ft.Container(
                content=ft.Row(
                    [ft.ProgressRing(width=18, height=18, stroke_width=2),
                     ft.Text("准备中：解密数据库并读取会话列表…",
                             color=theme.COLOR_TEXT_MUTED)],
                    spacing=theme.SPACING_SM,
                ),
                padding=ft.Padding.only(
                    left=theme.SPACING_MD, top=theme.SPACING_MD,
                    right=theme.SPACING_MD, bottom=theme.SPACING_MD),
            ),
            margin=ft.Margin.only(bottom=theme.SPACING_SM),
        )
        ctx.page.run_task(_load(ctx))
    else:
        body = ft.Column(
            [
                ft.Row(
                    [search_field,
                     ft.OutlinedButton("全选", on_click=lambda _e: select_all()),
                     ft.OutlinedButton("全不选",
                                       on_click=lambda _e: select_none()),
                     ft.OutlinedButton("反选", on_click=lambda _e: invert()),
                     ft.OutlinedButton(
                         "重新加载", icon=ft.Icons.REFRESH,
                         disabled=ctx.config_busy,
                         on_click=lambda _e:
                             ctx.page.run_task(_load(ctx)))],
                    spacing=theme.SPACING_SM,
                ),
                count_label,
                ft.Container(content=list_container, expand=True),
            ],
            spacing=theme.SPACING_XS,
            expand=True,
        )
        refresh_list()

    footer = ft.Row(
        [
            ft.OutlinedButton("上一步", icon=ft.Icons.ARROW_BACK,
                              on_click=lambda _e: ctx.go(1)),
            ft.FilledButton(
                "开始导出", icon=ft.Icons.PLAY_ARROW,
                disabled=not ctx.selected_ids,
                on_click=lambda _e: _start(ctx)),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )

    return ft.Container(
        content=ft.Column(
            [_header(),
             ft.Container(content=body, expand=True),
             _config_card(ctx, cfg, refresh_list),
             footer],
            spacing=theme.SPACING_SM,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )
