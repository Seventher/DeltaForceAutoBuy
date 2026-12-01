"""版本/代码新鲜度自检：确认你跑的确实是当前这份代码。"""

from __future__ import annotations

import argparse
import platform
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .. import __version__
from ..win.dpi import enable_dpi_awareness
from ..win.elevation import is_admin

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # src/auction_sniper


def newest_source() -> tuple[Path, datetime] | None:
    newest: tuple[Path, float] | None = None
    for path in PACKAGE_DIR.rglob("*.py"):
        ts = path.stat().st_mtime
        if newest is None or ts > newest[1]:
            newest = (path, ts)
    if newest is None:
        return None
    return newest[0], datetime.fromtimestamp(newest[1])


def version_stamp() -> str:
    """一行版本戳，写进每条日志，方便事后确认跑的是哪份代码。"""
    newest = newest_source()
    if newest is None:
        return f"v{__version__}"
    path, ts = newest
    return f"v{__version__} 最新改动 {path.name}@{ts:%Y-%m-%d %H:%M:%S}"


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("version", help="显示版本、代码路径与最新改动时间（确认是否在跑新代码）")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    enable_dpi_awareness()
    console = Console()
    newest = newest_source()
    table = Table(title="sniper 运行信息", show_header=False)
    table.add_row("版本", __version__)
    table.add_row("Python", f"{sys.version.split()[0]}  ({platform.machine()})")
    table.add_row("Python 路径", sys.executable)
    table.add_row("代码目录", str(PACKAGE_DIR))
    if newest is not None:
        path, ts = newest
        table.add_row("最新改动的文件", f"{path.relative_to(PACKAGE_DIR)}")
        table.add_row("最新改动时间", ts.strftime("%Y-%m-%d %H:%M:%S"))
    table.add_row("管理员权限", "是" if is_admin() else "否（真实点击需要管理员）")
    try:
        from ..vision.ocr import shared_engine  # noqa: PLC0415

        table.add_row("OCR", "可用" if shared_engine().available else "不可用")
    except Exception as exc:  # pragma: no cover
        table.add_row("OCR", f"异常: {exc}")
    console.print(table)

    from . import _common  # noqa: PLC0415
    from ..cli import COMMANDS  # noqa: PLC0415

    names = sorted(getattr(m, "__name__", "?").rsplit(".", 1)[-1] for m in COMMANDS)
    console.print(f"已注册命令: {', '.join(names)}")
    _ = _common
    return 0
