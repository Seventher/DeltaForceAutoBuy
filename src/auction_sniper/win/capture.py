"""抓屏后端：dxcam（Desktop Duplication，快）优先，mss 兜底。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np
from loguru import logger

from ..config import CaptureCfg
from ..geometry import Rect
from ..vision.frame import Frame
from .dpi import primary_screen_size


class CaptureError(RuntimeError):
    pass


@dataclass
class CaptureStats:
    frames: int = 0
    total_s: float = 0.0
    last_s: float = 0.0
    none_frames: int = 0
    samples: list[float] = field(default_factory=list)

    def add(self, elapsed: float) -> None:
        self.frames += 1
        self.total_s += elapsed
        self.last_s = elapsed
        if len(self.samples) < 600:
            self.samples.append(elapsed)

    @property
    def mean_ms(self) -> float:
        return (self.total_s / self.frames * 1000.0) if self.frames else 0.0

    @property
    def p95_ms(self) -> float:
        if not self.samples:
            return 0.0
        ordered = sorted(self.samples)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] * 1000.0


class FrameSource:
    """按需抓取屏幕/窗口客户区。

    抓屏结果永远是**物理像素**；``downscale_width`` 只影响识别用的图，
    Frame.scale 会记录缩放比，ROI 仍用客户区坐标表达。
    """

    def __init__(self, cfg: CaptureCfg) -> None:
        self.cfg = cfg
        self.backend = ""
        self.stats = CaptureStats()
        self._dx = None
        self._sct = None
        self._open()

    # ---- 生命周期 ----
    def _open(self) -> None:
        wanted = self.cfg.backend
        errors: list[str] = []
        if wanted in ("auto", "dxcam"):
            if self._try_dxcam():
                return
            errors.append("dxcam 不可用")
        if wanted in ("auto", "mss"):
            if self._try_mss():
                return
            errors.append("mss 不可用")
        raise CaptureError("没有可用的抓屏后端: " + "; ".join(errors))

    def _try_dxcam(self) -> bool:
        try:
            import dxcam  # noqa: PLC0415
        except Exception as exc:
            logger.bind(scope="capture").debug(f"dxcam 导入失败: {exc}")
            return False
        try:
            self._dx = dxcam.create(output_idx=self.cfg.monitor_index, output_color="BGR")
            if self._dx is None:
                return False
            self.backend = "dxcam"
            logger.bind(scope="capture").info("抓屏后端: dxcam")
            return True
        except Exception as exc:
            logger.bind(scope="capture").warning(f"dxcam 初始化失败: {exc}")
            self._dx = None
            return False

    def _try_mss(self) -> bool:
        try:
            import mss  # noqa: PLC0415
        except Exception as exc:
            logger.bind(scope="capture").debug(f"mss 导入失败: {exc}")
            return False
        try:
            self._sct = mss.mss()
            self.backend = "mss"
            logger.bind(scope="capture").info("抓屏后端: mss")
            return True
        except Exception as exc:
            logger.bind(scope="capture").warning(f"mss 初始化失败: {exc}")
            return False

    def close(self) -> None:
        if self._dx is not None:
            try:
                self._dx.release()
            except Exception:
                pass
            self._dx = None
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    # ---- 抓取 ----
    def _grab_raw(self, region: Rect) -> np.ndarray:
        if self.backend == "dxcam":
            return self._grab_dxcam(region)
        if self.backend == "mss":
            return self._grab_mss(region)
        raise CaptureError("抓屏后端未初始化")

    def _grab_dxcam(self, region: Rect) -> np.ndarray:
        assert self._dx is not None
        box = (region.x, region.y, region.right, region.bottom)
        deadline = time.monotonic() + self.cfg.grab_timeout_ms / 1000.0
        while True:
            img = self._dx.grab(region=box)
            if img is not None and img.size:
                return img
            self.stats.none_frames += 1
            if time.monotonic() >= deadline:
                raise CaptureError("dxcam 在超时内没有返回新帧（独占全屏或 GPU 重置时可能出现）")
            time.sleep(0.002)

    def _grab_mss(self, region: Rect) -> np.ndarray:
        assert self._sct is not None
        shot = self._sct.grab(
            {"left": region.x, "top": region.y, "width": region.w, "height": region.h}
        )
        # mss 返回 BGRA
        return np.asarray(shot)[:, :, :3].copy()

    def discard_stale(self, rect: Rect, times: int = 2, downscale_width: int | None = None) -> Frame:
        """丢弃若干帧后再返回：窗口刚被置前/刚切换界面时，Dubplication 会给到过期帧。"""
        frame = None
        for _ in range(max(1, times)):
            frame = self.grab(rect, downscale_width=downscale_width)
        assert frame is not None
        return frame

    def grab(self, client_rect: Rect, *, downscale_width: int | None = None) -> Frame:
        """抓取客户区。

        ``downscale_width``: ``None`` = 用配置里的识别宽度；``0`` = 不降采样（原始像素）。
        """
        screen_w, screen_h = primary_screen_size()
        region = client_rect.clip(screen_w, screen_h) if screen_w and screen_h else client_rect
        if region is None:
            raise CaptureError(f"客户区完全在屏幕外: {client_rect}")
        t0 = time.perf_counter()
        img = self._grab_raw(region)
        elapsed = time.perf_counter() - t0

        scale = 1.0
        if downscale_width == 0:
            target_w = None
        elif downscale_width is not None:
            target_w = downscale_width
        else:
            target_w = self.cfg.downscale_width
        if target_w and img.shape[1] > target_w:
            ratio = target_w / img.shape[1]
            img = cv2.resize(
                img,
                (target_w, max(1, round(img.shape[0] * ratio))),
                interpolation=cv2.INTER_AREA,
            )
            scale = img.shape[1] / region.w

        self.stats.add(elapsed)
        return Frame(
            image=img,
            client_rect=region,
            scale=scale,
            backend=self.backend,
        )
