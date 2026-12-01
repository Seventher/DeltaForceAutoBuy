"""坐标换算回归：确保「裁剪图里的像素」能正确映射回屏幕坐标。

这条曾经出过真实 bug：buy_flow 里把客户区坐标当成帧坐标传给 point_to_client，
在 4K 降采样（scale=0.5）下点击点被放大两倍，直接点到屏幕外。
"""

from __future__ import annotations

import numpy as np

from auction_sniper.geometry import Rect
from auction_sniper.vision.frame import Frame


def _frame(scale: float, client: Rect) -> Frame:
    w = int(client.w * scale)
    h = int(client.h * scale)
    return Frame(image=np.zeros((h, w, 3), dtype=np.uint8), client_rect=client, scale=scale)


def test_point_from_crop_identity_scale():
    f = _frame(1.0, Rect(0, 0, 200, 100))
    assert f.point_from_crop(Rect(10, 20, 50, 40), 25, 20) == (35.0, 40.0)


def test_point_from_crop_handles_downscale():
    f = _frame(0.5, Rect(0, 0, 1920, 1080))
    roi = Rect(1000, 600, 400, 100)
    sx, sy = f.point_from_crop(roi, 200, 50)
    assert (round(sx), round(sy)) == (1400, 700)


def test_point_from_crop_with_window_offset():
    f = _frame(0.5, Rect(1920, 0, 1920, 1080))
    sx, sy = f.point_from_crop(Rect(100, 100, 200, 100), 100, 50)
    assert (round(sx), round(sy)) == (1920 + 300, 200)


def test_point_from_crop_matches_crop_pixels():
    """裁剪图任意像素都应落在 ROI 对应的屏幕矩形内。"""
    f = _frame(0.5, Rect(0, 0, 3840, 2160))
    roi = Rect(2132, 1378, 608, 90)
    crop = f.crop(roi)
    h, w = crop.shape[:2]
    for px, py in [(0, 0), (w - 1, h - 1), (w // 2, h // 2)]:
        sx, sy = f.point_from_crop(roi, px, py)
        assert roi.x - 2 <= sx <= roi.x + roi.w + 2, (px, py, sx)
        assert roi.y - 2 <= sy <= roi.y + roi.h + 2, (px, py, sy)


def test_old_buggy_conversion_would_go_offscreen():
    """把客户区坐标误当帧坐标会算出屏幕外坐标（回归锁定）。"""
    f = _frame(0.5, Rect(0, 0, 3840, 2160))
    roi = Rect(2132, 1378, 608, 90)
    buggy_x, buggy_y = f.point_to_client(roi.x + 152, roi.y + 22)
    assert buggy_x > 3840 or buggy_y > 2160
    good_x, good_y = f.point_from_crop(roi, 152, 22)
    assert 2132 <= good_x <= 2740 and 1378 <= good_y <= 1468
