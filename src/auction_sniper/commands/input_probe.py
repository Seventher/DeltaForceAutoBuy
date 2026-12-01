"""输入方式探测：找出游戏真正接受的点击方式。

不同引擎接受的事件不同。本作（Unreal Engine）实测会忽略纯 SendInput，
必须逐种方式实测，用「界面是否发生可见变化」来判定。

用法：
    sniper input-probe                      # 点第二张商品卡（切换到别的商品）
    sniper input-probe --point 760,232      # 指定客户区坐标
"""

from __future__ import annotations

import argparse
import sys
import time

import cv2
import numpy as np
from loguru import logger
from rich.console import Console
from rich.table import Table

from ..geometry import Rect
from ..win.dpi import enable_dpi_awareness
from ..win.elevation import is_admin, relaunch_elevated
from ..win.input import CLICK_METHODS, InputController
from ._common import boot, find_window, open_source, resolve_layout

# 判定「界面变了」：整页平均灰度变化阈值 + 变化像素比例阈值
DIFF_MEAN_MIN = 0.8
DIFF_RATIO_MIN = 0.004


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("input-probe", help="逐种方式探测游戏接受哪种点击（会发出真实点击）")
    p.add_argument("--point", default=None, help="客户区坐标 x,y（默认点第二张商品卡）")
    p.add_argument("--roi", default=None, help="用布局 ROI 中心作为点击点")
    p.add_argument("--hold-ms", type=int, default=45)
    p.add_argument("--wait-ms", type=int, default=650, help="点击后等待界面反应的时长")
    p.add_argument(
        "--verify-roi",
        default="detail_title",
        help="用于判定是否生效的 ROI（默认 detail_title：点选其它商品时标题文字必然改变）",
    )
    p.add_argument("--methods", default=",".join(CLICK_METHODS), help="要探测的方式（逗号分隔）")
    p.add_argument("--json-out", default=None, help="把探测结果写到 json（便于提权运行后读取）")
    p.add_argument(
        "--hold-sweep",
        default=None,
        help="按下时长扫描，例如 30,50,70,90,120,140 —— 逐个测试哪个最快要能生效（点商品卡切换选中）",
    )
    p.add_argument("--elevate", action="store_true", help="以管理员权限重新启动本命令（游戏进程完整性级别更高时必须）")
    p.add_argument("--i-understand", action="store_true", help="确认会发出真实点击")
    p.set_defaults(func=run)


def _snapshot(source, rect: Rect) -> np.ndarray:
    return source.grab(rect, downscale_width=None).image.copy()


def _park_cursor(ctl: InputController) -> None:
    """把鼠标移开被测元素：否则悬停高亮会被误判成「点击生效」。"""
    try:
        ctl.move_to(4, 4)
    except Exception:
        pass


def _write_summary(path, payload: dict) -> None:
    import json
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _diff(before: np.ndarray, after: np.ndarray) -> tuple[float, float]:
    if before.shape != after.shape:
        return (255.0, 1.0)
    b = before.astype(np.int16)
    a = after.astype(np.int16)
    mean = float(np.abs(a - b).mean())
    gray_b = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.int16)
    gray_a = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY).astype(np.int16)
    ratio = float((np.abs(gray_a - gray_b) > 10).mean())
    return mean, ratio


def _hold_sweep(args, settings, guard, console: Console, source, info, layout, verify_screen) -> int:
    """逐个测试按下时长：点商品卡切换选中，用标题变化判定是否生效。"""
    holds = []
    for raw in str(args.hold_sweep).split(","):
        raw = raw.strip()
        if raw.isdigit():
            holds.append(int(raw))
    if not holds:
        console.print("[red]--hold-sweep 需要逗号分隔的毫秒数，例如 30,50,70,90,120[/red]")
        return 2

    cards = layout.cards(*info.size)
    if len(cards) < 2:
        console.print("[red]可见商品卡不足 2 张，无法用切换选中的方式判定[/red]")
        return 2
    targets = [cards[1].card.center(), cards[0].card.center()]

    table = Table(title="按下时长扫描（点商品卡切换选中）", header_style="bold")
    for col in ("按下时长", "平均差", "变化像素比", "结论", "耗时"):
        table.add_column(col)
    rows = []
    winner = None
    try:
        for idx, hold in enumerate(sorted(holds)):
            cx, cy = targets[idx % 2]
            screen_x, screen_y = info.client_x + cx, info.client_y + cy
            before = _snapshot(source, verify_screen)
            ctl = InputController(guard, method="sendinput")
            t0 = time.perf_counter()
            ctl.click(screen_x, screen_y, press_ms=hold, label=f"hold:{hold}")
            cost = (time.perf_counter() - t0) * 1000
            _park_cursor(ctl)
            time.sleep(max(250, args.wait_ms) / 1000.0)
            after = _snapshot(source, verify_screen)
            mean, ratio = _diff(before, after)
            ok = mean >= DIFF_MEAN_MIN or ratio >= DIFF_RATIO_MIN
            table.add_row(
                f"{hold}ms",
                f"{mean:.2f}",
                f"{ratio:.4f}",
                "[green]生效[/green]" if ok else "无反应",
                f"{cost:.0f}ms",
            )
            rows.append({"hold_ms": hold, "mean": mean, "ratio": ratio, "ok": ok, "click_cost_ms": round(cost, 1)})
            if ok and winner is None:
                winner = hold
    finally:
        source.close()
    console.print(table)
    if args.json_out:
        _write_summary(args.json_out, {"admin": is_admin(), "rows": rows, "fastest_ok": winner})
    if winner is not None:
        console.print(
            f"最快可生效的按下时长: [bold green]{winner}ms[/bold green]\n"
            f"把它写进 config/settings.yaml: buy.burst_press_ms: {winner}"
        )
        return 0
    console.print("[red]所有测试时长都无反应[/red]（可能不是管理员，或当前页面不可切换选中）")
    return 1


