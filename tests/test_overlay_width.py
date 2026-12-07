# -*- coding: utf-8 -*-
"""悬浮歌词条宽度：跟「当前这一句」走，不被整首最宽句永久撑宽。

2026-12-07 用户反馈截图：短句时卡片右侧空出一大片（整首只有一句特别长，
旧实现按整首最宽的定宽）。这里锁住三条：
1. 同一首歌里短句的卡片必须明显窄于长句；
2. 短句卡片不能被撑到长句的宽度（也就不能再留出一大片空白）；
3. 长句播放时仍要整句放得下（宽度不能被收得过狠）。
"""
import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

import lyrics_overlay as L


@pytest.fixture(scope="module")
def ov():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    L._load_fonts()
    L.set_ui_lang("zh-CN")
    o = L.LyricOverlay(L.MediaWatcher())
    o.set_style_mode("glass")
    o.song = {"title": "有些 (Live)", "artist": "颜人中", "duration": 268.0}
    o.duration = 268.0
    o.status = "PLAYING"
    o.show_cover = True
    o.lines = [
        [0.0, "Oh 好像是我的错"],
        [6.0, "再多一个拥抱"],
        [12.0, "我们之间隔着一条银河的距离却还要假装若无其事"],
    ]
    return o


def _size_for(o, idx):
    o.cur_idx = idx
    o._current_text = o.lines[idx][1]
    o._next_text = o.lines[idx + 1][1] if idx + 1 < len(o.lines) else ""
    o._size_cache = None
    return o._pill_size()


def test_short_line_hugs_content(ov):
    short_w, _ = _size_for(ov, 0)
    long_w, _ = _size_for(ov, 2)
    assert short_w < long_w - 100, (short_w, long_w)

    # 短句卡片：封面 + 左右内边距 + 文本 + 10px 余量，不该再有大片空白
    fm = QFontMetrics(ov._font_cur(ov._px(23)))
    text_w = fm.horizontalAdvance(ov.lines[0][1])
    overhead = short_w - text_w
    assert overhead < ov._px(200), overhead


def test_long_line_still_fits(ov):
    long_w, _ = _size_for(ov, 2)
    fm = QFontMetrics(ov._font_cur(ov._px(23)))
    text_w = fm.horizontalAdvance(ov.lines[2][1])
    assert long_w - text_w > ov._px(120), (long_w, text_w)   # 封面 + 内边距仍要占位


def test_height_stable_across_lines(ov):
    _, h0 = _size_for(ov, 0)
    _, h2 = _size_for(ov, 2)
    assert abs(h0 - h2) <= 1, (h0, h2)     # 只有宽度跟句走，高度不能上下跳
