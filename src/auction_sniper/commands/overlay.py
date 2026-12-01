"""把布局 ROI / 颜色特征画回画面，肉眼确认识别区域是否正确。"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
from loguru import logger

from ..geometry import Rect
from ..layout import Layout
from ..vision import color
from ..vision.frame import Frame
from ._common import (
    boot,
    draw_label,
    find_window,
    fit_factor,
    frame_from_image,
    open_source,
    read_image,
    resolve_layout,
    sidebar,
)

ROI_COLOR = (200, 200, 60)
CARD_COLOR = (60, 200, 200)
SELFDESTRUCT_KEYS = (27, ord("q"))


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("overlay", help="ROI/掩码可视化（静态图片或实时）")
    p.add_argument("--image", type=Path, default=None, help="静态图片；省略则实时抓窗口")
    p.add_argument("--live", action="store_true", help="实时模式")
    p.add_argument("--masks", action="store_true", help="叠加颜色掩码")
    p.add_argument("--cards", action="store_true", help="显示商品卡网格")
    p.add_argument("--save", type=Path, default=None, help="保存标注结果（单帧模式）")
    p.add_argument("--downscale", type=int, default=None, help="实时模式识别宽度")
    p.set_defaults(func=run)


def annotate(frame: Frame, layout: Layout, *, masks: bool, cards: bool) -> tuple[np.ndarray, list[tuple[str, tuple[int, int, int]]]]:
    img = frame.image.copy()
    w, h = frame.client_rect.w, frame.client_rect.h
    lines: list[tuple[str, tuple[int, int, int]]] = []

    def to_px(rect: Rect) -> tuple[int, int, int, int]:
        s = frame.scale
        return (int(rect.x * s), int(rect.y * s), max(1, int(rect.w * s)), max(1, int(rect.h * s)))

    if masks:
        g = color.green_mask(img)
        img = color.overlay_mask(img, g, (0, 255, 0), 0.45)
        img = color.overlay_mask(img, color.gold_mask(img), (0, 200, 255), 0.35)
        img = color.overlay_mask(img, color.purple_mask(img), (255, 0, 255), 0.35)

    for name, roi in layout.resolve_all(w, h).items():
        x, y, rw, rh = to_px(roi)
        cv2.rectangle(img, (x, y), (x + rw, y + rh), ROI_COLOR, 1)
        draw_label(img, name, (x + 1, y - 3), ROI_COLOR, 0.38)
        crop = frame.crop_safe(roi)
        if crop is not None and crop.size:
            cov = color.coverage(color.green_mask(crop))
            mark = ""
            if name == "btn_action":
                mark = " <== GREEN" if cov > 0.01 else " (no green)"
            lines.append((f"{name:<20} {roi.w:>4}x{roi.h:<4} g={cov:.3f}{mark}", ROI_COLOR))

    if cards and layout.grid is not None:
        for card in layout.cards(w, h):
            x, y, cw, ch = to_px(card.card)
            cv2.rectangle(img, (x, y), (x + cw, y + ch), CARD_COLOR, 1)
            for label, sub_rect, col in (
                ("name", card.name, (255, 120, 255)),
                ("q", card.quality, (120, 255, 255)),
                ("$", card.price, (80, 255, 80)),
                ("L", card.lock, (255, 255, 255)),
            ):
                sx, sy, sw, sh = to_px(sub_rect)
                cv2.rectangle(img, (sx, sy), (sx + sw, sy + sh), col, 1)
            draw_label(img, f"r{card.row}c{card.col}", (x + 2, y + ch - 4), CARD_COLOR, 0.38)
        lines.append((f"cards: {len(layout.cards(w, h))} (grid)", CARD_COLOR))

    return img, lines


def _show(frame: Frame, layout: Layout, args: argparse.Namespace, title: str) -> None:
    img, lines = annotate(frame, layout, masks=args.masks, cards=args.cards)
    factor = fit_factor(img.shape[1], img.shape[0])
    view = cv2.resize(img, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    header = [
        (f"{title}  frame={frame.size[0]}x{frame.size[1]} scale={frame.scale:.3f}", (200, 200, 200)),
        (f"layout={layout.name} ref={layout.reference_size[0]}x{layout.reference_size[1]}", (200, 200, 200)),
        ("", (0, 0, 0)),
    ]
    canvas = np.hstack([view, sidebar(header + lines, view.shape[0])])
    if args.save is not None:
        cv2.imwrite(str(args.save), canvas)
        logger.bind(scope="overlay").info(f"已保存: {args.save}")
        return
    cv2.imshow("overlay", canvas)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "overlay")

    if args.image is not None:
        img = read_image(args.image)
        frame = frame_from_image(img)
        layout, _ = resolve_layout(settings, frame.size, "overlay")
        _show(frame, layout, args, f"image {args.image.name}")
        if args.save is None:
            print("按任意键关闭窗口")
            cv2.waitKey(0)
            cv2.destroyAllWindows()
        return 0

    info = find_window(settings, "overlay")
    source = open_source(settings)
    layout, _ = resolve_layout(settings, info.size, "overlay")
    try:
        while True:
            guard.check()
            frame = source.grab(info.client_rect, downscale_width=args.downscale)
            _show(frame, layout, args, f"live {source.backend}")
            if args.save is not None:
                break
            key = cv2.waitKey(1) & 0xFF
            if key in SELFDESTRUCT_KEYS:
                break
            guard.heartbeat()
    finally:
        source.close()
        cv2.destroyAllWindows()
    return 0
