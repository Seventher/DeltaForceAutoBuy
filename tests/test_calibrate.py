"""标定工具的纯逻辑测试（无需 GUI）：模拟拖框、键盘微调、导出布局。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from auction_sniper.commands.calibrate import Calibrator, _build_items
from auction_sniper.geometry import Rect
from auction_sniper.layout import load_layout

W, H = 1365, 768


@pytest.fixture()
def blank_image() -> np.ndarray:
    return np.zeros((H, W, 3), dtype=np.uint8)


@pytest.fixture()
def calibrator(blank_image, base_layout, tmp_path: Path):
    items = _build_items(base_layout, W, H)
    return Calibrator(blank_image, items, tmp_path / "1365x768.yaml", base_layout)


def test_items_cover_rois_and_cards(base_layout):
    items = _build_items(base_layout, W, H)
    names = [i.name for i in items]
    assert "btn_action" in names
    assert "card_r0c0" in names and "card_r2c1" in names
    assert len([i for i in items if i.kind == "card"]) == 6


def test_drag_sets_selected_rect(calibrator: Calibrator):
    calib = calibrator
    calib.sel = [i.name for i in calib.items].index("btn_action")
    calib.on_mouse(cv2.EVENT_LBUTTONDOWN, 100, 100, 0, None)
    calib.on_mouse(cv2.EVENT_MOUSEMOVE, 200, 150, 0, None)
    calib.on_mouse(cv2.EVENT_LBUTTONUP, 200, 150, 0, None)
    rect = calib.items[calib.sel].rect
    f = calib.factor
    assert rect.x == pytest.approx(round(100 / f), abs=1)
    assert rect.w == pytest.approx(round(100 / f), abs=2)
    assert calib.dirty


def test_tiny_drag_is_ignored(calibrator: Calibrator):
    calib = calibrator
    before = calib.items[0].rect
    calib.on_mouse(cv2.EVENT_LBUTTONDOWN, 10, 10, 0, None)
    calib.on_mouse(cv2.EVENT_LBUTTONUP, 10, 10, 0, None)
    assert calib.items[0].rect == before


def test_right_click_resets_to_base(calibrator: Calibrator):
    calib = calibrator
    calib.items[0].rect = Rect(1, 1, 5, 5)
    calib.on_mouse(cv2.EVENT_RBUTTONUP, 10, 10, 0, None)
    assert calib.items[0].rect == calib.items[0].base


def test_keyboard_nudge_and_resize(calibrator: Calibrator):
    calib = calibrator
    start = calib.items[0].rect
    calib.handle_key(ord("l"))  # 右移 10
    assert calib.items[0].rect.x == start.x + 10
    calib.handle_key(ord("]"))
    assert calib.items[0].rect.w == start.w + 1


def test_save_writes_layout_with_derived_grid(calibrator: Calibrator, tmp_path: Path):
    calib = calibrator
    # 把第一张卡整体右移 5px，保存后应反映到 columns[0]
    idx = [i.name for i in calib.items].index("card_r0c0")
    base_x = calib.items[idx].rect.x
    calib.items[idx].rect = calib.items[idx].rect.translate(5, 0)
    out = calib.save()
    assert out.is_file()
    saved = load_layout(out)
    assert saved.reference_size == (W, H)
    assert saved.grid is not None
    assert abs(saved.grid.columns[0] - (base_x + 5)) <= 3
    assert saved.grid.columns[1] > saved.grid.columns[0]
    assert len(saved.grid.rows) == 3
    assert saved.name == f"{W}x{H}"
    assert not calib.dirty
