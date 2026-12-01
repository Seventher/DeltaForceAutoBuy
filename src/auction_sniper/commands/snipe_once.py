"""第一次点击：盯住「公示中」按钮，点亮即点（默认 dry-run）。

用法：
    sniper snipe-once                         # 试运行：识别 + 打印将点击的坐标，不发输入
    sniper snipe-once --live                  # 真实点击（按钮点亮后点击一次）
    sniper snipe-once --image <png>           # 离线验证判定逻辑（不抓屏、不点击）
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from loguru import logger
from rich.console import Console
from rich.table import Table

from ..flows.click_once import ClickOnceRunner, ClickOutcome
from ..geometry import Rect
from ..safety import StopRequested
from ..vision.button import probe_button
from ..vision.frame import Frame
from ..win.elevation import is_admin, likely_higher_integrity, relaunch_elevated
from ..win.hotkey import HotkeyListener
from ..win.input import InputController
from ..win.window import is_foreground
from ._common import boot, find_window, frame_from_image, open_source, read_image, resolve_layout

EXIT_CLICKED = 0
EXIT_NOT_READY = 3
EXIT_ABORTED = 4
EXIT_NOT_FOREGROUND = 5
EXIT_NEED_ADMIN = 6


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("snipe-once", help="盯住公示按钮，点亮即点（默认 dry-run）")
    p.add_argument("--roi", default="btn_action", help="按钮 ROI 名（默认 btn_action）")
    p.add_argument("--live", action="store_true", help="真实点击（默认只识别不点击）")
    p.add_argument("--image", type=Path, default=None, help="用静态截图做离线判定演示")
    p.add_argument("--hz", type=float, default=None, help="轮询频率（默认取配置）")
    p.add_argument("--timeout", type=float, default=None, help="等待秒数（默认取配置）")
    p.add_argument("--confirm", type=int, default=None, help="连续确认帧数（默认取配置）")
    p.add_argument("--hold-ms", type=int, default=None, help="按下时长（默认取配置）")
    p.add_argument("--pad", type=int, default=None, help="抓取按钮时的外扩像素")
    p.add_argument("--save-dir", type=Path, default=None, help="证据截图目录")
    p.add_argument("--elevate", action="store_true", help="以管理员权限重启本命令（游戏以更高权限运行时必须）")
    p.set_defaults(func=run)


def _apply_overrides(settings, args: argparse.Namespace) -> None:
    if args.hz is not None:
        settings.snipe.poll_hz = args.hz
    if args.timeout is not None:
        settings.snipe.timeout_s = args.timeout
    if args.confirm is not None:
        settings.snipe.confirm_frames = args.confirm
    if args.hold_ms is not None:
        settings.snipe.click_hold_ms = args.hold_ms
    if args.pad is not None:
        settings.snipe.capture_pad = args.pad


def _offline(args: argparse.Namespace, settings, console: Console) -> int:
    img = read_image(args.image)
    frame = frame_from_image(img)
    layout, src = resolve_layout(settings, frame.size, "snipe")
    roi = layout.resolve(args.roi, *frame.size)
    crop = frame.crop(roi)
    probe = probe_button(crop)
    console.print(f"布局: {src}  ROI {args.roi}={roi}")
    console.print(f"判定: [bold]{probe.state.value}[/bold]  {probe.describe()}")
    if probe.ready:
        px, py = probe.click_point(crop.shape[1], crop.shape[0])
        console.print(f"将点击: 客户区({roi.x + px},{roi.y + py})，价格色=[bold]{probe.price_color.value}[/bold]")
        return EXIT_CLICKED
    console.print("[yellow]该截图下按钮未点亮，不会点击[/yellow]")
    return EXIT_NOT_READY


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "snipe", live=args.live)
    console = Console()
    _apply_overrides(settings, args)

    if args.image is not None:
        return _offline(args, settings, console)

    guard.dry_run = not args.live
    logger.bind(scope="snipe").warning(
        "模式: " + ("LIVE 将发送真实点击" if args.live else "DRY-RUN 只识别不点击（加 --live 才会点）")
    )

    if args.live and args.elevate and not is_admin():
        console.print("[yellow]正在请求管理员权限重新启动（会弹出 UAC 确认）…[/yellow]")
        rc = relaunch_elevated([a for a in sys.argv[1:] if a != "--elevate"])
        console.print("已提交提权请求" if rc > 32 else f"提权失败/被取消 (rc={rc})")
        return 0 if rc > 32 else EXIT_NEED_ADMIN

    info = find_window(settings, "snipe")
    if args.live and not is_admin() and likely_higher_integrity(info.pid):
        console.print(
            "[red]游戏以更高权限运行[/red]：系统会静默丢弃本进程发送的点击"
            "（表现为鼠标能移动、点了毫无反应）。\n"
            "请用管理员权限运行，或加 --elevate 自动提权重启。"
        )
        return EXIT_NEED_ADMIN
    if settings.window.require_foreground and not is_foreground(info.hwnd):
        console.print(
            "[red]游戏窗口不在前台[/red]。抓屏取的是屏幕像素，后台时只会抓到别的窗口。\n"
            "请点击游戏窗口使其处于前台后重试；若游戏是全屏独占，请改为「无边框全屏」或「窗口化」。"
        )
        return EXIT_NOT_FOREGROUND
    layout, src = resolve_layout(settings, info.size, "snipe")
    roi = layout.resolve(args.roi, *info.size)
    btn_screen = Rect(info.client_x + roi.x, info.client_y + roi.y, roi.w, roi.h)
    pad = settings.snipe.capture_pad
    grab_client = Rect(roi.x - pad, roi.y - pad, roi.w + 2 * pad, roi.h + 2 * pad).clip(
        info.client_w, info.client_h
    ) or roi
    grab_rect = Rect(
        info.client_x + grab_client.x,
        info.client_y + grab_client.y,
        grab_client.w,
        grab_client.h,
    )

    console.print(
        f"窗口 {info.client_w}x{info.client_h}  布局 {src}\n"
        f"按钮 ROI 客户区={roi} -> 屏幕={btn_screen}  抓取区域={grab_rect}"
    )
    console.print(
        f"轮询 {settings.snipe.poll_hz:.0f}Hz  确认 {settings.snipe.confirm_frames} 帧  "
        f"超时 {settings.snipe.timeout_s:.0f}s  模式={'[red]LIVE[/red]' if args.live else '[green]DRY-RUN[/green]'}"
    )

    source = open_source(settings)
    evidence_dir = args.save_dir or (settings.recordings_dir / f"snipe_{datetime.now():%Y%m%d_%H%M%S}")
    hotkeys = HotkeyListener(
        settings.safety.stop_hotkey,
        settings.safety.marker_hotkey,
        on_stop=lambda reason: guard.stop.request(reason),
        on_marker=lambda note: logger.bind(scope="snipe").info(f"标记: {note}"),
    )
    hotkeys.start()

    last_frame: dict[str, Frame] = {}
    first_frame: dict[str, Frame] = {}

    def frame_provider() -> Frame:
        frame = source.grab(grab_rect, downscale_width=None)  # 小区域，不做降采样
        last_frame["frame"] = frame
        first_frame.setdefault("frame", frame)
        guard.heartbeat()
        return frame

    controller: InputController | None = None
    if args.live:
        controller = InputController(guard, method=settings.safety.click_method)

    def clicker(x: float, y: float, label: str) -> bool:
        if controller is None:
            guard.allow_input(label, f"({x:.0f},{y:.0f})")  # dry-run 只记录，不发送
            return True
        return controller.click(x, y, press_ms=settings.snipe.click_hold_ms, label=label)

    runner = ClickOnceRunner(
        guard=guard,
        cfg=settings.snipe,
        btn_screen=btn_screen,
        frame_provider=frame_provider,
        clicker=clicker,
        foreground_check=lambda: is_foreground(info.hwnd),
    )

    try:
        result = runner.run()
    except StopRequested as exc:
        console.print(f"[yellow]已急停: {exc}[/yellow]")
        hotkeys.stop()
        source.close()
        return EXIT_ABORTED

    # 点击后复检：抓一帧比较变化，直接回答「点了有没有反应」
    post_diff = None
    post_path = None
    if result.outcome is ClickOutcome.SENT:
        import time as _time

        _time.sleep(0.35)
        try:
            post = source.grab(grab_rect, downscale_width=None)
            before = last_frame.get("frame")
            if before is not None and post.image.shape == before.image.shape:
                post_diff = float(
                    np.abs(post.image.astype(np.int16) - before.image.astype(np.int16)).mean()
                )
            evidence_dir.mkdir(parents=True, exist_ok=True)
            post_path = post.save(evidence_dir / "after_click.png")
        except Exception as exc:  # 复检失败不影响主流程结论
            logger.bind(scope="snipe").warning(f"点击后复检失败: {exc}")

    hotkeys.stop()
    source.close()

    # 证据落盘
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for tag, store in (("first", first_frame), ("last", last_frame)):
        frame = store.get("frame")
        if frame is not None:
            frame.save(evidence_dir / f"{tag}.png")
            _annotate(frame, btn_screen, evidence_dir / f"{tag}_roi.png")
    _write_result(
        evidence_dir / "result.json",
        {
            "outcome": result.outcome.value,
            "state": result.state.value,
            "price_color": result.price_color.value,
            "point": list(result.point) if result.point else None,
            "reason": result.reason,
            "samples": result.samples,
            "elapsed_s": round(result.elapsed_s, 3),
            "ready_after_ms": round(result.ready_after_ms, 1) if result.ready_after_ms is not None else None,
            "mean_sample_ms": round(result.mean_sample_ms, 2),
            "post_click_diff": post_diff,
            "probe": result.probe.describe() if result.probe else None,
            "admin": is_admin(),
            "click_method": settings.safety.click_method,
            "click_hold_ms": settings.snipe.click_hold_ms,
            "window": {
                "hwnd": info.hwnd,
                "client": [info.client_x, info.client_y, info.client_w, info.client_h],
            },
            "roi": list(roi.tuple()),
        },
    )
    table = Table(title="结果", show_header=False)
    table.add_row("识别状态", result.state.value)
    table.add_row("价格颜色", result.price_color.value)
    table.add_row("点击结果", {"sent": "已发送真实点击", "dry-run": "dry-run 已拦截", "blocked": "未点击"}[result.outcome.value])
    table.add_row("点击坐标", f"({result.point[0]:.0f},{result.point[1]:.0f})" if result.point else "-")
    table.add_row("点亮用时", f"{result.ready_after_ms:.0f}ms" if result.ready_after_ms is not None else "-")
    table.add_row("采样帧数", str(result.samples))
    table.add_row("单帧均耗时", f"{result.mean_sample_ms:.1f}ms")
    table.add_row("说明", result.reason)
    if post_diff is not None:
        verdict = "画面已变化（点击生效）" if post_diff >= 1.0 else "画面几乎无变化（可能被拒绝/无响应）"
        table.add_row("点击后差异", f"{post_diff:.2f} → {verdict}")
    table.add_row("证据", str(evidence_dir))
    console.print(table)
    if post_path is not None:
        console.print(f"点击后帧: {post_path}")

    if result.outcome is ClickOutcome.SENT:
        return EXIT_CLICKED
    if result.outcome is ClickOutcome.DRY_RUN:
        return EXIT_CLICKED  # 判定成功（只是没真点）
    return EXIT_NOT_READY


def _annotate(frame: Frame, btn_screen: Rect, out: Path) -> None:
    img = frame.image.copy()
    x = btn_screen.x - frame.client_rect.x
    y = btn_screen.y - frame.client_rect.y
    cv2.rectangle(img, (x, y), (x + btn_screen.w, y + btn_screen.h), (0, 255, 255), 2)
    cv2.imwrite(str(out), img)


def _write_result(path: Path, payload: dict) -> None:
    import json

    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
