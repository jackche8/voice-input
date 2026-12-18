from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from _contracts import OcrTextBlock, OcrTextLine
from _ui_desktop import theme
from _ui_desktop.inplace_layout import block_font_px, layout_ocr_block, layout_translated_block


@pytest.fixture(scope="module", autouse=True)
def _qt_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.mark.parametrize("symbol_text", ["---", "...", "===", "___", "~~~", "."])
def test_block_font_px_does_not_explode_on_short_symbol_lines(symbol_text: str):
    """矮符号/标点行（如 ---、...、=、_）墨迹极矮时，字号不得爆炸，必须受行框高度上限约束。"""
    block = OcrTextBlock(
        bbox=(10, 10, 120, 20),
        lines=[OcrTextLine(bbox=(10, 10, 120, 20), text=symbol_text)],
        ocr_text=symbol_text,
        translated_text=symbol_text,
    )
    layout = layout_ocr_block(block)
    assert len(layout.rows) == 1
    max_allowed = round(20 * theme.OCR_MAX_FONT_HEIGHT_RATIO)
    assert theme.OCR_MIN_FONT_PX <= layout.rows[0].font_px <= max_allowed


def test_block_font_px_mixed_normal_and_symbol_lines_uses_normal_line_scale():
    """正常文字行与矮符号行混在同一块时，由正常行主导字号，不会被符号行拉爆。"""
    block = OcrTextBlock(
        bbox=(10, 10, 160, 48),
        lines=[
            OcrTextLine(bbox=(10, 10, 140, 18), text="Hello World"),
            OcrTextLine(bbox=(10, 34, 100, 18), text="---"),
        ],
        ocr_text="Hello World\n---",
        translated_text="你好世界\n---",
    )
    layout = layout_translated_block(block)
    assert len(layout.rows) == 2
    max_allowed = round(18 * theme.OCR_MAX_FONT_HEIGHT_RATIO)
    for row in layout.rows:
        assert theme.OCR_MIN_FONT_PX <= row.font_px <= max_allowed
