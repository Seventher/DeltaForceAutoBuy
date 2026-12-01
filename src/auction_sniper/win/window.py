"""游戏窗口定位与客户区（屏幕坐标）计算。"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from loguru import logger

from ..config import WindowCfg
from ..geometry import Rect
from .dpi import window_scale

try:  # pragma: no cover - 非 Windows 环境下仅用于静态检查
    import win32api
    import win32con
    import win32gui
    import win32process
except ImportError:  # pragma: no cover
    win32api = None
    win32con = None
    win32gui = None
    win32process = None


class WindowNotFound(RuntimeError):
    pass


class WindowNotReady(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    pid: int
    client_x: int
    client_y: int
    client_w: int
    client_h: int
    scale: float
    minimized: bool
    foreground: bool

    @property
    def client_rect(self) -> Rect:
        return Rect(self.client_x, self.client_y, self.client_w, self.client_h)

    @property
    def size(self) -> tuple[int, int]:
        return (self.client_w, self.client_h)

    @property
    def aspect(self) -> float:
        return self.client_w / self.client_h if self.client_h else 0.0

    def describe(self) -> str:
        return (
            f"hwnd=0x{self.hwnd:X} pid={self.pid} {self.client_w}x{self.client_h} "
            f"@({self.client_x},{self.client_y}) aspect={self.aspect:.3f} scale={self.scale:.2f} "
            f"class={self.class_name!r} title={self.title!r}"
        )


def _describe(hwnd: int) -> WindowInfo | None:
    try:
        if not win32gui.IsWindowVisible(hwnd):
            return None
        title = win32gui.GetWindowText(hwnd)
        class_name = win32gui.GetClassName(hwnd)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        minimized = bool(win32gui.IsIconic(hwnd))
        client_w, client_h = win32gui.GetClientRect(hwnd)[2:]
        client_x, client_y = win32gui.ClientToScreen(hwnd, (0, 0))
    except Exception:  # 窗口在枚举过程中被销毁
        return None
    foreground = win32gui.GetForegroundWindow() == hwnd
    return WindowInfo(
        hwnd=hwnd,
        title=title,
        class_name=class_name,
        pid=pid,
        client_x=client_x,
        client_y=client_y,
        client_w=client_w,
        client_h=client_h,
        scale=window_scale(hwnd),
        minimized=minimized,
        foreground=foreground,
    )


def enum_windows() -> list[WindowInfo]:
    if win32gui is None:
        return []
    result: list[WindowInfo] = []

    def _cb(hwnd, _):
        info = _describe(hwnd)
        if info is not None:
            result.append(info)
        return True

    win32gui.EnumWindows(_cb, None)
    return result


class WindowLocator:
    def __init__(self, cfg: WindowCfg) -> None:
        self.cfg = cfg

    def _match(self, info: WindowInfo) -> bool:
        if info.pid == os.getpid():
            return False
        title = info.title.lower()
        cls = info.class_name.lower()
        if not title and not cls:
            return False
        if any(word.lower() in title or word.lower() in cls for word in self.cfg.exclude_keywords):
            return False
        hit_titles = [w for w in self.cfg.title_keywords if w.lower() in title]
        hit_classes = [w for w in self.cfg.class_keywords if w.lower() in cls]
        if self.cfg.title_keywords or self.cfg.class_keywords:
            return bool(hit_titles or hit_classes)
        return True

    def candidates(self) -> list[WindowInfo]:
        items = [i for i in enum_windows() if self._match(i)]
        # 客户区更大的窗口更可能是游戏
        return sorted(items, key=lambda i: i.client_w * i.client_h, reverse=True)

    def find(self) -> WindowInfo | None:
        items = self.candidates()
        return items[0] if items else None

    def require(self) -> WindowInfo:
        info = self.find()
        if info is None:
            raise WindowNotFound(
                "未找到游戏窗口，请确认游戏已启动；可用 `sniper windows --all` 查看全部窗口标题"
            )
        return info

    def require_ready(self) -> WindowInfo:
        info = self.require()
        if info.minimized:
            raise WindowNotReady("游戏窗口处于最小化状态")
        if info.client_w < 320 or info.client_h < 180:
            raise WindowNotReady(f"游戏客户区太小: {info.client_w}x{info.client_h}")
        return info


def is_foreground(hwnd: int) -> bool:
    """廉价的前台判断（每帧都能调用）。"""
    if win32gui is None:
        return False
    try:
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False


def ensure_foreground(info: WindowInfo, timeout_s: float = 0.6) -> bool:
    """把窗口置前，返回是否成功（失败不抛错，由调用方决定）。

    Windows 会阻止非前台进程调用 SetForegroundWindow，因此这里依次尝试
    AttachThreadInput（最可靠）与 Alt 键解锁两种手段。
    """
    if win32gui is None:
        return False
    if is_foreground(info.hwnd):
        return True
    try:
        if info.minimized:
            win32gui.ShowWindow(info.hwnd, win32con.SW_RESTORE)
        win32gui.BringWindowToTop(info.hwnd)
        win32gui.SetForegroundWindow(info.hwnd)
    except Exception as exc:
        logger.bind(scope="window").debug(f"SetForegroundWindow 直调失败: {exc}")

    if not is_foreground(info.hwnd):
        _attach_and_raise(info.hwnd)

    if not is_foreground(info.hwnd):
        # Alt 键解锁：模拟一次按键后 Windows 通常允许切换前台
        try:
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            win32gui.SetForegroundWindow(info.hwnd)
        except Exception as exc:
            logger.bind(scope="window").debug(f"Alt 解锁置前失败: {exc}")

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_foreground(info.hwnd):
            return True
        time.sleep(0.02)
    return is_foreground(info.hwnd)


def _attach_and_raise(hwnd: int) -> None:
    """AttachThreadInput 到前台线程后提升窗口，规避前台锁定限制。"""
    try:
        import win32api  # noqa: PLC0415
        import win32process  # noqa: PLC0415

        fg = win32gui.GetForegroundWindow()
        if not fg:
            return
        cur_tid = win32api.GetCurrentThreadId()
        fg_tid, _ = win32process.GetWindowThreadProcessId(fg)
        tgt_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        for tid in {fg_tid, tgt_tid}:
            if tid and tid != cur_tid:
                win32process.AttachThreadInput(cur_tid, tid, True)
        try:
            win32gui.SetForegroundWindow(hwnd)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetFocus(hwnd)
        finally:
            for tid in {fg_tid, tgt_tid}:
                if tid and tid != cur_tid:
                    win32process.AttachThreadInput(cur_tid, tid, False)
    except Exception as exc:
        logger.bind(scope="window").debug(f"AttachThreadInput 置前失败: {exc}")
