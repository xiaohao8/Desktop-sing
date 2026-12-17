# -*- coding: utf-8 -*-
"""窗口内毛玻璃 v1（Acrylic lite）。

思路来自 PyQt-Fluent-Widgets 的 AcrylicBrush 与 Qt Custom Widgets 的
AcrylicEffect：先取控件背后的父窗口画面，缩小后放大做低成本模糊，再叠
tint / 顶部高光 / 1px 描边。Qt 没有 backdrop-filter，所以只在内存里做
一次模糊并缓存；滚动、进度刷新只复用缓存，不重算。

这里不使用 Windows DWM / ctypes，也不创建独立窗口；控件仍是普通子控件。
"""
from __future__ import annotations

import ui_glass
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QWidget

TOP_HIGHLIGHT_H = 12
DEFAULT_BLUR_DOWNSCALE = 4


def _color(token, fallback: QColor) -> QColor:
    return ui_glass.qcolor(token, fallback)


def blurred_backdrop(
    widget: QWidget,
    rect: QRect,
    theme,
    cache: dict,
    version: int = 0,
    downscale: int = DEFAULT_BLUR_DOWNSCALE,
) -> QPixmap | None:
    """缓存父窗口在 ``rect`` 区域的低成本模糊图。

    缓存键包含尺寸、主题与背景版本号；背景不变时零重算。
    """
    if rect.width() <= 0 or rect.height() <= 0:
        return None
    theme_key = (getattr(theme, "id", ""), getattr(theme, "appearance", ""))
    key = (rect.width(), rect.height(), theme_key, int(version or 0))
    cached = cache.get("key")
    if cached == key and not cache.get("pix", QPixmap()).isNull():
        return cache["pix"]
    parent = widget.parentWidget()
    if parent is None or theme is None:
        return None
    # 取舞台背景层（NowStage.backdrop）而不是整个父控件：后者会把子控件
    # 一起渲染进来，玻璃条会捕到自己的旧帧，滚动/换歌时出现拖影。
    source_widget = getattr(parent, "backdrop", parent)
    top_left = widget.mapTo(parent, rect.topLeft())
    if source_widget is not parent:
        top_left = source_widget.mapFrom(parent, top_left)
    source_rect = QRect(top_left, rect.size())
    source = QPixmap(rect.size())
    source.fill(Qt.transparent)
    try:
        flags = (QWidget.RenderFlag.DrawWindowBackground
                 | QWidget.RenderFlag.IgnoreMask)
        source_widget.render(source, QPoint(0, 0), source_rect, flags)
    except (TypeError, RuntimeError):
        return None
    if source.isNull():
        return None
    step = max(2, int(downscale))
    small = source.scaled(max(1, rect.width() // step),
                          max(1, rect.height() // step),
                          Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    pix = small.scaled(rect.size(), Qt.IgnoreAspectRatio,
                       Qt.SmoothTransformation)
    cache["key"] = key
    cache["pix"] = pix
    return pix


def paint_glass(
    widget: QWidget,
    painter: QPainter,
    rect: QRect,
    theme,
    cache: dict,
    *,
    radius: float = 20.0,
    version: int = 0,
) -> None:
    """按固定顺序画毛玻璃：模糊背景 → tint → 顶部高光 → 1px 描边。"""
    if theme is None or rect.width() <= 0 or rect.height() <= 0:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    painter.setClipPath(path)

    blurred = blurred_backdrop(widget, rect, theme, cache, version)
    if blurred is not None:
        # v2：模糊图放大 1.03 居中，边缘轻微位移，模拟玻璃折射的放大感。
        grow_x = rect.width() * 0.015
        grow_y = rect.height() * 0.015
        target = QRectF(rect).adjusted(-grow_x, -grow_y, grow_x, grow_y)
        painter.drawPixmap(target, blurred, QRectF(blurred.rect()))

    tint = _color(theme.glass_fill, QColor(18, 18, 18, 140))
    painter.fillPath(path, tint)

    highlight = _color(theme.glass_highlight, QColor(255, 255, 255, 90))
    grad = QLinearGradient(rect.left(), rect.top(),
                           rect.left(), rect.top() + TOP_HIGHLIGHT_H)
    top = QColor(highlight)
    top.setAlpha(min(255, int(highlight.alpha() * 0.9)))
    clear = QColor(highlight)
    clear.setAlpha(0)
    grad.setColorAt(0.0, top)
    grad.setColorAt(1.0, clear)
    painter.fillRect(
        QRectF(rect.left(), rect.top(), rect.width(), TOP_HIGHLIGHT_H), grad)

    border = _color(theme.glass_border, QColor(255, 255, 255, 40))
    pen = QPen(border, 1.0)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5),
                            radius, radius)
    # 边缘内发光：10~20% 白，给深色背景上的玻璃一条可读的折射边缘。
    glow = QColor(highlight)
    glow.setAlpha(26)
    painter.setPen(QPen(glow, 1.2))
    painter.drawRoundedRect(QRectF(rect).adjusted(1.5, 1.5, -1.5, -1.5),
                            max(0.0, radius - 1.0), max(0.0, radius - 1.0))
    painter.restore()
