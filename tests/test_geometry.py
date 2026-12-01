from __future__ import annotations

import pytest

from auction_sniper.geometry import Rect


def test_map_to_scales_proportionally():
    rect = Rect(1052, 638, 216, 50)
    mapped = rect.map_to(1365, 768, 3840, 2160)
    assert mapped.x == round(1052 * 3840 / 1365)
    assert mapped.w == round((1052 + 216) * 3840 / 1365) - mapped.x
    assert abs(mapped.w / mapped.h - rect.w / rect.h) < 0.05


def test_map_to_identity():
    rect = Rect(63, 162, 461, 140)
    assert rect.map_to(1365, 768, 1365, 768) == rect


def test_clip_returns_none_when_outside():
    assert Rect(-50, -50, 10, 10).clip(100, 100) is None
    assert Rect(200, 10, 10, 10).clip(100, 100) is None


def test_clip_trims_edges():
    assert Rect(-5, -5, 20, 20).clip(100, 100) == Rect(0, 0, 15, 15)


def test_center_and_edges():
    rect = Rect(10, 20, 30, 40)
    assert rect.center() == (25, 40)
    assert (rect.right, rect.bottom) == (40, 60)


def test_rect_from_sequence_rejects_bad_values():
    from auction_sniper.geometry import rect_from_sequence

    assert rect_from_sequence([1, 2, 3, 4]) == Rect(1, 2, 3, 4)
    with pytest.raises(ValueError):
        rect_from_sequence([1, 2, 3])
    with pytest.raises(ValueError):
        rect_from_sequence([1, 2, 0, 4])
