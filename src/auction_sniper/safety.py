"""安全层：急停开关、点击预算、dry-run、看门狗。

原则：任何会产生真实输入的动作都必须先通过 SafetyGuard，绝不允许绕过。
"""

from __future__ import annotations

import threading
import time

from loguru import logger

from .config import SafetyCfg


class StopRequested(RuntimeError):
    """收到急停信号。"""


class BudgetExceeded(RuntimeError):
    """点击预算/频率限制被触发。"""


class StopSwitch:
    """线程安全的急停开关（热键线程写，主循环读）。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason = ""

    def request(self, reason: str) -> None:
        if not self._event.is_set():
            self.reason = reason
            self._event.set()
            logger.bind(scope="safety").warning(f"急停触发: {reason}")

    def clear(self) -> None:
        self._event.clear()
        self.reason = ""

    @property
    def triggered(self) -> bool:
        return self._event.is_set()

    def raise_if_set(self) -> None:
        if self._event.is_set():
            raise StopRequested(self.reason or "stop requested")


class ClickBudget:
    """点击次数上限 + 最小间隔，双保险。"""

    def __init__(self, limit: int, min_interval_ms: int) -> None:
        self.limit = limit
        self.min_interval_ms = min_interval_ms
        self.used = 0
        self._last_ts: float | None = None
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def acquire(self, label: str = "click") -> None:
        with self._lock:
            if self.used >= self.limit:
                raise BudgetExceeded(f"点击预算耗尽 ({self.limit})，拒绝 {label}")
            interval = self.min_interval_ms / 1000.0
            if self._last_ts is not None and interval > 0:
                # time.sleep 在 Windows 上可能提前返回，这里循环到真正满足最小间隔
                while True:
                    remaining = interval - (time.monotonic() - self._last_ts)
                    if remaining <= 0:
                        break
                    time.sleep(min(remaining, 0.01))
            self.used += 1
            self._last_ts = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self.used = 0
            self._last_ts = None


class SafetyGuard:
    def __init__(self, cfg: SafetyCfg) -> None:
        self.cfg = cfg
        self.dry_run = cfg.dry_run
        self.stop = StopSwitch()
        self.budget = ClickBudget(cfg.click_budget, cfg.min_click_interval_ms)
        self._heartbeat = time.monotonic()

    def check(self) -> None:
        self.stop.raise_if_set()

    def allow_input(self, action: str, detail: str = "") -> bool:
        """返回 True 表示可以真正发出输入；dry-run 时只记录。"""
        self.check()
        if self.dry_run:
            logger.bind(scope="safety").info(f"[dry-run] 拦截输入: {action} {detail}".rstrip())
            return False
        try:
            self.budget.acquire(action)
        except BudgetExceeded:
            logger.bind(scope="safety").error(f"预算拦截: {action} {detail}".rstrip())
            raise
        return True

    def heartbeat(self) -> None:
        self._heartbeat = time.monotonic()

    def watchdog_ok(self) -> bool:
        return (time.monotonic() - self._heartbeat) <= self.cfg.watchdog_seconds

    def describe(self) -> str:
        mode = "DRY-RUN(不点击)" if self.dry_run else "LIVE(会点击)"
        return f"{mode} 点击剩余={self.budget.remaining}/{self.budget.limit}"
