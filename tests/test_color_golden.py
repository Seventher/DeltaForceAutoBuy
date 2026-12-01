"""颜色特征回归：用三张真实截图锁定「公示中 vs 可购买」的判定阈值。

这两张图是同一位置、同一尺寸的同一按钮，唯一差别是可用状态，因此非常适合做回归：
* 图1（公示中）：btn_action 内没有任何绿色像素；
* 图2（可购买）：绿色描边 + 绿色价格数字，覆盖率显著大于 1%。
任何改动阈值/布局导致这里失败，都说明状态判定会出错。
"""

from __future__ import annotations

import pytest

from auction_sniper.vision import color


def _roi_crop(img, layout, name):
    h, w = img.shape[:2]
    roi = layout.resolve(name, w, h)
    ys, xs = roi.to_slices()
    return img[ys, xs], roi


def test_locked_button_has_no_green(image_locked, base_layout):
    crop, roi = _roi_crop(image_locked, base_layout, "btn_action")
    mask = color.green_mask(crop)
    cov = color.coverage(mask)
    assert cov < 0.002, f"公示中状态下不应有绿色，实际覆盖率={cov:.4f}"
    assert color.bbox(mask) is None


def test_unlocked_button_has_green(image_unlocked, base_layout):
    crop, roi = _roi_crop(image_unlocked, base_layout, "btn_action")
    mask = color.green_mask(crop)
    cov = color.coverage(mask)
    assert cov > 0.01, f"可购买状态应有明显绿色，实际覆盖率={cov:.4f}"
    box = color.bbox(mask)
    assert box is not None
    # 绿色范围应覆盖按钮宽度的 60% 以上（描边 + 数字）
    assert box.w >= roi.w * 0.6
    assert box.h >= roi.h * 0.5


def test_dialog_buy_button_has_green(image_dialog, base_layout):
    crop, _ = _roi_crop(image_dialog, base_layout, "dialog_buy_btn")
    cov = color.coverage(color.green_mask(crop))
    assert cov > 0.02, f"二级页购买按钮应为绿色，实际覆盖率={cov:.4f}"


def test_gold_price_icon_detected(image_unlocked, base_layout):
    crop, _ = _roi_crop(image_unlocked, base_layout, "btn_action")
    cov = color.coverage(color.gold_mask(crop))
    assert cov > 0.002, f"按钮内应有金币图标，实际金色覆盖率={cov:.4f}"


@pytest.mark.parametrize(
    "fixture_name",
    ["image_locked", "image_unlocked", "image_dialog"],
)
def test_green_mask_does_not_flood_background(fixture_name, request):
    """回归：界面的浅青色背景曾被宽松阈值判成绿色（全帧 24%），必须保持在全帧 1% 以下。"""
    img = request.getfixturevalue(fixture_name)
    cov = color.coverage(color.green_mask(img))
    assert cov < 0.01, f"{fixture_name} 全帧绿色覆盖率过高: {cov:.4f}"


@pytest.mark.parametrize("name", ["list_locked_1365x768.png", "list_unlocked_1365x768.png"])
def test_card_name_has_purple(name, base_layout):
    import cv2
    import numpy as np

    from tests.conftest import REFERENCE_DIR

    img = cv2.imdecode(np.frombuffer((REFERENCE_DIR / name).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    card = base_layout.cards(img.shape[1], img.shape[0])[0]
    ys, xs = card.name.to_slices()
    cov = color.coverage(color.purple_mask(img[ys, xs]))
    assert cov > 0.02, f"{name} 卡片名称应以紫色文字为主，实际覆盖率={cov:.4f}"
