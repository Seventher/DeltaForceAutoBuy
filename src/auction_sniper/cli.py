"""命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from loguru import logger

from .commands import (
    calibrate,
    capture_test,
    click_test,
    doctor,
    input_probe,
    ocr_check,
    overlay,
    record,
    snipe_flow,
    snipe_once,
    version,
    windows,
)

COMMANDS = (
    version,
    doctor,
    windows,
    capture_test,
    overlay,
    calibrate,
    record,
    click_test,
    input_probe,
    ocr_check,
    snipe_once,
    snipe_flow,
)


def default_settings_path() -> str:
    """配置默认路径：优先当前目录，其次包所在项目的 config/settings.yaml。

    这样无论从哪个目录调用 ``sniper`` 都能找到配置。
    """
    cwd_candidate = Path("config/settings.yaml")
    if cwd_candidate.is_file():
        return str(cwd_candidate)
    root = Path(__file__).resolve().parents[2]  # src/auction_sniper/cli.py -> 项目根
    fallback = root / "config" / "settings.yaml"
    return str(fallback if fallback.is_file() else cwd_candidate)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sniper",
        description="三角洲行动 交易行自动化 —— P0 工具集（抓屏/标定/可视化/录制/点击回显）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for module in COMMANDS:
        module.add_parser(sub)
    for sp in sub.choices.values():
        sp.add_argument(
            "--settings",
            default=default_settings_path(),
            help="配置文件路径（默认自动定位 config/settings.yaml）",
        )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    except FileNotFoundError as exc:
        print(f"[配置错误] {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底
        logger.bind(scope="cli").opt(exception=True).error(f"{type(exc).__name__}: {exc}")
        print(f"[错误] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
