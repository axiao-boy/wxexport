"""④ Run page: background export with streaming progress, cancel, summary.

The export itself runs in a worker thread (``tasks.run_export`` via
``asyncio.to_thread``); its progress / message callbacks only mutate fields on
``ctx.run_state``. A singleton poll coroutine on the event loop reads that
state ~10 times per second and pushes values to the mounted controls — this
keeps UI updates on the Flet thread (no cross-thread control mutation) and
gives throttling for free (design doc §5.3). Control references live on
``ctx.run_controls`` so the page can be rebuilt (e.g. after navigating away
and back) without interrupting the in-flight export.
"""

from __future__ import annotations

import asyncio
import os
import time

import flet as ft

from .. import theme
from ..context import GuiContext
from ..tasks import core as tasks
from ..widgets import common
from . import step_title

_DESC = "后台解密导出，实时进度、可取消、可断点续跑"


# ---- helpers --------------------------------------------------------------
def _fmt_duration(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}时{m}分{s}秒"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


def _open_out_dir(ctx: GuiContext) -> None:
    cfg = ctx.config
    try:
        os.startfile(str(cfg.out_dir))  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        ctx.toast(f"无法打开目录：{exc}", theme.COLOR_ERROR)


def _open_preview(ctx: GuiContext) -> None:
    cfg = ctx.config
    try:
        url = tasks.open_preview(cfg.out_dir)
        ctx.toast(f"已在浏览器打开预览：{url}", theme.COLOR_SUCCESS)
    except Exception as exc:  # noqa: BLE001
        ctx.toast(f"打开预览失败：{exc}", theme.COLOR_ERROR)


def _on_cancel(ctx: GuiContext) -> None:
    rs = ctx.run_state
    rs.cancel_event.set()
    ctx.toast("正在取消，已完成的会话将保留，可续跑", theme.COLOR_WARNING)
    btn = ctx.run_controls.get("cancel")
    if btn is not None:
        btn.disabled = True
        try:
            btn.update()
        except RuntimeError:
            pass


