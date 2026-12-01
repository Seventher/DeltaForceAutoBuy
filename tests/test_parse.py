"""倒计时文本解析的单测（纯函数，不依赖 OCR 引擎）。"""

from __future__ import annotations

import pytest

from auction_sniper.vision.parse import (
    is_unlock_hint,
    looks_like_countdown,
    normalize,
    parse_duration_seconds,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("剩余：23小时29分", 23 * 3600 + 29 * 60),
        ("剩余：2天23小时", 2 * 86400 + 23 * 3600),
        ("剩余: 1天2小时3分4秒", 86400 + 2 * 3600 + 3 * 60 + 4),
        ("1分40秒后解锁购买", 100),
        ("0分3秒后解锁购买", 3),
        ("0分4秒后解锁购买", 4),
        ("12秒", 12),
        ("0秒", 0),
        ("1分0秒", 60),
        ("剩余：0小时0分1秒", 1),
    ],
)
def test_parse_valid(text, expected):
    assert parse_duration_seconds(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    "text",
    ["剩余：", "", "外观购买", "成色 A(0.592492)", "12345", "取消", "充值"],
)
def test_parse_invalid_returns_none(text):
    assert parse_duration_seconds(text) is None


def test_parse_tolerates_ocr_noise():
    # 全角数字、OCR 误识（份/砂/O/l）
    assert parse_duration_seconds("剩余：２３小时２９分") == 23 * 3600 + 29 * 60
    assert parse_duration_seconds("0份3砂后解锁购买") == 3
    assert parse_duration_seconds("O分3秒") == 3


def test_normalize_strips_spaces_and_fixes_chars():
    assert normalize("剩余： 23小时 29分") == "剩余:23小时29分"
    assert normalize("0份3砂") == "0分3秒"


def test_is_unlock_hint():
    assert is_unlock_hint("1分40秒后解锁购买")
    assert not is_unlock_hint("剩余：23小时29分")


def test_looks_like_countdown_rejects_noise():
    assert looks_like_countdown("剩余：23小时29分")
    assert looks_like_countdown("1分40秒后解锁购买")
    assert not looks_like_countdown("外观购买")
    assert not looks_like_countdown("23小时29分")  # 没有「剩余/后解锁」等上下文，要求谨慎
