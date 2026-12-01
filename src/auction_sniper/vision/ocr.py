"""OCR 封装（RapidOCR / PP-OCRv4 ONNX）。

只用于读倒计时这类**已知是单行文字**的小区域，因此跳过文本检测（``use_det=False``）：
实测 ``det+rec`` 约 190ms，``rec only`` 仅 **8ms**，足够 4~5Hz 轮询。

OCR 是可选依赖：没装时 ``available`` 为 False，调用方回退到「按钮点亮即点」。
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from loguru import logger

_TARGET_H = 48
_MAX_W = 1200


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    score: float

    @property
    def ok(self) -> bool:
        return bool(self.text) and self.score >= 0.3


class OcrEngine:
    """懒加载的单例式封装。"""

    def __init__(self) -> None:
        self._engine = None
        self._failed = False

    @property
    def available(self) -> bool:
        if self._engine is not None:
            return True
        if self._failed:
            return False
        try:
            from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415

            self._engine = RapidOCR()
            logger.bind(scope="ocr").info("OCR 引擎已加载 (RapidOCR)")
            return True
        except Exception as exc:  # 依赖缺失或模型损坏
            self._failed = True
            logger.bind(scope="ocr").warning(f"OCR 不可用（倒计时识别将关闭）: {exc}")
            return False

    @staticmethod
    def _prepare(bgr: np.ndarray) -> np.ndarray:
        """统一到固定高度并转灰度，兼顾 4K 与 1365 宽度下的识别率。"""
        h, w = bgr.shape[:2]
        scale = _TARGET_H / max(1, h)
        new_w = min(_MAX_W, max(1, round(w * scale)))
        resized = cv2.resize(bgr, (new_w, _TARGET_H), interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    def read_line(self, bgr: np.ndarray) -> OcrLine | None:
        """读取单行文字；失败或不可用返回 None。"""
        if bgr is None or bgr.size == 0:
            return None
        if not self.available:
            return None
        assert self._engine is not None
        try:
            result, _ = self._engine(self._prepare(bgr), use_det=False, use_cls=False)
        except Exception as exc:
            logger.bind(scope="ocr").warning(f"OCR 识别异常: {exc}")
            return None
        if not result:
            return None
        # rec-only 输出形如 [["剩余： 23小时29分", 0.95]]
        first = result[0]
        text, score = (first[0], first[1]) if len(first) >= 2 else (str(first), 0.0)
        return OcrLine(text=str(text).strip(), score=float(score))


_SHARED: OcrEngine | None = None


def shared_engine() -> OcrEngine:
    global _SHARED
    if _SHARED is None:
        _SHARED = OcrEngine()
    return _SHARED
