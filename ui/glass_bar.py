# -*- coding: utf-8 -*-
"""舞台内悬浮玻璃播放条（Acrylic v1/v2）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QGraphicsDropShadowEffect

import ui_glass
from ui.acrylic import paint_glass


class GlassPlayBar(QFrame):
    """舞台内的悬浮玻璃播放条（Acrylic v1）。

    父级背景先缩到 1/4 再放大得到模糊图；缓存键含尺寸/主题/封面版本，
    只在换歌、换主题或尺寸变化时重算，进度刷新只复用缓存。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("playbar")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._theme = None
        self._cache = {}
        self._bg_version = 0
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(24)
        self._shadow.setOffset(0, 8)
        self.setGraphicsEffect(self._shadow)

    def set_theme(self, theme):
        self._theme = theme
        shadow = ui_glass.qcolor(getattr(theme, "shadow", ""))
        shadow.setAlpha(89)
        self._shadow.setColor(shadow)
        self._bg_version += 1
        self.update()

    def bump_backdrop(self):
        self._bg_version += 1
        self._cache.clear()
        self.update()

    def paintEvent(self, event):
        if self._theme is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        paint_glass(self, painter, self.rect(), self._theme, self._cache,
                    radius=float(getattr(self._theme, "r_card", 20)),
                    version=self._bg_version)
        painter.end()
