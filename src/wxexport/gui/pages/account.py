"""② Account & Key page: resolve the database key for the selected account."""

from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from .. import theme
from ..context import GuiContext, KeyResult
from ..tasks import core as tasks
from ..widgets import common
from . import account_subtitle, step_title


_DESC = "从运行中的微信进程内存获取数据库密钥，失败时可手工输入或选择已解密库"


def _mask_key(key_hex: str) -> str:
    if not key_hex:
        return ""
    if len(key_hex) >= 12:
        return f"{key_hex[:8]} … {key_hex[-4:]}"
    return "•" * min(len(key_hex), 8)


def _account_card(ctx: GuiContext) -> ft.Control:
    acc = ctx.selected
    return ft.Card(
        content=ft.Container(
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.ACCOUNT_CIRCLE, size=40,
                            color=theme.COLOR_PRIMARY),
                    ft.Column(
                        [
                            ft.Row(
                                [ft.Text(acc.wxid, size=18,
                                         weight=ft.FontWeight.BOLD,
                                         color=theme.COLOR_TEXT),
                                 ft.Container(
                                     content=ft.Text(
                                         acc.version, size=11,
                                         weight=ft.FontWeight.BOLD,
                                         color=ft.Colors.WHITE),
                                     bgcolor=(theme.COLOR_PRIMARY
                                              if acc.version == "4.x"
                                              else theme.COLOR_SUCCESS),
                                     padding=ft.Padding.only(
                                         left=6, top=2, right=6, bottom=2),
                                     border_radius=theme.RADIUS_SM)],
                                spacing=theme.SPACING_SM),
                            ft.Text(account_subtitle(acc), size=12,
                                    color=theme.COLOR_TEXT_MUTED),
                            ft.Text(str(acc.root), size=11,
                                    color=theme.COLOR_TEXT_MUTED,
                                    selectable=True),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def _status_card(ctx: GuiContext) -> ft.Control:
    if ctx.key_busy:
        body = ft.Row(
            [ft.ProgressRing(width=20, height=20, stroke_width=2),
             ft.Text("正在获取密钥（可能需要数秒）…",
                     color=theme.COLOR_TEXT_MUTED)],
            spacing=theme.SPACING_SM,
        )
    elif ctx.key is None:
        body = ft.Row(
            [ft.Icon(ft.Icons.KEY, color=theme.COLOR_TEXT_MUTED),
             ft.Text("尚未获取密钥", color=theme.COLOR_TEXT_MUTED)],
            spacing=theme.SPACING_SM,
        )
    else:
        body = _result_body(ctx.key)
    return ft.Card(
        content=ft.Container(
            content=body,
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def _result_body(key: KeyResult) -> ft.Control:
    color = theme.COLOR_SUCCESS if key.ok else theme.COLOR_ERROR
    icon = (ft.Icons.CHECK_CIRCLE if key.ok
            else ft.Icons.ERROR_OUTLINE)
    extra = ""
    if key.ok:
        if key.mode == "dbdir":
            extra = f"目录：{key.db_dir}"
        elif key.mode in ("cache3", "memory3", "manual3"):
            extra = f"密钥：{_mask_key(key.key_hex)}"
            if key.profile:
                extra += f"  ·  {key.profile}"
        else:  # 4.x
            extra = f"已覆盖 {len(key.keys4)} 个数据库"
    lines = [key.message]
    if extra:
        lines.append(extra)
    children = [
        ft.Row(
            [ft.Icon(icon, color=color),
             ft.Column(
                 [ft.Text(l, color=theme.COLOR_TEXT, selectable=True)
                  for l in lines],
                 spacing=2, expand=True)],
            spacing=theme.SPACING_SM,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
    ]
    if key.logs:
        log_view = ft.ListView(
            controls=[ft.Text(l, size=11, color=theme.COLOR_TEXT_MUTED,
                              selectable=True) for l in key.logs[-30:]],
            height=120,
            padding=ft.Padding.only(
                left=theme.SPACING_SM, top=theme.SPACING_SM,
                right=theme.SPACING_SM, bottom=theme.SPACING_SM),
        )
        children.append(
            ft.Container(
                content=log_view,
                bgcolor="#f3f4f6",
                border_radius=theme.RADIUS_SM,
                margin=ft.Margin.only(top=theme.SPACING_SM),
            )
        )
    return ft.Column(children, spacing=0)


# ---- async actions -------------------------------------------------------
async def _obtain(ctx: GuiContext) -> None:
    acc = ctx.selected
    if acc is None:
        return
    ctx.key_busy = True
    ctx.key = None
    ctx.rerender()
    try:
        if acc.version == "4.x":
            res = await tasks.obtain_key4(acc, ctx.work_dir)
        else:
            res = await tasks.obtain_key3(acc, ctx.work_dir)
        ctx.key = res
        ctx.toast("密钥获取成功" if res.ok else "密钥获取失败",
                  theme.COLOR_SUCCESS if res.ok else theme.COLOR_ERROR)
    except Exception as exc:  # noqa: BLE001
        ctx.key = KeyResult(ok=False, mode="", message=f"异常：{exc}")
        ctx.toast("发生异常", theme.COLOR_ERROR)
    finally:
        ctx.key_busy = False
        ctx.rerender()


async def _test_manual(ctx: GuiContext) -> None:
    acc = ctx.selected
    raw = (ctx.manual_key or "").strip()
    if acc is None or not raw:
        ctx.toast("请先粘贴密钥", theme.COLOR_WARNING)
        return
    ctx.key_busy = True
    ctx.rerender()
    try:
        res = await tasks.test_manual_key3(acc, raw)
        ctx.key = res
        if res.ok:
            await tasks.save_key3_cache(acc, ctx.work_dir, res.key_hex,
                                        res.profile)
            ctx.toast("密钥有效，已缓存", theme.COLOR_SUCCESS)
        else:
            ctx.toast(res.message, theme.COLOR_ERROR)
    finally:
        ctx.key_busy = False
        ctx.rerender()


async def _browse_db_dir(ctx: GuiContext) -> None:
    if ctx.file_picker is None:
        ctx.toast("文件选择器不可用，请手动粘贴目录路径", theme.COLOR_ERROR)
        return
    initial = (ctx.db_dir_text
               if Path(ctx.db_dir_text).exists() else str(ctx.work_dir))
    path = await asyncio.to_thread(
        ctx.file_picker.get_directory_path,
        dialog_title="选择已解密数据库目录",
        initial_directory=initial,
    )
    if path:
        ctx.db_dir_text = path
        ctx.rerender()


async def _apply_db_dir(ctx: GuiContext) -> None:
    acc = ctx.selected
    if acc is None or not ctx.db_dir_text.strip():
        ctx.toast("请先填写目录路径", theme.COLOR_WARNING)
        return
    ctx.key_busy = True
    ctx.rerender()
    try:
        res = await tasks.set_db_dir(acc, Path(ctx.db_dir_text.strip()))
        ctx.key = res
        ctx.toast("已设置明文库目录" if res.ok else res.message,
                  theme.COLOR_SUCCESS if res.ok else theme.COLOR_ERROR)
    finally:
        ctx.key_busy = False
        ctx.rerender()


def _actions(ctx: GuiContext) -> ft.Control:
    acc = ctx.selected
    is4 = acc is not None and acc.version == "4.x"
    children: list[ft.Control] = [
        ft.FilledButton(
            "重新获取密钥" if ctx.key else "获取密钥",
            icon=ft.Icons.VPN_KEY,
            disabled=ctx.key_busy,
            on_click=lambda _e: ctx.page.run_task(_obtain(ctx)),
        ),
    ]
    if not is4:
        manual_field = ft.TextField(
            value=ctx.manual_key,
            label="手工粘贴 64 位 hex 密钥",
            hint_text="32 或 64 位十六进制字符",
            password=True,
            expand=True,
            on_change=lambda e: setattr(ctx, "manual_key", e.control.value),
        )
        children.append(
            ft.Container(height=theme.SPACING_MD))
        children.append(
            ft.Text("或手工提供密钥（仅 3.x）", weight=ft.FontWeight.W_600,
                    color=theme.COLOR_TEXT))
        children.append(
            ft.Row(
                [manual_field,
                 ft.OutlinedButton(
                     "测试密钥", icon=ft.Icons.VERIFIED_USER,
                     disabled=ctx.key_busy,
                     on_click=lambda _e: ctx.page.run_task(_test_manual(ctx)))],
                spacing=theme.SPACING_SM,
            )
        )
    else:
        children.append(
            ft.Container(height=theme.SPACING_MD))
        children.append(
            ft.Text("微信 4.x 使用逐库密钥，不支持手工粘贴 --key；"
                    "请保持微信登录后自动获取，或选择已解密库。",
                    size=12, color=theme.COLOR_TEXT_MUTED))

    db_field = ft.TextField(
        value=ctx.db_dir_text,
        label="已解密数据库目录（--db-dir）",
        hint_text="跳过密钥，直接使用已解密的 .db 目录",
        expand=True,
        on_change=lambda e: setattr(ctx, "db_dir_text", e.control.value),
    )
    children.append(ft.Container(height=theme.SPACING_MD))
    children.append(
        ft.Text("或使用已解密数据库目录", weight=ft.FontWeight.W_600,
                color=theme.COLOR_TEXT))
    children.append(
        ft.Row(
            [db_field,
             ft.OutlinedButton(
                 "选择目录", icon=ft.Icons.FOLDER_OPEN,
                 on_click=lambda _e: ctx.page.run_task(_browse_db_dir(ctx))),
             ft.OutlinedButton(
                 "应用", icon=ft.Icons.CHECK,
                 disabled=ctx.key_busy,
                 on_click=lambda _e: ctx.page.run_task(_apply_db_dir(ctx)))],
            spacing=theme.SPACING_SM,
        )
    )
    children.append(
        ft.Container(height=theme.SPACING_SM))
    children.append(
        ft.Text("若内存读取反复失败，请尝试以管理员身份运行本程序后重试。",
                size=12, color=theme.COLOR_TEXT_MUTED))
    return ft.Card(
        content=ft.Container(
            content=ft.Column(children, spacing=theme.SPACING_XS,
                              tight=True),
            padding=ft.Padding.only(
                left=theme.SPACING_MD, top=theme.SPACING_MD,
                right=theme.SPACING_MD, bottom=theme.SPACING_MD),
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def build(ctx: GuiContext) -> ft.Control:
    if ctx.selected is None:
        return ft.Container(
            content=ft.Column(
                [
                    ft.Text(step_title("account"), size=24,
                            weight=ft.FontWeight.BOLD, color=theme.COLOR_TEXT),
                    ft.Container(height=theme.SPACING_XL),
                    ft.Card(
                        content=ft.Container(
                            content=ft.Column(
                                [
                                    ft.Icon(ft.Icons.ACCOUNT_CIRCLE, size=36,
                                            color=theme.COLOR_TEXT_MUTED),
                                    ft.Text("尚未选择账号",
                                            weight=ft.FontWeight.W_600),
                                    ft.Text("请先在「检测账号」页选择一个微信账号。",
                                            color=theme.COLOR_TEXT_MUTED),
                                    ft.FilledButton(
                                        "返回检测页",
                                        icon=ft.Icons.ARROW_BACK,
                                        on_click=lambda _e: ctx.go(0)),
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

    header = ft.Column(
        [
            ft.Text(step_title("account"), size=24, weight=ft.FontWeight.BOLD,
                    color=theme.COLOR_TEXT),
            ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
        ],
        spacing=theme.SPACING_XS,
    )

    footer = ft.Row(
        [
            ft.OutlinedButton("上一步", icon=ft.Icons.ARROW_BACK,
                              on_click=lambda _e: ctx.go(0)),
            ft.FilledButton(
                "下一步：导出配置", icon=ft.Icons.ARROW_FORWARD,
                disabled=(ctx.key is None or not ctx.key.ok),
                on_click=lambda _e: ctx.go(2)),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )

    if ctx.key is None and not ctx.key_busy:
        ctx.page.run_task(_obtain(ctx))

    return ft.Container(
        content=ft.Column(
            [header, _account_card(ctx), _status_card(ctx), _actions(ctx),
             footer],
            spacing=theme.SPACING_SM,
            scroll=ft.ScrollMode.AUTO,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )
