"""权限/完整性级别检测与提权重启。

实测本作（Unreal Engine + 反作弊）以更高完整性级别运行：
* 非管理员进程 ``OpenProcess(PROCESS_QUERY_INFORMATION)`` 被拒（错误 5）；
* ``PostMessage`` 返回「拒绝访问」；
* ``SendInput`` 不报错但事件被 UIPI 丢弃 —— 表现为「鼠标能移动、点击毫无反应」。

因此真实点击必须让本程序以管理员权限运行。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_QUERY_INFORMATION = 0x0400
ERROR_ACCESS_DENIED = 5


def is_admin() -> bool:
    try:
        ctypes.windll.shell32.IsUserAnAdmin.restype = ctypes.c_int
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def can_full_query(pid: int) -> bool | None:
    """能否以 PROCESS_QUERY_INFORMATION 打开目标进程。

    返回 None 表示无法判断（进程不存在/权限异常之外的错误）。
    """
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return True
    return False if ctypes.GetLastError() == ERROR_ACCESS_DENIED else None


def likely_higher_integrity(pid: int) -> bool:
    """高完整性级别进程的典型特征：LIMITED 可开、QUERY_INFORMATION 被拒。"""
    if is_admin():
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    limited = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if limited:
        kernel32.CloseHandle(ctypes.c_void_p(limited))
    else:
        return False
    return can_full_query(pid) is False


def relaunch_elevated(extra_args: list[str] | None = None) -> int:
    """以管理员权限重启当前 CLI，返回 ShellExecute 的结果码（>32 为成功）。"""
    args = ["-m", "auction_sniper.cli"] + list(sys.argv[1:] if extra_args is None else extra_args)
    params = subprocess.list2cmdline(args)
    try:
        ctypes.windll.shell32.ShellExecuteW.restype = ctypes.c_void_p
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return int(rc or 0)
    except Exception:
        return 0
