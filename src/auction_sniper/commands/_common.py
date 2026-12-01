"""子命令共用的装配代码。"""

from __future__ import annotations

import argparse
import sys
import json
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from loguru import logger

from ..config import Settings
from ..geometry import Rect
from ..layout import Layout
from ..logs import setup_logging
from ..safety import SafetyGuard
from ..vision.frame import Frame
from ..win.capture import FrameSource
from ..win.dpi import enable_dpi_awareness
from ..win.window import WindowInfo, WindowLocator, ensure_foreground

MAX_VIEW_W = 1520
MAX_VIEW_H = 860
SIDEBAR_W = 380
FONT = cv2.FONT_HERSHEY_SIMPLEX


class BootError(RuntimeError):
    pass


def boot(args: argparse.Namespace, scope: str, live: bool | None = None) -> tuple[Settings, SafetyGuard]:
    """初始化。``live=True`` 会关闭 dry-run；不传则沿用配置值。"""
    enable_dpi_awareness()
    settings = Settings.load(args.settings)
    run_id = f"{datetime.now():%Y%m%d_%H%M%S}_{scope}"
    setup_logging(settings.logging, settings.log_dir, run_id=run_id)
    guard = SafetyGuard(settings.safety)
    if live is not None:
        guard.dry_run = not live
    from .version import version_stamp  # 避免循环导入

    logger.bind(scope=scope).info(f"配置: {Path(args.settings).resolve()}")
    logger.bind(scope=scope).info(f"运行模式: {guard.describe()}")
    logger.bind(scope=scope).info(f"代码: {version_stamp()}")
    logger.bind(scope=scope).info(f"命令行: {' '.join(sys.argv[1:])}")
    return settings, guard


def find_window(settings: Settings, scope: str) -> WindowInfo:
    locator = WindowLocator(settings.window)
    info = locator.require_ready()
    if settings.window.require_foreground and not info.foreground:
        # dxcam 抓的是屏幕像素：窗口被遮挡时抓到的是遮挡它的窗口，因此必须先置前
        raised = ensure_foreground(info)
        logger.bind(scope=scope).warning(
            f"游戏窗口不在前台，尝试置前: {'成功' if raised else '失败（截图可能抓到别的窗口）'}"
        )
        if raised:
            info = locator.require_ready()
    logger.bind(scope=scope).info(f"窗口: {info.describe()}")
    return info


def open_source(settings: Settings) -> FrameSource:
    return FrameSource(settings.capture)


def read_image(path: str | Path) -> np.ndarray:
    p = Path(path)
    if not p.is_file():
        raise BootError(f"图片不存在: {p}")
    data = np.fromfile(str(p), dtype=np.uint8)  # 支持中文路径
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise BootError(f"无法解码图片: {p}")
    return img


def frame_from_image(img: np.ndarray) -> Frame:
    h, w = img.shape[:2]
    return Frame(image=img, client_rect=Rect(0, 0, w, h), scale=1.0, backend="image")


def resolve_layout(settings: Settings, size: tuple[int, int], scope: str) -> tuple[Layout, str]:
    layout = settings.load_layout_for(size)
    src = settings.layout_source(size)
    logger.bind(scope=scope).info(
        f"布局: {layout.name} (ref={layout.reference_size[0]}x{layout.reference_size[1]}) 来源={src.name}"
    )
    for warning in layout.bounds_warnings(*size):
        logger.bind(scope=scope).warning(f"布局越界: {warning}")
    return layout, src.name


def fit_factor(width: int, height: int, max_w: int = MAX_VIEW_W, max_h: int = MAX_VIEW_H) -> float:
    return min(1.0, max_w / max(1, width), max_h / max(1, height))


def scale_rect(rect: Rect, factor: float) -> Rect:
    return Rect(
        int(round(rect.x * factor)),
        int(round(rect.y * factor)),
        max(1, int(round(rect.w * factor))),
        max(1, int(round(rect.h * factor))),
    )


def draw_label(img: np.ndarray, text: str, xy: tuple[int, int], color: tuple[int, int, int], scale: float = 0.4) -> None:
    x, y = xy
    (tw, th), _ = cv2.getTextSize(text, FONT, scale, 1)
    cv2.rectangle(img, (x - 1, y - th - 3), (x + tw + 2, y + 2), (0, 0, 0), -1)
    cv2.putText(img, text, (x, y), FONT, scale, color, 1, cv2.LINE_AA)


def sidebar(lines: list[tuple[str, tuple[int, int, int]]], height: int) -> np.ndarray:
    panel = np.full((height, SIDEBAR_W, 3), 28, dtype=np.uint8)
    y = 20
    for text, color in lines:
        cv2.putText(panel, text, (10, y), FONT, 0.42, color, 1, cv2.LINE_AA)
        y += 19
        if y > height - 10:
            break
    return panel


def append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
