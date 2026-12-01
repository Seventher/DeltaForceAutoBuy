"""抓屏性能与黑帧检测：确认 4K 下能拿到画面、延迟是否满足热窗轮询。"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from loguru import logger
from rich.console import Console

from ._common import boot, find_window, open_source


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("capture-test", help="抓屏延迟/黑帧测试，并保存一张样张")
    p.add_argument("--frames", type=int, default=20, help="采样帧数")
    p.add_argument("--downscale", type=int, default=None, help="识别宽度（默认取配置）")
    p.add_argument("--save", type=Path, default=None, help="样张保存路径")
    p.add_argument("--screen", action="store_true", help="抓整个屏幕而不是游戏窗口")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "capture")
    console = Console()
    source = open_source(settings)
    try:
        if args.screen:
            from ..win.dpi import primary_screen_size  # noqa: PLC0415
            from ..geometry import Rect  # noqa: PLC0415

            w, h = primary_screen_size()
            rect = Rect(0, 0, w, h)
            console.print(f"抓屏区域: 全屏 {w}x{h}")
        else:
            info = find_window(settings, "capture")
            rect = info.client_rect
            console.print(f"抓屏区域: 窗口客户区 {info.client_w}x{info.client_h} @({info.client_x},{info.client_y})")

        frame = source.grab(rect, downscale_width=args.downscale)  # 预热
        samples = []
        for _ in range(max(1, args.frames)):
            t0 = time.perf_counter()
            frame = source.grab(rect, downscale_width=args.downscale)
            samples.append((time.perf_counter() - t0) * 1000.0)
            guard.heartbeat()
        samples.sort()
        p50 = samples[len(samples) // 2]
        p95 = samples[min(len(samples) - 1, int(len(samples) * 0.95))]
        console.print(
            f"后端 [green]{source.backend}[/green]  帧尺寸 {frame.size[0]}x{frame.size[1]} "
            f"scale={frame.scale:.3f}  亮度={frame.mean:.1f}"
        )
        console.print(f"延迟 ms: p50={p50:.1f}  p95={p95:.1f}  max={samples[-1]:.1f}")
        if p95 > 60:
            console.print("[yellow]p95 > 60ms：最后 5 秒 20Hz 轮询会吃紧，建议加 --downscale 或改用区域抓取[/yellow]")
        if frame.mean < settings.capture.black_frame_mean:
            console.print("[red]画面接近全黑[/red]：可能是独占全屏/受保护内容，dxcam 需要窗口化或无边框全屏")
            logger.bind(scope="capture").error("黑帧")
        out = args.save or (settings.recordings_dir / f"capture_test_{int(time.time())}.png")
        frame.save(out)
        console.print(f"样张: {out}")
    finally:
        source.close()
    return 0
