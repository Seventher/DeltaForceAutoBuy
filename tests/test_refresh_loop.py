"""刷新循环的流程测试：用假 arm/buy/refresh 驱动，验证停止条件与顺序。

真实场景：抢到 → 二级窗口消失 → 点右上角刷新 → 继续抢。
这里不碰游戏，只验证编排逻辑。
"""

from __future__ import annotations

import pytest

from auction_sniper.config import LoopCfg, SafetyCfg
from auction_sniper.flows.buy_flow import BuyFlowResult, BuyOutcome
from auction_sniper.flows.click_once import ClickOutcome, SnipeOnceResult
from auction_sniper.flows.refresh_loop import RefreshLoopRunner, StopCode
from auction_sniper.safety import SafetyGuard
from auction_sniper.vision.button import ButtonState, PriceColor


def _armed(outcome=ClickOutcome.SENT, state=ButtonState.READY, price=PriceColor.GREEN) -> SnipeOnceResult:
    return SnipeOnceResult(
        clicked=outcome is ClickOutcome.SENT,
        state=state,
        price_color=price,
        point=(3264.0, 1864.0) if outcome is ClickOutcome.SENT else None,
        reason="test",
        samples=2,
        elapsed_s=0.01,
        ready_after_ms=0.0,
        mean_sample_ms=5.0,
        outcome=outcome,
    )


def _bought(
    outcome=BuyOutcome.BURST_DIALOG_GONE,
    clicks=5,
    intervals=(80.0, 95.0, 70.0),
    countdown=1.0,
) -> BuyFlowResult:
    return BuyFlowResult(
        outcome=outcome,
        reason="test",
        observed_dialog=True,
        last_probe=None,
        clicked_buy=clicks > 0,
        point=(2436.0, 1423.0) if clicks else None,
        elapsed_s=1.0,
        samples=10,
        buy_clicks=clicks,
        countdown_s=countdown,
        intervals_ms=list(intervals),
    )


def _runner(
    *,
    arm_seq,
    buy_seq,
    refresh_ok=True,
    wait_ok=True,
    max_rounds=5,
    max_idle=2,
    foreground=True,
    refresh_delay_ms=0,
    recover=None,
    idle_sleep_ms=0,
    error_backoff_ms=0,
    arm_factory=None,
):
    arms = list(arm_seq)
    buys = list(buy_seq)
    calls = {"arm": 0, "buy": 0, "refresh": 0, "wait": 0, "recover": 0}

    def arm():
        if arm_factory is not None:
            return arm_factory(calls["arm"])
        i = min(calls["arm"], len(arms) - 1)
        calls["arm"] += 1
        return arms[i]

    def buy():
        i = min(calls["buy"], len(buys) - 1)
        calls["buy"] += 1
        return buys[i]

    def refresh():
        calls["refresh"] += 1
        return (2744.0, 388.0) if refresh_ok else None

    def wait_list():
        calls["wait"] += 1
        return wait_ok

    def do_recover(why):
        calls["recover"] += 1
        if recover is True:
            return True
        if callable(recover):
            return bool(recover(why))
        return False

    guard = SafetyGuard(SafetyCfg(dry_run=False, click_budget=10000, min_click_interval_ms=0))
    runner = RefreshLoopRunner(
        guard=guard,
        cfg=LoopCfg(
            max_rounds=max_rounds,
            max_idle_rounds=max_idle,
            refresh_delay_ms=refresh_delay_ms,
            idle_sleep_ms=idle_sleep_ms,
            error_backoff_ms=error_backoff_ms,
            error_backoff_max_ms=max(error_backoff_ms, 100),
        ),
        arm=arm,
        buy=buy,
        refresh=refresh,
        wait_list=wait_list,
        recover=None if recover is None else do_recover,
        foreground_check=lambda: foreground,
    )
    return runner, calls


def test_three_rounds_then_max_rounds():
    runner, calls = _runner(arm_seq=[_armed()], buy_seq=[_bought()], max_rounds=3)
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert len(result.rounds) == 3
    assert calls["arm"] == 3
    assert calls["buy"] == 3
    assert calls["refresh"] == 3, "每轮结束都应刷新"
    assert result.bought_rounds == 3
    assert all(r.refreshed for r in result.rounds)


