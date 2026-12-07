# -*- coding: utf-8 -*-
"""正在播放舞台的浅色皮肤。

深色舞台（暖黑 + 封面光晕 + 暗角）一直写在 lyrics_view 里；参考稿的
「正在播放」是暖白纸面 + 衬线大标题，于是浅色主题改走这里的一套：
纸底、封面主色只做很淡的印染、不压暗角，正文用主题墨色。
单开一个模块是为了不把 lyrics_view 顶过 5000 行预算。
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QRadialGradient

from ui import tints


def light_wash(p: QPainter, w: float, h: float, paper: QColor, accent: QColor):
    """在 p 上铺一层「纸 + 封面色印染」的舞台底（颜色全部来自令牌/叠加色）。"""
    p.setRenderHint(QPainter.Antialiasing, True)
    p.fillRect(QRectF(0, 0, w, h), QColor(paper))

    # 上部提亮、下部压一档：纸面有受光方向，不是一整块死白。
    top = QLinearGradient(0, 0, 0, h * 0.42)
    top.setColorAt(0.0, tints.white(120))
    top.setColorAt(1.0, tints.white(0))
    p.fillRect(QRectF(0, 0, w, h * 0.42), top)
    bottom = QLinearGradient(0, h * 0.72, 0, h)
    bottom.setColorAt(0.0, tints.black(0))
    bottom.setColorAt(1.0, tints.black(12))
    p.fillRect(QRectF(0, h * 0.72, w, h * 0.28), bottom)

    # 封面主色只在左上角洇开一小片：印染，不是光晕。
    wash = QRadialGradient(QPointF(w * 0.26, h * 0.40), max(w, h) * 0.62)
    wash.setColorAt(0.0, tints.with_alpha(QColor(accent), 26))
    wash.setColorAt(0.55, tints.with_alpha(QColor(accent), 8))
    wash.setColorAt(1.0, tints.with_alpha(QColor(accent), 0))
    p.fillRect(QRectF(0, 0, w, h), wash)

    # 唱片纹路：只在唱片附近浮一圈极淡的同心圆，别铺满整张纸——
    # 铺满会像靶心，还压在歌词下面抢字。
    p.setBrush(Qt.NoBrush)
    radius, limit = 40, max(w, h) * 0.36
    while radius < limit:
        fade = max(0.0, 1.0 - radius / limit)
        p.setPen(tints.black(int(round(3.2 * fade))))
        p.drawEllipse(QPointF(w * 0.26, h * 0.46), radius, radius)
        radius += 14


def placeholder(theme):
    """封面占位：深色是「被打亮的玻璃板」，浅色是一张纸封套。

    返回 (top, bottom, icon, ring) 四件颜色，调用方直接解包。
    """
    if getattr(theme, "appearance", "dark") == "dark":
        return (tints.COVER_PLACEHOLDER_TOP, tints.COVER_PLACEHOLDER_BOTTOM,
                tints.with_alpha(tints.STAGE_BODY_MID, 130), tints.white(24))
    return (QColor(theme.surface_raised), QColor(theme.surface_sunken),
            tints.with_alpha(QColor(theme.text_muted), 150),
            QColor(theme.divider))


def chrome(theme):
    """舞台上的文字/玻璃件配色：浅色用主题墨色，深色保持暖白。"""
    if getattr(theme, "appearance", "dark") == "dark":
        return tints.STAGE_TEXT_WARM, tints.white(190), None
    return QColor(theme.text), QColor(theme.text_secondary), theme
