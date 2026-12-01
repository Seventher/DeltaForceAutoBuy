"""「公示中 / 可购买」按钮状态识别。

实测结论（1365x768 参考截图，同一 ROI `btn_action`）：

===========  =========  =========  ========================================
状态          绿色像素    红色像素    外观
===========  =========  =========  ========================================
公示中        0          0          灰色斜纹底 + 低对比「公示中」文字
可购买(绿价)   ~600       0          亮绿描边 + 金币 + 绿色价格数字
可购买(红价)   ~430       ~180       亮绿描边 + 金币 + **红色**价格数字
===========  =========  =========  ========================================

红价代表「余额不足」一类的情况，但按钮本身仍然可点（倒计时 ≤5 秒即点亮），
因此两种价格颜色都必须判为 READY。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np

from ..geometry import Rect
from . import color


class ButtonState(str, Enum):
    READY = "ready"
    LOCKED = "locked"
    UNKNOWN = "unknown"


class PriceColor(str, Enum):
    GREEN = "green"
    RED = "red"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ButtonThresholds:
    """阈值全部来自实测采样，改动必须让 tests/test_button_golden.py 继续通过。"""

    # 亮绿描边覆盖率：可购买实测 0.040~0.056，公示中 0
    green_cov_ready: float = 0.015
    green_cov_absent: float = 0.002
    # 描边包围盒至少要占 ROI 的这个比例，避免把零星绿点当按钮
    frame_w_ratio: float = 0.55
    frame_h_ratio: float = 0.45
    # 红色价格数字像素数：实测 182；少于该值视为杂点
    red_px_ready: int = 20
    # 红字必须伴随描边（否则可能是别处飘进来的红色）
    red_requires_green_cov: float = 0.005


DEFAULT_THRESHOLDS = ButtonThresholds()


@dataclass(frozen=True, slots=True)
class ButtonProbe:
    """一次按钮识别的结果。bbox 均为传入裁剪图内的坐标。"""

    state: ButtonState
    green_cov: float
    red_px: int
    price_color: PriceColor
    frame_bbox: Rect | None
    price_bbox: Rect | None
    reason: str

    @property
    def ready(self) -> bool:
        return self.state is ButtonState.READY

    def click_point(self, roi_w: int, roi_h: int) -> tuple[int, int]:
        """可点击位置：优先取绿色外框中心（一定是按钮内部）。"""
        if self.frame_bbox is not None:
            return self.frame_bbox.center()
        return (roi_w // 2, roi_h // 2)

    def describe(self) -> str:
        return (
            f"{self.state.value} green_cov={self.green_cov:.4f} red_px={self.red_px} "
            f"price={self.price_color.value} frame={self.frame_bbox} ({self.reason})"
        )


def probe_button(crop: np.ndarray, thresholds: ButtonThresholds = DEFAULT_THRESHOLDS) -> ButtonProbe:
    """判断裁剪图（必须是 btn_action ROI）里的按钮状态。"""
    if crop is None or crop.size == 0:
        return ButtonProbe(ButtonState.UNKNOWN, 0.0, 0, PriceColor.NONE, None, None, "空裁剪")

    h, w = crop.shape[:2]
    green = color.green_mask(crop)
    green_cov = color.coverage(green)
    frame_box = color.bbox(green)

    red = color.red_mask(crop)
    red_px = int(np.count_nonzero(red))
    red_box = color.bbox(red)

    green_frame = (
        frame_box is not None
        and green_cov >= thresholds.green_cov_ready
        and frame_box.w >= w * thresholds.frame_w_ratio
        and frame_box.h >= h * thresholds.frame_h_ratio
    )
    red_digits = red_px >= thresholds.red_px_ready and green_cov >= thresholds.red_requires_green_cov

    if green_frame:
        price = PriceColor.RED if red_digits else PriceColor.GREEN
        return ButtonProbe(ButtonState.READY, green_cov, red_px, price, frame_box, red_box, "绿色描边点亮")
    if red_digits:
        return ButtonProbe(ButtonState.READY, green_cov, red_px, PriceColor.RED, frame_box, red_box, "红色价格且已点亮")
    if green_cov < thresholds.green_cov_absent and red_px < thresholds.red_px_ready // 2:
        return ButtonProbe(ButtonState.LOCKED, green_cov, red_px, PriceColor.NONE, None, None, "无绿色描边")
    return ButtonProbe(ButtonState.UNKNOWN, green_cov, red_px, PriceColor.NONE, frame_box, red_box, "特征不完整")