def run(args: argparse.Namespace) -> int:
    settings, guard = boot(args, "inputprobe", live=True)
    console = Console()
    if not args.i_understand:
        console.print("[red]该命令会发出真实鼠标点击[/red]，确认无误请加 --i-understand")
        return 2

    enable_dpi_awareness()
    if args.elevate and not is_admin():
        console.print("[yellow]正在请求管理员权限重新启动本命令（会弹出 UAC 确认）…[/yellow]")
        rc = relaunch_elevated([a for a in sys.argv[1:] if a != "--elevate"])
        console.print("已提交提权请求" if rc > 32 else f"提权失败/被取消 (rc={rc})")
        return 0 if rc > 32 else 2
    if not is_admin():
        console.print(
            "[yellow]提示：当前不是管理员[/yellow]。若目标游戏以更高权限运行，"
            "UIPI 会丢弃所有注入的点击（表现为「鼠标能动、点了没反应」）。可加 --elevate。"
        )
    guard.dry_run = False
    info = find_window(settings, "inputprobe")
    layout, _ = resolve_layout(settings, info.size, "inputprobe")

    if args.point:
        cx, cy = (int(v) for v in args.point.split(","))
    elif args.roi:
        roi = layout.resolve(args.roi, *info.size)
        cx, cy = roi.center()
    else:
        cards = layout.cards(*info.size)
        target = cards[1] if len(cards) > 1 else cards[0]
        cx, cy = target.card.center()

    screen_x, screen_y = info.client_x + cx, info.client_y + cy
    methods = [m.strip() for m in args.methods.split(",") if m.strip()]
    verify = layout.resolve(args.verify_roi, *info.size)
    verify_screen = Rect(
        info.client_x + verify.x, info.client_y + verify.y, verify.w, verify.h
    )
    console.print(
        f"目标: 客户区({cx},{cy}) -> 屏幕({screen_x},{screen_y})\n"
        f"判定区: {args.verify_roi}={verify} (只比这一小块，避开动态背景) "
        f"阈值 mean>={DIFF_MEAN_MIN} 或 ratio>={DIFF_RATIO_MIN}"
    )

    source = open_source(settings)
    if args.hold_sweep:
        return _hold_sweep(args, settings, guard, console, source, info, layout, verify_screen)
    table = Table(title="点击方式探测结果", header_style="bold")
    for col in ("方式", "平均差", "变化像素比", "结论"):
        table.add_column(col)
    winner: str | None = None
    rows: list[dict] = []
    try:
        for method in methods:
            before = _snapshot(source, verify_screen)
            ctl = InputController(guard, method=method)
            started = time.perf_counter()
            try:
                sent = ctl.click(
                    screen_x,
                    screen_y,
                    press_ms=args.hold_ms,
                    label=f"probe:{method}",
                )
                error = "" if sent else "未发送"
            except Exception as exc:  # 某些方式可能被系统拒绝（例如 UIPI）
                error = f"{type(exc).__name__}: {exc}"
                sent = False
            elapsed = (time.perf_counter() - started) * 1000
            _park_cursor(ctl)
            time.sleep(args.wait_ms / 1000.0)
            after = _snapshot(source, verify_screen)
            mean, ratio = _diff(before, after)
            ok = bool(sent) and (mean >= DIFF_MEAN_MIN or ratio >= DIFF_RATIO_MIN)
            verdict = "[green]生效[/green]" if ok else ("发送失败" if error else "无反应")
            table.add_row(
                method,
                f"{mean:.2f}",
                f"{ratio:.4f}",
                f"{verdict} {elapsed:.0f}ms" + (f" ({error})" if error else ""),
            )
            rows.append({"method": method, "mean": mean, "ratio": ratio, "ok": ok, "error": error})
            logger.bind(scope="inputprobe").info(f"{method}: mean={mean:.2f} ratio={ratio:.4f} ok={ok} err={error}")
            if ok:
                winner = method
                break
    finally:
        source.close()
    console.print(table)
    if args.json_out:
        _write_summary(
            args.json_out,
            {
                "admin": is_admin(),
                "target": [cx, cy],
                "verify_roi": args.verify_roi,
                "rows": rows,
                "winner": winner,
            },
        )

    if winner:
        console.print(
            f"可用方式: [bold green]{winner}[/bold green]\n"
            f"请把它写入 config/settings.yaml 的 safety.click_method: {winner}"
        )
        return 0
    console.print(
        "[red]所有方式都无反应[/red]。剩余可能是：独占全屏拦截、需要管理员权限运行、"
        "或需要内核级输入驱动（Interception）。请先尝试把游戏改成无边框全屏/窗口化，再以管理员身份重跑。"
    )
    return 1
