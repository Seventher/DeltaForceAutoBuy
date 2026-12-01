"""鼠标/键盘输入（SendInput 绝对坐标）。

为什么不直接用 pyautogui：它走 SetCursorPos + mouse_event 组合，速度慢且
在游戏里常被忽略；这里直接构造 SendInput 结构体，可控制按下时长与抖动，
并且所有调用都经过 SafetyGuard（dry-run 时只记录不发送）。
"""

from __future__ import annotations

import ctypes
import sys
import time

from loguru import logger

from ..safety import SafetyGuard
from .dpi import enable_dpi_awareness, primary_screen_size

if sys.platform == "win32":  # pragma: no cover - 平台相关
    _ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", ctypes.c_ulong),
            ("wParamL", ctypes.c_ushort),
            ("wParamH", ctypes.c_ushort),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040

KEYEVENTF_KEYUP = 0x0002

_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

_VK = {
    "esc": 0x1B,
    "enter": 0x0D,
    "space": 0x20,
    "tab": 0x09,
    "f": 0x46,
    "r": 0x52,
}


class InputError(RuntimeError):
    pass


CLICK_METHODS = ("sendinput", "sendinput_long")


class InputController:
    """真实输入控制器；构造时确保 DPI 感知已开启。

    只使用 **SendInput**（系统级模拟鼠标/键盘事件），等价于真人操作产生的输入：

    * 不用 ``PostMessage``/``SendMessage`` 直接投递 ``WM_LBUTTONDOWN`` ——
      那是窗口消息注入，属于反作弊重点标记的手法；
    * 不用内核驱动（Interception 等）或 DLL 注入；
    * 不用 ``SetCursorPos`` 之类的旁路移动，移动也走 ``MOUSEEVENTF_MOVE|ABSOLUTE``。

    ``method`` 仅决定按下时长策略（实测本作 45ms 会被丢弃，140ms 生效）。
    """

    def __init__(self, guard: SafetyGuard, method: str = "sendinput") -> None:
        if sys.platform != "win32":
            raise InputError("输入控制仅支持 Windows")
        if method not in CLICK_METHODS:
            raise InputError(f"未知点击方式: {method}（可选 {', '.join(CLICK_METHODS)}）")
        enable_dpi_awareness()
        self.guard = guard
        self.method = method
        self.screen_w, self.screen_h = primary_screen_size()
        if self.screen_w <= 1 or self.screen_h <= 1:
            raise InputError(f"无法获取主显示器分辨率: {self.screen_w}x{self.screen_h}")

    # ---- 底层 ----
    def _send(self, *inputs: "_INPUT") -> None:
        array = (_INPUT * len(inputs))(*inputs)
        sent = ctypes.windll.user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT))
        if sent != len(inputs):
            raise InputError(f"SendInput 只发送了 {sent}/{len(inputs)} 个事件 (err={ctypes.GetLastError()})")

    def _mouse_input(self, flags: int, x: int = 0, y: int = 0) -> "_INPUT":
        ax = int(x * 65535 / max(1, self.screen_w - 1))
        ay = int(y * 65535 / max(1, self.screen_h - 1))
        mi = _MOUSEINPUT(ax, ay, 0, flags, 0, 0)
        return _INPUT(INPUT_MOUSE, _INPUTUNION(mi=mi))

    def _key_input(self, vk: int, up: bool) -> "_INPUT":
        ki = _KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)
        return _INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=ki))

    # ---- 对外 ----
    def move_to(self, x: float, y: float) -> None:
        self._send(self._mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, int(x), int(y)))

    def click(
        self,
        x: float,
        y: float,
        *,
        button: str = "left",
        press_ms: int = 140,
        label: str = "click",
    ) -> bool:
        """点击屏幕绝对坐标 (x, y)。dry-run 时返回 False 且不发送任何事件。"""
        if button not in _BUTTONS:
            raise ValueError(f"不支持的按键: {button}")
        if not self.guard.allow_input(label, f"({int(x)},{int(y)}) {self.method}"):
            return False
        hold = max(press_ms, 140) if self.method == "sendinput_long" else press_ms
        self._click_sendinput(x, y, button, hold)
        logger.bind(scope="input").debug(
            f"{label} @({int(x)},{int(y)}) {button} {hold}ms via {self.method}"
        )
        return True

    def _click_sendinput(self, x: float, y: float, button: str, press_ms: int) -> None:
        down, up = _BUTTONS[button]
        self.move_to(x, y)
        time.sleep(0.012)
        self._send(self._mouse_input(down))
        time.sleep(max(0, press_ms) / 1000.0)
        self._send(self._mouse_input(up))

    def tap_key(self, key: str, *, label: str = "key", press_ms: int = 40) -> bool:
        vk = _VK.get(key.lower())
        if vk is None:
            raise ValueError(f"未登记的按键: {key}")
        if not self.guard.allow_input(label, f"key={key}"):
            return False
        self._send(self._key_input(vk, up=False))
        time.sleep(max(0, press_ms) / 1000.0)
        self._send(self._key_input(vk, up=True))
        return True
