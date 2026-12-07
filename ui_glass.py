# -*- coding: utf-8 -*-
"""Liquid-glass buttons for Desktop-sing.

Qt style sheets cannot animate, so these buttons paint themselves: a frosted
translucent fill, a specular top highlight, a hairline rim and a soft shadow.
Hover and press feedback are driven by ``QPropertyAnimation`` so the surface
flows instead of snapping between states.

The widget deliberately does not call ``super().paintEvent()``: the glass
look is drawn from scratch, which keeps the rounded rim, the inner shine and
the animated states in one place. Style sheets still apply to size hints and
padding, they just no longer paint the button itself.
"""
from __future__ import annotations

from PySide6.QtCore import (QEasingCurve, QEvent, QPropertyAnimation,
                            QRectF, Qt, Property)
from PySide6.QtGui import (QBrush, QColor, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QPushButton
from ui import tints

# Variants ------------------------------------------------------------------
ACCENT = "accent"        # filled with the accent colour
GLASS = "glass"          # frosted translucent fill
GHOST = "ghost"          # transparent, hairline rim only
DANGER = "danger"        # danger tinted
SEGMENT = "segment"      # segmented control item
SEG_GLASS = "seg_glass"  # 玻璃分段项：选中段用主色薄片，不用灰块


def qcolor(value, fallback: str = "#888888") -> QColor:
    """Parse a theme colour (``#RRGGBB`` or ``rgba(r,g,b,a)``) into a QColor."""
    if isinstance(value, QColor):
        return QColor(value)
    text = ("" if value is None else str(value)).strip()
    if text.startswith("#"):
        color = QColor(text)
        if color.isValid():
            return color
    lowered = text.lower()
    if lowered.startswith("rgba") or lowered.startswith("rgb"):
        try:
            inner = text[text.index("(") + 1:text.rindex(")")]
            parts = [p.strip() for p in inner.split(",")]
            red, green, blue = (int(float(parts[i])) for i in range(3))
            alpha = 255
            if len(parts) >= 4:
                raw = float(parts[3])
                alpha = int(round(raw * 255)) if raw <= 1.0 else int(raw)
            return QColor(red, green, blue, max(0, min(255, alpha)))
        except (ValueError, IndexError):
            pass
    color = QColor(text)
    if color.isValid():
        return color
    return QColor(fallback)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * t)),
        int(round(a.green() + (b.green() - a.green()) * t)),
        int(round(a.blue() + (b.blue() - a.blue()) * t)),
        int(round(a.alpha() + (b.alpha() - a.alpha()) * t)),
    )


def _lighten(color: QColor, t: float) -> QColor:
    return _mix(color, tints.white(color.alpha()), t)


def _darken(color: QColor, t: float) -> QColor:
    return _mix(color, tints.black(color.alpha()), t)


