"""第一次点击的流程测试：用假帧源驱动 ClickOnceRunner，验证「只在点亮时点一次」。"""

from __future__ import annotations

import numpy as np
import pytest

from auction_sniper.config import SafetyCfg, SnipeCfg
from auction_sniper.flows.click_once import ClickOnceRunner
from auction_sniper.geometry import Rect
from auction_sniper.safety import SafetyGuard, StopRequested
from auction_sniper.vision.frame import Frame

ROI = Rect(100, 200, 216, 50)
PAD = 20
ACCENT = (150, 230, 0)  # BGR 亮绿（与实测 H≈81 一致）


def _padded_frame(lit: bool = False) -> Frame:
    """构造覆盖「按钮 ROI + pad」的帧；lit=True 时在按钮处画绿色外框。"""
    w = ROI.w + 2 * PAD
    h = ROI.h + 2 * PAD
    img = np.full((h, w, 3), 40, dtype=np.uint8)
    if lit:
        left = PAD + 1
        right = PAD + ROI.w - 3
        top = PAD + 4
        bottom = PAD + ROI.h - 5
        img[top : top + 4, left:right] = ACCENT
        img[bottom : bottom + 4, left:right] = ACCENT
        img[top:bottom, left : left + 3] = ACCENT
        img[top:bottom, right - 3 : right] = ACCENT
    return Frame(image=img, client_rect=Rect(ROI.x - PAD, ROI.y - PAD, w, h), scale=1.0, backend="fake")


def _runner(sequence, *, cfg: SnipeCfg | None = None, foreground: bool = True):
    clicks: list[tuple[float, float]] = []
    frames = list(sequence)
    cursor = {"i": 0}

    def provider() -> Frame:
        idx = min(cursor["i"], len(frames) - 1)
        cursor["i"] += 1
        return frames[idx]

    guard = SafetyGuard(SafetyCfg(dry_run=False, click_budget=10, min_click_interval_ms=0))
    runner = ClickOnceRunner(
        guard=guard,
        cfg=cfg
        or SnipeCfg(poll_hz=60, confirm_frames=2, timeout_s=2.0, capture_pad=PAD, allow_red_price=True),
        btn_screen=ROI,
        frame_provider=provider,
        clicker=lambda x, y, label: (clicks.append((x, y)), True)[1],
        foreground_check=lambda: foreground,
    )
    return runner, clicks


def test_padded_frame_lit_is_detected_ready():
    from auction_sniper.vision.button import ButtonState, probe_button

    frame = _padded_frame(True)
    crop = frame.crop(Rect(PAD, PAD, ROI.w, ROI.h))
    probe = probe_button(crop)
    assert probe.state is ButtonState.READY, probe.describe()


def test_clicks_once_when_button_lights_up():
    locked = _padded_frame()
    ready = _padded_frame(True)
    runner, clicks = _runner([locked, locked, ready, ready, ready])
    result = runner.run()
    assert result.clicked is True
    assert len(clicks) == 1, "只允许点一次"
    x, y = clicks[0]
    assert abs(x - (ROI.x + ROI.w / 2)) <= 3
    assert abs(y - (ROI.y + ROI.h / 2)) <= 3


def test_never_clicks_while_locked():
    locked = _padded_frame()
    runner, clicks = _runner([locked], cfg=SnipeCfg(poll_hz=60, confirm_frames=2, timeout_s=0.25))
    result = runner.run()
    assert result.clicked is False
    assert clicks == []
    assert result.state.value == "locked"
    assert "超时" in result.reason


def test_requires_consecutive_confirmation():
    """单帧闪一下不足以触发点击（防止动画/反光误判）。"""
    ready = _padded_frame(True)
    locked = _padded_frame()
    runner, clicks = _runner(
        [ready, locked, ready, locked, ready, locked],
        cfg=SnipeCfg(poll_hz=60, confirm_frames=2, timeout_s=0.25),
    )
    result = runner.run()
    assert result.clicked is False
    assert clicks == []


def test_skips_click_when_foreground_lost():
    ready = _padded_frame(True)
    runner, clicks = _runner([ready, ready, ready], foreground=False)
    result = runner.run()
    assert result.clicked is False
    assert clicks == []
    assert "前台" in result.reason


def test_red_price_clickable_and_blocks_when_disallowed(image_red_price, base_layout):
    """红价按钮：allow_red_price=True 时可点；False 时只记录不点。"""
    h, w = image_red_price.shape[:2]
    roi = base_layout.resolve("btn_action", w, h)
    frame = Frame(image=image_red_price.copy(), client_rect=Rect(0, 0, w, h), scale=1.0)

    for allowed, expect_click in ((True, 1), (False, 0)):
        clicks: list[tuple[float, float]] = []
        guard = SafetyGuard(SafetyCfg(dry_run=False, click_budget=10, min_click_interval_ms=0))
        runner = ClickOnceRunner(
            guard=guard,
            cfg=SnipeCfg(poll_hz=60, confirm_frames=1, timeout_s=0.5, capture_pad=0, allow_red_price=allowed),
            btn_screen=roi,
            frame_provider=lambda: frame,
            clicker=lambda x, y, label: (clicks.append((x, y)), True)[1],
        )
        result = runner.run()
        assert len(clicks) == expect_click, f"allow_red_price={allowed}"
        assert result.price_color.value == "red"
        if not allowed:
            assert "红价" in result.reason


def test_stop_switch_aborts_loop():
    guard = SafetyGuard(SafetyCfg(dry_run=True))
    guard.stop.request("unit-test")
    runner = ClickOnceRunner(
        guard=guard,
        cfg=SnipeCfg(poll_hz=60, timeout_s=1.0),
        btn_screen=ROI,
        frame_provider=lambda: _padded_frame(),
        clicker=lambda x, y, label: True,
    )
    with pytest.raises(StopRequested):
        runner.run()
