"""loguru 日志：控制台 + 轮转文本日志 + 可选 JSONL（便于事后按时间轴复盘）。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from loguru import logger

from .config import LoggingCfg

_CONSOLE_FMT = (
    "<green>{time:HH:mm:ss.SSS}</green> | <level>{level: <7}</level> | "
    "<cyan>{extra[scope]: <10}</cyan> | <level>{message}</level>"
)


def setup_logging(cfg: LoggingCfg, log_dir: Path, run_id: str | None = None) -> str:
    """初始化日志，返回 run_id。重复调用会重置 sink。"""
    run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir.mkdir(parents=True, exist_ok=True)

    logger.remove()
    logger.configure(extra={"scope": "app"})
    logger.add(
        sys.stderr,
        level=cfg.level.upper(),
        format=_CONSOLE_FMT,
        colorize=True,
        backtrace=False,
        diagnose=False,
    )
    text_path = log_dir / f"{run_id}.log"
    logger.add(
        text_path,
        level="DEBUG",
        rotation=cfg.rotation,
        retention=cfg.retention,
        encoding="utf-8",
        enqueue=False,
        backtrace=False,
        diagnose=False,
    )
    if cfg.jsonl:
        logger.add(
            log_dir / f"{run_id}.jsonl",
            level="DEBUG",
            serialize=True,
            rotation=cfg.rotation,
            retention=cfg.retention,
            encoding="utf-8",
            enqueue=False,
        )
    logger.bind(scope="app").info(f"日志已启动 run_id={run_id} -> {text_path}")
    return run_id


def get_logger(scope: str):
    return logger.bind(scope=scope)
