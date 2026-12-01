"""按钮状态识别回归：三张真机截图 + 阈值锁定。

覆盖三种真实状态：公示中（灰）、可购买·绿价、可购买·红价。
红价必须判为 READY —— 倒计时最后 5 秒按钮点亮即可点击，与价格颜色无关。
"""

from __future__ import annotations

import numpy as np
import pytest

from auction_sniper.vision import color
from auction_sniper.vision.button import ButtonState, PriceColor, probe_button


def _btn(img, layout):
    h, w = img.shape[:2]
    roi = layout.resolve("btn_action", w, h)
    ys, xs = roi.to_slices()
    return img[ys, xs], roi


def test_locked_is_not_ready(image_locked, base_layout):
    crop, _ = _btn(image_locked, base_layout)
    probe = probe_button(crop)
    assert probe.state is ButtonState.LOCKED
    assert probe.price_color is PriceColor.NONE
    assert probe.frame_bbox is None


def test_green_price_is_ready(image_unlocked, base_layout):
    crop, roi = _btn(image_unlocked, base_layout)
    probe = probe_button(crop)
    assert probe.state is ButtonState.READY
    assert probe.price_color is PriceColor.GREEN
    assert probe.frame_bbox is not None
    # 点击点必须落在 ROI 内部
    px, py = probe.click_point(roi.w, roi.h)
    assert 0 < px < roi.w and 0 < py < roi.h


def test_red_price_is_ready(image_red_price, base_layout):
    crop, roi = _btn(image_red_price, base_layout)
    probe = probe_button(crop)
    assert probe.state is ButtonState.READY, probe.describe()
    assert probe.price_color is PriceColor.RED, probe.describe()
    assert probe.red_px >= 100
    # 红字包围盒应落在按钮中下部（价格行的位置）
    assert probe.price_bbox is not None
    assert probe.price_bbox.y > roi.h * 0.25
    assert probe.price_bbox.right < roi.w


def test_red_mask_absent_when_price_green(image_unlocked, base_layout):
    crop, _ = _btn(image_unlocked, base_layout)
    assert int(np.count_nonzero(color.red_mask(crop))) < 20


def test_red_mask_absent_when_locked(image_locked, base_layout):
    crop, _ = _btn(image_locked, base_layout)
    assert int(np.count_nonzero(color.red_mask(crop))) == 0
    assert int(np.count_nonzero(color.green_mask(crop))) == 0


def test_red_mask_does_not_flood_green_frame_screenshot(image_red_price):
    """红色掩码只能命中按钮里的价格数字，不能把红色枪皮判成红色。"""
    cov = color.coverage(color.red_mask(image_red_price))
    assert cov < 0.01, f"全帧红色覆盖率过高: {cov:.4f}"


@pytest.mark.parametrize(
    ("state_kind", "expected"),
    [
        ("half lit", ButtonState.UNKNOWN),  # 有绿但不是完整外框 -> 无法判定
        ("tiny speck", ButtonState.LOCKED),  # 零星噪点 -> 干净地判为未点亮
    ],
)
def test_ambiguous_states_are_never_ready(state_kind, expected):
    """过渡动画/零星亮点绝不可判 READY（否则未解锁就点）。"""
    crop = np.zeros((50, 216, 3), dtype=np.uint8)
    accent = (150, 230, 0)  # BGR：#00e696 一类的亮绿，与实测 H≈81 一致
    if state_kind == "half lit":
        # 只有一小段绿线，不构成按钮外框
        crop[4:8, 4:60] = accent
    else:
        crop[10:12, 10:12] = accent
    probe = probe_button(crop)
    assert probe.state is not ButtonState.READY, probe.describe()
    assert probe.state is expected, probe.describe()


def test_blank_roi_is_locked():
    crop = np.full((50, 216, 3), 30, dtype=np.uint8)
    probe = probe_button(crop)
    assert probe.state is ButtonState.LOCKED


def test_empty_crop_is_unknown():
    probe = probe_button(np.zeros((0, 0, 3), dtype=np.uint8))
    assert probe.state is ButtonState.UNKNOWN


def test_click_point_falls_back_to_roi_center_when_no_frame():
    probe = probe_button(np.full((50, 216, 3), 10, dtype=np.uint8))
    assert probe.click_point(216, 50) == (108, 25)
