"""布局模型：ROI 表 + 商品卡网格，负责参考坐标系到实际客户区的映射。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .geometry import Rect, rect_from_sequence

GridOffset = tuple[int, int, int, int]


class GridCfg(BaseModel):
    """商品卡网格。name/quality 相对卡片左上角，price/lock 相对卡片右边。

    之所以让 price/lock 贴右边，是因为价格与徽标在卡片内是右对齐的，
    换分辨率后右对齐比左对齐更稳定。
    """

    model_config = ConfigDict(extra="forbid")

    columns: list[int] = Field(min_length=1)
    rows: list[int] = Field(min_length=1)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    name: GridOffset = (6, 4, 220, 16)
    quality: GridOffset = (6, 122, 80, 20)
    price: GridOffset = (110, 112, 105, 22)
    lock: GridOffset = (34, -10, 26, 24)

    @field_validator("columns", "rows")
    @classmethod
    def _sorted_unique(cls, value: list[int]) -> list[int]:
        if value != sorted(value):
            raise ValueError("columns/rows 必须升序排列")
        return value


@dataclass(frozen=True, slots=True)
class Card:
    """一张商品卡及其内部子区域，坐标均为客户区空间。"""

    index: int
    row: int
    col: int
    card: Rect
    name: Rect
    quality: Rect
    price: Rect
    lock: Rect


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "base"
    reference_size: tuple[int, int]
    rois: dict[str, list[int]]
    grid: GridCfg | None = None

    @field_validator("reference_size")
    @classmethod
    def _check_reference(cls, value: tuple[int, int]) -> tuple[int, int]:
        w, h = value
        if w <= 0 or h <= 0:
            raise ValueError(f"reference_size 非法: {value}")
        return (w, h)

    @field_validator("rois")
    @classmethod
    def _check_rois(cls, value: dict[str, list[int]]) -> dict[str, list[int]]:
        for name, rect in value.items():
            rect_from_sequence(rect, where=f"rois.{name}")
        return value

    # ---- 参考空间 ----
    def roi_ref(self, name: str) -> Rect:
        try:
            return rect_from_sequence(self.rois[name], where=f"rois.{name}")
        except KeyError as exc:
            raise KeyError(f"布局 {self.name} 中没有 ROI: {name}") from exc

    def card_ref(self) -> list[Rect]:
        if self.grid is None:
            return []
        g = self.grid
        cards: list[Rect] = []
        for row_y in g.rows:
            for col_x in g.columns:
                cards.append(Rect(col_x, row_y, g.width, g.height))
        return cards

    # ---- 映射到客户区 ----
    @property
    def ref_w(self) -> int:
        return self.reference_size[0]

    @property
    def ref_h(self) -> int:
        return self.reference_size[1]

    def resolve(self, name: str, width: int, height: int) -> Rect:
        return self.roi_ref(name).map_to(self.ref_w, self.ref_h, width, height)

    def resolve_all(self, width: int, height: int) -> dict[str, Rect]:
        return {name: self.resolve(name, width, height) for name in self.rois}

    def cards(self, width: int, height: int) -> list[Card]:
        """返回当前客户区尺寸下所有可见卡片（含内部子区域）。"""
        if self.grid is None:
            return []
        g = self.grid
        sx = width / self.ref_w
        sy = height / self.ref_h
        out: list[Card] = []
        index = 0
        for row, row_y in enumerate(g.rows):
            for col, col_x in enumerate(g.columns):
                card = Rect(col_x, row_y, g.width, g.height).map_to(
                    self.ref_w, self.ref_h, width, height
                )
                name_off = self._scale_offset(g.name, sx, sy)
                quality_off = self._scale_offset(g.quality, sx, sy)
                price_off = self._scale_offset(g.price, sx, sy)
                lock_off = self._scale_offset(g.lock, sx, sy)
                out.append(
                    Card(
                        index=index,
                        row=row,
                        col=col,
                        card=card,
                        name=Rect(card.x + name_off[0], card.y + name_off[1], name_off[2], name_off[3]),
                        quality=Rect(card.x + quality_off[0], card.y + quality_off[1], quality_off[2], quality_off[3]),
                        price=Rect(card.right - price_off[0], card.y + price_off[1], price_off[2], price_off[3]),
                        lock=Rect(card.right - lock_off[0], card.y + lock_off[1], lock_off[2], lock_off[3]),
                    )
                )
                index += 1
        return out

    @staticmethod
    def _scale_offset(offset: GridOffset, sx: float, sy: float) -> GridOffset:
        dx, dy, w, h = offset
        return (round(dx * sx), round(dy * sy), max(1, round(w * sx)), max(1, round(h * sy)))

    def bounds_warnings(self, width: int, height: int) -> list[str]:
        """检查 ROI 是否越界；越界多为布局与分辨率不匹配。"""
        warnings: list[str] = []
        for name, rect in self.resolve_all(width, height).items():
            clipped = rect.clip(width, height)
            if clipped is None:
                warnings.append(f"{name} 完全越界: {rect}")
            elif clipped != rect:
                warnings.append(f"{name} 部分越界: {rect} -> {clipped}")
        return warnings


def load_layout(path: Path) -> Layout:
    if not path.is_file():
        raise FileNotFoundError(f"布局文件不存在: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if "reference_size" not in data:
        raise ValueError(f"{path} 缺少 reference_size")
    data["reference_size"] = tuple(data["reference_size"])
    return Layout(**data)


def save_layout(layout: Layout, path: Path) -> None:
    payload = {
        "name": layout.name,
        "reference_size": list(layout.reference_size),
        "rois": {k: list(v) for k, v in layout.rois.items()},
    }
    if layout.grid is not None:
        g = layout.grid
        payload["grid"] = {
            "columns": list(g.columns),
            "rows": list(g.rows),
            "width": g.width,
            "height": g.height,
            "name": list(g.name),
            "quality": list(g.quality),
            "price": list(g.price),
            "lock": list(g.lock),
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(payload, fh, allow_unicode=True, sort_keys=False, default_flow_style=None)
