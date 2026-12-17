# -*- coding: utf-8 -*-
"""BottomBar 毛玻璃悬浮条契约测试：安全区与内缩布局。"""
from PySide6.QtWidgets import QApplication, QFrame

import ui_theme
from ui.player_shell import BAR_H, BottomBar


def _app():
    return QApplication.instance() or QApplication([])


def test_safe_area_contract():
    _app()
    bar = BottomBar()
    assert bar.safe_area() == BAR_H + bar.INSET_BOTTOM
    assert bar.safe_area() >= BAR_H


def test_glass_toggle_and_theme():
    app = _app()
    bar = BottomBar()
    bar.set_theme(ui_theme.THEMES["aurora"]["dark"])
    bar.set_glass(False)
    bar.set_glass(True)
    bar.resize(800, BAR_H)
    inner = QFrame()
    bar.attach(inner)
    bar.show()
    app.processEvents()
    assert inner.width() == 800 - bar.INSET_X * 2
    assert inner.x() == bar.INSET_X
    bar.hide()
