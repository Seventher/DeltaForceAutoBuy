"""环境自检：依赖、DPI、抓屏、窗口、布局、颜色特征一次跑完。"""

from __future__ import annotations

import argparse
import importlib
import platform
import sys

from loguru import logger
from rich.console import Console
from rich.table import Table

from ..config import Settings
from ..safety import SafetyGuard
from ..vision import color
from ..win import capture as capture_mod
from ..win.dpi import awareness_state, physical_desktop_size, primary_screen_size
from ..win.window import WindowLocator, enum_windows
from ._common import boot, read_image, resolve_layout

PACKAGES = ["numpy", "cv2", "dxcam", "mss", "win32gui", "pynput", "pydantic", "yaml", "loguru"]


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("doctor", help="环境自检（依赖/DPI/抓屏/窗口/布局）")
    p.set_defaults(func=run)


def _check_packages(console: Console) -> None:
    table = Table(title="依赖", show_header=True, header_style="bold")
    table.add_column("包")
    table.add_column("状态")
    table.add_column("版本")
    for name in PACKAGES:
        try:
            mod = importlib.import_module(name)
            version = getattr(mod, "__version__", "")
            if not version:
                try:
                    from importlib.metadata import version as _v  # noqa: PLC0415

                    version = _v({"cv2": "opencv-python", "win32gui": "pywin32", "yaml": "pyyaml"}.get(name, name))
                except Exception:
                    version = "-"
            table.add_row(name, "[green]OK[/green]", str(version))
        except Exception as exc:
            table.add_row(name, f"[red]缺失[/red]", str(exc))
    console.print(table)


def run(args: argparse.Namespace) -> int:
    console = Console()
    settings: Settings
    guard: SafetyGuard
    settings, guard = boot(args, "doctor")
    log = logger.bind(scope="doctor")

    console.rule("[bold]环境自检")
    console.print(f"Python      : {sys.version.split()[0]}  ({platform.machine()})")
    console.print(f"平台        : {platform.platform()}")
    console.print(f"工作目录    : {settings.root}")
    console.print(f"安全模式    : {guard.describe()}")
    console.print(f"DPI 感知    : {awareness_state()}")
    from ..win.elevation import is_admin, likely_higher_integrity  # noqa: PLC0415

    admin = is_admin()
    console.print(f"管理员权限  : {'[green]是[/green]' if admin else '[yellow]否（真实点击需要管理员）[/yellow]'}")
    console.print(f"物理分辨率  : {physical_desktop_size()}")
    console.print(f"系统度量    : {primary_screen_size()}")
    scale = 1.0
    try:
        from ..win.dpi import window_scale  # noqa: PLC0415

        scale = window_scale(0)
    except Exception:
        pass
    console.print(f"显示器缩放  : {scale:.2f}x")

    _check_packages(console)

    table = Table(title="窗口候选", header_style="bold")
    for col in ("hwnd", "客户区", "宽高比", "缩放", "最小化", "前台", "class", "title"):
        table.add_column(col)
    locator = WindowLocator(settings.window)
    candidates = locator.candidates()
    for info in candidates[:8]:
        table.add_row(
            f"0x{info.hwnd:X}",
            f"{info.client_w}x{info.client_h}",
            f"{info.aspect:.3f}",
            f"{info.scale:.2f}",
            "Y" if info.minimized else "-",
            "Y" if info.foreground else "-",
            info.class_name[:28],
            info.title[:40],
        )
    if not candidates:
        table.add_row("-", "-", "-", "-", "-", "-", "[yellow]未匹配[/yellow]", "检查 window.title_keywords")
    console.print(table)
    console.print(f"可见窗口总数: {len(enum_windows())}")
    if candidates:
        top = candidates[0]
        elevated = likely_higher_integrity(top.pid)
        console.print(
            f"目标完整性  : {'[red]高于本进程（必须管理员运行，否则点击被丢弃）[/red]' if elevated else '[green]同级/可注入[/green]'}"
        )
        console.print(f"点击方式    : {settings.safety.click_method}  按下时长 {settings.snipe.click_hold_ms}ms")

    # 抓屏
    source = None
    try:
        source = capture_mod.FrameSource(settings.capture)
        screen_w, screen_h = primary_screen_size()
        from ..geometry import Rect  # noqa: PLC0415

        frames = []
        for _ in range(5):
            frames.append(source.grab(Rect(0, 0, screen_w, screen_h)))
        means = [f.mean for f in frames]
        console.print(
            f"抓屏后端    : [green]{source.backend}[/green]  平均 {source.stats.mean_ms:.1f}ms "
            f"p95 {source.stats.p95_ms:.1f}ms  亮度 {min(means):.1f}~{max(means):.1f}"
        )
        if max(means) < settings.capture.black_frame_mean:
            console.print("[red]抓到的画面接近全黑[/red]：独占全屏/受保护内容时 Desktop Duplication 可能拿不到画面")
    except Exception as exc:
        console.print(f"抓屏        : [red]失败[/red] {exc}")
    finally:
        if source is not None:
            source.close()

    # 布局 + 颜色特征
    ref_assets = settings.root / "assets" / "reference"
    try:
        size = (physical_desktop_size() or primary_screen_size())
        layout, src_name = resolve_layout(settings, size, "doctor")
        cards = layout.cards(*size)
        console.print(f"布局        : {src_name}  ROI={len(layout.rois)}  卡片={len(cards)}  目标尺寸={size}")
    except Exception as exc:
        console.print(f"布局        : [red]失败[/red] {exc}")

    for asset, roi_name, expect_green in (
        ("list_locked_1365x768.png", "btn_action", False),
        ("list_unlocked_1365x768.png", "btn_action", True),
        ("buy_dialog_1365x768.png", "dialog_buy_btn", True),
    ):
        path = ref_assets / asset
        if not path.is_file():
            console.print(f"参考图      : [yellow]缺失[/yellow] {asset}")
            continue
        img = read_image(path)
        layout = settings.load_layout_for((img.shape[1], img.shape[0]))
        roi = layout.resolve(roi_name, img.shape[1], img.shape[0])
        ys, xs = roi.to_slices()
        crop = img[ys, xs]
        cov = color.coverage(color.green_mask(crop)) if crop.size else 0.0
        ok = (cov > 0.01) == expect_green
        console.print(
            f"参考图      : {asset}  {roi_name} 绿覆盖率={cov:.4f}  "
            f"期望={'有绿' if expect_green else '无绿'} {'[green]OK[/green]' if ok else '[red]不符[/red]'}"
        )

    log.info("doctor 完成")
    return 0
