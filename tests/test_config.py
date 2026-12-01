from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from auction_sniper.config import Settings


def test_settings_loads_project_config(settings):
    assert settings.safety.dry_run is True
    assert settings.capture.backend == "auto"
    assert settings.layout_dir.name == "layouts"
    assert settings.base_layout_path().is_file()


def test_unknown_field_rejected(tmp_path: Path):
    cfg = tmp_path / "config" / "settings.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("safety:\n  dry_run: true\n  typo_field: 1\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Settings.load(cfg)


def test_bad_aspect_range_rejected(tmp_path: Path):
    cfg = tmp_path / "config" / "settings.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("safety:\n  aspect_range: [2.0, 1.0]\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Settings.load(cfg)


def _make_project(tmp_path: Path, override_size: str | None = None) -> Path:
    from auction_sniper.layout import Layout, save_layout

    root = tmp_path / "proj"
    (root / "config" / "layouts").mkdir(parents=True)
    (root / "config" / "settings.yaml").write_text("safety:\n  dry_run: true\n", encoding="utf-8")
    base = Layout(name="base", reference_size=(100, 100), rois={"btn_action": [10, 10, 20, 10]})
    save_layout(base, root / "config" / "layouts" / "_base.yaml")
    if override_size:
        w, h = (int(v) for v in override_size.split("x"))
        other = Layout(
            name=override_size,
            reference_size=(w, h),
            rois={"btn_action": [10, 20, 30, 40]},
        )
        save_layout(other, root / "config" / "layouts" / f"{override_size}.yaml")
    return root


def test_layout_for_size_falls_back_to_base(tmp_path: Path):
    root = _make_project(tmp_path)
    settings = Settings.load(root / "config" / "settings.yaml")
    layout = settings.load_layout_for((100, 100))
    assert layout.name == "base"
    assert settings.layout_source((100, 100)).name == "_base.yaml"


def test_layout_for_size_prefers_override(tmp_path: Path):
    root = _make_project(tmp_path, override_size="200x100")
    settings = Settings.load(root / "config" / "settings.yaml")
    layout = settings.load_layout_for((200, 100))
    assert layout.name == "200x100"
    assert layout.roi_ref("btn_action").w == 30


def test_saved_layout_roundtrip(tmp_path: Path):
    from auction_sniper.layout import Layout, load_layout, save_layout

    layout = Layout(name="t", reference_size=(10, 10), rois={"a": [1, 2, 3, 4]})
    path = tmp_path / "l.yaml"
    save_layout(layout, path)
    again = load_layout(path)
    assert again.roi_ref("a").tuple() == (1, 2, 3, 4)
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["reference_size"] == [10, 10]
