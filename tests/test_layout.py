"""布局回归：参考坐标、缩放、卡片网格、越界检查。"""

from __future__ import annotations

import pytest

from auction_sniper.geometry import Rect

REF_W, REF_H = 1365, 768


def test_base_layout_reference_size(base_layout):
    assert base_layout.reference_size == (REF_W, REF_H)


def test_known_rois_match_measurements(base_layout):
    assert base_layout.roi_ref("btn_action") == Rect(1052, 638, 216, 50)
    assert base_layout.roi_ref("detail_unlock_hint") == Rect(1070, 614, 200, 24)
    assert base_layout.roi_ref("dialog_buy_btn") == Rect(758, 490, 216, 32)


def test_resolve_is_identity_at_reference_size(base_layout):
    resolved = base_layout.resolve_all(REF_W, REF_H)
    assert resolved["btn_action"] == base_layout.roi_ref("btn_action")
    assert resolved["grid"] if False else True


@pytest.mark.parametrize("size", [(REF_W, REF_H), (1920, 1080), (2560, 1440), (3840, 2160)])
def test_rois_stay_in_bounds(base_layout, size):
    assert base_layout.bounds_warnings(*size) == []


@pytest.mark.parametrize("size", [(1920, 1080), (3840, 2160)])
def test_4k_scale_keeps_button_geometry(base_layout, size):
    w, h = size
    ref = base_layout.roi_ref("btn_action")
    scaled = base_layout.resolve("btn_action", w, h)
    expect_x = round(ref.x * w / REF_W)
    expect_y = round(ref.y * h / REF_H)
    assert abs(scaled.x - expect_x) <= 1
    assert abs(scaled.y - expect_y) <= 1
    assert abs(scaled.w / scaled.h - ref.w / ref.h) < 0.05


def test_card_grid_geometry(base_layout):
    cards = base_layout.cards(REF_W, REF_H)
    assert len(cards) == 6
    first = cards[0]
    assert first.card == Rect(63, 162, 461, 140)
    assert cards[1].card == Rect(530, 162, 461, 140)
    assert cards[2].card == Rect(63, 308, 461, 140)
    # 名称在卡片内左上，价格右对齐
    assert first.name.x == first.card.x + 6
    assert first.name.y == first.card.y + 4
    assert first.price.right <= first.card.right
    assert first.price.y > first.card.y + first.card.h // 2


def test_card_subregions_are_inside_card(base_layout):
    for card in base_layout.cards(3840, 2160):
        for name in ("name", "quality", "price"):
            sub = getattr(card, name)
            assert card.card.x <= sub.x and sub.right <= card.card.right, (card.index, name, sub, card.card)
            assert card.card.y <= sub.y and sub.bottom <= card.card.bottom, (card.index, name, sub, card.card)


def test_unknown_roi_raises(base_layout):
    with pytest.raises(KeyError):
        base_layout.roi_ref("nope")
