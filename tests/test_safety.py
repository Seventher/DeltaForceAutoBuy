from __future__ import annotations

import time

import pytest

from auction_sniper.config import SafetyCfg
from auction_sniper.safety import BudgetExceeded, ClickBudget, SafetyGuard, StopRequested


def _cfg(**kwargs) -> SafetyCfg:
    base = dict(dry_run=True, click_budget=3, min_click_interval_ms=0)
    base.update(kwargs)
    return SafetyCfg(**base)


def test_dry_run_blocks_input_and_counts_nothing():
    guard = SafetyGuard(_cfg())
    assert guard.allow_input("click") is False
    assert guard.budget.used == 0


def test_live_mode_consumes_budget():
    guard = SafetyGuard(_cfg(dry_run=False))
    for _ in range(3):
        assert guard.allow_input("click") is True
    assert guard.budget.remaining == 0
    with pytest.raises(BudgetExceeded):
        guard.allow_input("click")


def test_min_interval_enforced():
    budget = ClickBudget(limit=5, min_interval_ms=60)
    t0 = time.monotonic()
    budget.acquire()
    budget.acquire()
    assert (time.monotonic() - t0) >= 0.05


def test_stop_switch_raises():
    guard = SafetyGuard(_cfg(dry_run=False))
    guard.stop.request("test")
    with pytest.raises(StopRequested):
        guard.allow_input("click")
    guard.stop.clear()
    assert guard.allow_input("click") is True


def test_watchdog_expires():
    guard = SafetyGuard(_cfg(watchdog_seconds=0.05))
    assert guard.watchdog_ok()
    time.sleep(0.08)
    assert not guard.watchdog_ok()
    guard.heartbeat()
    assert guard.watchdog_ok()