def test_stops_on_no_balance_without_refresh():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.NO_BALANCE, clicks=0)],
        max_rounds=5,
    )
    result = runner.run()
    assert result.stop_code is StopCode.NO_BALANCE
    assert calls["refresh"] == 0, "余额不足时不应刷新继续"
    assert len(result.rounds) == 1


def test_stops_when_dialog_not_gone():
    """连点次数/时长到上限但窗口还在 -> 停止，不刷新（刷新按钮被弹窗挡住）。"""
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.BURST_MAX_CLICKS, clicks=40)],
    )
    result = runner.run()
    assert result.stop_code is StopCode.DIALOG_STUCK
    assert calls["refresh"] == 0


def test_stops_after_idle_rounds():
    """连续 N 轮等不到可购买按钮 -> 停止。"""
    runner, calls = _runner(
        arm_seq=[_armed(outcome=ClickOutcome.BLOCKED, state=ButtonState.LOCKED, price=PriceColor.NONE)],
        buy_seq=[_bought()],
        max_idle=2,
    )
    result = runner.run()
    assert result.stop_code is StopCode.IDLE
    assert calls["buy"] == 0
    assert calls["refresh"] == 0
    assert len(result.rounds) == 2


def test_idle_counter_resets_after_success():
    arms = [
        _armed(outcome=ClickOutcome.BLOCKED, state=ButtonState.LOCKED, price=PriceColor.NONE),
        _armed(),
        _armed(outcome=ClickOutcome.BLOCKED, state=ButtonState.LOCKED, price=PriceColor.NONE),
        _armed(),
    ]
    runner, _ = _runner(arm_seq=arms, buy_seq=[_bought()], max_rounds=4, max_idle=2)
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS, result.stop_reason
    assert len(result.rounds) == 4


def test_refresh_failure_stops():
    runner, calls = _runner(arm_seq=[_armed()], buy_seq=[_bought()], refresh_ok=False)
    result = runner.run()
    assert result.stop_code is StopCode.REFRESH_FAILED
    assert calls["refresh"] == 1


def test_dry_run_does_not_loop():
    runner, calls = _runner(arm_seq=[_armed(ClickOutcome.DRY_RUN)], buy_seq=[_bought()])
    result = runner.run()
    assert result.stop_code is StopCode.DRY_RUN
    assert calls["buy"] == 0
    assert calls["refresh"] == 0


def test_foreground_lost_stops():
    runner, calls = _runner(arm_seq=[_armed()], buy_seq=[_bought()], foreground=False)
    result = runner.run()
    assert result.stop_code is StopCode.FOREGROUND_LOST
    assert calls["buy"] == 0


def test_stop_requested_mid_loop():
    runner, calls = _runner(arm_seq=[_armed(), _armed()], buy_seq=[_bought()], max_rounds=5)
    # 第二轮开始前触发急停
    original_arm = runner.arm
    state = {"n": 0}

    def arm_then_stop():
        state["n"] += 1
        if state["n"] == 2:
            runner.guard.stop.request("test")
        return original_arm()

    runner.arm = arm_then_stop
    result = runner.run()
    assert result.stop_code is StopCode.STOP_REQUESTED
    # 第 2 轮的 arm 期间触发急停：该轮被记录，但绝不能继续购买
    assert len(result.rounds) == 2
    assert result.rounds[1].buy_outcome is None
    assert result.total_clicks == 5, "急停后不应再有点击"


def test_wait_list_timeout_still_continues():
    runner, calls = _runner(arm_seq=[_armed()], buy_seq=[_bought()], wait_ok=False, max_rounds=2)
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert calls["refresh"] == 2
    assert "未就绪" in result.rounds[0].note


def test_vanished_counts_as_dialog_gone():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.VANISHED, clicks=0)],
        max_rounds=2,
    )
    result = runner.run()
    assert calls["refresh"] == 2
    assert result.rounds[0].likely_bought is False


def test_total_clicks_accumulates():
    runner, _ = _runner(arm_seq=[_armed()], buy_seq=[_bought(clicks=4)], max_rounds=3)
    result = runner.run()
    assert result.total_clicks == 12


def test_refresh_delay_waits_before_refreshing():
    """二级窗口消失后要先等 refresh_delay_ms，再点刷新。"""
    import time

    started = time.monotonic()
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought()],
        max_rounds=1,
        refresh_delay_ms=200,
    )
    result = runner.run()
    elapsed_ms = (time.monotonic() - started) * 1000
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert calls["refresh"] == 1
    assert elapsed_ms >= 190, f"应至少等待 200ms，实际 {elapsed_ms:.0f}ms"


