"""整数矩形与坐标系换算。

约定：
* 客户区坐标（client space）：以游戏窗口客户区左上角为原点，单位是物理像素。
* 参考空间（reference space）：布局文件里的像素坐标，绑定 reference_size。
* 帧坐标（frame space）：抓到的图像像素坐标；开启降采样时 frame = client * scale。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def area(self) -> int:
        return self.w * self.h

    def tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)

    def center(self) -> tuple[int, int]:
        return (self.cx, self.cy)

    def translate(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def to_slices(self) -> tuple[slice, slice]:
        return (slice(self.y, self.y + self.h), slice(self.x, self.x + self.w))

    def clip(self, width: int, height: int) -> "Rect | None":
        """裁剪到 [0,width) x [0,height)；完全在框外时返回 None。"""
        x0 = max(0, self.x)
        y0 = max(0, self.y)
        x1 = min(width, self.right)
        y1 = min(height, self.bottom)
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            return None
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def map_to(self, ref_w: int, ref_h: int, dst_w: int, dst_h: int) -> "Rect":
        """把参考空间中的矩形等比映射到目标空间（四舍五入，保证宽高至少 1px）。"""
        if ref_w <= 0 or ref_h <= 0:
            raise ValueError(f"invalid reference size {ref_w}x{ref_h}")
        sx = dst_w / ref_w
        sy = dst_h / ref_h
        x = round(self.x * sx)
        y = round(self.y * sy)
        w = max(1, round(self.right * sx) - x)
        h = max(1, round(self.bottom * sy) - y)
        return Rect(x, y, w, h)

    def __str__(self) -> str:  # pragma: no cover - 便于日志阅读
        return f"({self.x},{self.y},{self.w}x{self.h})"


def rect_from_sequence(values: object, *, where: str = "rect") -> Rect:
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        raise ValueError(f"{where} 必须是 [x, y, w, h]，当前为 {values!r}")
    try:
        x, y, w, h = (int(v) for v in values)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{where} 必须是 4 个整数，当前为 {values!r}") from exc
    if w <= 0 or h <= 0:
        raise ValueError(f"{where} 的宽高必须为正，当前为 {values!r}")
    return Rect(x, y, w, h)
