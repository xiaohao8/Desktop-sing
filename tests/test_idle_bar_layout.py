# -*- coding: utf-8 -*-
"""待机态（无播放会话）玻璃胶囊排版回归。

2026-12-16 用户截图「显示异常」：待机态玻璃胶囊左侧画了封面占位方块，但
`_paint_waiting` 仍把标题/副标题 AlignCenter 在整条胶囊上 → 标题压到封面上、
双语副标题两头被裁；且宽度固定 _px(330) 根本装不下副标题（实测 298px 文本 +
封面位只剩 208px）。另外字号放大到 1.3× 时两行矩形写死偏移会互相压住。

这里锁住：
1. 胶囊宽度按待机文案实测，且封面位 + 内边距 + 文案在几何上放得下；
2. 文字区起点在封面右侧（不再与封面占位重叠）；
3. 字号缩放 1.3× 仍成立（不靠写死常量）；
4. show_cover=False 时不预留封面位、文字区从内边距起排；
5. 纵向两行文字块高度不超过胶囊高度（不互相压）。
"""
import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

import lyrics_overlay as L
from ui.lyric_geometry import COVER, GAP, PAD_L, PAD_R


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setQuitOnLastWindowClosed(False)
    L._load_fonts()
    return a


def _idle_glass(app, cover=True, font_scale=1.0):
    L.set_ui_lang("zh-CN")
    o = L.LyricOverlay(L.MediaWatcher())
    o.set_style_mode("glass")
    o.song = None
    o.show_cover = cover
    o.font_scale = font_scale
    o._ctrl_t = 0.0
    o._ctrl_anim.stop()
    o._relayout_instant()
    return o


@pytest.mark.parametrize("font_scale", [1.0, 1.3])
@pytest.mark.parametrize("cover", [True, False])
def test_glass_idle_pill_fits_idle_texts(app, cover, font_scale):
    o = _idle_glass(app, cover=cover, font_scale=font_scale)
    try:
        pill = o._content_rect()
        t1, t2 = L.idle_texts()[:2]
        fm1 = QFontMetrics(o._font_cur(o._px(22)))
        fm2 = QFontMetrics(o._font_reg(o._px(13)))
        text_w = max(fm1.horizontalAdvance(t1), fm2.horizontalAdvance(t2))
        m = o._margin()
        cov_gap = (o._px(COVER) + o._px(GAP)) if cover else 0
        need = 2 * m + o._px(PAD_L) + cov_gap + text_w + o._px(PAD_R)
        assert pill.width() + 1.0 >= need, (pill.width(), need)

        # 文字区在封面右侧，且宽度装得下最长那行待机文案
        box = o._waiting_text_rect(pill)
        assert box.width() + 1.0 >= text_w, (box.width(), text_w)
        expect_x0 = pill.x() + o._px(PAD_L) + cov_gap
        assert box.x() == pytest.approx(expect_x0, abs=0.01)
        assert box.right() <= pill.right() - o._px(PAD_R) + 0.01
    finally:
        o.close()


def test_glass_idle_text_rect_is_right_of_cover(app):
    """show_cover 时文字区必须在封面占位方块（x = margin + PAD_L，宽 COVER）右侧。"""
    o = _idle_glass(app, cover=True)
    try:
        pill = o._content_rect()
        box = o._waiting_text_rect(pill)
        cover_right = o._margin() + o._px(PAD_L) + o._px(COVER)
        assert box.x() >= cover_right + o._px(GAP) - 0.01, (box.x(), cover_right)
        assert box.x() > cover_right, "文字区起点压进了封面占位方块"
    finally:
        o.close()


def test_glass_idle_rows_do_not_overlap(app):
    """标题行 + 间距 + 副标题行的高度不超过胶囊高（字号缩放后也不互相压）。"""
    for fs in (1.0, 1.3):
        o = _idle_glass(app, cover=True, font_scale=fs)
        try:
            pill = o._content_rect()
            fm1 = QFontMetrics(o._font_cur(o._px(22)))
            fm2 = QFontMetrics(o._font_reg(o._px(13)))
            block = fm1.height() + o._px(2) + fm2.height()
            assert block <= pill.height() + 0.01, (fs, block, pill.height())
        finally:
            o.close()
