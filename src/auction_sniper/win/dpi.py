"""DPI 感知。

必须在进程早期调用 ``enable_dpi_awareness()``：
* 非 DPI 感知进程在 150% 缩放下看到的是虚拟化坐标（3840x2160 -> 2560x1440），
  直接拿这些坐标去 SendInput，点击会整体偏移；
* 抓屏（Desktop Duplication）永远给物理像素，两者不一致会导致“识别对了但点错地方”。
"""

from __future__ import annotations

import ctypes
import sys

_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_DPI_AWARE: str | None = None


def enable_dpi_awareness() -> str:
    """尽力设置最高级别的 DPI 感知，返回实际生效的模式名。"""
    global _DPI_AWARE
    if _DPI_AWARE is not None:
        return _DPI_AWARE
    if sys.platform != "win32":
        _DPI_AWARE = "non-windows"
        return _DPI_AWARE

    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        ):
            _DPI_AWARE = "per-monitor-v2"
            return _DPI_AWARE
    except (AttributeError, OSError):
        pass
    try:
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if hr == 0:
            _DPI_AWARE = "per-monitor"
            return _DPI_AWARE
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.windll.user32.SetProcessDPIAware():
            _DPI_AWARE = "system"
            return _DPI_AWARE
    except (AttributeError, OSError):
        pass
    _DPI_AWARE = "none"
    return _DPI_AWARE


def awareness_state() -> str:
    """当前进程的 DPI 感知状态（用于 doctor）。"""
    if sys.platform != "win32":
        return "non-windows"
    try:
        value = ctypes.c_int()
        hr = ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(value))
        if hr == 0:
            return {0: "unaware", 1: "system", 2: "per-monitor"}.get(value.value, str(value.value))
    except (AttributeError, OSError):
        pass
    return _DPI_AWARE or "unknown"


def primary_screen_size() -> tuple[int, int]:
    """主显示器分辨率（DPI 感知进程下为物理像素）。"""
    if sys.platform != "win32":
        return (0, 0)
    enable_dpi_awareness()
    return (
        ctypes.windll.user32.GetSystemMetrics(0),
        ctypes.windll.user32.GetSystemMetrics(1),
    )


def window_scale(hwnd: int) -> float:
    """窗口所在显示器的缩放系数（1.0 / 1.25 / 1.5 ...）。"""
    if sys.platform != "win32":
        return 1.0
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
        if dpi:
            return dpi / 96.0
    except (AttributeError, OSError):
        pass
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if dpi:
            return dpi / 96.0
    except (AttributeError, OSError):
        pass
    return 1.0


def physical_desktop_size() -> tuple[int, int]:
    """通过 EnumDisplaySettings 读取主显示器物理分辨率（不受 DPI 虚拟化影响）。"""
    if sys.platform != "win32":
        return (0, 0)

    class DEVMODE(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", ctypes.c_wchar * 32),
            ("dmSpecVersion", ctypes.c_ushort),
            ("dmDriverVersion", ctypes.c_ushort),
            ("dmSize", ctypes.c_ushort),
            ("dmDriverExtra", ctypes.c_ushort),
            ("dmFields", ctypes.c_ulong),
            ("dmPositionX", ctypes.c_long),
            ("dmPositionY", ctypes.c_long),
            ("dmDisplayOrientation", ctypes.c_ulong),
            ("dmDisplayFixedOutput", ctypes.c_ulong),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", ctypes.c_wchar * 32),
            ("dmLogPixels", ctypes.c_ushort),
            ("dmBitsPerPel", ctypes.c_ulong),
            ("dmPelsWidth", ctypes.c_ulong),
            ("dmPelsHeight", ctypes.c_ulong),
            ("dmDisplayFlags", ctypes.c_ulong),
            ("dmDisplayFrequency", ctypes.c_ulong),
        ]

    devmode = DEVMODE()
    devmode.dmSize = ctypes.sizeof(DEVMODE)
    ENUM_CURRENT_SETTINGS = -1
    if ctypes.windll.user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(devmode)):
        return (int(devmode.dmPelsWidth), int(devmode.dmPelsHeight))
    return primary_screen_size()
