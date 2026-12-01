"""二级界面识别：外观购买弹窗 与 余额不足横幅。

判定分两步，都是纯像素统计，不依赖 OCR：

**第一步：有没有模态弹出？**
用一块纯背景带（布局 `bg_probe_band`）的亮度分布判断 —— 模态会在全屏压一层遮罩。

=========  ==============  ==============  ==================
区域        列表页          外观购买弹窗     余额不足横幅
=========  ==============  ==============  ==================
暗像素比    0.00 ~ 0.01    0.64            0.99
亮像素比    0.56 ~ 0.69    0.00            0.00
=========  ==============  ==============  ==================

**第二步：是哪一种模态？**
余额不足横幅横跨全屏，左侧（布局 `banner_probe_band`）是均匀的中间调；
外观购买弹窗只占中间一块，左侧是纯遮罩（全暗）。

=========  ==============  ==============  ==================
区域        列表页          外观购买弹窗     余额不足横幅
=========  ==============  ==============  ==================
中间调比    0.57 ~ 0.78    0.00            1.00
暗像素比    0.19 ~ 0.42    1.00            0.00
=========  ==============  ==============  ==================

余额不足横幅**常驻**（不会自动消失），里面还有一个绿色描边的「充值」按钮 ——
本程序只做识别，任何情况下都不会点击充值。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import cv2
import numpy as np

from ..geometry import Rect
from .button import ButtonProbe, ButtonState, PriceColor, probe_button


class DialogState(str, Enum):
    ABSENT = "absent"  # 没有模态，仍在列表页
    PURCHASE_WAIT = "purchase_wait"  # 外观购买弹窗，购买按钮未就绪
    PURCHASE_READY = "purchase_ready"  # 外观购买弹窗，购买按钮已点亮
    NO_BALANCE = "no_balance"  # 余额不足（横幅常驻，或弹窗内价格为红）


@dataclass(frozen=True, slots=True)
class DialogThresholds:
    """阈值来自 5 张真实截图的对比测量，改动需让 tests/test_buy_flow.py 继续通过。"""

    # 背景带：暗像素比例达到该值 => 有模态遮罩
    mask_dark_on: float = 0.45
    # 背景带：亮像素比例必须低于该值（列表页底部的亮色背景会把它推到 0.56+）
    mask_bright_on: float = 0.10
    # 背景带：暗像素比例低于该值 => 确定没有遮罩
    mask_dark_off: float = 0.20
    # 横幅带：暗像素比例低于该值 且 中间调比例高于该值 => 余额不足横幅
    banner_dark_max: float = 0.15
    banner_mid_min: float = 0.85

    dim_value: int = 80  # 「暗」的 V 阈值
    mid_value: int = 150  # 中间调上界（超过即「亮」）


DEFAULT_THRESHOLDS = DialogThresholds()


@dataclass(frozen=True, slots=True)
class DialogProbe:
    state: DialogState
    dim_ratio: float
    bright_ratio: float
    banner_dark: float
    banner_mid: float
    buy: ButtonProbe | None
    reason: str

    @property
    def present(self) -> bool:
        return self.state is not DialogState.ABSENT

    @property
    def no_balance(self) -> bool:
        return self.state is DialogState.NO_BALANCE

    @property
    def price_color(self) -> PriceColor:
        return self.buy.price_color if self.buy else PriceColor.NONE

    def describe(self) -> str:
        buy = self.buy.describe() if self.buy else "-"
        return (
            f"{self.state.value} dim={self.dim_ratio:.3f} bright={self.bright_ratio:.3f} "
            f"banner(dark={self.banner_dark:.3f},mid={self.banner_mid:.3f}) buy[{buy}] ({self.reason})"
        )


def _tonal(crop: np.ndarray, thresholds: DialogThresholds) -> tuple[float, float, float]:
    """返回 (暗, 中间调, 亮) 三种像素的比例。"""
    v = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 2]
    dark = float((v < thresholds.dim_value).mean())
    bright = float((v > thresholds.mid_value).mean())
    return dark, 1.0 - dark - bright, bright


def probe_dialog(
    bg_crop: np.ndarray,
    banner_crop: np.ndarray,
    buy_crop: np.ndarray | None,
    thresholds: DialogThresholds = DEFAULT_THRESHOLDS,
) -> DialogProbe:
    """判定二级界面状态。

    ``bg_crop``      布局 bg_probe_band 的裁剪图（纯背景）
    ``banner_crop``  布局 banner_probe_band 的裁剪图（横幅左侧）
    ``buy_crop``     布局 dialog_buy_btn 的裁剪图，弹窗未开时可传 None
    """
    if bg_crop is None or bg_crop.size == 0:
        return DialogProbe(DialogState.ABSENT, 0.0, 0.0, 0.0, 0.0, None, "背景带裁剪失败")

    dim_ratio, _, bright_ratio = _tonal(bg_crop, thresholds)
    if dim_ratio <= thresholds.mask_dark_off:
        return DialogProbe(DialogState.ABSENT, dim_ratio, bright_ratio, 0.0, 0.0, None, "背景未变暗")
    if dim_ratio < thresholds.mask_dark_on or bright_ratio > thresholds.mask_bright_on:
        return DialogProbe(DialogState.ABSENT, dim_ratio, bright_ratio, 0.0, 0.0, None, "遮罩特征不完整")

    banner_dark = banner_mid = 0.0
    if banner_crop is not None and banner_crop.size:
        banner_dark, banner_mid, _ = _tonal(banner_crop, thresholds)
        if banner_dark < thresholds.banner_dark_max and banner_mid > thresholds.banner_mid_min:
            return DialogProbe(
                DialogState.NO_BALANCE,
                dim_ratio,
                bright_ratio,
                banner_dark,
                banner_mid,
                None,
                "检测到余额不足横幅（三角币不足，请充值）",
            )

    if buy_crop is None or buy_crop.size == 0:
        return DialogProbe(
            DialogState.PURCHASE_WAIT,
            dim_ratio,
            bright_ratio,
            banner_dark,
            banner_mid,
            None,
            "弹窗已开，购买按钮区域不可用",
        )

    buy = probe_button(buy_crop)
    if buy.price_color is PriceColor.RED:
        return DialogProbe(
            DialogState.NO_BALANCE, dim_ratio, bright_ratio, banner_dark, banner_mid, buy, "购买按钮价格为红色（余额不足）"
        )
    if buy.state is ButtonState.READY:
        return DialogProbe(
            DialogState.PURCHASE_READY, dim_ratio, bright_ratio, banner_dark, banner_mid, buy, "购买按钮已点亮"
        )
    return DialogProbe(
        DialogState.PURCHASE_WAIT, dim_ratio, bright_ratio, banner_dark, banner_mid, buy, "购买按钮未就绪"
    )


def dialog_rois(layout, width: int, height: int) -> dict[str, Rect]:
    """二级界面 / 列表相关的全部 ROI（客户区坐标）。"""
    return {
        "bg": layout.resolve("bg_probe_band", width, height),
        "banner": layout.resolve("banner_probe_band", width, height),
        "buy": layout.resolve("dialog_buy_btn", width, height),
        "countdown": layout.resolve("dialog_countdown", width, height),
        "panel": layout.resolve("dialog_panel", width, height),
        "recharge": layout.resolve("balance_recharge", width, height),
        "cancel": layout.resolve("balance_cancel", width, height),
        "refresh": layout.resolve("btn_refresh", width, height),
    }
