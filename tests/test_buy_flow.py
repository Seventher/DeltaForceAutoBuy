"""二级界面识别 + 余额不足处置的回归测试。

余额不足的真实表现（用户实测）：**常驻横幅**「您当前的三角币不足，是否前往充值?」，
带「取消 / 充值」两个按钮，不会自动关闭。因此程序绝不能：
* 把横幅误判成外观购买弹窗；
* 点击「充值」（会真实消费）；
* 把弹窗的绿色边框当成可购买而重复点击。
"""

from __future__ import annotations

import numpy as np
import pytest

from auction_sniper.config import BuyCfg, SafetyCfg, SnipeCfg
from auction_sniper.flows.buy_flow import BuyFlowConfig, BuyFlowRunner, BuyOutcome
from auction_sniper.geometry import Rect
from auction_sniper.safety import SafetyGuard
from auction_sniper.vision.dialog import DialogState, probe_dialog
from auction_sniper.vision.frame import Frame

W, H = 1365, 768


def _image(request, name):
    import cv2

    from tests.conftest import REFERENCE_DIR

    return cv2.imdecode(np.frombuffer((REFERENCE_DIR / name).read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def _rois(layout):
    from auction_sniper.vision.dialog import dialog_rois

    return dialog_rois(layout, W, H)


def _probe(img, layout):
    rois = _rois(layout)
    return probe_dialog(img[rois["bg"].to_slices()], img[rois["banner"].to_slices()], img[rois["buy"].to_slices()])


# ---------------- 识别层：5 张真实截图 ----------------


def test_list_page_has_no_modal(image_unlocked, base_layout):
    probe = _probe(image_unlocked, base_layout)
    assert probe.state is DialogState.ABSENT, probe.describe()
    assert not probe.present


@pytest.mark.parametrize("fixture", ["image_locked", "image_red_price"])
def test_other_list_pages_have_no_modal(fixture, request, base_layout):
    img = request.getfixturevalue(fixture)
    assert _probe(img, base_layout).state is DialogState.ABSENT


def test_purchase_dialog_is_detected_and_ready(image_dialog, base_layout):
    probe = _probe(image_dialog, base_layout)
    assert probe.state is DialogState.PURCHASE_READY, probe.describe()
    assert probe.dim_ratio > 0.45
    assert probe.banner_mid < 0.5, "外观购买弹窗左侧应是纯遮罩，不能像横幅那样是中间调"


def test_balance_banner_is_detected_as_no_balance(image_balance, base_layout):
    probe = _probe(image_balance, base_layout)
    assert probe.state is DialogState.NO_BALANCE, probe.describe()
    assert probe.no_balance is True
    assert probe.banner_mid > 0.9
    assert probe.dim_ratio > 0.45


def test_balance_banner_is_not_confused_with_purchase_dialog(image_balance, image_dialog, base_layout):
    banner = _probe(image_balance, base_layout)
    dialog = _probe(image_dialog, base_layout)
    assert banner.state is not dialog.state
    assert banner.banner_mid > dialog.banner_mid + 0.8


def test_red_price_inside_purchase_dialog_means_no_balance(image_dialog, base_layout):
    img = image_dialog.copy()
    roi = _rois(base_layout)["buy"]
    # 把购买按钮里的价格区涂成红字（模拟余额不足）
    img[roi.y + int(roi.h * 0.4) : roi.y + int(roi.h * 0.9), roi.x + int(roi.w * 0.45) : roi.x + int(roi.w * 0.7)] = (
        60,
        60,
        244,
    )
    probe = _probe(img, base_layout)
    assert probe.state is DialogState.NO_BALANCE, probe.describe()
    assert probe.buy is not None and probe.buy.price_color.value == "red"


# ---------------- 流程层：假帧源 ----------------


def _frame(img) -> Frame:
    return Frame(image=img.copy(), client_rect=Rect(0, 0, img.shape[1], img.shape[0]), scale=1.0)


def _runner(sequence, layout, *, allow_buy: bool, foreground: bool = True):
    frames = list(sequence)
    cursor = {"i": 0}
    clicks: list[tuple[float, float, str]] = []

    def provider():
        idx = min(cursor["i"], len(frames) - 1)
        cursor["i"] += 1
        return _frame(frames[idx])

    guard = SafetyGuard(SafetyCfg(dry_run=False, click_budget=10, min_click_interval_ms=0))
    cfg = BuyFlowConfig(
        dialog_open_timeout_ms=250,
        settle_ms=120,
        result_wait_ms=150,
        poll_hz=60,
        allow_buy=allow_buy,
        max_buy_clicks=1,
        buy_hold_ms=140,
    )
    runner = BuyFlowRunner(
        guard=guard,
        cfg=cfg,
        frame_provider=provider,
        clicker=lambda x, y, label: (clicks.append((x, y, label)), True)[1],
        rois=_rois(layout),
        foreground_check=lambda: foreground,
    )
    return runner, clicks


def test_flow_no_dialog_when_page_stays_list(image_unlocked, base_layout):
    runner, clicks = _runner([image_unlocked], base_layout, allow_buy=False)
    result = runner.run()
    assert result.outcome is BuyOutcome.NO_DIALOG
    assert clicks == []


def test_flow_reports_no_balance_for_banner(image_balance, base_layout):
    """余额不足横幅常驻：必须判定 NO_BALANCE，且一次都不点（尤其不能点充值）。"""
    runner, clicks = _runner([image_balance], base_layout, allow_buy=True)
    result = runner.run()
    assert result.outcome is BuyOutcome.NO_BALANCE, result.reason
    assert clicks == [], "余额不足时绝不能点击任何按钮（含充值）"


def test_flow_never_targets_recharge_button(image_balance, base_layout):
    rois = _rois(base_layout)
    runner, clicks = _runner([image_balance], base_layout, allow_buy=True)
    runner.run()
    for x, y, _ in clicks:
        assert not (rois["recharge"].x <= x <= rois["recharge"].right and rois["recharge"].y <= y <= rois["recharge"].bottom)


def test_flow_does_not_buy_by_default(image_dialog, base_layout):
    runner, clicks = _runner([image_dialog], base_layout, allow_buy=False)
    result = runner.run()
    assert result.outcome is BuyOutcome.READY_NOT_BOUGHT, result.reason
    assert clicks == []


def test_flow_buys_once_when_allowed(image_dialog, base_layout):
    runner, clicks = _runner([image_dialog], base_layout, allow_buy=True)
    result = runner.run()
    assert result.clicked_buy is True
    assert len(clicks) == 1
    roi = _rois(base_layout)["buy"]
    x, y, _ = clicks[0]
    assert roi.x <= x <= roi.right and roi.y <= y <= roi.bottom


def test_flow_reports_vanished_when_dialog_closed_manually(image_dialog, image_unlocked, base_layout):
    runner, clicks = _runner([image_dialog, image_unlocked, image_unlocked], base_layout, allow_buy=True)
    result = runner.run()
    assert result.outcome is BuyOutcome.VANISHED, result.reason
    assert clicks == []


def test_flow_aborts_when_foreground_lost(image_dialog, base_layout):
    runner, clicks = _runner([image_dialog], base_layout, allow_buy=True, foreground=False)
    result = runner.run()
    assert result.outcome is BuyOutcome.ABORTED
    assert clicks == []


def test_defaults_are_safe():
    assert BuyCfg().allow_buy is False
    assert BuyCfg().burst_enabled is False
    flow = BuyFlowConfig.from_settings(BuyCfg(), SnipeCfg())
    assert flow.allow_buy is False
    assert flow.burst_enabled is False
    assert flow.max_buy_clicks <= 5


# ---------------- 连点模式 ----------------


def _burst_runner(sequence, layout, *, countdowns, allow_buy=True, seed=1234, **overrides):
    """sequence 里的每一帧依次消费；countdowns 是每次读取的剩余秒数序列（None 表示读不到）。"""
    import random

    frames = list(sequence)
    cursor = {"i": 0}
    cd = list(countdowns)
    cd_cursor = {"i": 0}
    clicks: list[tuple[float, float, str]] = []

    def provider():
        idx = min(cursor["i"], len(frames) - 1)
        cursor["i"] += 1
        return _frame(frames[idx])

    def reader(_frame_arg):
        idx = min(cd_cursor["i"], len(cd) - 1)
        cd_cursor["i"] += 1
        return cd[idx]

    guard = SafetyGuard(SafetyCfg(dry_run=False, click_budget=200, min_click_interval_ms=0))
    cfg = BuyFlowConfig(
        dialog_open_timeout_ms=200,
        settle_ms=60,
        settle_min_ms=0,
        result_wait_ms=100,
        poll_hz=60,
        allow_buy=allow_buy,
        burst_enabled=True,
        trigger_remaining_s=1.0,
        countdown_poll_hz=60,
        burst_click_min_ms=120,
        burst_click_max_ms=260,
        max_burst_clicks=overrides.pop("max_burst_clicks", 10),
        max_burst_s=overrides.pop("max_burst_s", 2.0),
        burst_wait_s=overrides.pop("burst_wait_s", 2.0),
        point_jitter_px=overrides.pop("point_jitter_px", 2),
        **overrides,
    )
    runner = BuyFlowRunner(
        guard=guard,
        cfg=cfg,
        frame_provider=provider,
        clicker=lambda x, y, label: (clicks.append((x, y, label)), True)[1],
        rois=_rois(layout),
        countdown_reader=reader,
        rng=random.Random(seed),
    )
    return runner, clicks


def test_burst_waits_until_one_second_then_clicks(image_dialog, base_layout):
    """倒计时 5s→3s→1s：前两次不能点，到 1s 才开始连点。"""
    runner, clicks = _burst_runner(
        [image_dialog], base_layout, countdowns=[5.0, 3.0, 1.0, 0.0, None, None, None, None, None, None, None, None]
    )
    result = runner.run()
    assert result.outcome in (BuyOutcome.BURST_DIALOG_GONE, BuyOutcome.BURST_MAX_CLICKS, BuyOutcome.BURST_TIMEOUT)
    assert result.buy_clicks >= 1
    assert clicks, "到达触发条件后必须开始点击"
    assert result.countdown_s is not None and result.countdown_s <= 1.0


def test_burst_stops_immediately_when_dialog_disappears(image_dialog, image_unlocked, base_layout):
    """弹窗消失即停止，不再继续点。"""
    frames = [image_dialog] * 6 + [image_unlocked] * 4
    runner, clicks = _burst_runner(frames, base_layout, countdowns=[0.5])
    result = runner.run()
    assert result.outcome is BuyOutcome.BURST_DIALOG_GONE, result.reason
    assert 1 <= result.buy_clicks <= 3


def test_burst_never_exceeds_max_clicks(image_dialog, base_layout):
    runner, clicks = _burst_runner([image_dialog], base_layout, countdowns=[0.0], max_burst_clicks=3)
    result = runner.run()
    assert result.outcome is BuyOutcome.BURST_MAX_CLICKS
    assert result.buy_clicks == 3
    assert len(clicks) == 3


def test_burst_intervals_are_randomized_within_bounds(image_dialog, base_layout):
    """点击间隔必须落在配置区间内，且不能全都一样。"""
    runner, clicks = _burst_runner([image_dialog], base_layout, countdowns=[0.0], max_burst_clicks=8)
    result = runner.run()
    assert len(result.intervals_ms) >= 3
    for iv in result.intervals_ms:
        assert 120 <= iv <= 260, iv
    assert len(set(result.intervals_ms)) > 1, f"间隔不应完全相同: {result.intervals_ms}"


def test_burst_stops_on_no_balance(image_balance, base_layout):
    runner, clicks = _burst_runner([image_balance], base_layout, countdowns=[0.0])
    result = runner.run()
    assert result.outcome is BuyOutcome.NO_BALANCE
    assert clicks == [], "余额不足时立即停止，绝不点击"


def test_burst_starts_immediately_when_button_ready_without_countdown(image_dialog, base_layout):
    """读不到倒计时、但按钮已点亮 -> 立即开抢（不等）。"""
    runner, clicks = _burst_runner([image_dialog], base_layout, countdowns=[None], max_burst_clicks=2)
    result = runner.run()
    assert result.buy_clicks >= 1
    assert clicks


def test_burst_does_not_start_when_countdown_far_and_button_not_ready(base_layout):
    """倒计时还很远且按钮未就绪 -> 一直等，不点击。"""
    import numpy as np

    # 构造一张「有遮罩 + 无绿色按钮」的假帧：整帧偏暗
    img = np.full((768, 1365, 3), 20, dtype=np.uint8)
    runner, clicks = _burst_runner([img], base_layout, countdowns=[120.0], burst_wait_s=0.25, max_burst_clicks=3)
    result = runner.run()
    assert clicks == [], "按钮未就绪时绝不能点击"
    assert result.outcome in (
        BuyOutcome.BURST_WAIT_TIMEOUT,
        BuyOutcome.OPEN_WAIT,
        BuyOutcome.VANISHED,
        BuyOutcome.BURST_MAX_CLICKS,
    )
