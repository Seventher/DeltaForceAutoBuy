"""交互式 ROI 标定：鼠标拖拽改框，键盘微调，保存为 <W>x<H>.yaml。

用法：
    sniper calibrate --image assets/reference/list_unlocked_1365x768.png
    sniper calibrate --live              # 直接抓游戏窗口（4K 全屏就标 3840x2160）
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from loguru import logger

from ..geometry import Rect
from ..layout import GridCfg, Layout, save_layout
from ._common import (
    boot,
    find_window,
    frame_from_image,
    open_source,
    read_image,
    sidebar,
)

MAX_W = 1500
MAX_H = 830

KEY_ESC = 27
ARROWS = {2424832: "left", 2490368: "up", 2555904: "right", 2621440: "down",
          65361: "left", 65362: "up", 65363: "right", 65364: "down"}
VI_MOVE = {ord("i"): (0, -10), ord("k"): (0, 10), ord("j"): (-10, 0), ord("l"): (10, 0)}
ARROW_MOVE = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


@dataclass
class Item:
    name: str
    kind: str  # "roi" | "card"
    row: int
    col: int
    rect: Rect
    base: Rect


def _mean(values: list[int]) -> int:
    return round(sum(values) / max(1, len(values)))


class Calibrator:
    def __init__(self, img: np.ndarray, items: list[Item], out_path: Path, base: Layout) -> None:
        self.img = img
        self.items = items
        self.out_path = out_path
        self.base = base
        self.h, self.w = img.shape[:2]
        self.factor = min(MAX_W / self.w, MAX_H / self.h, 1.0)
        self.view = cv2.resize(img, None, fx=self.factor, fy=self.factor, interpolation=cv2.INTER_AREA).copy()
        self.sel = 0
        self.dragging = False
        self.drag_start: tuple[int, int] | None = None
        self.drag_cur: tuple[int, int] | None = None
        self.dirty = False

    # ---- 坐标换算 ----
    def to_image(self, x: int, y: int) -> tuple[int, int]:
        f = self.factor or 1.0
        return (
            int(np.clip(round(x / f), 0, self.w - 1)),
            int(np.clip(round(y / f), 0, self.h - 1)),
        )

    def to_view(self, rect: Rect) -> tuple[int, int, int, int]:
        f = self.factor
        return (
            int(round(rect.x * f)),
            int(round(rect.y * f)),
            max(1, int(round(rect.w * f))),
            max(1, int(round(rect.h * f))),
        )

    # ---- 绘制 ----
    def render(self) -> np.ndarray:
        canvas = self.view.copy()
        for idx, item in enumerate(self.items):
            x, y, w, h = self.to_view(item.rect)
            if idx == self.sel:
                cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 255, 0), 2)
                cv2.putText(canvas, item.name, (x, max(12, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 0), 1, cv2.LINE_AA)
            else:
                cv2.rectangle(canvas, (x, y), (x + w, y + h), (120, 120, 120), 1)
            bx, by, bw, bh = self.to_view(item.base)
            cv2.rectangle(canvas, (bx, by), (bx + bw, by + bh), (0, 120, 200), 1)
        if self.dragging and self.drag_start and self.drag_cur:
            cv2.rectangle(canvas, self.drag_start, self.drag_cur, (0, 220, 255), 1)

        cur = self.items[self.sel]
        lines = [
            (f"image {self.w}x{self.h}  factor {self.factor:.3f}", (200, 200, 200)),
            ("", (0, 0, 0)),
            (f"[{self.sel + 1}/{len(self.items)}] {cur.name}", (0, 255, 0)),
            (f"  rect={cur.rect.tuple()}", (0, 220, 120)),
            (f"  base={cur.base.tuple()}", (0, 160, 190)),
            ("", (0, 0, 0)),
            ("drag LMB : set rect", (200, 200, 200)),
            ("RMB       : reset to base", (200, 200, 200)),
            ("n / p     : next / prev", (200, 200, 200)),
            ("arrows    : move 1px", (200, 200, 200)),
            ("i j k l   : move 10px", (200, 200, 200)),
            ("[ ]       : width  -/+ 1", (200, 200, 200)),
            ("- =       : height -/+ 1", (200, 200, 200)),
            ("s         : SAVE", (0, 255, 120)),
            ("r / x     : reset cur / all", (200, 200, 200)),
            ("q / ESC   : quit", (200, 200, 200)),
            ("", (0, 0, 0)),
            (f"out: {self.out_path.name}", (180, 180, 120)),
            (f"dirty: {self.dirty}", (180, 120, 120)),
        ]
        panel = sidebar(lines, canvas.shape[0])
        return np.hstack([canvas, panel])

    # ---- 交互 ----
    def on_mouse(self, event: int, x: int, y: int, flags: int, param) -> None:
        if x >= self.view.shape[1]:
            return
        if event == cv2.EVENT_LBUTTONDOWN:
            self.dragging = True
            self.drag_start = self.to_image(x, y)
            self.drag_cur = self.drag_start
        elif event == cv2.EVENT_MOUSEMOVE and self.dragging:
            self.drag_cur = self.to_image(x, y)
        elif event == cv2.EVENT_LBUTTONUP and self.dragging:
            self.dragging = False
            if self.drag_start and self.drag_cur:
                x0, y0 = self.drag_start
                x1, y1 = self.drag_cur
                rect = Rect(min(x0, x1), min(y0, y1), abs(x1 - x0) + 1, abs(y1 - y0) + 1)
                if rect.w >= 3 and rect.h >= 3:
                    self.items[self.sel].rect = rect
                    self.dirty = True
            self.drag_start = None
            self.drag_cur = None
        elif event == cv2.EVENT_RBUTTONUP:
            self.items[self.sel].rect = self.items[self.sel].base
            self.dirty = True

    def handle_key(self, key: int) -> str | None:
        if key in (KEY_ESC, ord("q")):
            return "quit"
        if key == -1:
            return None
        if key == ord("n"):
            self.sel = (self.sel + 1) % len(self.items)
        elif key == ord("p"):
            self.sel = (self.sel - 1) % len(self.items)
        elif key == ord("s"):
            return "save"
        elif key == ord("r"):
            self.items[self.sel].rect = self.items[self.sel].base
            self.dirty = True
        elif key == ord("x"):
            for item in self.items:
                item.rect = item.base
            self.dirty = True
        elif key in ARROWS:
            dx, dy = ARROW_MOVE[ARROWS[key]]
            self._nudge(dx, dy)
        elif key in VI_MOVE:
            self._nudge(*VI_MOVE[key])
        elif key == ord("["):
            self._resize(-1, 0)
        elif key == ord("]"):
            self._resize(1, 0)
        elif key == ord("-"):
            self._resize(0, -1)
        elif key == ord("="):
            self._resize(0, 1)
        elif ord("1") <= key <= ord("9"):
            idx = key - ord("1")
            if idx < len(self.items):
                self.sel = idx
        return None

    def _nudge(self, dx: int, dy: int) -> None:
        r = self.items[self.sel].rect
        self.items[self.sel].rect = Rect(
            max(0, min(self.w - r.w, r.x + dx)), max(0, min(self.h - r.h, r.y + dy)), r.w, r.h
        )
        self.dirty = True

    def _resize(self, dw: int, dh: int) -> None:
        r = self.items[self.sel].rect
        self.items[self.sel].rect = Rect(r.x, r.y, max(2, r.w + dw), max(2, r.h + dh))
        self.dirty = True

    # ---- 保存 ----
    def derive_grid(self) -> GridCfg | None:
        cards = [it for it in self.items if it.kind == "card"]
        base_grid = self.base.grid
        if base_grid is None:
            return None
        if not cards:
            sx = self.w / self.base.ref_w
            sy = self.h / self.base.ref_h
            return GridCfg(
                columns=[round(c * sx) for c in base_grid.columns],
                rows=[round(r * sy) for r in base_grid.rows],
                width=max(1, round(base_grid.width * sx)),
                height=max(1, round(base_grid.height * sy)),
                name=tuple(round(v * s) for v, s in zip(base_grid.name, (sx, sy, sx, sy))),
                quality=tuple(round(v * s) for v, s in zip(base_grid.quality, (sx, sy, sx, sy))),
                price=tuple(round(v * s) for v, s in zip(base_grid.price, (sx, sy, sx, sy))),
                lock=tuple(round(v * s) for v, s in zip(base_grid.lock, (sx, sy, sx, sy))),
            )
        cols = sorted({it.col for it in cards})
        rows = sorted({it.row for it in cards})
        sx = self.w / self.base.ref_w
        sy = self.h / self.base.ref_h
        return GridCfg(
            columns=[_mean([it.rect.x for it in cards if it.col == c]) for c in cols],
            rows=[_mean([it.rect.y for it in cards if it.row == r]) for r in rows],
            width=_mean([it.rect.w for it in cards]),
            height=_mean([it.rect.h for it in cards]),
            name=tuple(round(v * s) for v, s in zip(base_grid.name, (sx, sy, sx, sy))),
            quality=tuple(round(v * s) for v, s in zip(base_grid.quality, (sx, sy, sx, sy))),
            price=tuple(round(v * s) for v, s in zip(base_grid.price, (sx, sy, sx, sy))),
            lock=tuple(round(v * s) for v, s in zip(base_grid.lock, (sx, sy, sx, sy))),
        )

    def save(self) -> Path:
        rois = {it.name: list(it.rect.tuple()) for it in self.items if it.kind == "roi"}
        layout = Layout(
            name=f"{self.w}x{self.h}",
            reference_size=(self.w, self.h),
            rois=rois,
            grid=self.derive_grid(),
        )
        save_layout(layout, self.out_path)
        self.dirty = False
        return self.out_path


def _build_items(layout: Layout, width: int, height: int) -> list[Item]:
    items = [
        Item(name=name, kind="roi", row=-1, col=-1, rect=layout.resolve(name, width, height),
             base=layout.resolve(name, width, height))
        for name in layout.rois
    ]
    for card in layout.cards(width, height):
        items.append(
            Item(name=f"card_r{card.row}c{card.col}", kind="card", row=card.row, col=card.col,
                 rect=card.card, base=card.card)
        )
    return items


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("calibrate", help="交互式标定 ROI，生成 <W>x<H>.yaml")
    p.add_argument("--image", type=Path, default=None, help="用静态截图标定")
    p.add_argument("--live", action="store_true", help="实时抓游戏窗口标定")
    p.add_argument("--out", type=Path, default=None, help="输出布局路径（默认 config/layouts/<W>x<H>.yaml）")
    p.add_argument("--roi", default=None, help="只标定某个 ROI（其余保留布局值）")
    p.add_argument("--downscale", type=int, default=None, help="实时模式识别宽度")
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "calibrate")
    log = logger.bind(scope="calibrate")

    if args.image is not None:
        img = read_image(args.image)
        frame = frame_from_image(img)
    else:
        info = find_window(settings, "calibrate")
        source = open_source(settings)
        try:
            frame_local = source.grab(info.client_rect, downscale_width=args.downscale)
            if frame_local.scale != 1.0:
                log.warning(
                    f"实时帧被缩放到 {frame_local.size}，标定结果会按该尺寸保存；"
                    "如需标定原始客户区尺寸请加 --downscale 0"
                )
            img = frame_local.image.copy()
            frame = frame_local
        finally:
            source.close()

    width, height = frame.size
    layout = settings.load_layout_for((width, height))
    items = _build_items(layout, width, height)
    if args.roi:
        filtered = [it for it in items if it.name == args.roi]
        if not filtered:
            raise SystemExit(f"布局中没有 ROI: {args.roi}")
        items = filtered

    out_path = args.out or (settings.layout_dir / f"{width}x{height}.yaml")
    calib = Calibrator(img, items, out_path, layout)
    win = "calibrate"
    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(win, calib.on_mouse)

    log.info(f"标定开始: 目标文件 {out_path}，共 {len(items)} 个区域")
    try:
        while True:
            guard.check()
            cv2.imshow(win, calib.render())
            action = calib.handle_key(cv2.waitKeyEx(20))
            if action == "quit":
                if calib.dirty:
                    log.warning("有未保存的修改，直接退出")
                break
            if action == "save":
                path = calib.save()
                log.info(f"已保存布局: {path}")
    finally:
        cv2.destroyAllWindows()
    return 0
