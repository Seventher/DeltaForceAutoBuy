"""配置模型与加载：settings.yaml -> Settings（严格校验，防止配置错了还去点）。"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .layout import Layout, load_layout


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WindowCfg(_Strict):
    title_keywords: list[str] = ["Delta Force"]
    class_keywords: list[str] = []
    exclude_keywords: list[str] = []
    require_foreground: bool = True


class CaptureCfg(_Strict):
    backend: Literal["auto", "dxcam", "mss"] = "auto"
    monitor_index: int = 0
    downscale_width: int | None = None
    grab_timeout_ms: int = 200
    black_frame_mean: float = 3.0

    @field_validator("downscale_width")
    @classmethod
    def _check_downscale(cls, value: int | None) -> int | None:
        if value is not None and value < 320:
            raise ValueError("downscale_width 不能小于 320")
        return value


class SafetyCfg(_Strict):
    dry_run: bool = True
    stop_hotkey: str = "f12"
    marker_hotkey: str = "f9"
    # 底层点击方式，用 `sniper input-probe` 现场测定
    click_method: Literal["sendinput", "sendinput_long"] = "sendinput"
    click_budget: int = Field(default=400, gt=0)
    min_click_interval_ms: int = Field(default=250, ge=0)
    watchdog_seconds: float = Field(default=2.0, gt=0)
    aspect_range: tuple[float, float] = (1.70, 1.85)

    @field_validator("aspect_range")
    @classmethod
    def _check_aspect(cls, value: tuple[float, float]) -> tuple[float, float]:
        low, high = value
        if not 0 < low < high:
            raise ValueError(f"aspect_range 非法: {value}")
        return (low, high)


class LoggingCfg(_Strict):
    dir: Path = Path("logs")
    level: str = "INFO"
    rotation: str = "20 MB"
    retention: int = 20
    jsonl: bool = True


class LayoutsCfg(_Strict):
    dir: Path = Path("config/layouts")
    base_file: str = "_base.yaml"


class SnipeCfg(_Strict):
    """「点亮即点」的轮询参数。"""

    poll_hz: float = Field(default=20.0, ge=1, le=60)
    # 连续多少帧 READY 才允许点击（防过渡动画误判）
    confirm_frames: int = Field(default=2, ge=1, le=5)
    timeout_s: float = Field(default=90.0, gt=0)
    click_hold_ms: int = Field(default=140, ge=10, le=300)
    # 抓取时在按钮 ROI 四周额外留出的像素（保留上下文用于证据截图）
    capture_pad: int = Field(default=48, ge=0, le=200)
    # 红价=余额不足；置 false 时只记录不点击
    allow_red_price: bool = True
    # 连续多少帧检测到游戏失去前台就停止（抓屏抓的是屏幕，后台只会抓到别的窗口）
    foreground_grace_frames: int = Field(default=10, ge=1, le=120)


class BuyCfg(_Strict):
    """二级购买界面的处置参数。"""

    # 点击解锁后等待弹窗出现的上限
    dialog_open_timeout_ms: int = Field(default=1500, ge=100, le=10000)
    # 弹窗出现后的稳定观察时长（模态有淡入动画，需等画面静止再判定）
    settle_ms: int = Field(default=450, ge=0, le=5000)
    # 最短观察时长：即便画面很快静止，也至少等这么久
    settle_min_ms: int = Field(default=260, ge=0, le=2000)
    # 相邻帧平均灰度差小于该值即视为「画面静止」
    settle_diff: float = Field(default=1.2, ge=0.0, le=20.0)
    # 购买点击后观察结果的时长
    result_wait_ms: int = Field(default=2500, ge=200, le=30000)
    # 是否真的点购买（默认关闭：先人工核对识别无误再打开）
    allow_buy: bool = False
    max_buy_clicks: int = Field(default=2, ge=1, le=5)
    buy_hold_ms: int = Field(default=140, ge=10, le=300)

    # ---- 连点模式（倒计时到点后持续点击，直到窗口消失）----
    burst_enabled: bool = False
    # 倒计时剩余多少秒开始连点
    trigger_remaining_s: float = Field(default=1.0, ge=0.0, le=30.0)
    # 读倒计时的轮询频率（OCR 单次约 8ms）
    countdown_poll_hz: float = Field(default=4.0, ge=1.0, le=20.0)
    # 连点间隔下限/上限（毫秒）：随机取值，避免固定节奏
    burst_click_min_ms: int = Field(default=40, ge=10, le=2000)
    burst_click_max_ms: int = Field(default=110, ge=10, le=3000)
    # 连点时的按下时长（决定最高频率；用 input-probe --hold-sweep 测出最短可用值）
    burst_press_ms: int = Field(default=50, ge=10, le=300)
    # 连点期间安全层的最小点击间隔（毫秒）。普通模式仍是 safety.min_click_interval_ms
    burst_min_gap_ms: int = Field(default=30, ge=0, le=2000)
    # 连点次数与总时长上限（硬性安全阀）
    max_burst_clicks: int = Field(default=40, ge=1, le=200)
    max_burst_s: float = Field(default=15.0, ge=1.0, le=120.0)
    # 等待倒计时归零的最长时间
    burst_wait_s: float = Field(default=300.0, ge=5.0, le=3600.0)
    # 点击点随机偏移（像素，屏幕空间），让落点不完全一致
    point_jitter_px: int = Field(default=2, ge=0, le=12)


class LoopCfg(_Strict):
    """「抢完 → 刷新 → 再抢」的循环参数。"""

    # 最多执行多少轮；0 = 无限（只能靠 F12 / 手动结束）
    max_rounds: int = Field(default=0, ge=0, le=100000)
    # 连续多少轮等不到可购买按钮就退避休息（不会退出循环）
    max_idle_rounds: int = Field(default=3, ge=1, le=20)
    # 连续空轮后的退避时长
    idle_sleep_ms: int = Field(default=1500, ge=0, le=60000)
    # 点刷新后等待列表恢复的最长时间
    refresh_wait_ms: int = Field(default=3000, ge=300, le=15000)
    # 二级窗口消失后，延迟多久再点刷新（给界面完成收起动画的时间）
    refresh_delay_ms: int = Field(default=1000, ge=0, le=10000)
    # 点刷新后的按下时长
    refresh_hold_ms: int = Field(default=140, ge=10, le=300)
    # 列表「稳定」判据：连续多少帧完全相同
    stable_frames: int = Field(default=2, ge=1, le=10)

    # ---- 自愈 ----
    # 余额不足时点「取消」关掉横幅（绝不会点「充值」）
    recover_no_balance: bool = True
    # 二级窗口卡住时用 Esc 关闭
    recover_close_dialog: bool = True
    # 异常后退避时长（指数增长到上限）
    error_backoff_ms: int = Field(default=500, ge=0, le=60000)
    error_backoff_max_ms: int = Field(default=5000, ge=100, le=120000)
    # 每轮开始时重置点击预算（否则长时间运行会被预算提前掐断）
    reset_budget_each_round: bool = True
    # 全局点击上限：0 = 不限
    max_total_clicks: int = Field(default=0, ge=0)


class Settings(_Strict):
    window: WindowCfg = WindowCfg()
    capture: CaptureCfg = CaptureCfg()
    safety: SafetyCfg = SafetyCfg()
    logging: LoggingCfg = LoggingCfg()
    layouts: LayoutsCfg = LayoutsCfg()
    snipe: SnipeCfg = SnipeCfg()
    buy: BuyCfg = BuyCfg()
    loop: LoopCfg = LoopCfg()

    # 项目根目录（settings.yaml 的上级目录的上级），不参与序列化
    root: Path = Field(default=Path("."), exclude=True)

    @property
    def layout_dir(self) -> Path:
        return (self.root / self.layouts.dir).resolve()

    @property
    def log_dir(self) -> Path:
        return (self.root / self.logging.dir).resolve()

    @property
    def recordings_dir(self) -> Path:
        return (self.root / "recordings").resolve()

    def base_layout_path(self) -> Path:
        return self.layout_dir / self.layouts.base_file

    def load_base_layout(self) -> Layout:
        return load_layout(self.base_layout_path())

    def load_layout_for(self, size: tuple[int, int]) -> Layout:
        """优先用与客户区尺寸同名的标定布局，否则把基础布局等比缩放使用。"""
        w, h = size
        override = self.layout_dir / f"{w}x{h}.yaml"
        if override.is_file():
            return load_layout(override)
        return self.load_base_layout()

    def layout_source(self, size: tuple[int, int]) -> Path:
        w, h = size
        override = self.layout_dir / f"{w}x{h}.yaml"
        return override if override.is_file() else self.base_layout_path()

    @classmethod
    def load(cls, path: str | Path = "config/settings.yaml") -> "Settings":
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"配置文件不存在: {p.resolve()}")
        with p.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        root = p.resolve().parent.parent
        return cls(root=root, **data)
