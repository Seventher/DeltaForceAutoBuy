"""全局热键：F12 急停、F9 打标记（录制/调试时用）。"""

from __future__ import annotations

import threading
from collections.abc import Callable

from loguru import logger


class HotkeyError(RuntimeError):
    pass


class HotkeyListener:
    """基于 pynput 的全局按键监听（后台线程，不阻塞主循环）。"""

    def __init__(
        self,
        stop_key: str = "f12",
        marker_key: str = "f9",
        on_stop: Callable[[str], None] | None = None,
        on_marker: Callable[[str], None] | None = None,
    ) -> None:
        self.stop_key = stop_key.lower()
        self.marker_key = marker_key.lower()
        self.on_stop = on_stop or (lambda reason: None)
        self.on_marker = on_marker or (lambda note: None)
        self._listener = None
        self._thread: threading.Thread | None = None
        self._running = threading.Event()

    def _match(self, key) -> str | None:
        from pynput import keyboard  # noqa: PLC0415

        name = getattr(key, "name", None)
        if name:
            name = name.lower()
            if name == self.stop_key:
                return "stop"
            if name == self.marker_key:
                return "marker"
        else:
            char = getattr(key, "char", None)
            if char and char.lower() == self.stop_key:
                return "stop"
            if char and char.lower() == self.marker_key:
                return "marker"
        return None

    def start(self) -> bool:
        try:
            from pynput import keyboard  # noqa: PLC0415
        except Exception as exc:
            logger.bind(scope="hotkey").warning(f"pynput 不可用，全局热键失效: {exc}")
            return False
        try:
            self._listener = keyboard.Listener(on_press=self._on_press)
            self._listener.daemon = True
            self._listener.start()
            self._running.set()
            logger.bind(scope="hotkey").info(
                f"热键已注册: {self.stop_key.upper()} 急停 / {self.marker_key.upper()} 标记"
            )
            return True
        except Exception as exc:
            logger.bind(scope="hotkey").warning(f"热键注册失败: {exc}")
            return False

    def _on_press(self, key) -> None:
        hit = self._match(key)
        if hit == "stop":
            logger.bind(scope="hotkey").warning("收到急停热键")
            self.on_stop(f"hotkey {self.stop_key.upper()}")
        elif hit == "marker":
            self.on_marker(f"marker {self.marker_key.upper()}")

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
        self._running.clear()
