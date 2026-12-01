"""刷新循环：抢一轮 → 等二级窗口消失 → 延迟 → 点刷新 → 继续抢。

**容错原则（重要）**

除了「F12 急停」和「手动结束进程」，任何异常都不退出，而是把界面拉回列表后
从「监测右下角购买按钮」重新开始：

============================  ==========================================
异常                            自愈动作
============================  ==========================================
余额不足横幅                     点「取消」（绝不点「充值」）→ 刷新 → 重新监测
二级窗口卡住（连点达上限）        按 Esc 关闭 → 刷新 → 重新监测
刷新点击失败 / 列表没恢复         退避后重试刷新 → 重新监测
游戏失去前台                     重新置前 → 重新监测
识别异常 / 代码抛异常            记录证据 + 退避 → 重新监测
连续多轮等不到可购买按钮          退避后继续监测（不退出）
============================  ==========================================

只有在未提供 ``recover`` 回调时（例如单轮调试）才会以「停止码」结束。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from loguru import logger

from ..config import LoopCfg
from ..flows.buy_flow import BuyFlowResult, BuyOutcome
from ..flows.click_once import ClickOutcome, SnipeOnceResult
from ..safety import SafetyGuard

ArmFn = Callable[[], SnipeOnceResult]
BuyFn = Callable[[], BuyFlowResult]
RefreshFn = Callable[[], tuple[float, float] | None]
WaitListFn = Callable[[], bool]
RecoverFn = Callable[[str], bool]
ForegroundCheck = Callable[[], bool]

# 二级窗口确实已经关掉了
DIALOG_GONE = frozenset(
    {
        BuyOutcome.BURST_DIALOG_GONE,
        BuyOutcome.BOUGHT_DIALOG_CLOSED,
        BuyOutcome.VANISHED,
    }
)
# 关窗且真的点过购买 -> 很可能成交
LIKELY_BOUGHT = frozenset({BuyOutcome.BURST_DIALOG_GONE, BuyOutcome.BOUGHT_DIALOG_CLOSED})


class StopCode(str, Enum):
    """只有前两个是「正常结束」，其余仅在未提供 recover 回调时出现。"""

    STOP_REQUESTED = "stop_requested"  # F12 / Ctrl+C：唯一允许的"异常"退出
    MAX_ROUNDS = "max_rounds"  # 达到 --loop N 的轮数（计划内完成）
    NO_BALANCE = "no_balance"  # 仅在无法自愈时
    DIALOG_STUCK = "dialog_stuck"  # 仅在无法自愈时
    REFRESH_FAILED = "refresh_failed"  # 仅在无法自愈时
    IDLE = "idle"  # 仅在无法自愈时
    FOREGROUND_LOST = "foreground_lost"  # 仅在无法自愈时
    DRY_RUN = "dry_run"
    ERROR = "error"  # 仅在无法自愈时


@dataclass(slots=True)
class RoundLog:
    index: int
    unlock_outcome: str
    unlock_state: str
    price_color: str
    buy_outcome: str | None
    buy_clicks: int
    countdown_s: float | None
    interval_avg_ms: float | None
    refreshed: bool
    note: str

    @property
    def likely_bought(self) -> bool:
        return self.buy_clicks > 0 and self.buy_outcome in {o.value for o in LIKELY_BOUGHT}


@dataclass(slots=True)
class LoopResult:
    rounds: list[RoundLog] = field(default_factory=list)
    stop_code: StopCode = StopCode.MAX_ROUNDS
    stop_reason: str = ""
    recoveries: int = 0

    @property
    def bought_rounds(self) -> int:
        return sum(1 for r in self.rounds if r.likely_bought)

    @property
    def total_clicks(self) -> int:
        return sum(r.buy_clicks for r in self.rounds)


class RefreshLoopRunner:
    def __init__(
        self,
        guard: SafetyGuard,
        cfg: LoopCfg,
        *,
        arm: ArmFn,
        buy: BuyFn,
        refresh: RefreshFn,
        wait_list: WaitListFn,
        recover: RecoverFn | None = None,
        foreground_check: ForegroundCheck | None = None,
        logger_scope: str = "loop",
    ) -> None:
        self.guard = guard
        self.cfg = cfg
        self.arm = arm
        self.buy = buy
        self.refresh = refresh
        self.wait_list = wait_list
        self.recover = recover
        self.foreground_check = foreground_check
        self.log = logger.bind(scope=logger_scope)

    # ---- 基础工具 ----
    def _foreground_ok(self) -> bool:
        return True if self.foreground_check is None else self.foreground_check()

    def _delay(self, ms: int) -> bool:
        """可被急停打断的等待；返回 False 表示期间收到急停。"""
        if ms <= 0:
            return not self.guard.stop.triggered
        deadline = time.monotonic() + ms / 1000.0
        while True:
            if self.guard.stop.triggered:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(0.05, remaining))

    def _try_recover(self, why: str, result: LoopResult) -> bool:
        """尝试自愈；没有 recover 回调时返回 False（调用方回落到停止码）。"""
        if self.recover is None or self.guard.stop.triggered:
            return False
        try:
            if self.recover(why):
                result.recoveries += 1
                self.log.info(f"已自愈：{why} → 回到监测购买按钮")
                return True
        except Exception:
            self.log.opt(exception=True).error(f"自愈失败（{why}）")
        return False

    # ---- 主循环 ----
    def run(self) -> LoopResult:
        result = LoopResult()
        index = 0
        idle_rounds = 0
        backoff = self.cfg.error_backoff_ms
        max_rounds = self.cfg.max_rounds

        self.log.info(
            f"进入刷新循环：{'无限轮' if max_rounds <= 0 else f'最多 {max_rounds} 轮'}；"
            "除 F12/手动结束外，任何异常都会自动从「监测购买按钮」重来"
        )

        while True:
            # 用迭代计数（而不是已记录轮数）做上限：自愈轮可能不产生明细记录
            if max_rounds > 0 and index >= max_rounds:
                return self._stop(result, StopCode.MAX_ROUNDS, f"已完成 {max_rounds} 轮")
            if self.guard.stop.triggered:
                return self._stop(result, StopCode.STOP_REQUESTED, f"急停: {self.guard.stop.reason}")

            index += 1
            try:
                verdict = self._one_round(index, result, idle_rounds)
            except Exception as exc:  # 任何单轮异常都不退出
                self.log.opt(exception=True).error(f"第 {index} 轮异常: {type(exc).__name__}: {exc}")
                if not self._try_recover(f"异常:{type(exc).__name__}", result):
                    return self._stop(result, StopCode.ERROR, f"异常且无法自愈: {exc}")
                if not self._delay(backoff):
                    return self._stop(result, StopCode.STOP_REQUESTED, "急停")
                backoff = min(backoff * 2, self.cfg.error_backoff_max_ms)
                continue

            backoff = self.cfg.error_backoff_ms
            if verdict == "stop":
                return result
            if verdict == "idle":
                idle_rounds += 1
                if idle_rounds >= self.cfg.max_idle_rounds:
                    # 不退出：退避后继续监测（商品可能补货/重新上架）
                    self.log.warning(
                        f"连续 {idle_rounds} 轮未等到可购买按钮，退避 {self.cfg.idle_sleep_ms}ms 后继续监测"
                    )
                    if not self._delay(self.cfg.idle_sleep_ms):
                        return self._stop(result, StopCode.STOP_REQUESTED, "急停")
                    idle_rounds = 0
            else:
                idle_rounds = 0

    def _one_round(self, index: int, result: LoopResult, idle_rounds: int) -> str:
        """跑一轮；返回 'next' / 'idle' / 'stop'。"""
        self.guard.check()
        if not self._foreground_ok():
            if self._try_recover("游戏不在前台", result):
                return "next"
            self._stop(result, StopCode.FOREGROUND_LOST, "游戏窗口不在前台")
            return "stop"

        self.log.info(f"===== 第 {index} 轮：等待购买按钮点亮 =====")
        armed = self.arm()

        if armed.outcome is ClickOutcome.DRY_RUN:
            result.rounds.append(
                RoundLog(
                    index=index,
                    unlock_outcome=armed.outcome.value,
                    unlock_state=armed.state.value,
                    price_color=armed.price_color.value,
                    buy_outcome=None,
                    buy_clicks=0,
                    countdown_s=None,
                    interval_avg_ms=None,
                    refreshed=False,
                    note="dry-run：未真实点击，无法进入二级界面",
                )
            )
            self._stop(result, StopCode.DRY_RUN, "dry-run 模式不进入循环")
            return "stop"

        if self.guard.stop.triggered:
            result.rounds.append(
                RoundLog(
                    index=index,
                    unlock_outcome=armed.outcome.value,
                    unlock_state=armed.state.value,
                    price_color=armed.price_color.value,
                    buy_outcome=None,
                    buy_clicks=0,
                    countdown_s=None,
                    interval_avg_ms=None,
                    refreshed=False,
                    note=f"急停：{self.guard.stop.reason}",
                )
            )
            self._stop(result, StopCode.STOP_REQUESTED, f"急停: {self.guard.stop.reason}")
            return "stop"

        if armed.outcome is not ClickOutcome.SENT:
            count = idle_rounds + 1
            result.rounds.append(
                RoundLog(
                    index=index,
                    unlock_outcome=armed.outcome.value,
                    unlock_state=armed.state.value,
                    price_color=armed.price_color.value,
                    buy_outcome=None,
                    buy_clicks=0,
                    countdown_s=None,
                    interval_avg_ms=None,
                    refreshed=False,
                    note=f"未等到可购买按钮（{armed.reason}），连续 {count}/{self.cfg.max_idle_rounds}",
                )
            )
            if self.recover is not None:
                # 有自愈能力时永不退出：主循环退避后继续监测
                return "idle"
            if count >= self.cfg.max_idle_rounds:
                self._stop(result, StopCode.IDLE, f"连续 {count} 轮未等到可购买按钮")
                return "stop"
            return "idle"

        bought = self.buy()
        avg_iv = sum(bought.intervals_ms) / len(bought.intervals_ms) if bought.intervals_ms else None

        if self.guard.stop.triggered:
            result.rounds.append(
                self._round_log(index, armed, bought, avg_iv, False, f"急停：{self.guard.stop.reason}")
            )
            self._stop(result, StopCode.STOP_REQUESTED, f"急停: {self.guard.stop.reason}")
            return "stop"

        if bought.outcome is BuyOutcome.ABORTED:
            result.rounds.append(self._round_log(index, armed, bought, avg_iv, False, bought.reason))
            if self._try_recover("二级流程中止", result):
                return "next"
            self._stop(result, StopCode.STOP_REQUESTED, f"二级流程中止: {bought.reason}")
            return "stop"

        if bought.outcome is BuyOutcome.NO_BALANCE:
            result.rounds.append(self._round_log(index, armed, bought, avg_iv, False, "余额不足"))
            if self._try_recover("余额不足", result):
                return "next"
            self._stop(result, StopCode.NO_BALANCE, "余额不足，停止（不会点击充值）")
            return "stop"

        if bought.outcome not in DIALOG_GONE:
            result.rounds.append(
                self._round_log(index, armed, bought, avg_iv, False, f"二级窗口未消失（{bought.outcome.value}）")
            )
            if self._try_recover(f"二级窗口卡住（{bought.outcome.value}）", result):
                return "next"
            self._stop(result, StopCode.DIALOG_STUCK, f"二级窗口未消失（{bought.outcome.value}）")
            return "stop"

        # 二级窗口已消失：延迟后刷新
        self.log.info(f"第 {index} 轮结束：二级窗口已消失（{bought.outcome.value}），准备刷新")
        if self.cfg.refresh_delay_ms > 0:
            self.log.info(f"等待 {self.cfg.refresh_delay_ms}ms 后再点刷新（等界面收起动画）")
            if not self._delay(self.cfg.refresh_delay_ms):
                result.rounds.append(self._round_log(index, armed, bought, avg_iv, False, "刷新前收到急停"))
                self._stop(result, StopCode.STOP_REQUESTED, f"急停: {self.guard.stop.reason}")
                return "stop"

        point = self.refresh()
        if point is None:
            result.rounds.append(self._round_log(index, armed, bought, avg_iv, False, "刷新点击失败"))
            if self._try_recover("刷新点击失败", result):
                return "next"
            self._stop(result, StopCode.REFRESH_FAILED, "刷新按钮点击失败/被安全层拒绝")
            return "stop"

        self.log.info(f"已点击刷新 @({point[0]:.0f},{point[1]:.0f})")
        note = bought.reason
        if not self.wait_list():
            self.log.warning("刷新后列表未在超时内恢复，继续下一轮（仍会重新判定界面）")
            note += "；刷新后列表未就绪"
        result.rounds.append(self._round_log(index, armed, bought, avg_iv, True, note))
        return "next"

    def _round_log(
        self,
        index: int,
        armed: SnipeOnceResult,
        bought: BuyFlowResult,
        avg_iv: float | None,
        refreshed: bool,
        note: str,
    ) -> RoundLog:
        return RoundLog(
            index=index,
            unlock_outcome=armed.outcome.value,
            unlock_state=armed.state.value,
            price_color=armed.price_color.value,
            buy_outcome=bought.outcome.value,
            buy_clicks=bought.buy_clicks,
            countdown_s=bought.countdown_s,
            interval_avg_ms=avg_iv,
            refreshed=refreshed,
            note=note,
        )

    def _stop(self, result: LoopResult, code: StopCode, reason: str) -> LoopResult:
        result.stop_code = code
        result.stop_reason = reason
        self.log.info(
            f"刷新循环结束: {code.value} - {reason}"
            f"（共 {len(result.rounds)} 轮，点击 {result.total_clicks} 次，自愈 {result.recoveries} 次）"
        )
        return result
