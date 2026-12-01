import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

REFERENCE_DIR = ROOT / "assets" / "reference"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def settings(project_root: Path):
    from auction_sniper.config import Settings

    return Settings.load(project_root / "config" / "settings.yaml")


@pytest.fixture(scope="session")
def base_layout(settings):
    return settings.load_base_layout()


def _load_image(name: str):
    import cv2
    import numpy as np

    path = REFERENCE_DIR / name
    if not path.is_file():
        pytest.skip(f"缺少参考图 {path}")
    data = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        pytest.skip(f"无法解码 {path}")
    return img


@pytest.fixture(scope="session")
def image_locked():
    return _load_image("list_locked_1365x768.png")


@pytest.fixture(scope="session")
def image_unlocked():
    return _load_image("list_unlocked_1365x768.png")


@pytest.fixture(scope="session")
def image_dialog():
    return _load_image("buy_dialog_1365x768.png")


@pytest.fixture(scope="session")
def image_red_price():
    return _load_image("list_red_price_1365x768.png")


@pytest.fixture(scope="session")
def image_balance():
    """余额不足横幅（「您当前的三角币不足，是否前往充值?」）。"""
    return _load_image("balance_banner_1365x768.png")