# ---- guards / control construction ---------------------------------------
def _guard(ctx: GuiContext, title: str, body: str, back_index: int) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(step_title("run"), size=24, weight=ft.FontWeight.BOLD,
                        color=theme.COLOR_TEXT),
                ft.Container(height=theme.SPACING_XL),
                ft.Card(
                    content=ft.Container(
                        content=ft.Column(
                            [
                                ft.Icon(ft.Icons.INFO_OUTLINE, size=36,
                                        color=theme.COLOR_TEXT_MUTED),
                                ft.Text(title, weight=ft.FontWeight.W_600),
                                ft.Text(body, color=theme.COLOR_TEXT_MUTED),
                                ft.FilledButton(
                                    "返回上一步", icon=ft.Icons.ARROW_BACK,
                                    on_click=lambda _e: ctx.go(back_index)),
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


def _ensure_controls(ctx: GuiContext) -> None:
    """(Re)create the progress controls and register them on the context."""
    bar = ft.ProgressBar(value=0.0)
    stage = ft.Text("准备中…", color=theme.COLOR_TEXT)
    conv = ft.Text("", size=12, color=theme.COLOR_TEXT_MUTED)
    log = ft.ListView(
        controls=[], expand=True, spacing=0,
        padding=ft.Padding.only(left=8, top=4, right=8, bottom=4),
    )
    body = ft.Container(expand=True)
    cancel_btn = ft.FilledButton(
        "取消导出", icon=ft.Icons.STOP,
        on_click=lambda _e: _on_cancel(ctx))
    ctx.run_controls = {
        "bar": bar, "stage": stage, "conv": conv, "log": log,
        "body": body, "cancel": cancel_btn, "_log_count": -1,
    }


# ---- poll loop (singleton) -----------------------------------------------
def _paint(ctx: GuiContext) -> None:
    rs = ctx.run_state
    ctl = ctx.run_controls
    if not ctl:
        return
    try:
        if rs.conv_total:
            frac = (rs.conv_index - 1) / rs.conv_total
            if rs.msg_expected:
                frac += (min(rs.msg_done, rs.msg_expected)
                         / rs.msg_expected / rs.conv_total)
            ctl["bar"].value = max(0.0, min(1.0, frac))
        ctl["stage"].value = rs.stage or "准备中…"
        if rs.running and rs.conv_total:
            elapsed = (time.time() - rs.start_ts) if rs.start_ts else 0.0
            ctl["conv"].value = (
                f"{rs.current_conv}   {rs.msg_done:,} / {rs.msg_expected:,}"
                f"   ·   已用时 {_fmt_duration(elapsed)}"
            )
        else:
            ctl["conv"].value = ""
        ctl["bar"].update()
        ctl["stage"].update()
        ctl["conv"].update()

        n = len(rs.logs)
        if n != ctl.get("_log_count", -1):
            ctl["log"].controls = [
                ft.Text(line, size=11, color=theme.COLOR_TEXT_MUTED,
                        selectable=True)
                for line in rs.logs[-300:]
            ]
            ctl["_log_count"] = n
            ctl["log"].update()
    except RuntimeError:
        # Controls not yet attached to the page (initial build) or detached
        # (user navigated away) — the tree paints when mounted; the poll loop
        # keeps trying until done.
        pass


def _stat_chip(label: str, value: str, color: str) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [ft.Text(value, size=22, weight=ft.FontWeight.BOLD, color=color),
             ft.Text(label, size=11, color=theme.COLOR_TEXT_MUTED)],
            spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(left=16, top=10, right=16, bottom=10),
        bgcolor="#f9fafb", border_radius=theme.RADIUS_SM,
    )


def _show_summary(ctx: GuiContext) -> None:
    rs = ctx.run_state
    ctl = ctx.run_controls
    body = ctl.get("body")
    if body is None:
        return
    cfg = ctx.config
    manifest = rs.manifest or {}
    stats = manifest.get("stats") or {}
    dur = _fmt_duration((rs.end_ts or time.time()) - (rs.start_ts or time.time()))

    if rs.error:
        icon = ft.Icons.ERROR_OUTLINE
        color = theme.COLOR_ERROR
        title = "导出失败"
        note = rs.error
    elif rs.cancelled:
        icon = ft.Icons.STOP_CIRCLE_OUTLINED
        color = theme.COLOR_WARNING
        title = "已取消"
        note = "已完成的会话已保留；返回配置页再次开始即可续跑。"
    else:
        icon = ft.Icons.CHECK_CIRCLE_OUTLINE
        color = theme.COLOR_SUCCESS
        title = "导出完成"
        note = f"耗时 {dur}。可在浏览器中预览，或打开输出目录查看文件。"

    chips = [
        _stat_chip("会话", f"{stats.get('conversations', 0):,}", theme.COLOR_TEXT),
        _stat_chip("消息", f"{stats.get('messages', 0):,}", theme.COLOR_TEXT),
        _stat_chip("附件成功", f"{stats.get('attachments_ok', 0):,}",
                   theme.COLOR_SUCCESS),
        _stat_chip("未解析", f"{stats.get('attachments_unresolved', 0):,}",
                   theme.COLOR_WARNING),
        _stat_chip("耗时", dur, theme.COLOR_TEXT),
    ]
    buttons = [
        ft.OutlinedButton("打开输出目录", icon=ft.Icons.FOLDER_OPEN,
                          on_click=lambda _e: _open_out_dir(ctx)),
    ]
    if not rs.error:
        buttons.append(ft.FilledButton(
            "打开预览", icon=ft.Icons.OPEN_IN_BROWSER,
            on_click=lambda _e: _open_preview(ctx)))
    buttons.append(ft.OutlinedButton(
        "返回配置", icon=ft.Icons.ARROW_BACK,
        on_click=lambda _e: ctx.go(2)))

    card = ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [ft.Icon(icon, color=color, size=30),
                         ft.Text(title, size=20, weight=ft.FontWeight.BOLD,
                                 color=color)],
                        spacing=theme.SPACING_SM,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Text(note, color=theme.COLOR_TEXT_MUTED),
                    ft.Row(chips, wrap=True, spacing=theme.SPACING_MD),
                    ft.Row(buttons, wrap=True, spacing=theme.SPACING_SM),
                ],
                spacing=theme.SPACING_MD,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_LG, top=theme.SPACING_LG,
                right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        ),
        margin=ft.Margin.only(top=theme.SPACING_SM),
    )
    try:
        body.content = card
        body.update()
    except RuntimeError:
        pass


