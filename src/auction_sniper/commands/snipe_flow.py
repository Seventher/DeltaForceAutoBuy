"""两段式抢购：点亮即点 → 判定二级界面（余额不足/可购买/秒关）。

用法：
    sniper snipe-flow --image <二级页面截图>     # 离线判定某张图（不抓屏、不点击）
    sniper snipe-flow                            # dry-run：识别 + 模拟点击 + 判定二级页
    sniper snipe-flow --live --elevate           # 真实点击解锁按钮
    sniper snipe-flow --live --elevate --allow-buy   # 额外点「购买」（充值确认后再用）
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from loguru import logger
from rich.console import Console
from rich.table import Table

from ..flows.buy_flow import BuyFlowConfig, BuyFlowRunner, BuyOutcome, evidence_from_frame
from ..flows.click_once import ClickOnceRunner, ClickOutcome
from ..geometry import Rect
from ..safety import StopRequested
from ..vision.button import probe_button
from ..vision.dialog import DialogState, dialog_rois, probe_dialog
from ..vision.ocr import shared_engine
from ..vision.parse import parse_duration_seconds
from ..win.elevation import is_admin, likely_higher_integrity, relaunch_elevated
from ..win.hotkey import HotkeyListener
from ..win.input import InputController
from ..win.window import is_foreground
from ._common import boot, find_window, frame_from_image, open_source, read_image, resolve_layout
from .version import version_stamp

EXIT_OK = 0
EXIT_NOT_READY = 3
EXIT_ABORTED = 4
EXIT_NOT_FOREGROUND = 5
EXIT_NEED_ADMIN = 6
EXIT_NO_BALANCE = 7


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("snipe-flow", help="点亮即点 + 二级界面判定（余额不足等）")
    p.add_argument("--image", type=Path, default=None, help="离线：对一张二级页面截图做判定")
    p.add_argument("--live", action="store_true", help="真实点击（默认 dry-run）")
    p.add_argument("--elevate", action="store_true", help="以管理员权限重启（游戏权限更高时必须）")
    p.add_argument("--allow-buy", action="store_true", help="额外点击二级页的「购买」（充值确认后再用）")
    p.add_argument(
        "--burst",
        action="store_true",
        help="连点模式：倒计时到 trigger 秒后按随机间隔持续点击购买，直到弹窗消失（隐含 --allow-buy）",
    )
    p.add_argument("--unlock-roi", default="btn_action", help="解锁按钮 ROI")
    p.add_argument("--timeout", type=float, default=None, help="等待按钮点亮的秒数")
    p.add_argument("--save-dir", type=Path, default=None, help="证据目录")
    p.set_defaults(func=run)


def _offline(args: argparse.Namespace, settings, console: Console) -> int:
    img = read_image(args.image)
    frame = frame_from_image(img)
    layout, src = resolve_layout(settings, frame.size, "flow")
    w, h = frame.size
    rois = dialog_rois(layout, w, h)
    probe = probe_dialog(
        frame.crop_safe(rois["bg"]), frame.crop_safe(rois["banner"]), frame.crop_safe(rois["buy"])
    )
    console.print(f"布局 {src}  图片 {w}x{h}")
    console.print(f"二级界面判定: [bold]{probe.state.value}[/bold]  {probe.describe()}")
    if probe.state is DialogState.ABSENT:
        unlock = frame.crop(layout.resolve(args.unlock_roi, w, h))
        bp = probe_button(unlock)
        console.print(f"（图片不是二级界面）列表按钮状态: {bp.describe()}")
        return EXIT_NOT_READY
    if probe.state is DialogState.NO_BALANCE:
        console.print("[red]余额不足：请充值后重试。本流程不会点击「充值」或「购买」。[/red]")
        return EXIT_NO_BALANCE
    console.print(f"购买按钮: {probe.buy.describe() if probe.buy else '-'}")
    console.print(f"价格颜色: {probe.price_color.value}")
    if probe.state is DialogState.PURCHASE_READY and not settings.buy.allow_buy:
        console.print("[yellow]可购买，但 buy.allow_buy=false，仅定位不点击[/yellow]")
    if args.burst:
        _offline_burst(args, settings, console, frame, layout, rois)
    return EXIT_OK


def _offline_burst(args, settings, console: Console, frame, layout, rois) -> None:
    """用同一张静态图模拟连点决策（只记录坐标，不发送输入）。"""
    from ..flows.buy_flow import BuyFlowConfig, BuyFlowRunner
    from ..safety import SafetyCfg, SafetyGuard
    from ..vision.ocr import shared_engine

    ocr = shared_engine()
    guard = SafetyGuard(SafetyCfg(dry_run=True, click_budget=500, min_click_interval_ms=0))
    cfg = BuyFlowConfig.from_settings(settings.buy, settings.snipe)
    cfg.max_burst_clicks = 5
    cfg.max_burst_s = 3.0
    cfg.burst_wait_s = 1.0
    clicks: list[tuple[float, float]] = []

    def reader(_f) -> float | None:
        crop = frame.crop_safe(rois["countdown"])
        line = ocr.read_line(crop) if crop is not None else None
        return parse_duration_seconds(line.text) if line and line.ok else None

    runner = BuyFlowRunner(
        guard=guard,
        cfg=cfg,
        frame_provider=lambda: frame,
        clicker=lambda x, y, label: (clicks.append((x, y)), True)[1],
        rois=rois,
        countdown_reader=reader,
    )
    result = runner.run()
    table = Table(title="连点决策模拟（静态图，仅记录坐标）", show_header=False)
    table.add_row("结果", result.outcome.value)
    table.add_row("说明", result.reason)
    table.add_row("触发时剩余", f"{result.countdown_s:.0f}s" if result.countdown_s is not None else "读不到")
    table.add_row("点击次数", str(result.buy_clicks))
    if result.intervals_ms:
        iv = result.intervals_ms
        table.add_row("间隔", f"{min(iv):.0f}~{max(iv):.0f}ms（均值 {sum(iv) / len(iv):.0f}ms）")
    table.add_row("坐标", "; ".join(f"({x:.0f},{y:.0f})" for x, y in clicks[:3]) + (" ..." if len(clicks) > 3 else ""))
    console.print(table)


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "flow", live=args.live)
    console = Console()

    if args.burst:
        settings.buy.burst_enabled = True
        settings.buy.allow_buy = True
    elif args.allow_buy:
        settings.buy.allow_buy = True

    if settings.buy.burst_enabled:
        # 连点节奏由 burst_click_min/max 控制，安全层的 250ms 下限会把频率压到 4/s 以下
        guard.budget.min_interval_ms = settings.buy.burst_min_gap_ms
        console.print(
            f"连点参数: 按压 {settings.buy.burst_press_ms}ms  间隔 "
            f"{settings.buy.burst_click_min_ms}~{settings.buy.burst_click_max_ms}ms  "
            f"安全层最小间隔 {settings.buy.burst_min_gap_ms}ms"
        )

    if args.image is not None:
        return _offline(args, settings, console)

    if args.timeout is not None:
        settings.snipe.timeout_s = args.timeout

    if args.live and args.elevate and not is_admin():
        console.print("[yellow]正在请求管理员权限重新启动（会弹出 UAC 确认）…[/yellow]")
        rc = relaunch_elevated([a for a in sys.argv[1:] if a != "--elevate"])
        console.print("已提交提权请求" if rc > 32 else f"提权失败/被取消 (rc={rc})")
        return EXIT_OK if rc > 32 else EXIT_NEED_ADMIN

    info = find_window(settings, "flow")
    if args.live and not is_admin() and likely_higher_integrity(info.pid):
        console.print("[red]游戏以更高权限运行[/red]，点击会被系统丢弃。请用管理员运行或加 --elevate。")
        return EXIT_NEED_ADMIN
    if settings.window.require_foreground and not is_foreground(info.hwnd):
        console.print("[red]游戏窗口不在前台[/red]，请先切到游戏后重试。")
        return EXIT_NOT_FOREGROUND

    layout, src = resolve_layout(settings, info.size, "flow")
    w, h = info.size
    unlock_roi = layout.resolve(args.unlock_roi, w, h)
    unlock_screen = Rect(info.client_x + unlock_roi.x, info.client_y + unlock_roi.y, unlock_roi.w, unlock_roi.h)
    dialog_rois_live = dialog_rois(layout, w, h)
    # 整窗抓取（降到 1920 识别），二级界面判定需要跨区域看背景与弹窗
    full_rect = info.client_rect

    console.print(
        f"窗口 {info.client_w}x{info.client_h}  布局 {src}\n"
        f"解锁按钮 {unlock_roi} -> 屏幕 {unlock_screen}\n"
        f"模式 {'[red]LIVE 真实点击[/red]' if args.live else '[green]DRY-RUN 不点击[/green]'}  "
        f"二级={('[red]连点抢购[/red]' if settings.buy.burst_enabled else '[red]单次购买[/red]') if settings.buy.allow_buy else '只判定不购买'}"
        + (
            f"  间隔={settings.buy.burst_click_min_ms}~{settings.buy.burst_click_max_ms}ms"
            f" 触发=剩余{settings.buy.trigger_remaining_s:.1f}s"
            f" 上限={settings.buy.max_burst_clicks}次/{settings.buy.max_burst_s:.0f}s"
            if settings.buy.burst_enabled
            else ""
        )
    )
    console.print(f"代码版本: {version_stamp()}")
    if not settings.buy.allow_buy:
        console.print(
            "[yellow]提示：本次只做识别与定位，不会点「购买」。[/yellow]\n"
            "      要单次购买加 [bold]--allow-buy[/bold]；要连点抢购加 [bold]--burst[/bold]"
        )

    ocr = shared_engine()
    if settings.buy.burst_enabled and not ocr.available:
        console.print("[yellow]OCR 不可用：将无法读倒计时，只能等购买按钮点亮后再连点[/yellow]")

    def read_countdown(frame) -> float | None:
        crop = frame.crop_safe(dialog_rois_live["countdown"])
        if crop is None or crop.size == 0:
            return None
        line = ocr.read_line(crop)
        if line is None or not line.ok:
            return None
        return parse_duration_seconds(line.text)

    source = open_source(settings)
    evidence_dir = args.save_dir or (settings.recordings_dir / f"flow_{datetime.now():%Y%m%d_%H%M%S}")
    hotkeys = HotkeyListener(
        settings.safety.stop_hotkey,
        settings.safety.marker_hotkey,
        on_stop=lambda reason: guard.stop.request(reason),
        on_marker=lambda note: logger.bind(scope="flow").info(f"标记: {note}"),
    )
    hotkeys.start()

    controller: InputController | None = None
    if args.live:
        controller = InputController(guard, method=settings.safety.click_method)

    def full_frame():
        f = source.grab(full_rect)
        guard.heartbeat()
        return f

    def make_clicker(hold_ms: int):
        def clicker(x: float, y: float, label: str) -> bool:
            if controller is None:
                guard.allow_input(label, f"({x:.0f},{y:.0f})")
                return True
            return controller.click(x, y, press_ms=hold_ms, label=label)

        return clicker

    # ---- 阶段 1：点亮即点 ----
    pad = settings.snipe.capture_pad
    grab_client = Rect(
        unlock_roi.x - pad, unlock_roi.y - pad, unlock_roi.w + 2 * pad, unlock_roi.h + 2 * pad
    ).clip(w, h) or unlock_roi
    grab_rect = Rect(info.client_x + grab_client.x, info.client_y + grab_client.y, grab_client.w, grab_client.h)

    def unlock_frame():
        f = source.grab(grab_rect, downscale_width=None)
        guard.heartbeat()
        return f

    runner = ClickOnceRunner(
        guard=guard,
        cfg=settings.snipe,
        btn_screen=unlock_screen,
        frame_provider=unlock_frame,
        clicker=make_clicker(settings.snipe.click_hold_ms),
        foreground_check=lambda: is_foreground(info.hwnd),
        logger_scope="flow",
    )

    stage1 = None
    buy_result = None
    evidence_paths: list[str] = []
    preflight = None
    try:
        # 前置检查：界面上是否已经挂着模态（余额不足横幅 / 未关闭的购买弹窗）
        # 置前后 dxcam 可能给到过期帧，先丢弃两帧
        frame0 = source.discard_stale(full_rect, times=3)
        preflight = probe_dialog(
            frame0.crop_safe(dialog_rois_live["bg"]),
            frame0.crop_safe(dialog_rois_live["banner"]),
            frame0.crop_safe(dialog_rois_live["buy"]),
        )
        if preflight.state is DialogState.NO_BALANCE:
            console.print(
                "[red]当前界面已处于「余额不足」提示[/red]（常驻横幅）。\n"
                "请先充值，或手动点「取消」回到关注列表后重试。本程序不会点击「充值」。"
            )
            evidence_paths.append(str(evidence_from_frame(full_frame(), dialog_rois_live, evidence_dir, "preflight")))
        elif preflight.state is not DialogState.ABSENT:
            console.print(
                "[yellow]当前界面上已经有一个弹窗[/yellow]，因此**跳过「点亮即点」**，只做二级界面判定。\n"
                "如果你要重新抢购，请先在游戏里关掉它（Esc 或「取消」）回到关注列表，再运行本命令。"
            )

        if preflight.state is DialogState.ABSENT:
            stage1 = runner.run()
        if (stage1 is not None and stage1.outcome in (ClickOutcome.SENT, ClickOutcome.DRY_RUN)) or (
            stage1 is None and preflight.state is not DialogState.ABSENT
        ):
            if stage1 is not None and stage1.outcome is ClickOutcome.DRY_RUN:
                logger.bind(scope="flow").info("dry-run：跳过二级界面判定（没有真实弹出）")
            else:
                buy_cfg = BuyFlowConfig.from_settings(settings.buy, settings.snipe)
                buy_runner = BuyFlowRunner(
                    guard=guard,
                    cfg=buy_cfg,
                    frame_provider=full_frame,
                    clicker=make_clicker(settings.buy.buy_hold_ms),
                    burst_clicker=make_clicker(settings.buy.burst_press_ms),
                    rois=dialog_rois_live,
                    foreground_check=lambda: is_foreground(info.hwnd),
                    countdown_reader=read_countdown,
                    logger_scope="flow",
                )
                buy_result = buy_runner.run()
                snap = full_frame()
                p = evidence_from_frame(snap, dialog_rois_live, evidence_dir, "after_stage2")
                if p:
                    evidence_paths.append(str(p))
    except StopRequested as exc:
        console.print(f"[yellow]已急停: {exc}[/yellow]")
        return EXIT_ABORTED
    finally:
        hotkeys.stop()
        source.close()

    table = Table(title="两段式流程结果", show_header=False)
    if guard.dry_run:
        table.add_row("运行模式", "[bold yellow]DRY-RUN（未加 --live，不会真实点击）[/bold yellow]")
    else:
        table.add_row("运行模式", "[bold red]LIVE（会发出真实点击）[/bold red]")
    if preflight is not None:
        table.add_row("前置界面", f"{preflight.state.value} ({preflight.reason})")
    if stage1 is not None:
        table.add_row(
            "解锁点击", {"sent": "已发送", "dry-run": "dry-run 拦截", "blocked": "未点击"}[stage1.outcome.value]
        )
        table.add_row("解锁坐标", f"({stage1.point[0]:.0f},{stage1.point[1]:.0f})" if stage1.point else "-")
        table.add_row("按钮状态", stage1.state.value)
        table.add_row("价格颜色", stage1.price_color.value)
    if stage1 is None and preflight is not None and preflight.state is not DialogState.ABSENT:
        table.add_row("跳过原因", "界面已有弹窗，未执行「点亮即点」")
    if buy_result is not None:
        table.add_row("二级说明", buy_result.reason)
        table.add_row("是否购买", "是" if buy_result.clicked_buy else "否")
        if buy_result.buy_clicks:
            table.add_row("连点次数", str(buy_result.buy_clicks))
        if buy_result.countdown_s is not None:
            table.add_row("触发时剩余", f"{buy_result.countdown_s:.1f}s")
        if buy_result.intervals_ms:
            iv = buy_result.intervals_ms
            mean_iv = sum(iv) / len(iv)
            cycle = mean_iv + settings.buy.burst_press_ms + 12  # +12ms = 移动到位后的稳定等待
            table.add_row(
                "点击间隔",
                f"{min(iv):.0f}~{max(iv):.0f}ms，{len(iv)} 次（均值 {mean_iv:.0f}ms）",
            )
            table.add_row("实际节奏", f"约 {1000 / cycle:.1f} 次/秒（按压 {settings.buy.burst_press_ms}ms）")
        if buy_result.last_probe is not None:
            table.add_row("二级识别", buy_result.last_probe.describe())
    table.add_row("证据", str(evidence_dir))
    console.print(table)
    for p in evidence_paths:
        console.print(f"证据图: {p}")

    if stage1 is not None and stage1.outcome is ClickOutcome.DRY_RUN:
        from rich.panel import Panel

        console.print(
            Panel(
                "[bold yellow]本次是 DRY-RUN：识别与定位都正常，但[red]没有发出任何鼠标点击[/red]。[/bold yellow]\n\n"
                "识别结果：按钮状态 = "
                f"[green]{stage1.state.value}[/green]，价格色 = [green]{stage1.price_color.value}[/green]，"
                f"点击坐标 = ({stage1.point[0]:.0f},{stage1.point[1]:.0f})\n\n"
                "真实执行请复制下面这条（在[bold]管理员窗口[/bold]里）：\n"
                "  [bold cyan]sniper snipe-flow --live --burst[/bold cyan]\n\n"
                "只需单次购买（不连点）：\n"
                "  [bold cyan]sniper snipe-flow --live --allow-buy[/bold cyan]",
                title="dry-run 未点击",
                border_style="yellow",
            )
        )

    _write_result(
        evidence_dir,
        {
            "preflight": None
            if preflight is None
            else {"state": preflight.state.value, "reason": preflight.reason, "probe": preflight.describe()},
            "stage1": None
            if stage1 is None
            else {
                "outcome": stage1.outcome.value,
                "state": stage1.state.value,
                "price_color": stage1.price_color.value,
                "point": list(stage1.point) if stage1.point else None,
                "reason": stage1.reason,
                "samples": stage1.samples,
                "mean_sample_ms": round(stage1.mean_sample_ms, 2),
            },
            "stage2": None
            if buy_result is None
            else {
                "outcome": buy_result.outcome.value,
                "reason": buy_result.reason,
                "observed_dialog": buy_result.observed_dialog,
                "clicked_buy": buy_result.clicked_buy,
                "buy_clicks": buy_result.buy_clicks,
                "intervals_ms": buy_result.intervals_ms,
                "countdown_s": buy_result.countdown_s,
                "point": list(buy_result.point) if buy_result.point else None,
                "elapsed_s": round(buy_result.elapsed_s, 3),
                "samples": buy_result.samples,
                "probe": buy_result.last_probe.describe() if buy_result.last_probe else None,
            },
            "admin": is_admin(),
            "live": args.live,
            "allow_buy": settings.buy.allow_buy,
        },
    )

    if buy_result is not None and buy_result.outcome is BuyOutcome.NO_BALANCE:
        return EXIT_NO_BALANCE
    if preflight is not None and preflight.state is DialogState.NO_BALANCE:
        return EXIT_NO_BALANCE
    if stage1 is not None and stage1.outcome in (ClickOutcome.SENT, ClickOutcome.DRY_RUN):
        return EXIT_OK
    if buy_result is not None:
        return EXIT_OK
    return EXIT_NOT_READY


def _write_result(evidence_dir: Path, payload: dict) -> None:
    import json

    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
