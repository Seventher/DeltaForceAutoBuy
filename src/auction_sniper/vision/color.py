"""颜色特征：绿色可用按钮、金色货币、紫色名称、白色文本。

这些阈值来自对参考截图的实测采样（BGR/HSV 均为 OpenCV 口径），
并通过 tests/test_color_golden.py 回归，改阈值必须让测试继续通过。
"""

from __future__ import annotations

import cv2
import numpy as np

from ..geometry import Rect

# (hue_lo, hue_hi, sat_min, val_min) —— OpenCV HSV: H∈[0,180], S/V∈[0,255]
# 注意：绿色 accent(#00e696 一类) S≈255，而界面上的浅青色底 S≈110~130，
# 因此 sat_min 必须 ≥170，否则整片背景都会命中（实测宽松阈值会让全帧 24% 变成“绿色”）。
_GREEN = (70, 95, 170, 120)
# 红色价格数字实测 BGR≈(61,59,244) → H≈0, S≈193, V≈244；H 跨越 0 两侧，需两段合并。
_RED_RANGES = (((0, 12), 140, 110), ((168, 180), 140, 110))
_GOLD = (10, 40, 70, 110)
_PURPLE = (118, 168, 35, 90)
_WHITE = (0, 180, 0, 150)


def _hsv(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)


def _mask(bgr: np.ndarray, spec: tuple[int, int, int, int]) -> np.ndarray:
    hue_lo, hue_hi, sat_min, val_min = spec
    hsv = _hsv(bgr)
    lo = np.array([hue_lo, sat_min, val_min], dtype=np.uint8)
    hi = np.array([hue_hi, 255, 255], dtype=np.uint8)
    return cv2.inRange(hsv, lo, hi)


def green_mask(bgr: np.ndarray) -> np.ndarray:
    """亮绿/青绿：#00e696 一类的描边与价格数字。"""
    return _mask(bgr, _GREEN)


def gold_mask(bgr: np.ndarray) -> np.ndarray:
    """金币图标（琥珀色）。"""
    return _mask(bgr, _GOLD)


def purple_mask(bgr: np.ndarray) -> np.ndarray:
    """商品名紫色文字，用于缩小 OCR 范围。"""
    return _mask(bgr, _PURPLE)


def red_mask(bgr: np.ndarray) -> np.ndarray:
    """红色价格数字（余额不足时的按钮价格）。H 跨 0 两侧，两段取并。"""
    hsv = _hsv(bgr)
    out = np.zeros(hsv.shape[:2], dtype=np.uint8)
    for (h_lo, h_hi), sat, val in _RED_RANGES:
        out = cv2.bitwise_or(
            out,
            cv2.inRange(hsv, np.array([h_lo, sat, val], np.uint8), np.array([h_hi, 255, 255], np.uint8)),
        )
    return out


def white_text_mask(bgr: np.ndarray) -> np.ndarray:
    """白色/浅色文字（倒计时、公示中）。"""
    return _mask(bgr, _WHITE)


def coverage(mask: np.ndarray) -> float:
    """掩码覆盖率 0..1。"""
    if mask.size == 0:
        return 0.0
    return float(np.count_nonzero(mask)) / float(mask.size)


def bbox(mask: np.ndarray) -> Rect | None:
    """掩码整体包围盒（无前景返回 None）。"""
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return Rect(x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def overlay_mask(bgr: np.ndarray, mask: np.ndarray, color: tuple[int, int, int] = (0, 255, 0),
                 alpha: float = 0.5) -> np.ndarray:
    """把掩码叠到原图上（调试用，输入不会被修改）。"""
    out = bgr.copy()
    sel = mask.astype(bool)
    if sel.any():
        tint = np.zeros_like(out)
        tint[:] = color
        out[sel] = cv2.addWeighted(out, 1 - alpha, tint, alpha, 0)[sel]
    return out