async def _do_export(ctx: GuiContext) -> None:
    rs = ctx.run_state
    try:
        manifest = await tasks.run_export(ctx)
        rs.manifest = manifest
        rs.stage = "导出完成"
    except Exception as exc:  # noqa: BLE001 — surface to the summary card
        rs.error = str(exc)
        rs.stage = "导出失败"
        rs.logs.append(f"错误：{exc}")
    finally:
        rs.running = False
        rs.done = True
        rs.end_ts = time.time()


async def _poll(ctx: GuiContext) -> None:
    if ctx._run_poll_active:
        return
    ctx._run_poll_active = True
    try:
        while not ctx.run_state.done:
            _paint(ctx)
            await asyncio.sleep(0.1)
        _paint(ctx)
        _show_summary(ctx)
    finally:
        ctx._run_poll_active = False


# ---- layout ---------------------------------------------------------------
def _layout(ctx: GuiContext) -> ft.Control:
    ctl = ctx.run_controls
    rs = ctx.run_state
    cfg = ctx.config

    progress_card = ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ctl["stage"],
                    ft.Container(height=6),
                    ctl["bar"],
                    ft.Container(height=4),
                    ctl["conv"],
                ],
                spacing=0,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )

    log_card = ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Text("日志", size=13, weight=ft.FontWeight.W_500,
                            color=theme.COLOR_TEXT),
                    ft.Container(
                        content=ctl["log"],
                        bgcolor="#f3f4f6",
                        border_radius=theme.RADIUS_SM,
                        height=170,
                    ),
                ],
                spacing=theme.SPACING_XS,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )

    header = ft.Column(
        [
            ft.Text(step_title("run"), size=24, weight=ft.FontWeight.BOLD,
                    color=theme.COLOR_TEXT),
            ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
            ft.Text(f"输出目录：{cfg.out_dir}", size=11,
                    color=theme.COLOR_TEXT_MUTED, selectable=True),
        ],
        spacing=theme.SPACING_XS,
    )

    cancel_row = ft.Row(
        [ctl["cancel"]],
        alignment=ft.MainAxisAlignment.END,
    )
    # Hide cancel once the run is finished.
    ctl["cancel"].visible = rs.running

    footer = ft.Row(
        [ft.OutlinedButton("上一步", icon=ft.Icons.ARROW_BACK,
                           on_click=lambda _e: ctx.go(2))],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )

    return ft.Container(
        content=ft.Column(
            [header, progress_card, cancel_row, log_card,
             ctl["body"], footer],
            spacing=theme.SPACING_SM,
            expand=True,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )


def build(ctx: GuiContext) -> ft.Control:
    if ctx.key is None or not ctx.key.ok:
        return _guard(ctx, "尚未获取密钥",
                      "请先在「账号与密钥」页完成密钥获取。", 1)
    if (ctx.config is None or ctx.schema is None
            or not ctx.selected_ids):
        return _guard(ctx, "尚未准备导出",
                      "请先在「导出配置」页选择会话并加载列表。", 2)

    rs = ctx.run_state
    _ensure_controls(ctx)

    # Kick off the export on first entry; re-entry while running/done is a no-op.
    if not rs.running and not rs.done:
        rs.running = True
        rs.start_ts = time.time()
        ctx.page.run_task(_do_export(ctx))

    ctx.page.run_task(_poll(ctx))

    # If we're viewing an already-finished run, paint it immediately.
    if rs.done:
        _paint(ctx)
        _show_summary(ctx)

    return _layout(ctx)
