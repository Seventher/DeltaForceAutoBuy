"""OCR 校验：对截图或实时画面的指定 ROI 做识别并解析倒计时。"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from ..vision.ocr import shared_engine
from ..vision.parse import looks_like_countdown, parse_duration_seconds
from ._common import boot, find_window, frame_from_image, open_source, read_image, resolve_layout


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("ocr-check", help="对指定 ROI 做 OCR 并解析倒计时（验证识别是否可用）")
    p.add_argument("--image", type=Path, default=None, help="静态图片；省略则实时抓窗口")
    p.add_argument("--roi", default="dialog_countdown", help="要识别的 ROI 名")
    p.add_argument("--save-crop", type=Path, default=None, help="把裁剪图存下来，便于核对")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    settings, _ = boot(args, "ocr")
    console = Console()
    engine = shared_engine()
    if not engine.available:
        console.print("[red]OCR 不可用[/red]：请安装 rapidocr-onnxruntime")
        return 2

    if args.image is not None:
        frame = frame_from_image(read_image(args.image))
        source = None
    else:
        info = find_window(settings, "ocr")
        source = open_source(settings)
        frame = source.discard_stale(info.client_rect, times=3)

    try:
        layout, src = resolve_layout(settings, frame.size, "ocr")
        roi = layout.resolve(args.roi, *frame.size)
        crop = frame.crop(roi)
        if args.save_crop:
            args.save_crop.parent.mkdir(parents=True, exist_ok=True)
            import cv2

            cv2.imwrite(str(args.save_crop), crop)
        times = []
        line = None
        for _ in range(5):
            t0 = time.perf_counter()
            line = engine.read_line(crop)
            times.append((time.perf_counter() - t0) * 1000)
        table = Table(title=f"OCR @ {args.roi}", show_header=False)
        table.add_row("布局", f"{src}  ROI={roi}  图片={frame.size}")
        table.add_row("识别文本", line.text if line else "(空)")
        table.add_row("置信度", f"{line.score:.3f}" if line else "-")
        table.add_row("解析秒数", str(parse_duration_seconds(line.text)) if line else "-")
        table.add_row("像倒计时", "是" if line and looks_like_countdown(line.text) else "否")
        table.add_row("耗时", f"{min(times):.1f}~{max(times):.1f}ms")
        console.print(table)
    finally:
        if source is not None:
            source.close()
    return 0
