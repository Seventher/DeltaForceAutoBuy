"""帧封装：把「一张图」和「它对应的客户区」绑在一起，避免坐标空间混用。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from ..geometry import Rect


@dataclass(slots=True)
class Frame:
    image: np.ndarray  # BGR
    client_rect: Rect  # 该帧覆盖的客户区（屏幕坐标，物理像素）
    scale: float = 1.0  # 帧像素 / 客户区像素
    backend: str = ""
    ts: float = field(default_factory=time.monotonic)
    wall: datetime = field(default_factory=datetime.now)

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def mean(self) -> float:
        return float(self.image.mean()) if self.image.size else 0.0

    def is_black(self, threshold: float = 3.0) -> bool:
        return self.mean < threshold

    def client_to_frame(self, rect: Rect) -> Rect | None:
        """客户区矩形 -> 帧像素矩形（并裁剪到帧内）。"""
        s = self.scale
        mapped = Rect(
            round(rect.x * s),
            round(rect.y * s),
            max(1, round(rect.w * s)),
            max(1, round(rect.h * s)),
        )
        return mapped.clip(self.width, self.height)

    def crop(self, rect: Rect) -> np.ndarray:
        """按客户区坐标裁剪；越界时抛错而不是悄悄返回空图。"""
        r = self.client_to_frame(rect)
        if r is None:
            raise ValueError(f"ROI 完全在帧外: {rect} (frame={self.size}, scale={self.scale})")
        ys, xs = r.to_slices()
        return self.image[ys, xs]

    def crop_safe(self, rect: Rect) -> np.ndarray | None:
        r = self.client_to_frame(rect)
        if r is None:
            return None
        ys, xs = r.to_slices()
        return self.image[ys, xs]

    def point_to_client(self, x: int, y: int) -> tuple[float, float]:
        """帧像素坐标 -> 屏幕坐标（注意：x/y 必须是**帧**坐标，不是客户区坐标）。"""
        s = self.scale or 1.0
        return (self.client_rect.x + x / s, self.client_rect.y + y / s)

    def point_from_crop(self, rect: Rect, x: float, y: float) -> tuple[float, float]:
        """把「按客户区矩形裁出来的那张小图」里的像素坐标换算成屏幕坐标。

        裁剪时经过了 ``client_to_frame``（含降采样），这里必须走同一条映射，
        否则 4K 降采样（scale=0.5）会把点击点放大两倍、甚至点到屏幕外。
        """
        local = self.client_to_frame(rect)
        if local is None:
            s = self.scale or 1.0
            local = Rect(round(rect.x * s), round(rect.y * s), max(1, round(rect.w * s)), max(1, round(rect.h * s)))
        s = self.scale or 1.0
        return (self.client_rect.x + (local.x + x) / s, self.client_rect.y + (local.y + y) / s)

    def save(self, path: str | Path, quality: int | None = None) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        params: list[int] = []
        if quality is not None and p.suffix.lower() in {".jpg", ".jpeg"}:
            params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
        ok = cv2.imwrite(str(p), self.image, params)
        if not ok:
            raise OSError(f"写入失败: {p}")
        return p