def test_refresh_delay_interruptible_by_stop():
    """延迟期间收到急停 -> 立即停止，且不点刷新。"""
    import threading

    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought()],
        max_rounds=1,
        refresh_delay_ms=3000,
    )

    def trigger():
        import time as _t

        _t.sleep(0.15)
        runner.guard.stop.request("test-delay")

    threading.Thread(target=trigger, daemon=True).start()
    result = runner.run()
    assert result.stop_code is StopCode.STOP_REQUESTED
    assert calls["refresh"] == 0, "急停后不得点刷新"


# ---------------- 容错自愈：除急停外任何异常都回到监测按钮 ----------------


def test_recover_no_balance_continues_looping():
    """余额不足时点「取消」自愈，然后继续监测（不退出）。"""
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.NO_BALANCE, clicks=0)],
        max_rounds=3,
        recover=True,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS, result.stop_reason
    assert calls["recover"] == 3, "每轮余额不足都应尝试自愈"
    assert len(result.rounds) == 3
    assert result.recoveries == 3


def test_recover_dialog_stuck_continues_looping():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.BURST_MAX_CLICKS, clicks=40)],
        max_rounds=2,
        recover=True,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert calls["recover"] == 2
    assert result.recoveries == 2


def test_recover_refresh_failure_retries():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought()],
        refresh_ok=False,
        max_rounds=2,
        recover=True,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert calls["recover"] == 2


def test_recover_foreground_lost():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought()],
        max_rounds=2,
        foreground=False,
        recover=True,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert calls["buy"] == 0, "失去前台时不应继续购买"
    assert calls["recover"] == 2


def test_idle_rounds_never_stop_when_recover_available():
    """连续等不到按钮也不退出，只退避后继续监测。"""
    runner, calls = _runner(
        arm_seq=[_armed(outcome=ClickOutcome.BLOCKED, state=ButtonState.LOCKED, price=PriceColor.NONE)],
        buy_seq=[_bought()],
        max_rounds=5,
        max_idle=2,
        recover=True,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS
    assert len(result.rounds) == 5
    assert calls["buy"] == 0


def test_exception_in_round_is_recovered_not_fatal():
    """arm 抛异常 -> 自愈后继续，不影响后续轮次。"""
    state = {"n": 0}

    def arm_factory(i):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("模拟识别异常")
        return _armed()

    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought()],
        max_rounds=3,
        recover=True,
        arm_factory=arm_factory,
    )
    result = runner.run()
    assert result.stop_code is StopCode.MAX_ROUNDS, result.stop_reason
    assert calls["recover"] >= 1
    assert calls["refresh"] >= 1


def test_exception_without_recover_stops_with_error():
    def arm_factory(i):
        raise RuntimeError("boom")

    runner, _ = _runner(arm_seq=[_armed()], buy_seq=[_bought()], max_rounds=3, arm_factory=arm_factory)
    result = runner.run()
    assert result.stop_code is StopCode.ERROR


def test_recover_failure_falls_back_to_stop_code():
    runner, calls = _runner(
        arm_seq=[_armed()],
        buy_seq=[_bought(outcome=BuyOutcome.NO_BALANCE, clicks=0)],
        max_rounds=5,
        recover=lambda why: False,
    )
    result = runner.run()
    assert result.stop_code is StopCode.NO_BALANCE
    assert len(result.rounds) == 1


def test_unlimited_rounds_stop_only_on_request():
    """max_rounds=0（无限）时只能靠急停结束。"""
    state = {"n": 0, "runner": None}

    def arm_factory(_i):
        state["n"] += 1
        if state["n"] >= 4 and state["runner"] is not None:
            state["runner"].guard.stop.request("test-unlimited")
        return _armed()

    runner, calls = _runner(
        arm_seq=[_armed()], buy_seq=[_bought()], max_rounds=0, recover=True, arm_factory=arm_factory
    )
    state["runner"] = runner
    result = runner.run()
    assert result.stop_code is StopCode.STOP_REQUESTED
    assert len(result.rounds) >= 3, "无限模式下应一直跑到急停"
    assert calls["refresh"] >= 2
