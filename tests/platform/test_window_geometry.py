from __future__ import annotations

import json
from pathlib import Path

from _window.geometry import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    MIN_HEIGHT,
    MIN_WIDTH,
    WindowGeometry,
    clamp_to_screens,
    load_geometry,
    save_geometry,
)


def test_load_missing_and_corrupted_geometry_falls_back_to_default(tmp_path: Path):
    missing = tmp_path / "missing.json"
    assert load_geometry(missing) == WindowGeometry(DEFAULT_WIDTH, DEFAULT_HEIGHT, None, None, False)

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{broken json", encoding="utf-8")
    assert load_geometry(corrupt) == WindowGeometry(DEFAULT_WIDTH, DEFAULT_HEIGHT, None, None, False)

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({"width": -10, "height": 0}), encoding="utf-8")
    assert load_geometry(invalid) == WindowGeometry(DEFAULT_WIDTH, DEFAULT_HEIGHT, None, None, False)


def test_save_and_reload_geometry_roundtrip_and_min_clamp(tmp_path: Path):
    target = tmp_path / "window_geometry.json"
    save_geometry(target, WindowGeometry(width=1440, height=900, x=120, y=80, maximized=True))
    loaded = load_geometry(target)
    assert loaded == WindowGeometry(width=1440, height=900, x=120, y=80, maximized=True)

    # 极小尺寸自动夹紧至最小安全尺寸
    save_geometry(target, WindowGeometry(width=200, height=100, x=50, y=50, maximized=False))
    loaded_min = load_geometry(target)
    assert loaded_min.width == MIN_WIDTH and loaded_min.height == MIN_HEIGHT


def test_clamp_to_screens_recovers_disconnected_external_monitor():
    primary = (0, 0, 1920, 1080)
    # 之前保存在右侧外接屏 x=2200，如今只剩主屏 → 自动移回主屏居中
    offscreen = WindowGeometry(width=1200, height=800, x=2200, y=100, maximized=False)
    clamped = clamp_to_screens(offscreen, [primary])
    assert clamped.width == 1200 and clamped.height == 800
    assert clamped.x == (1920 - 1200) // 2
    assert clamped.y == (1080 - 800) // 2

    # 在第二块屏幕内时保持原位置不变
    secondary = (1920, 0, 1920, 1080)
    kept = clamp_to_screens(offscreen, [primary, secondary])
    assert kept == offscreen
