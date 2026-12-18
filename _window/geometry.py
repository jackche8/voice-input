"""主窗口几何状态持久化（宽、高、坐标、最大化）与多屏可见区边界校验。

单一权威数据源：`<config_root>/window_geometry.json`（经 `_atomic_file.atomic_write_bytes` 原子写入）。
Windows / macOS（pywebview）与 Linux（WebKit2GTK）共用本模块，彻底消除硬编码 1180×820。
"""
from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from _atomic_file import atomic_write_bytes

DEFAULT_WIDTH = 1180
DEFAULT_HEIGHT = 820
MIN_WIDTH = 640
MIN_HEIGHT = 480
_MIN_VISIBLE_W = 120
_MIN_VISIBLE_H = 48


@dataclass(frozen=True)
class WindowGeometry:
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    x: int | None = None
    y: int | None = None
    maximized: bool = False


def _to_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    return None


def normalize_geometry(geom: WindowGeometry) -> WindowGeometry:
    width = max(MIN_WIDTH, int(geom.width))
    height = max(MIN_HEIGHT, int(geom.height))
    x = None if geom.x is None else int(geom.x)
    y = None if geom.y is None else int(geom.y)
    if x is None or y is None:
        x, y = None, None
    return WindowGeometry(width=width, height=height, x=x, y=y, maximized=bool(geom.maximized))


def load_geometry(path: Path | str | None) -> WindowGeometry:
    """读取上次保存的窗口几何状态；文件缺失或损坏时安全回落默认 1180×820（不阻塞开窗）。"""
    if not path:
        return WindowGeometry()
    file_path = Path(path)
    if not file_path.is_file():
        return WindowGeometry()
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("根节点必须是 JSON 对象")
        width = _to_int(raw.get("width"))
        height = _to_int(raw.get("height"))
        if width is None or height is None or width <= 0 or height <= 0:
            raise ValueError(f"宽高非法: width={raw.get('width')!r}, height={raw.get('height')!r}")
        x = _to_int(raw.get("x"))
        y = _to_int(raw.get("y"))
        maximized = bool(raw.get("maximized", False))
        return normalize_geometry(WindowGeometry(width=width, height=height, x=x, y=y, maximized=maximized))
    except Exception as exc:
        print(f"[window] 读取窗口尺寸配置失败，已回落默认尺寸：{exc}", file=sys.stderr, flush=True)
        return WindowGeometry()


def save_geometry(path: Path | str | None, geom: WindowGeometry) -> None:
    """原子保存窗口几何状态；异常仅写 stderr，不影响窗口关闭。"""
    if not path:
        return
    normalized = normalize_geometry(geom)
    payload = {
        "width": normalized.width,
        "height": normalized.height,
        "x": normalized.x,
        "y": normalized.y,
        "maximized": normalized.maximized,
    }
    try:
        data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        atomic_write_bytes(Path(path), data, 0o600)
    except Exception as exc:
        print(f"[window] 保存窗口尺寸失败：{exc}", file=sys.stderr, flush=True)


def clamp_to_screens(
    geom: WindowGeometry,
    screens: Sequence[tuple[int, int, int, int]],
) -> WindowGeometry:
    """校验窗口是否在当前任意显示器可见工作区内；拔掉外接屏导致越界时自动夹紧回主屏。

    `screens` 每项为 `(sx, sy, sw, sh)`，首项视为主屏。
    """
    norm = normalize_geometry(geom)
    valid_screens = [(int(sx), int(sy), int(sw), int(sh)) for sx, sy, sw, sh in screens if sw > 0 and sh > 0]
    if not valid_screens:
        return norm

    primary_x, primary_y, primary_w, primary_h = valid_screens[0]
    width = min(norm.width, max(MIN_WIDTH, primary_w)) if norm.x is None else norm.width
    height = min(norm.height, max(MIN_HEIGHT, primary_h)) if norm.y is None else norm.height

    if norm.x is None or norm.y is None:
        return WindowGeometry(width=width, height=height, x=None, y=None, maximized=norm.maximized)

    wx, wy = norm.x, norm.y
    # 检查窗口顶部标题栏区域是否与任一屏幕有足够交集
    for sx, sy, sw, sh in valid_screens:
        inter_w = min(wx + width, sx + sw) - max(wx, sx)
        inter_h = min(wy + min(height, 120), sy + sh) - max(wy, sy)
        if inter_w >= min(_MIN_VISIBLE_W, width) and inter_h >= min(_MIN_VISIBLE_H, height) and wy >= sy - 16:
            clamped_w = min(width, max(MIN_WIDTH, sw))
            clamped_h = min(height, max(MIN_HEIGHT, sh))
            return WindowGeometry(width=clamped_w, height=clamped_h, x=wx, y=wy, maximized=norm.maximized)

    # 已脱离所有当前屏幕（例如外接显示器已断开）：夹紧宽高并移回主屏居中
    clamped_w = min(width, max(MIN_WIDTH, primary_w))
    clamped_h = min(height, max(MIN_HEIGHT, primary_h))
    cx = primary_x + max(0, (primary_w - clamped_w) // 2)
    cy = primary_y + max(0, (primary_h - clamped_h) // 2)
    return WindowGeometry(width=clamped_w, height=clamped_h, x=cx, y=cy, maximized=norm.maximized)


__all__ = [
    "DEFAULT_HEIGHT",
    "DEFAULT_WIDTH",
    "MIN_HEIGHT",
    "MIN_WIDTH",
    "WindowGeometry",
    "clamp_to_screens",
    "load_geometry",
    "normalize_geometry",
    "save_geometry",
]
