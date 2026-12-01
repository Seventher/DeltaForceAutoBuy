"""第一次点击：盯着「公示中」按钮，点亮即点。

为什么只盯按钮 ROI 而不先认倒计时：
* 实测「公示中」(灰) 与「可购买」(绿框) 在同位置的绿色像素是 0 vs ~600，
  单帧判定的信息量已经足够，不需要 OCR；
* 只抓按钮附近的小区域，4K 下每帧约 1~2ms，20Hz 轮询毫无压力，
  能在按钮点亮的瞬间（最后 5 秒内）第一时间点下去；
* 「最后 5 秒」不需要我们计时 —— 游戏点亮按钮就是我们该点的信号。

安全约束：连续 N 帧 READY 才点、点击前复验窗口仍在前台、受点击预算与 F12 急停保护。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

import numpy as np
from loguru import logger

from ..config import SnipeCfg
from ..geometry import Rect
from ..safety import SafetyGuard
from ..vision.button import ButtonProbe, ButtonState, PriceColor, probe_button
from ..vision.frame import Frame

FrameProvider = Callable[[], Frame]
Clicker = Callable[[float, float, str], bool]
ForegroundCheck = Callable[[], bool]


def outcome_of(sent: bool, dry_run: bool) -> ClickOutcome:
    if not sent:
        return ClickOutcome.BLOCKED
    return ClickOutcome.DRY_RUN if dry_run else ClickOutcome.SENT


def _inside(sx: float, sy: float, frame: Frame, target: Rect, tolerance: int = 6) -> bool:
    """点击点必须落在目标 ROI（客户区坐标换算到屏幕）内，防止坐标换算错误点飞。"""
    x0 = frame.client_rect.x + target.x
    y0 = frame.client_rect.y + target.y
    return (
        x0 - tolerance <= sx <= x0 + target.w + tolerance
        and y0 - tolerance <= sy <= y0 + target.h + tolerance
    )


class ClickOutcome(str, Enum):
    """点击结果，区分「真发出去了」「dry-run 拦下了」「安全层拒绝了」。"""

    SENT = "sent"
    DRY_RUN = "dry-run"
    BLOCKED = "blocked"


@dataclass(slots=True)
class SnipeOnceResult:
    clicked: bool
    state: ButtonState
    price_color: PriceColor
    point: tuple[float, float] | None
    reason: str
    samples: int
    elapsed_s: float
    ready_after_ms: float | None
    mean_sample_ms: float
    probe: ButtonProbe | None = None
    outcome: ClickOutcome = ClickOutcome.BLOCKED


class ClickOnceRunner:
    def __init__(
        self,
        guard: SafetyGuard,
        cfg: SnipeCfg,
        btn_screen: Rect,
        frame_provider: FrameProvider,
        clicker: Clicker,
        *,
        foreground_check: ForegroundCheck | None = None,
        logger_scope: str = "snipe",
    ) -> None:
        self.guard = guard
        self.cfg = cfg
        self.btn_screen = btn_screen
        self.frame_provider = frame_provider
        self.clicker = clicker
        self.foreground_check = foreground_check
        self.log = logger.bind(scope=logger_scope)

    # ---- 内部 ----
    def _local_roi(self, frame: Frame) -> Rect:
        origin = frame.client_rect
        return Rect(
            self.btn_screen.x - origin.x,
            self.btn_screen.y - origin.y,
            self.btn_screen.w,
            self.btn_screen.h,
        )

    def _click(self, frame: Frame, local: Rect, crop: np.ndarray, probe: ButtonProbe) -> tuple[tuple[float, float] | None, str, ClickOutcome]:
        h, w = crop.shape[:2]
        px, py = probe.click_point(w, h)
        sx, sy = frame.point_from_crop(local, px, py)
        if not _inside(sx, sy, frame, local):
            self.log.error(
                f"点击点越界，拒绝点击: ({sx:.0f},{sy:.0f}) 不在 {local} 内 scale={frame.scale:.3f}"
            )
            return None, "点击点越界，已拒绝", ClickOutcome.BLOCKED
        if self.foreground_check is not None and not self.foreground_check():
            self.log.error("点击前复验失败：游戏窗口已不在前台，放弃点击")
            return None, "游戏窗口不在前台，放弃点击", ClickOutcome.BLOCKED
        started = time.perf_counter()
        sent = self.clicker(sx, sy, "unlock-click")
        outcome = outcome_of(sent, self.guard.dry_run)
        cost_ms = (time.perf_counter() - started) * 1000
        if outcome is ClickOutcome.SENT:
            self.log.info(f"点击已发送 @屏幕({sx:.0f},{sy:.0f}) 价格色={probe.price_color.value} 耗时={cost_ms:.1f}ms")
            return (sx, sy), "已点击", outcome
        if outcome is ClickOutcome.DRY_RUN:
            self.log.info(f"[dry-run] 将点击 @屏幕({sx:.0f},{sy:.0f}) 价格色={probe.price_color.value}")
            return (sx, sy), "dry-run：已定位但未发送点击", outcome
        return None, "点击被安全层拦截", outcome

    # ---- 主流程 ----
    def run(self) -> SnipeOnceResult:
        period = 1.0 / max(1.0, self.cfg.poll_hz)
        deadline = time.monotonic() + self.cfg.timeout_s
        started = time.monotonic()
        consecutive = 0
        samples = 0
        total_sample_s = 0.0
        first_ready_at: float | None = None
        last_probe: ButtonProbe | None = None
        last_state: ButtonState | None = None
        lost_foreground = 0

        self.log.info(
            f"开始盯按钮: roi={self.btn_screen} {self.cfg.poll_hz:.0f}Hz "
            f"确认帧数={self.cfg.confirm_frames} 超时={self.cfg.timeout_s:.0f}s"
        )
        while time.monotonic() < deadline:
            self.guard.check()
            if self.foreground_check is not None and not self.foreground_check():
                lost_foreground += 1
                if lost_foreground >= self.cfg.foreground_grace_frames:
                    self.log.error(
                        f"连续 {lost_foreground} 帧游戏不在前台，停止（抓屏抓到的是别的窗口，继续等没有意义）"
                    )
                    return self._result(
                        False,
                        last_probe,
                        None,
                        "游戏窗口不在前台，已停止",
                        samples,
                        started,
                        first_ready_at,
                        total_sample_s,
                    )
                time.sleep(period)
                continue
            lost_foreground = 0
            t0 = time.perf_counter()
            frame = self.frame_provider()
            local = self._local_roi(frame)
            crop = frame.crop_safe(local)
            if crop is None:
                raise RuntimeError(f"按钮 ROI 不在抓取范围内: roi={self.btn_screen} frame={frame.client_rect}")
            probe = probe_button(crop)
            total_sample_s += time.perf_counter() - t0
            samples += 1
            last_probe = probe

            if probe.state is not last_state:
                self.log.info(f"状态变化: {probe.state.value}  ({probe.reason})")
                last_state = probe.state

            if probe.ready:
                if first_ready_at is None:
                    first_ready_at = time.monotonic()
                    self.log.info(f"按钮点亮: {probe.describe()}")
                if not self.cfg.allow_red_price and probe.price_color is PriceColor.RED:
                    return self._result(
                        False, probe, None, "红价(余额不足)按配置不点", samples, started, first_ready_at, total_sample_s
                    )
                consecutive += 1
                if consecutive >= self.cfg.confirm_frames:
                    point, reason, outcome = self._click(frame, local, crop, probe)
                    return self._result(
                        outcome is ClickOutcome.SENT,
                        probe,
                        point,
                        reason,
                        samples,
                        started,
                        first_ready_at,
                        total_sample_s,
                        outcome,
                    )
            else:
                consecutive = 0

            elapsed = time.perf_counter() - t0
            if elapsed < period:
                time.sleep(period - elapsed)

        return self._result(
            False,
            last_probe,
            None,
            f"超时 {self.cfg.timeout_s:.0f}s 仍未点亮",
            samples,
            started,
            first_ready_at,
            total_sample_s,
        )

    def _result(
        self,
        clicked: bool,
        probe: ButtonProbe | None,
        point: tuple[float, float] | None,
        reason: str,
        samples: int,
        started: float,
        first_ready_at: float | None,
        total_sample_s: float,
        outcome: ClickOutcome = ClickOutcome.BLOCKED,
    ) -> SnipeOnceResult:
        elapsed = time.monotonic() - started
        ready_ms = (first_ready_at - started) * 1000.0 if first_ready_at is not None else None
        result = SnipeOnceResult(
            clicked=clicked,
            state=probe.state if probe else ButtonState.UNKNOWN,
            price_color=probe.price_color if probe else PriceColor.NONE,
            point=point,
            reason=reason,
            samples=samples,
            elapsed_s=elapsed,
            ready_after_ms=ready_ms,
            mean_sample_ms=(total_sample_s / samples * 1000.0) if samples else 0.0,
            probe=probe,
            outcome=outcome,
        )
        self.log.info(
            f"结束: outcome={outcome.value} state={result.state.value} 采样={samples} "
            f"单帧均耗时={result.mean_sample_ms:.1f}ms 用时={elapsed:.1f}s ({reason})"
        )
        return result
