"""把 OCR 文本解析成秒数（纯函数，便于单测）。

支持游戏里出现的各种倒计时/剩余时长写法：

* 二级购买页：``剩余：23小时29分``、``剩余: 2天23小时``
* 关注列表：``1分40秒后解锁购买``、``0分3秒后解锁购买``
* 其它：``剩余 1天2小时3分4秒``、``12秒``

同时容忍 OCR 常见误识：全角数字、``O→0``、``l/I→1``、``小时→4'时``、``分/份``、``秒/砂``。
"""

from __future__ import annotations

import re

_FULLWIDTH = str.maketrans("０１２３４５６７８９：　", "0123456789: ")

_CHAR_FIXES = {
    "份": "分",
    "砂": "秒",
    "钞": "秒",
    "夭": "天",
    "时 ": "时",
}

_UNIT_RE = re.compile(r"(\d+)\s*(天|小时|时|分|秒)")


def normalize(text: str) -> str:
    if not text:
        return ""
    out = text.translate(_FULLWIDTH)
    out = out.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").replace("|", "1")
    for bad, good in _CHAR_FIXES.items():
        out = out.replace(bad, good)
    return re.sub(r"\s+", "", out)


def parse_duration_seconds(text: str) -> float | None:
    """把倒计时文本解析成总秒数；解析不到返回 None。

    只认「数字+单位」的组合串。若同时出现多组（如 ``剩余：1天2小时``），取全部并累加。
    """
    norm = normalize(text)
    if not norm:
        return None
    matches = _UNIT_RE.findall(norm)
    if not matches:
        return None

    total = 0.0
    seen_unit = False
    for value, unit in matches:
        num = int(value)
        if unit == "天":
            total += num * 86400
        elif unit in ("小时", "时"):
            total += num * 3600
        elif unit == "分":
            total += num * 60
        else:  # 秒
            total += num
        seen_unit = True
    if not seen_unit:
        return None
    # 全是 0 也算有效（表示倒计时结束）
    return total


def is_unlock_hint(text: str) -> bool:
    """是否为「N分M秒后解锁购买」这类提示。"""
    norm = normalize(text)
    return "解锁购买" in norm or "后可以购买" in norm


def looks_like_countdown(text: str) -> bool:
    """是否像倒计时文本（用于决定要不要采信这次 OCR）。"""
    norm = normalize(text)
    if not norm:
        return False
    return ("剩余" in norm or "后解锁" in norm or "倒计时" in norm) and bool(_UNIT_RE.search(norm))
