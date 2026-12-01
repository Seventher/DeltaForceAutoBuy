"""列出窗口，便于确定 title_keywords。"""

from __future__ import annotations

import argparse

from rich.console import Console
from rich.table import Table

from ..win.window import WindowLocator, enum_windows
from ._common import boot


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("windows", help="列出窗口（含客户区/DPI/宽高比）")
    p.add_argument("--all", action="store_true", help="列出全部可见窗口（不按关键字过滤）")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    settings, _ = boot(args, "windows")
    console = Console()
    if args.all:
        infos = [i for i in enum_windows() if i.client_w >= 200 and i.client_h >= 150]
        title = "全部可见窗口"
    else:
        infos = WindowLocator(settings.window).candidates()
        title = "匹配 window.title_keywords 的窗口"

    table = Table(title=f"{title}：{len(infos)} 个", header_style="bold")
    for col, width in (
        ("hwnd", 12),
        ("客户区", 12),
        ("宽高比", 8),
        ("缩放", 6),
        ("最小化", 6),
        ("前台", 6),
        ("class", 30),
        ("title", 50),
    ):
        table.add_column(col, width=width)
    for info in infos:
        table.add_row(
            f"0x{info.hwnd:X}",
            f"{info.client_w}x{info.client_h}",
            f"{info.aspect:.3f}",
            f"{info.scale:.2f}",
            "Y" if info.minimized else "-",
            "Y" if info.foreground else "-",
            info.class_name[:30],
            info.title[:50],
        )
    console.print(table)
    console.print("提示：把游戏窗口标题里的独特片段加入 config/settings.yaml 的 window.title_keywords")
    return 0
