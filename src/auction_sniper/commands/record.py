"""录制帧序列 + 标记，用于事后离线回放与黄金样本。"""

from __future__ import annotations

import argparse
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from loguru import logger

from ..geometry import Rect
from ..win.hotkey import HotkeyListener
from ._common import append_jsonl, boot, find_window, open_source, write_json


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("record", help="录制屏幕/窗口帧序列（F9 打标记，F12 停止）")
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--seconds", type=float, default=0.0, help="0 = 直到 F12 / Ctrl+C")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p.add_argument("--quality", type=int, default=92)
    p.add_argument("--downscale", type=int, default=None, help="识别宽度；0 = 原始客户区")
    p.add_argument("--diff", type=float, default=0.0, help="相邻帧平均差超过该值才落盘；0 = 全部保存")
    p.add_argument("--screen", action="store_true", help="录整个屏幕")
    p.set_defaults(func=run)


def _thumb(img: np.ndarray) -> np.ndarray:
    small = cv2.resize(img, (96, 54), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.int16)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "record")
    log = logger.bind(scope="record")

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or (settings.recordings_dir / run_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    markers_path = out_dir / "markers.jsonl"

    if args.screen:
        from ..win.dpi import primary_screen_size  # noqa: PLC0415

        w, h = primary_screen_size()
        rect = Rect(0, 0, w, h)
        window_desc = f"screen {w}x{h}"
    else:
        info = find_window(settings, "record")
        rect = info.client_rect
        window_desc = info.describe()

    source = open_source(settings)
    downscale = args.downscale if args.downscale is not None else settings.capture.downscale_width
    if downscale == 0:
        downscale = None

    frame_index = 0
    saved = 0
    last_thumb: np.ndarray | None = None
    started = time.monotonic()
    marker_count = 0

    def on_stop(reason: str) -> None:
        guard.stop.request(reason)

    def on_marker(note: str) -> None:
        nonlocal marker_count
        marker_count += 1
        append_jsonl(
            markers_path,
            {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "frame": frame_index,
                "note": note,
                "count": marker_count,
            },
        )

    hotkeys = HotkeyListener(settings.safety.stop_hotkey, settings.safety.marker_hotkey, on_stop, on_marker)
    hotkeys.start()

    write_json(
        out_dir / "meta.json",
        {
            "run_id": run_id,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "window": window_desc,
            "client_rect": list(rect.tuple()),
            "backend": source.backend,
            "fps": args.fps,
            "format": args.format,
            "downscale": downscale,
            "diff_threshold": args.diff,
            "capture": settings.capture.model_dump(),
        },
    )

    period = 1.0 / max(0.5, args.fps)
    log.info(f"开始录制 -> {out_dir}  ({args.fps} fps, {args.format})  按 {settings.safety.marker_hotkey.upper()} 标记 / {settings.safety.stop_hotkey.upper()} 停止")
    try:
        while True:
            guard.check()
            if args.seconds and (time.monotonic() - started) >= args.seconds:
                break
            loop_t0 = time.monotonic()
            frame = source.grab(rect, downscale_width=downscale)
            guard.heartbeat()

            thumb = _thumb(frame.image)
            diff = 0.0 if last_thumb is None else float(np.abs(thumb - last_thumb).mean())
            if last_thumb is None or args.diff <= 0 or diff >= args.diff:
                name = f"frame_{frame_index:06d}_{datetime.now():%H%M%S.%f}"[:-3] + f".{args.format}"
                path = out_dir / name
                frame.save(path, quality=args.quality if args.format == "jpg" else None)
                saved += 1
                last_thumb = thumb
            frame_index += 1

            elapsed = time.monotonic() - loop_t0
            if elapsed < period:
                time.sleep(period - elapsed)
    except KeyboardInterrupt:
        log.warning("收到 Ctrl+C，停止录制")
    finally:
        hotkeys.stop()
        source.close()
        guard.stop.clear()
        write_json(
            out_dir / "summary.json",
            {
                "frames_seen": frame_index,
                "frames_saved": saved,
                "markers": marker_count,
                "elapsed_s": round(time.monotonic() - started, 2),
                "capture_mean_ms": round(source.stats.mean_ms, 2),
                "capture_p95_ms": round(source.stats.p95_ms, 2),
            },
        )
        log.info(f"录制结束: 采样 {frame_index} 帧，落盘 {saved} 帧，标记 {marker_count} 个 -> {out_dir}")
    return 0
