# -*- coding: utf-8 -*-
"""氛围光晕的适用样式（2026-12-02 报障「mini 版周围有红晕」）

玻璃条几乎占满窗口，整窗铺开的主色径向渐变在卡片边上就是一整圈红边（卡片
本体还是半透明的，光晕还会透进来染色）。所以卡片型样式不画光晕，只有黑胶
那圈小圆盘的四周留得住光；托盘菜单里该项也跟着样式置灰，不做失灵的开关。
"""
import inspect

import pytest
from PySide6.QtWidgets import QApplication

import lyrics_overlay


@pytest.fixture(scope="module", autouse=True)
def _app():
    yield QApplication.instance() or QApplication([])


@pytest.mark.parametrize("style,usable", [
    ("glass", False), ("ios", False), ("spotify", False), ("vinyl", True),
])
def test_glow_usable_per_style(style, usable):
    ov = lyrics_overlay.LyricOverlay.__new__(lyrics_overlay.LyricOverlay)
    ov.style_mode = style
    assert ov.glow_usable() is usable


@pytest.mark.parametrize("paint,draws", [
    ("_paint_glass", False), ("_paint_ios", False),
    ("_paint_spotify", False), ("_paint_vinyl", True),
])
def test_paint_calls_glow_only_on_vinyl(paint, draws):
    src = inspect.getsource(getattr(lyrics_overlay.LyricOverlay, paint))
    assert ("_paint_glow(" in src) is draws


def test_glow_clips_out_card_body():
    """光晕必须裁掉卡片本体：否则半透明卡片被主色染色，看着像红晕透进卡里。"""
    src = inspect.getsource(lyrics_overlay.LyricOverlay._paint_glow)
    assert "subtracted" in src and "setClipPath" in src