class GlassButton(QPushButton):
    """A capsule/round button painted in Apple's liquid-glass style."""

    def __init__(self, text: str = "", parent=None, variant: str = GLASS):
        super().__init__(text, parent)
        self._variant = variant
        self._theme = None
        self._hover = 0.0
        self._press = 0.0
        self._key_focus = False
        self._motion_ms = 140
        self._hover_anim = QPropertyAnimation(self, b"hoverT", self)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim = QPropertyAnimation(self, b"pressT", self)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)

    # -- animated state ---------------------------------------------------
    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float):
        value = float(value)
        if abs(value - self._hover) < 0.002:
            return
        self._hover = value
        self.update()

    def _get_press(self) -> float:
        return self._press

    def _set_press(self, value: float):
        value = float(value)
        if abs(value - self._press) < 0.002:
            return
        self._press = value
        self.update()

    hoverT = Property(float, _get_hover, _set_hover)
    pressT = Property(float, _get_press, _set_press)

    # -- public API --------------------------------------------------------
    @property
    def variant(self) -> str:
        return self._variant

    def set_variant(self, variant: str):
        self._variant = variant
        self.update()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_motion(self, milliseconds: int):
        """Animation length in ms; ``0`` snaps between states (reduced motion)."""
        self._motion_ms = max(0, int(milliseconds or 0))
        self._hover_anim.setDuration(self._motion_ms)
        self._press_anim.setDuration(self._motion_ms)

    # -- events ------------------------------------------------------------
    def enterEvent(self, event):
        # 禁用态不该有悬停提亮：加载中「导入歌单」变灰后还会跟着鼠标变亮，
        # 读起来像「其实能点」。
        if self.isEnabled():
            self._animate(self._hover_anim, 1.0, "hover")
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate(self._hover_anim, 0.0, "hover")
        self._animate(self._press_anim, 0.0, "press")
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._animate(self._press_anim, 1.0, "press")
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._animate(self._press_anim, 0.0, "press")
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event):
        # 只有键盘（Tab / Backtab）进入时才画焦点环：鼠标点开的按钮带一圈
        # 主色光晕，看起来像「选中」或「报错」，会让分段控件多出一层粉色。
        self._key_focus = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._key_focus = False
        self.update()
        super().focusOutEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.update()

    def _animate(self, animation: QPropertyAnimation, end: float, attr: str):
        if self._motion_ms <= 0:
            animation.stop()
            setattr(self, "_" + attr, float(end))
            self.update()
            return
        animation.stop()
        animation.setDuration(self._motion_ms)
        animation.setStartValue(float(getattr(self, "_" + attr)))
        animation.setEndValue(float(end))
        animation.start()

    # -- painting ----------------------------------------------------------
    def _is_dark(self) -> bool:
        theme = self._theme
        if theme is None:
            return True
        return getattr(theme, "appearance", "dark") == "dark"

    def _palette(self):
        theme = self._theme
        if theme is None:
            return {
                "surface": qcolor("#1C1C1E"),
                "accent": qcolor("#F06A4A"),
                "accent_pressed": qcolor("#A9341A"),
                "on_accent": qcolor("#FFF8F0"),
                "accent_soft": tints.GLASS_ACCENT_SOFT,
                "text": qcolor("#F3F0E9"),
                "text_muted": qcolor("#A6A6AB"),
                "text_secondary": qcolor("#B0ADA5"),
                "danger": qcolor("#F06A5E"),
                "focus": qcolor("#F06A4A"),
                "rim": tints.white(44),
                "track": qcolor("#0D0D0F"),
                "border_strong": tints.white(90),
            }
        return {
            "surface": qcolor(theme.surface_raised),
            "accent": qcolor(theme.accent_fill),
            "accent_pressed": qcolor(theme.accent_pressed),
            "on_accent": qcolor(theme.on_accent),
            "accent_soft": qcolor(theme.accent_soft),
            "text": qcolor(theme.text),
            "text_muted": qcolor(theme.text_muted),
            "text_secondary": qcolor(theme.text_secondary),
            "danger": qcolor(theme.danger),
            "focus": qcolor(theme.focus),
            "track": qcolor(theme.surface_sunken),
            "border_strong": qcolor(theme.border_strong),
            "rim": tints.white(52) if self._is_dark()
                   else tints.black(44),
        }

    def _radius(self, rect: QRectF) -> float:
        """按钮圆角对齐 LyricDeck：文字键 10px 圆角，方形图标键取正圆。

        LyricDeck 的 `.btn` 用 `--r-md`（10px），只有小徽章才是胶囊；上一版
        把按钮全做成胶囊，和参考稿一对比就「软」了。分段滑块仍是 7px。
        """
        if self._variant in (SEGMENT, SEG_GLASS):
            # 分段项高度只有 22~24，不能拿「高度 > 24」当分界，否则一律掉成胶囊。
            return 7.0 if rect.height() >= 18.0 else max(4.0, rect.height() / 2.0)
        if abs(rect.width() - rect.height()) <= 6.0:
            return max(4.0, rect.height() / 2.0)
        return min(10.0, rect.height() / 2.0)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        if rect.width() <= 2.0 or rect.height() <= 2.0:
            painter.end()
            return
        palette = self._palette()
        radius = self._radius(rect)
        hover = self._hover
        press = self._press
        enabled = self.isEnabled()

        # iOS 26 的液态玻璃只做三件事：一层材质、一圈发丝边、一道顶部高光。
        # 旧的 bloom 光晕 + 径向反光 + 黑色底影是「黑印」和掉帧的来源，
        # 全部删掉后一次绘制从 8 次渐变降到 3 次。
        # 实体键：和播放器的按压键同一套「面 + 侧壁 + 上缘受光」。
        # 按下时侧壁从 2px 压到 0.6px、面整体下沉，文字跟着下去半档 ——
        # 这才读得出「按下去的是个实体」，而不是一层色块换了个透明度。
        tactile = self._variant in (ACCENT, GLASS, DANGER)
        # 侧壁厚度是「实体」唯一的证据：2px 在浅色白卡上几乎看不见，抬到
        # 3px（小键按高度折半）才读出这是一块有厚度的键帽。按下时收到 0.6px，
        # 面顺势往下长 —— 于是文字也跟着下沉，而不是原地换个透明度。
        wall = min(3.0, max(1.6, rect.height() * 0.11))
        depth = max(0.0, wall - (wall - 0.6) * press) if tactile else 0.0
        face = QRectF(rect.left(), rect.top(), rect.width(),
                      max(4.0, rect.height() - depth))

        self._paint_fill(painter, rect, radius, hover, press, enabled, palette)
        if depth > 0.05:
            self._paint_depth(painter, rect, face, radius)
            self._paint_face_light(painter, face, radius, palette, press)
        self._paint_rim(painter, face, radius, hover, press, enabled, palette)
        self._paint_content(painter, face, hover, press, enabled, palette)
        self._paint_focus(painter, rect, radius, palette)
        painter.end()

    def _paint_depth(self, painter, rect, face, radius):
        """键的侧壁：只压暗「面」之外那条 2px 带子。

        用路径相减而不是再画一次渐变：带子必须跟着圆角走，否则四个角会
        露出直角，看起来像两块叠歪的矩形。
        """
        outer = QPainterPath()
        outer.addRoundedRect(rect, radius, radius)
        inner = QPainterPath()
        inner.addRoundedRect(face, radius, radius)
        painter.save()
        painter.setClipPath(outer.subtracted(inner))
        painter.setPen(Qt.NoPen)
        if self._is_dark():
            alpha = 86 if self._variant == ACCENT else 74
        else:
            alpha = 58 if self._variant == ACCENT else 44
        painter.setBrush(tints.black(alpha))
        painter.drawRect(rect)
        painter.restore()

    def _paint_face_light(self, painter, face, radius, palette, press):
        """面的上缘受光：只有上半圈接光，按下时收一半 —— 光被压没了。"""
        if self._variant == ACCENT:
            alpha = int(round(84 * (1.0 - 0.5 * press)))
        else:
            alpha = int(round(46 * (1.0 - 0.5 * press)))
        if alpha <= 0:
            return
        painter.save()
        painter.setClipRect(QRectF(face.left(), face.top(), face.width(),
                                   max(2.0, face.height() * 0.62)))
        inner = QPainterPath()
        inner.addRoundedRect(face.adjusted(0.8, 0.8, -0.8, -0.8),
                             max(1.0, radius - 0.8), max(1.0, radius - 0.8))
        painter.setClipPath(inner, Qt.IntersectClip)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(tints.white(alpha), 1.0))
        painter.drawRoundedRect(face.adjusted(0.8, 0.8, -0.8, -0.8),
                                max(1.0, radius - 0.8), max(1.0, radius - 0.8))
        painter.restore()

    def _paint_fill(self, painter, rect, radius, hover, press, enabled,
                    palette):
        variant = self._variant
        dark = self._is_dark()
        painter.setPen(Qt.NoPen)
        if variant == ACCENT:
            base = palette["accent"]
            if press > 0.0:
                base = _mix(base, palette["accent_pressed"], press)
            elif hover > 0.0:
                base = _lighten(base, 0.06 * hover)
            gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            gradient.setColorAt(0.0, _lighten(base, 0.07))
            gradient.setColorAt(1.0, _darken(base, 0.04))
            painter.setBrush(gradient)
            painter.drawRoundedRect(rect, radius, radius)
            return
        if variant == DANGER:
            danger = palette["danger"]
            alpha = int(round(24 + 30 * hover + 46 * press))
            painter.setBrush(QColor(danger.red(), danger.green(), danger.blue(),
                                    alpha))
            painter.drawRoundedRect(rect, radius, radius)
            return
        if variant == GHOST:
            # 关闭键悬停 = 系统惯例的红色实底（仅悬停时出现，平时完全透明）。
            if (str(self.property("glyph") or "") == "close" and hover > 0.01):
                danger = palette["danger"]
                painter.setBrush(tints.with_alpha(danger, int(round(225 * hover))))
                painter.drawRoundedRect(rect, radius, radius)
                return
            alpha = int(round((14 + 26 * hover + 20 * press) if dark
                              else (0 + 28 * hover + 26 * press)))
            painter.setBrush(tints.black(alpha) if not dark
                             else tints.white(alpha))
            painter.drawRoundedRect(rect, radius, radius)
            return
        if variant == SEG_GLASS:
            # 参考稿的 aria-pressed 选中段：抬起面 + 一道更亮的发丝边，不染主色。
            if self.isChecked():
                base = palette["surface"]
                if dark:
                    base = _lighten(base, 0.16)
                painter.setBrush(base)
                painter.drawRoundedRect(rect, radius, radius)
            elif hover > 0.01:
                painter.setBrush(tints.with_alpha(palette["accent"],
                                                  int(round(28 * hover))))
                painter.drawRoundedRect(rect, radius, radius)
            return
        if variant == SEGMENT:
            # iOS 分段控件：整条轨道由外层容器画，未选段完全透明，
            # 选中段是一块干净的白色滑块（深色下是抬起的一档灰）。
            if self.isChecked():
                base = tints.white() if not dark \
                    else _lighten(palette["surface"], 0.16)
                if press > 0.0:
                    base = _darken(base, 0.05 * press)
                painter.setBrush(base)
                painter.drawRoundedRect(rect, radius, radius)
            elif hover > 0.01:
                tint = tints.black(int(round(10 * hover))) if not dark \
                    else tints.white(int(round(14 * hover)))
                painter.setBrush(tint)
                painter.drawRoundedRect(rect, radius, radius)
            return
        # GLASS：v3 曾改成一层**平的**半透明材质 + 一圈发丝边，理由是旧的
        # 竖向渐变 + 顶部高光在深色底上会读成「塑料胶囊」。那条结论只对
        # 深色成立；浅色底上 12% 黑铺在白卡里就是一块看不出厚度的灰片。
        # 现在浅色走「白色键帽 + 上亮下暗的侧壁」，深色继续用薄材质 —— 塑料感
        # 是靠低对比渐变来的，不是靠有没有渐变，把渐变幅度压到 4% 即可。
        if dark:
            base = tints.white(int(round(16 + 10 * hover - 8 * press)))
            painter.setBrush(base)
            painter.drawRoundedRect(rect, radius, radius)
            return
        cap = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        lift = 0.012 * (1.0 - hover)
        cap.setColorAt(0.0, tints.white())
        cap.setColorAt(0.55, _darken(tints.white(), lift))
        cap.setColorAt(1.0, _darken(tints.white(), 0.05))
        painter.setBrush(cap)
        painter.drawRoundedRect(rect, radius, radius)

    def _paint_rim(self, painter, rect, radius, hover, press, enabled,
                   palette):
        """一圈发丝边：上缘接光、下缘收暗，不再画黑色投影。"""
        variant = self._variant
        dark = self._is_dark()
        if (variant == GHOST and str(self.property("glyph") or "") == "close"
                and hover > 0.01):
            return
        if variant in (SEGMENT, SEG_GLASS) and not self.isChecked():
            return
        if variant == SEG_GLASS:
            if not self.isChecked():
                return
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(palette["border_strong"], 1.0))
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                    radius, radius)
            return
        if variant == GHOST and hover <= 0.01:
            return
        if variant == ACCENT:
            top = tints.white(int(round(110 + 50 * hover)))
            bottom = tints.white(26)
        elif variant == DANGER:
            danger = palette["danger"]
            top = tints.with_alpha(danger, 120)
            bottom = tints.with_alpha(danger, 40)
        elif variant == GHOST:
            top = tints.with_alpha(palette["text"],
                                   int(round(28 * hover)))
            bottom = tints.black(0)
        elif variant == SEGMENT:
            top = tints.white(70 if dark else 220)
            bottom = tints.white(0) if dark \
                else tints.with_alpha(tints.GLASS_EDGE_LIGHT, 22)
        else:
            if dark:
                top = tints.white(int(round(30 + 16 * hover)))
                bottom = top
            else:
                # 浅色键帽：上缘几乎闭合（不然像描了黑框），下缘收暗当侧壁投影。
                top = tints.black(int(round(26 + 14 * hover)))
                bottom = tints.black(int(round(64 + 10 * hover)))
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(0.55, bottom)
        gradient.setColorAt(1.0, bottom)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QBrush(gradient), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                radius, radius)

    def _content_color(self, palette):
        variant = self._variant
        if variant == ACCENT:
            return palette["on_accent"]
        if variant == DANGER:
            return palette["danger"]
        if variant == SEG_GLASS:
            # 薄染块上的字必须用满亮正文色：主色字过不了 4.5:1（实测会挂门禁）。
            return palette["text"] if self.isChecked() else palette["text_muted"]
        if variant == SEGMENT:
            return palette["text"] if self.isChecked() else palette["text_muted"]
        if (variant == GHOST and str(self.property("glyph") or "") == "close"
                and self._hover > 0.4):
            return tints.white(240)
        return palette["text"]

    def _paint_content(self, painter, rect, hover, press, enabled, palette):
        color = self._content_color(palette)
        if not enabled:
            color = QColor(color.red(), color.green(), color.blue(),
                           int(color.alpha() * 0.4))
        glyph = self.property("glyph")
        if glyph:
            self._paint_glyph(painter, rect, color, str(glyph), hover)
            return
        text = self.text()
        icon = self.icon()
        has_icon = not icon.isNull()
        metrics = self.fontMetrics()
        text_width = metrics.horizontalAdvance(text) if text else 0
        icon_size = self.iconSize()
        icon_width = icon_size.width() if has_icon else 0
        gap = 8 if (text and has_icon) else 0
        total = text_width + gap + icon_width
        x = rect.center().x() - total / 2.0
        if has_icon:
            painter.save()
            painter.setOpacity(1.0 if enabled else 0.45)
            icon_rect = QRectF(x, rect.center().y() - icon_size.height() / 2.0,
                               icon_size.width(), icon_size.height())
            icon.paint(painter, icon_rect.toRect(), Qt.AlignCenter,
                       QIcon.Normal if enabled else QIcon.Disabled)
            painter.restore()
            x += icon_width + gap
        if text:
            painter.setPen(QPen(color))
            painter.setFont(self.font())
            text_rect = QRectF(x, rect.center().y() - metrics.height() / 2.0,
                               text_width, metrics.height())
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)

    def _paint_glyph(self, painter, rect, color, glyph, hover):
        center = rect.center()
        pen = QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap)
        if glyph == "close":
            painter.setPen(pen)
            painter.drawLine(center.x() - 5, center.y() - 5,
                             center.x() + 5, center.y() + 5)
            painter.drawLine(center.x() + 5, center.y() - 5,
                             center.x() - 5, center.y() + 5)
            return
        if glyph == "max":
            painter.setPen(pen)
            painter.drawRoundedRect(QRectF(center.x() - 5, center.y() - 5,
                                           10, 10), 1.5, 1.5)
            return
        painter.setPen(pen)
        # min 横线必须和 max 方框、close 叉同高：+3 会把横线压到偏下 3px
        # （实测 dy +3.1），三个键摆一起就是不平的。
        painter.drawLine(center.x() - 5, center.y() + 0.5,
                         center.x() + 5, center.y() + 0.5)

    def _paint_focus(self, painter, rect, radius, palette):
        if not self.hasFocus() or not self._key_focus:
            return
        focus = palette["focus"]
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(focus, 2.0))
        area = rect.adjusted(-1.5, -1.5, 1.5, 1.5)
        painter.drawRoundedRect(area, radius + 1.5, radius + 1.5)
