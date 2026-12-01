"""二级购买界面流程：点开之后到底发生了什么，以及要不要继续点。

设计要点（对应「余额不足导致弹窗瞬间关闭」这个真实故障）：

1. 点击解锁后必须**先确认弹窗真的打开了**（背景遮罩变暗），否则不认为进入二级页；
2. 弹窗打开后要**再观察一小段时间**（settle），因为余额不足时弹窗会开了又秒关；
3. 购买按钮价格是红色 => **余额不足**，直接判定失败，不做任何后续点击；
4. 购买动作默认**不执行**（``allow_buy=False``）：需要显式开启才点第二下，避免误消费；
5. 所有判定都留证据帧，且绝不在识别不清时点击。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import cv2
import numpy as np
from loguru import logger

from ..config import BuyCfg, SnipeCfg
from ..geometry import Rect
from ..safety import SafetyGuard
from ..vision.button import PriceColor
from ..vision.dialog import DialogProbe, DialogState, probe_dialog
from ..vision.frame import Frame

FrameProvider = Callable[[], Frame]
Clicker = Callable[[float, float, str], bool]
ForegroundCheck = Callable[[], bool]


def _inside(sx: float, sy: float, frame: Frame, target: Rect, tolerance: int = 6) -> bool:
    """点击点必须落在目标 ROI（帧内坐标）对应的屏幕矩形里，防止坐标换算错误点飞。"""
    x0 = frame.client_rect.x + target.x
    y0 = frame.client_rect.y + target.y
    return (
        x0 - tolerance <= sx <= x0 + target.w + tolerance
        and y0 - tolerance <= sy <= y0 + target.h + tolerance
    )


class BuyOutcome(str, Enum):
    NO_DIALOG = "no_dialog"  # 点了但弹窗没出现
    OPEN_WAIT = "open_wait"  # 弹窗开着，购买按钮还没亮
    READY_NOT_BOUGHT = "ready_not_bought"  # 可购买，但未开启购买（默认）
    NO_BALANCE = "no_balance"  # 余额不足：价格红色 / 常驻横幅
    VANISHED = "vanished"  # 弹窗在观察期内关闭
    BOUGHT = "bought"  # 已发出购买点击（单次模式）
    BOUGHT_DIALOG_CLOSED = "bought_dialog_closed"  # 购买点击后弹窗关闭（结果未确认）
    BOUGHT_DIALOG_OPEN = "bought_dialog_open"  # 购买点击后弹窗仍在（可能失败）
    BURST_DIALOG_GONE = "burst_dialog_gone"  # 连点后弹窗消失（最理想）
    BURST_MAX_CLICKS = "burst_max_clicks"  # 连点次数用尽仍未见效
    BURST_TIMEOUT = "burst_timeout"  # 连点超时仍未见效
    BURST_WAIT_TIMEOUT = "burst_wait_timeout"  # 等倒计时到点超时
    ABORTED = "aborted"  # 急停/前台丢失


@dataclass(slots=True)
class BuyFlowResult:
    outcome: BuyOutcome
    reason: str
    observed_dialog: bool
    last_probe: DialogProbe | None
    clicked_buy: bool
    point: tuple[float, float] | None
    elapsed_s: float
    samples: int
    buy_clicks: int = 0
    countdown_s: float | None = None
    intervals_ms: list[float] = field(default_factory=list)


@dataclass(slots=True)
class BuyFlowConfig:
    dialog_open_timeout_ms: int = 1500
    settle_ms: int = 450
    result_wait_ms: int = 2500
    poll_hz: float = 20.0
    allow_buy: bool = False
    max_buy_clicks: int = 2
    buy_hold_ms: int = 140
    # 判定前要求画面「静止」：模态有淡入动画，过早判定会读到过渡帧
    settle_min_ms: int = 260
    settle_diff: float = 1.2
    settle_stable_pairs: int = 2
    # 连点模式
    burst_enabled: bool = False
    trigger_remaining_s: float = 1.0
    countdown_poll_hz: float = 4.0
    burst_click_min_ms: int = 40
    burst_click_max_ms: int = 110
    burst_press_ms: int = 140
    max_burst_clicks: int = 40
    max_burst_s: float = 15.0
    burst_wait_s: float = 300.0
    point_jitter_px: int = 2

    @classmethod
    def from_settings(cls, buy: BuyCfg, snipe: SnipeCfg) -> "BuyFlowConfig":
        return cls(
            dialog_open_timeout_ms=buy.dialog_open_timeout_ms,
            settle_ms=buy.settle_ms,
            result_wait_ms=buy.result_wait_ms,
            poll_hz=snipe.poll_hz,
            allow_buy=buy.allow_buy,
            max_buy_clicks=buy.max_buy_clicks,
            buy_hold_ms=buy.buy_hold_ms,
            settle_min_ms=buy.settle_min_ms,
            settle_diff=buy.settle_diff,
            burst_enabled=buy.burst_enabled,
            trigger_remaining_s=buy.trigger_remaining_s,
            countdown_poll_hz=buy.countdown_poll_hz,
            burst_click_min_ms=buy.burst_click_min_ms,
            burst_click_max_ms=buy.burst_click_max_ms,
            burst_press_ms=buy.burst_press_ms,
            max_burst_clicks=buy.max_burst_clicks,
            max_burst_s=buy.max_burst_s,
            burst_wait_s=buy.burst_wait_s,
            point_jitter_px=buy.point_jitter_px,
        )


class BuyFlowRunner:
    def __init__(
        self,
        guard: SafetyGuard,
        cfg: BuyFlowConfig,
        *,
        frame_provider: FrameProvider,
        clicker: Clicker,
        rois: dict[str, Rect],
        foreground_check: ForegroundCheck | None = None,
        countdown_reader: Callable[[Frame], float | None] | None = None,
        burst_clicker: Clicker | None = None,
        rng: random.Random | None = None,
        logger_scope: str = "buyflow",
    ) -> None:
        self.guard = guard
        self.cfg = cfg
        self.frame_provider = frame_provider
        self.clicker = clicker
        self.burst_clicker = burst_clicker or clicker
        self.rois = rois
        self.foreground_check = foreground_check
        self.countdown_reader = countdown_reader
        self.rng = rng or random.Random()
        self.log = logger.bind(scope=logger_scope)
        self._period = 1.0 / max(1.0, cfg.poll_hz)

    # ---- 基础 ----
    def _probe(self, frame: Frame) -> DialogProbe:
        bg = frame.crop_safe(self.rois["bg"])
        banner = frame.crop_safe(self.rois["banner"])
        buy = frame.crop_safe(self.rois["buy"])
        return probe_dialog(bg, banner, buy)

    def _foreground_ok(self) -> bool:
        return True if self.foreground_check is None else self.foreground_check()

    def _sleep(self, elapsed: float) -> None:
        rest = self._period - elapsed
        if rest > 0:
            time.sleep(rest)

    def _click(
        self,
        frame: Frame,
        local_rect: Rect,
        offset: tuple[int, int],
        label: str,
        clicker: Clicker | None = None,
    ) -> tuple[float, float] | None:
        sx, sy = frame.point_from_crop(local_rect, offset[0], offset[1])
        if not self._foreground_ok():
            self.log.error("点击前复验失败：游戏窗口已不在前台")
            return None
        target = self.rois.get("buy", local_rect)
        if not _inside(sx, sy, frame, target):
            self.log.error(
                f"点击点越界，拒绝点击: ({sx:.0f},{sy:.0f}) 不在按钮区域内 {target} scale={frame.scale:.3f}"
            )
            return None
        fn = clicker or self.clicker
        return (sx, sy) if fn(sx, sy, label) else None

    # ---- 主流程 ----
    def run(self) -> BuyFlowResult:
        started = time.monotonic()
        samples = 0
        last: DialogProbe | None = None

        # 阶段 1：等弹窗出现
        deadline = started + self.cfg.dialog_open_timeout_ms / 1000.0
        while time.monotonic() < deadline:
            self.guard.check()
            t0 = time.perf_counter()
            frame = self.frame_provider()
            probe = self._probe(frame)
            samples += 1
            last = probe
            if probe.present:
                self.log.info(f"弹窗已打开: {probe.describe()}")
                break
            if not self._foreground_ok():
                return self._result(BuyOutcome.ABORTED, "游戏窗口不在前台", False, probe, False, None, started, samples)
            self._sleep(time.perf_counter() - t0)
        else:
            self.log.warning("点击后在超时内没看到二级弹窗")
            return self._result(
                BuyOutcome.NO_DIALOG,
                f"{self.cfg.dialog_open_timeout_ms}ms 内未检测到弹窗",
                False,
                last,
                False,
                None,
                started,
                samples,
            )

        # 阶段 2：等画面静止后再判定（模态是淡入动画，过早判定会读到过渡帧）
        settle_start = time.monotonic()
        hard_deadline = settle_start + max(self.cfg.settle_ms, self.cfg.settle_min_ms) * 4 / 1000.0
        prev_thumb: np.ndarray | None = None
        stable_pairs = 0
        framed = False
        while time.monotonic() < hard_deadline:
            self.guard.check()
            t0 = time.perf_counter()
            frame = self.frame_provider()
            probe = self._probe(frame)
            samples += 1
            if not probe.present:
                self.log.warning("弹窗已关闭（可能被手动关闭，或商品状态变化）")
                return self._result(
                    BuyOutcome.VANISHED,
                    f"弹窗在观察期内关闭（上次价格色={last.price_color.value if last else 'unknown'}）",
                    True,
                    last,
                    False,
                    None,
                    started,
                    samples,
                )
            last = probe

            thumb = cv2.resize(cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY), (96, 54), interpolation=cv2.INTER_AREA)
            if prev_thumb is not None:
                diff = float(np.abs(thumb.astype(np.int16) - prev_thumb.astype(np.int16)).mean())
                stable_pairs = stable_pairs + 1 if diff <= self.cfg.settle_diff else 0
            prev_thumb = thumb

            elapsed_ms = (time.monotonic() - settle_start) * 1000.0
            if stable_pairs >= self.cfg.settle_stable_pairs and elapsed_ms >= self.cfg.settle_min_ms:
                framed = True
                break
            self._sleep(time.perf_counter() - t0)

        if not framed:
            self.log.warning(
                f"画面在 {self.cfg.settle_ms}ms 观察期内未完全静止（稳定对={stable_pairs}），仍按当前帧判定"
            )

        assert last is not None
        if last.state is DialogState.NO_BALANCE:
            self.log.error(f"余额不足：{last.describe()}  —— 请充值后重试，本流程不会点击充值/购买")
            return self._result(
                BuyOutcome.NO_BALANCE, f"余额不足（{last.reason}）", True, last, False, None, started, samples
            )

        if not self.cfg.allow_buy:
            reason = "可购买（未开启购买，仅定位）" if last.state is DialogState.PURCHASE_READY else "购买按钮尚未点亮"
            outcome = BuyOutcome.READY_NOT_BOUGHT if last.state is DialogState.PURCHASE_READY else BuyOutcome.OPEN_WAIT
            self.log.info(f"{reason}: {last.describe()}")
            return self._result(outcome, reason, True, last, False, None, started, samples)

        if self.cfg.burst_enabled:
            return self._run_burst(started, samples, last)

        if last.state is not DialogState.PURCHASE_READY:
            self.log.info(f"弹窗就绪中（无需操作）: {last.describe()}")
            return self._result(BuyOutcome.OPEN_WAIT, "购买按钮尚未点亮", True, last, False, None, started, samples)

        # 阶段 3：购买
        buy_rect = self.rois["buy"]
        point = None
        clicks = 0
        while clicks < max(1, self.cfg.max_buy_clicks):
            self.guard.check()
            frame = self.frame_provider()
            probe = self._probe(frame)
            samples += 1
            if not probe.present:
                return self._result(
                    BuyOutcome.BOUGHT_DIALOG_CLOSED, "购买点击后弹窗关闭（结果未确认）", True, probe, True, point, started, samples
                )
            if probe.state is DialogState.NO_BALANCE:
                return self._result(BuyOutcome.NO_BALANCE, "购买前复验发现余额不足", True, probe, False, point, started, samples)
            if probe.state is not DialogState.PURCHASE_READY:
                time.sleep(self._period)
                continue
            if probe.buy is None:
                break
            px, py = probe.buy.click_point(buy_rect.w, buy_rect.h)
            point = self._click(frame, buy_rect, (px, py), "buy-click")
            clicks += 1
            if point is None:
                return self._result(BuyOutcome.ABORTED, "购买点击被安全层拦截", True, probe, False, None, started, samples)
            self.log.info(f"已发出购买点击（第 {clicks} 次）@({point[0]:.0f},{point[1]:.0f})")
            time.sleep(self.cfg.buy_hold_ms / 1000.0)

        # 阶段 4：结果观察
        end = time.monotonic() + self.cfg.result_wait_ms / 1000.0
        while time.monotonic() < end:
            self.guard.check()
            t0 = time.perf_counter()
            probe = self._probe(self.frame_provider())
            samples += 1
            if not probe.present:
                return self._result(
                    BuyOutcome.BOUGHT_DIALOG_CLOSED, "购买后弹窗关闭（成功或失败均可能，需人工确认）", True, probe, True, point, started, samples
                )
            last = probe
            self._sleep(time.perf_counter() - t0)
        return self._result(
            BuyOutcome.BOUGHT_DIALOG_OPEN, "购买后弹窗仍在（大概率未成功）", True, last, True, point, started, samples
        )

    def _result(
        self,
        outcome: BuyOutcome,
        reason: str,
        observed: bool,
        last: DialogProbe | None,
        clicked: bool,
        point: tuple[float, float] | None,
        started: float,
        samples: int,
        *,
        buy_clicks: int = 0,
        countdown_s: float | None = None,
        intervals_ms: list[float] | None = None,
    ) -> BuyFlowResult:
        elapsed = time.monotonic() - started
        self.log.info(f"二级流程结束: {outcome.value} - {reason} ({elapsed * 1000:.0f}ms, 采样 {samples})")
        return BuyFlowResult(
            outcome=outcome,
            reason=reason,
            observed_dialog=observed,
            last_probe=last,
            clicked_buy=clicked,
            point=point,
            elapsed_s=elapsed,
            samples=samples,
            buy_clicks=buy_clicks,
            countdown_s=countdown_s,
            intervals_ms=list(intervals_ms or []),
        )

    # ---- 连点模式：倒计时到点后持续点击，直到弹窗消失 ----
    def _read_remaining(self, frame: Frame) -> float | None:
        if self.countdown_reader is None:
            return None
        try:
            return self.countdown_reader(frame)
        except Exception as exc:  # OCR 异常不应中断抢购
            self.log.debug(f"读倒计时失败: {exc}")
            return None

    def _should_start(self, probe: DialogProbe, remaining: float | None) -> bool:
        """什么时候开始连点。"""
        if remaining is not None and remaining <= self.cfg.trigger_remaining_s:
            return True
        if probe.state is DialogState.PURCHASE_READY:
            # 按钮已亮：若根本没有倒计时，或倒计时明显是「上架剩余时长」（大于 1 小时），立刻开抢
            return remaining is None or remaining > 3600
        return False

    def _run_burst(self, started: float, samples: int, last: DialogProbe) -> BuyFlowResult:
        buy_rect = self.rois["buy"]
        period = 1.0 / max(1.0, self.cfg.countdown_poll_hz)

        # 1) 等触发条件
        wait_deadline = time.monotonic() + self.cfg.burst_wait_s
        remaining: float | None = None
        while True:
            self.guard.check()
            if not self._foreground_ok():
                return self._result(BuyOutcome.ABORTED, "游戏窗口不在前台", True, last, False, None, started, samples)
            frame = self.frame_provider()
            probe = self._probe(frame)
            samples += 1
            if not probe.present:
                return self._result(
                    BuyOutcome.VANISHED, "等待期间弹窗关闭", True, probe, False, None, started, samples
                )
            if probe.state is DialogState.NO_BALANCE:
                return self._result(
                    BuyOutcome.NO_BALANCE, f"余额不足（{probe.reason}）", True, probe, False, None, started, samples
                )
            last = probe
            remaining = self._read_remaining(frame)
            if self._should_start(probe, remaining):
                self.log.info(
                    f"开始连点：剩余={remaining if remaining is None else round(remaining, 2)}s "
                    f"按钮={probe.state.value} 区间={self.cfg.burst_click_min_ms}~{self.cfg.burst_click_max_ms}ms"
                )
                break
            if time.monotonic() >= wait_deadline:
                return self._result(
                    BuyOutcome.BURST_WAIT_TIMEOUT,
                    f"等待 {self.cfg.burst_wait_s:.0f}s 仍未到触发条件（剩余={remaining}）",
                    True,
                    last,
                    False,
                    None,
                    started,
                    samples,
                    countdown_s=remaining,
                )
            if remaining is not None and remaining > 3:
                self.log.debug(f"等待倒计时: 剩余 {remaining:.0f}s")
            time.sleep(period)

        # 2) 连点直到弹窗消失 / 达到上限
        clicks = 0
        intervals: list[float] = []
        burst_start = time.monotonic()
        point: tuple[float, float] | None = None
        while clicks < self.cfg.max_burst_clicks:
            if time.monotonic() - burst_start > self.cfg.max_burst_s:
                return self._result(
                    BuyOutcome.BURST_TIMEOUT,
                    f"连点 {self.cfg.max_burst_s:.0f}s 仍未生效（点击 {clicks} 次）",
                    True,
                    last,
                    clicks > 0,
                    point,
                    started,
                    samples,
                    buy_clicks=clicks,
                    intervals_ms=intervals,
                    countdown_s=remaining,
                )
            self.guard.check()
            if not self._foreground_ok():
                return self._result(
                    BuyOutcome.ABORTED, "游戏窗口不在前台", True, last, clicks > 0, point, started, samples, buy_clicks=clicks
                )
            frame = self.frame_provider()
            probe = self._probe(frame)
            samples += 1
            if not probe.present:
                self.log.info(f"弹窗已消失（共点击 {clicks} 次）")
                return self._result(
                    BuyOutcome.BURST_DIALOG_GONE,
                    f"连点 {clicks} 次后弹窗消失",
                    True,
                    last,
                    clicks > 0,
                    point,
                    started,
                    samples,
                    buy_clicks=clicks,
                    intervals_ms=intervals,
                    countdown_s=remaining,
                )
            if probe.state is DialogState.NO_BALANCE:
                return self._result(
                    BuyOutcome.NO_BALANCE,
                    f"连点过程中出现余额不足（已点击 {clicks} 次）",
                    True,
                    probe,
                    False,
                    point,
                    started,
                    samples,
                    buy_clicks=clicks,
                    intervals_ms=intervals,
                    countdown_s=remaining,
                )
            last = probe
            if probe.state is not DialogState.PURCHASE_READY or probe.buy is None:
                time.sleep(period)
                continue

            bx, by = probe.buy.click_point(buy_rect.w, buy_rect.h)
            jitter = self.cfg.point_jitter_px
            if jitter > 0:
                bx += self.rng.randint(-jitter, jitter)
                by += self.rng.randint(-jitter, jitter)
            point = self._click(frame, buy_rect, (bx, by), "burst-buy", clicker=self.burst_clicker)
            clicks += 1
            if point is None:
                return self._result(
                    BuyOutcome.ABORTED,
                    "连点被安全层拦截",
                    True,
                    probe,
                    False,
                    None,
                    started,
                    samples,
                    buy_clicks=clicks,
                    intervals_ms=intervals,
                    countdown_s=remaining,
                )

            # 间隔随机：刻意不做成固定节奏
            low = float(min(self.cfg.burst_click_min_ms, self.cfg.burst_click_max_ms))
            high = float(max(self.cfg.burst_click_min_ms, self.cfg.burst_click_max_ms))
            interval_ms = self.rng.uniform(low, high)
            intervals.append(round(interval_ms, 1))
            self.log.info(
                f"连点 #{clicks} @({point[0]:.0f},{point[1]:.0f}) 间隔 {interval_ms:.0f}ms "
                f"剩余={remaining if remaining is None else round(remaining, 2)}s"
            )
            time.sleep(interval_ms / 1000.0)

        return self._result(
            BuyOutcome.BURST_MAX_CLICKS,
            f"已达最大连点次数 {self.cfg.max_burst_clicks}，弹窗仍在",
            True,
            last,
            True,
            point,
            started,
            samples,
            buy_clicks=clicks,
            intervals_ms=intervals,
            countdown_s=remaining,
        )


def evidence_from_frame(frame: Frame, rois: dict[str, Rect], out_dir: Path, tag: str) -> Path | None:
    """把关键区域标出来存盘，便于人工复核。"""
    import cv2

    img = frame.image.copy()
    for name, roi in rois.items():
        local = frame.client_to_frame(roi)
        if local is None:
            continue
        cv2.rectangle(img, (local.x, local.y), (local.right, local.bottom), (0, 255, 255), 2)
        cv2.putText(img, name, (local.x + 2, local.y + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    return frame.save(out_dir / f"{tag}.png")
