"""点击回显测试：验证游戏是否接受模拟输入。

这是 P0 必须先跑通的实验 —— 如果游戏忽略 SendInput，后面所有识别都白做。
做法：点一下目标点，比较点击前后该区域画面的变化，变化明显才算通过。
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime

import cv2
import numpy as np
from loguru import logger
from rich.console import Console

from ..geometry import Rect
from ..win.input import InputController
from ._common import boot, find_window, open_source, resolve_layout


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("click-test", help="点击回显测试（请选安全的按钮，如刷新）")
    p.add_argument("--roi", default="btn_refresh", help="用布局里的 ROI 中心作为点击点")
    p.add_argument("--point", default=None, help="客户区坐标 x,y（优先于 --roi）")
    p.add_argument("--radius", type=int, default=90, help="比对区域半径（客户区像素）")
    p.add_argument("--button", default="left", choices=["left", "right", "middle"])
    p.add_argument("--hold-ms", type=int, default=45)
    p.add_argument("--wait-ms", type=int, default=450, help="点击后等待画面变化的时长")
    p.add_argument("--i-understand", action="store_true", help="确认这会发出真实点击")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "clicktest", live=True)
    console = Console()
    if not args.i_understand:
        console.print("[red]该命令会发出真实鼠标点击[/red]，确认无误请加 --i-understand")
        return 2

    guard.dry_run = False
    logger.bind(scope="clicktest").warning("已临时关闭 dry-run，将发送真实输入")

    info = find_window(settings, "clicktest")
    layout, _ = resolve_layout(settings, info.size, "clicktest")

    if args.point:
        px, py = (int(v) for v in args.point.split(","))
    else:
        roi = layout.resolve(args.roi, *info.size)
        px, py = roi.center()

    screen_x = info.client_x + px
    screen_y = info.client_y + py
    region = Rect(px - args.radius, py - args.radius, args.radius * 2, args.radius * 2).clip(
        info.client_w, info.client_h
    )
    if region is None:
        console.print("[red]点击点不在客户区内[/red]")
        return 2

    source = open_source(settings)
    out_dir = settings.recordings_dir / f"clicktest_{datetime.now():%H%M%S}"
    try:
        before = source.grab(info.client_rect).crop(region).copy()
        console.print(f"点击点: 客户区({px},{py}) -> 屏幕({screen_x},{screen_y})  ROI={region}")
        controller = InputController(guard, method=settings.safety.click_method)
        emitted = controller.click(
            screen_x,
            screen_y,
            button=args.button,
            press_ms=args.hold_ms,
            label="click-test",
        )
        console.print(f"输入方式: {controller.method}  发送: {'是' if emitted else '被 dry-run 拦截'}")
        # 先把鼠标移开再取 after，排除悬停高亮造成的假阳性
        try:
            controller.move_to(4, 4)
        except Exception:
            pass
        time.sleep(args.wait_ms / 1000.0)
        after = source.grab(info.client_rect).crop(region).copy()
    finally:
        source.close()

    if before.shape != after.shape:
        console.print("[yellow]前后尺寸不一致，本次判定不可靠[/yellow]")
        return 1
    diff = float(np.abs(before.astype(np.int16) - after.astype(np.int16)).mean())
    gray_b = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)
    gray_a = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)
    changed = float((np.abs(gray_a.astype(np.int16) - gray_b.astype(np.int16)) > 12).mean())

    out_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_dir / "before.png"), before)
    cv2.imwrite(str(out_dir / "after.png"), after)
    cv2.imwrite(str(out_dir / "diff.png"), cv2.absdiff(before, after))

    passed = emitted and (diff >= 1.5 or changed >= 0.01)
    console.print(f"画面差异: mean={diff:.2f}  变化像素比={changed:.4f}")
    if passed:
        console.print("[green]PASS[/green] 点击被游戏接受（画面有响应）")
        return 0
    console.print(
        "[red]FAIL[/red] 点击似乎没有生效。可能原因：独占全屏拒绝 SendInput、点击点被遮挡、"
        "或该按钮本身无视觉反馈。请换一个必然有反馈的按钮重试。"
    )
    console.print(f"证据: {out_dir}")
    return 1
