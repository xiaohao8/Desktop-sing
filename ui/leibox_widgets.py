# -*- coding: utf-8 -*-
"""LeiBox 组件在本项目里的 Qt 复刻件（交互控件部分）。

本项目是 PySide6/Qt，LeiBox（https://leibox.pantoria.cn）的组件是 React/Vue/DOM
包，无法直接挂载；这里按「同一套视觉语言 + 同一套动效参数」用 QPainter 重画，
纯绘制函数放在 ``ui/leibox.py``，需要交互/动画的控件放在本文件。

已复刻（slug → 符号）：

- ``glass-tab-menu``      玻璃标签栏 → ``GlassNavButton`` + ``paint_nav_pill``
- ``dot-status``          Dot 工作状态 → ``DotStatus``
- ``tactile-push-button`` 立体按压按钮 → ``TactileButton``
- ``pixel-toggle``        像素日夜开关 → ``paint_pixel_switch``（供 ui.widgets.Switch 调用）
- ``reasoning-effort-slider`` 星空滑动 → ``StarSlider``
- ``optical-glass-cards`` 3D 光学卡片 → ``paint_optical_disc`` / ``GlassCard(disc=True)``
- ``perforated-stamp-cards`` 齿孔邮票卡 → ``StampCard``
- ``crumpled-paper``      揉皱纸张 → ``CrumpledPaper``
- ``glass-folder``        玻璃文件夹 → ``GlassFolderFrame``
- ``blister-dropdown``    胶囊下拉 → ``BlisterCombo``
- ``border-beam``         流光描边 → ``paint_border_beam``

来源与参数记录见 ``docs/leibox/README.md``。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtCore import QEasingCurve, QObject
from PySide6.QtGui import (
    QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox, QFrame, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from ui import tints
from ui.leibox import reduce_motion
from ui_glass import qcolor


# ---------------------------------------------------------------- 颜色小工具

def ink_of(color, alpha=255) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t),
                  int(a.alpha() + (b.alpha() - a.alpha()) * t))


def _tok(theme, name: str, fallback: str) -> QColor:
    if theme is None:
        return QColor(fallback)
    return qcolor(getattr(theme, name, fallback), QColor(fallback))


def resolve_theme(widget, own=None):
    """控件自己没拿到主题时向上找宿主 —— 卡片是 make_card 现造的，
    面板只给自己 set_theme，不向上找就永远画默认白底。"""
    if own is not None:
        return own
    p = widget.parentWidget() if widget is not None else None
    while p is not None:
        t = getattr(p, "_theme", None)
        if t is not None:
            return t
        p = p.parentWidget()
    return None


def _font(widget, px: int, weight=QFont.Normal) -> QFont:
    """取控件继承来的字体再改字号/字重。

    不要自己 new QFont("Noto Sans SC")：用户没装这个家族时 Qt 不一定回退到
    带中日韩字形的字体，自绘控件里的中文会变成一排方框（列表/标签走 QSS
    所以看不出来，自绘的才会暴露）。
    """
    f = QFont(widget.font() if widget is not None else QFont())
    # 主题里的家族优先，再补本机常见的中日韩字体做回退链：自绘控件不在
    # QSS 的 QLabel 规则覆盖范围内，只靠 widget.font() 会拿到 "Sans Serif"。
    fams = []
    theme = resolve_theme(widget)
    if theme is not None:
        first = str(getattr(theme, "font_text", "")).split(",")[0].strip().strip('"')
        if first:
            fams.append(first)
    if widget is not None and widget.font().family():
        fams.append(widget.font().family())
    fams += ["Microsoft YaHei UI", "Noto Sans SC", "Segoe UI"]
    seen, chain = set(), []
    for fam in fams:
        if fam and fam not in seen:
            seen.add(fam)
            chain.append(fam)
    f.setFamilies(chain)
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


# ---------------------------------------------------------------- border-beam

def paint_pill_chip(p: QPainter, rect: QRectF, theme, *, checked: bool,
                    hover: bool = False, focus: bool = False) -> None:
    """描边胶囊（选项块 / 应用配色 chips）：与 LyricDeck 同一套形状语言。

    只画一圈边：未选中中性发丝边、悬停加一层极淡底、选中用主色细边加粗半档。
    选中态**不填底**——填浅色底会把深色主题的文字压到 4.5:1 以下。
    """
    r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    rad = min(10.0, min(r.width(), r.height()) / 2.0)
    edge = QColor(theme.text)
    if checked:
        p.setBrush(Qt.NoBrush)
        pen = QPen(QColor(theme.accent_fill), 1.4)
    elif hover:
        p.setBrush(QColor(theme.surface_hover))
        edge.setAlpha(80)
        pen = QPen(edge, 1.0)
    else:
        p.setBrush(Qt.NoBrush)
        edge.setAlpha(52)
        pen = QPen(edge, 1.0)
    if focus:
        pen = QPen(QColor(theme.focus), 1.6)
    p.setPen(pen)
    p.drawRoundedRect(r, rad, rad)


def paint_border_beam(p: QPainter, rect: QRectF, radius: float, phase: float,
                      accent: QColor, *, width: float = 1.6, span: float = 0.22):
    """流光描边：一束光沿圆角矩形边缘游走（LeiBox border-beam）。

    做法是把边缘切成 ``N`` 段短弧/短线，按与光头的角距离给 alpha，
    不需要 conic-gradient（Qt 没有），也不做模糊（低帧率下会闪）。
    """
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    total = path.length()
    if total <= 0 or accent.alpha() == 0:
        return
    head = (phase % 1.0) * total
    # 每段必须很短：圆角矩形的周长只有一百多像素，段一长、笔一粗，
    # 相邻段互相盖住就糊成一坨棉花而不是「一束光」。
    seg = 5.0
    steps = max(72, int(total / 1.5))
    p.save()
    p.setBrush(Qt.NoBrush)
    for i in range(steps):
        d = (i / steps) * total
        delta = abs(d - head)
        delta = min(delta, total - delta)
        if delta > total * span:
            continue
        k = 1.0 - delta / (total * span)
        col = QColor(accent)
        col.setAlpha(int(accent.alpha() * (k ** 2)))
        pen = QPen(col, width * 0.72)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(path.pointAtPercent(d / total), path.pointAtPercent(min(1.0, (d + seg) / total)))
    p.restore()


# ---------------------------------------------------------------- pixel-toggle

def paint_pixel_switch(p: QPainter, w: float, h: float, k: float, *,
                       accent: QColor, theme=None, hover: bool = False,
                       focus: bool = False, press: bool = False,
                       disabled: bool = False):
    """像素日夜开关（LeiBox pixel-toggle）的 Qt 版。

    轨道被切成竖条像素格，亮格数量随 ``k`` 增长；滑块是一枚带像素缺口的方钮，
    亮格经过它时在钮下方留一条光带。
    """
    r = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
    rad = r.height() / 2.0
    # 轨道必须用「凹面」令牌：border_strong 是 rgba(255,255,255,26) 这类
    # 叠加色，解析成实色再抬 alpha 会变成一条白轨道（曾经整条糊白）。
    # 悬停不能只 lighter(118)：深色主题下 surface_sunken 近黑，抬 18% 实测
    # 0.00% 变化，等于没有反馈——直接换 surface_hover 令牌。
    track_bg = _tok(theme, "surface_sunken", "#2b2f36")
    if hover:
        track_bg = _tok(theme, "surface_hover", "#25252b")

    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    if disabled:
        # 禁用整块压到半透：像素格本身颜色跳，单独调某个令牌读不出「不能点」。
        p.setOpacity(0.45)
        hover = False
    clip = QPainterPath()
    clip.addRoundedRect(r, rad, rad)
    p.setClipPath(clip)
    p.fillRect(r, track_bg)

    # 已通电的一段：整块主色实心条（参考稿的开关是实心轨道，不做像素缝）
    lit_w = (r.width() - 4.0) * k
    if lit_w > 1.0:
        lit = QRectF(r.left() + 2.0, r.top() + 2.0, lit_w, r.height() - 4.0)
        lr = lit.height() / 2.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(accent))
        p.drawRoundedRect(lit, lr, lr)
    p.setClipping(False)

    # 滑块：正圆白钮 + 贴地投影（方钮带缺口那套像素语言已随参考稿一起放下）
    kd = max(8.0, r.height() - 6.0)
    if hover:
        kd = min(r.height() - 4.0, kd * 1.06)
    if press:
        kd *= 0.90
    kr = kd / 2.0
    kx = r.left() + 2.5 + kr + (r.width() - 5.0 - kd) * k
    cy = r.center().y()
    p.setPen(Qt.NoPen)
    p.setBrush(ink_of(QColor(0, 0, 0), 60))
    p.drawEllipse(QRectF(kx - kr, cy - kr + 1.0, kd, kd))
    knob = _tok(theme, "surface_raised", "#ffffff")
    dark_theme = theme is not None and theme.appearance == "dark"
    if dark_theme:
        knob = mix(knob, QColor(255, 255, 255), 0.88)
    knob_rect = QRectF(kx - kr, cy - kr, kd, kd)
    p.setBrush(knob)
    p.drawEllipse(knob_rect)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(tints.black(40) if not dark_theme else tints.white(60), 1.0))
    p.drawEllipse(knob_rect.adjusted(0.5, 0.5, -0.5, -0.5))

    if focus:
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(accent), 2))
        p.drawRoundedRect(QRectF(0, 0, w - 1, h - 1), rad, rad)
    p.restore()


# ---------------------------------------------------------------- 玻璃标签栏

def paint_nav_pill(p: QPainter, rect: QRectF, theme, accent: QColor, *, active: float = 1.0):
    """玻璃标签栏的「选中块」：一整块抬起面，不描边、不染主色。

    参考稿的侧栏选中态就是 surface-2 填充；描一圈边会立刻读成「卡片」，
    和整页去卡片化的方向相反。也不画左缘主色竖条：用户已明确否决过。
    """
    if rect.height() <= 0 or active <= 0.01:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    rad = min(10.0, rect.height() / 2.0)
    dark = getattr(theme, "appearance", "dark") == "dark"
    key = "surface_hover" if dark else "surface_raised"
    fill = QColor(_tok(theme, key, "#1e1e24"))
    # 轻微染入主题强调色：选中项在深/浅底上都能读出「当前页」，又不抢内容。
    fill = mix(fill, QColor(accent), 0.14 if dark else 0.18)
    fill.setAlpha(int(fill.alpha() * active))
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawRoundedRect(rect, rad, rad)
    p.restore()


class GlassNavButton(QPushButton):
    """侧栏导航项：自身不画底，选中块由父级 ``paint_nav_pill`` 统一画。"""

    def __init__(self, text: str, icon_kind: str, parent=None):
        super().__init__(text, parent)
        self._icon_kind = icon_kind
        self._theme = None
        self._accent = QColor("#c94322")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(44)
        self.setFlat(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._key_focus = False

    def focusInEvent(self, event):
        self._key_focus = event.reason() in (Qt.TabFocusReason,
                                             Qt.BacktabFocusReason)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._key_focus = False
        self.update()
        super().focusOutEvent(event)

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        self.update()

    def set_icon_kind(self, kind: str):
        self._icon_kind = kind
        self.update()

    def sizeHint(self):
        return QSize(180, 44)

    def enterEvent(self, event):
        # 选中块的填充由父级 Sidebar 画：悬停时要让父级跟着重绘，
        # 否则选中项悬上去毫无反馈（未选中项靠文字变色，选中项靠这层薄片）。
        parent = self.parentWidget()
        if parent is not None:
            parent.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        parent = self.parentWidget()
        if parent is not None:
            parent.update()
        super().leaveEvent(event)

    def paintEvent(self, _e):
        from ui.chrome import draw_media_glyph
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        checked = self.isChecked()
        col = _tok(self._theme, "text", "#f3f0e9")
        if not checked:
            col = _tok(self._theme, "text_secondary", "#b0ada5")
            if self.underMouse():
                col = mix(col, _tok(self._theme, "text", "#f3f0e9"), 0.55)
        if not self.isEnabled():
            # 侧栏项被禁用时（例如导入中锁页）必须看得出来：只改颜色不改布局。
            col = ink_of(col, 110)
        # 图标墨迹按 15px 反推方框：各字形在方框里的实际占比不同（play 62%、
        # 齿轮 73%、柱状图 62%），统一按 15px 出图才能和文字视觉对齐。
        _ratio = {"play": 0.62, "gear": 0.73, "settings": 0.73,
                  "report": 0.62, "search": 0.55, "profile": 0.62}
        icon_gs = 15.0 / _ratio.get(self._icon_kind, 0.60)
        icon_r = QRectF(r.left() + 16, r.center().y() - icon_gs / 2,
                        icon_gs, icon_gs)
        draw_media_glyph(p, self._icon_kind, icon_r, col)
        f = _font(self, 13, QFont.DemiBold if checked else QFont.Medium)
        p.setFont(f)
        p.setPen(QPen(col, 1))
        p.drawText(QRectF(icon_r.right() + 10, r.top(), r.width() - 52, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text())
        if self.hasFocus() and self._key_focus:
            # 焦点环对齐选中块（父级画的薄片）而不是整块按钮 rect：
            # 否则键盘走到侧栏会看到一圈比选中块宽出去的主色框。
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink_of(self._accent, 190), 1.4))
            p.drawRoundedRect(r.adjusted(6.5, 3.5, -24.5, -3.5), 9, 9)
        p.end()


# ---------------------------------------------------------------- dot-status

class DotStatus(QWidget):
    """Dot 工作状态：三点呼吸胶囊 + 一句状态，切换时柔和淡入淡出。

    LeiBox 原组件是「三个点轮流显示 emoji、14.4 秒循环」；这里保留
    呼吸节奏与胶囊外形，点内不画 emoji（桌面歌词条的状态不该闪表情），
    改成三点亮度依次流转——同一个呼吸感，不抢注意力。
    """

    def __init__(self, text: str = "", parent=None, height: int = 26):
        super().__init__(parent)
        self._text = text
        self._live = False
        self._theme = None
        self._accent = QColor("#c94322")
        self._t0 = time.monotonic()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        if self._live and not reduce_motion():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def set_status(self, text: str, live: bool = False):
        text = text or ""
        if text == self._text and bool(live) == self._live:
            return
        self._text = text
        self._live = bool(live)
        self._t0 = time.monotonic()
        if self._live:
            if not reduce_motion() and not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.setToolTip(text)
        self.update()

    def is_live(self) -> bool:
        return self._live

    def _tick(self):
        if not self.isVisible():
            return
        self.update()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if self._live and not reduce_motion():
            self._timer.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        rad = r.height() / 2.0
        fill = _tok(self._theme, "surface_raised", "#ffffff")
        fill.setAlpha(120 if (self._theme is not None and self._theme.appearance == "light") else 90)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(r, rad, rad)
        edge = _tok(self._theme, "border", "#e7eee9")
        edge.setAlpha(200)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(edge, 1))
        p.drawRoundedRect(r, rad, rad)

        base = self._accent if self._live else _tok(self._theme, "text_muted", "#7b8a83")
        t = 0.0 if reduce_motion() else (time.monotonic() - self._t0)
        cx0 = r.left() + 12.0
        for i in range(3):
            phase = (math.sin(t * 2.6 - i * 0.9) + 1.0) / 2.0
            # 呼吸幅度要读得出来：原来 alpha 70→240 只有 1.8% 的像素变化，
            # 静态截图上几乎看不出差别。亮度与半径同时起伏。
            a = int(45 + 205 * phase) if self._live else int(70 + 60 * phase)
            col = QColor(base)
            col.setAlpha(a)
            rad_dot = (1.65 + 1.55 * phase) if self._live else (1.9 + 0.5 * phase)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(cx0 + i * 7.6, r.center().y()), rad_dot, rad_dot)

        f = _font(self, 12, QFont.Medium)
        p.setFont(f)
        txt = _tok(self._theme, "text_secondary", "#45564e")
        p.setPen(QPen(txt, 1))
        p.drawText(QRectF(cx0 + 24, r.top(), r.width() - (cx0 + 30), r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._text)
        p.end()


# ---------------------------------------------------------------- 立体按压按钮

class TactileButton(QPushButton):
    """立体按压按钮（LeiBox tactile-push-button）：悬停下沉、按住内缩。

    不带 QSS 皮肤，完全自绘；``variant`` 取 ``"ghost"``（默认）/``"primary"``
    /``"icon"``。图标仍走 ``ui.chrome.draw_media_glyph``，不依赖字体。
    """

    def __init__(self, text: str = "", parent=None, *, glyph: str = "",
                 variant: str = "ghost", size: int = 32, accent=None,
                 circle: bool = False, bg_color=None, ink_color=None,
                 beam: bool = False):
        super().__init__(text, parent)
        self._glyph = glyph
        self._variant = variant
        self._theme = None
        self._accent = QColor(accent) if accent else QColor("#c94322")
        self._size = int(size)
        # 圆形钮（播放条三个键）与显式配色（舞台恒深色，不跟主题走）。
        self._circle = bool(circle)
        self._bg = QColor(bg_color) if bg_color is not None else None
        self._fg = QColor(ink_color) if ink_color is not None else None
        self._beam = bool(beam)
        self._beam_t0 = time.monotonic()
        self._beam_timer = None
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(self._size)
        if variant == "icon" or circle:
            self.setFixedSize(self._size, self._size)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_glyph(self, kind: str):
        if kind != self._glyph:
            self._glyph = kind
            self.update()

    def set_beam(self, on: bool):
        self._beam = bool(on)
        self._sync_beam_timer()
        self.update()

    def _sync_beam_timer(self):
        # 光带只在「可见 + 开着 + 没开减少动效」时走 33ms 定时器，隐藏就停。
        want = self._beam and self.isVisible() and not reduce_motion()
        if want and self._beam_timer is None:
            self._beam_timer = QTimer(self)
            self._beam_timer.setInterval(33)
            self._beam_timer.timeout.connect(self.update)
            self._beam_timer.start()
        elif not want and self._beam_timer is not None:
            self._beam_timer.stop()
            self._beam_timer.deleteLater()
            self._beam_timer = None

    def showEvent(self, e):
        super().showEvent(e)
        self._sync_beam_timer()

    def hideEvent(self, e):
        self._sync_beam_timer()
        super().hideEvent(e)

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
            # 圆形图标键默认给的是「深色舞台」配色；浅色舞台上要翻成白盘墨标，
            # 否则纸上会摆三颗黑棋子。
            if self._variant == "icon":
                light = getattr(theme, "appearance", "dark") != "dark"
                self._bg = tints.white(238) if light else tints.ink(33, 36, 44, 236)
                self._fg = tints.ink(23, 22, 26) if light else tints.STAGE_ICON
        self._sync_beam_timer()
        self.update()

    def set_accent(self, c):
        self._accent = QColor(c)
        self.update()

    def paintEvent(self, _e):
        from ui.chrome import draw_media_glyph
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        pressed = self.isDown()
        hover = self.underMouse() and self.isEnabled()
        down = 1.0 if pressed else 0.0
        lift = 0.0 if not hover else 1.0

        bg = _tok(self._theme, "surface_raised", "#ffffff")
        ink = _tok(self._theme, "text", "#1b1a18")
        if self._variant == "primary":
            bg = QColor(self._accent)
            ink = _tok(self._theme, "on_accent", "#fff8f0")
        elif self._variant == "icon":
            bg = _tok(self._theme, "surface_hover", "#eef2f0")
        if self._bg is not None:
            bg = QColor(self._bg)
        if self._fg is not None:
            ink = QColor(self._fg)
        if hover:
            # 播放条三键是显式深色底（ink 33,36,44），lighter(106) 只抬 4 个色阶，
            # 实测 0.00%——悬停等于没做。深底/圆钮统一抬 118%，浅底保持 106%。
            dark = self._circle or self._bg is not None
            bg = bg.lighter(118 if dark else 106)
        if pressed:
            bg = bg.darker(104)
        if not self.isEnabled():
            bg.setAlpha(90)

        if self._circle:
            rad = r.height() / 2.0
        elif self._variant == "icon":
            rad = min(10.0, r.height() / 2.0)
        else:
            rad = 9.0
        # 底面（厚度）：按下时缩到 1px，松开是 2px 的深色边
        depth = max(0.0, 2.0 - down * 1.4)
        p.setPen(Qt.NoPen)
        p.setBrush(bg.darker(118) if self._variant != "primary" else bg.darker(135))
        p.drawRoundedRect(QRectF(r.left(), r.top() + depth, r.width(), r.height() - depth),
                          rad, rad)
        face = QRectF(r.left(), r.top(), r.width(), r.height() - depth)
        p.setBrush(bg)
        p.drawRoundedRect(face, rad, rad)
        # 顶面高光：一条 1px 亮边，读成「压下去的是实体」
        hl = QColor(255, 255, 255, 34 if self._variant != "primary" else 60)
        p.setPen(QPen(hl, 1))
        p.setBrush(Qt.NoBrush)
        if self._circle:
            # 圆钮上没有直边可画，用一段顶部圆弧当高光。
            p.save()
            p.setClipRect(face.adjusted(0, 0, 0, -face.height() * 0.5))
            p.drawEllipse(face.adjusted(0.5, 0.5, -0.5, -0.5))
            p.restore()
        else:
            p.drawLine(QPointF(face.left() + rad, face.top() + 0.5),
                       QPointF(face.right() - rad, face.top() + 0.5))
        if not pressed:
            p.setPen(QPen(ink_of(QColor(0, 0, 0), 40), 1))
            p.drawRoundedRect(face.adjusted(0, 0, -0.5, -0.5), rad, rad)
        if hover and (self._circle or self._bg is not None):
            # 深底上再补一圈亮边：38px 圆钮上只抬亮度，实测仍然读不出来。
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink_of(tints.white(), 46), 1))
            p.drawRoundedRect(face.adjusted(1.0, 1.0, -1.0, -1.0), rad, rad)

        content = face.adjusted(0, 1.0 * down, 0, 1.0 * down)
        if self._glyph:
            # 字形墨迹要占控件 34%（现代播放器比例）。draw_media_glyph 里各字形
            # 的实际墨迹比例并不相同（prev/next 只有方框的一半高），所以在方框
            # 里直接塞 18/21px 会画成「小一号的图标」。按字形查表反推方框边长。
            box = min(content.height(), content.width())
            ink_h = box * (0.38 if self._circle else 0.40)
            if self.text():
                ink_h = max(ink_h, 13.0)
            # 比例来自 tools/glyph_probe.py（实测墨迹高度 / 方框边长）。
            ratio = {"play": 0.63, "pause": 0.57, "prev": 0.53,
                     "next": 0.53}.get(self._glyph, 0.60)
            gs = ink_h / ratio
            if self.text():
                gr = QRectF(content.left() + 11, content.center().y() - gs / 2,
                            gs, gs)
            else:
                # 内容对齐整块 r 而不是 face：face 去掉了 2px 厚度，按 face 居中
                # 会让图标整体上移 1px（实测偏移 -1.3px）。
                gr = QRectF(r.center().x() - gs / 2,
                            r.center().y() - gs / 2 + 1.0 * down, gs, gs)
            draw_media_glyph(p, self._glyph, gr, ink)
            if self.text():
                p.setFont(_font(self, 13, QFont.DemiBold))
                p.setPen(QPen(ink, 1))
                p.drawText(content.adjusted(34, 0, -10, 0),
                           Qt.AlignVCenter | Qt.AlignLeft, self.text())
        elif self.text():
            p.setFont(_font(self, 13, QFont.DemiBold))
            p.setPen(QPen(ink, 1))
            p.drawText(content, Qt.AlignCenter, self.text())

        if self._beam:
            # border-beam：一圈光沿边缘游走，作为「正在播放」的活体信号。
            phase = (time.monotonic() - self._beam_t0) * 0.42
            # 光必须是比底更亮的白，否则在强调色底上根本看不见。
            paint_border_beam(p, face, rad, phase,
                              ink_of(QColor(255, 250, 244), 215),
                              width=1.8, span=0.30)

        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink_of(self._accent, 200), 1.6))
            p.drawRoundedRect(face.adjusted(1, 1, -1, -1), rad, rad)
        p.end()


# ---------------------------------------------------------------- 星空滑块

class StarSlider(QSlider):
    """模型思考强度滑块的 Qt 版：轨道里是一片会漂的星，滑块是果冻圆钮。

    去掉「拖速形变」后保留两件事：轨道已走部分填充星空点阵、按住时圆钮轻微
    压扁；两者都不影响 QSlider 原有键盘/滚轮行为。
    """

    def __init__(self, parent=None, *, height: int = 26):
        super().__init__(Qt.Horizontal, parent)
        self._theme = None
        self._accent = QColor("#c94322")
        self._t0 = time.monotonic()
        self._hover = False
        self._squeeze = 0.0
        self.setFixedHeight(height)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)  # PRISM 参考参数：约 220ms
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_squeeze)
        self._timer = QTimer(self)
        self._timer.setInterval(66)
        self._timer.timeout.connect(self._tick)

    def _set_squeeze(self, v):
        self._squeeze = float(v)
        self.update()

    def _tick(self):
        if self.isVisible():
            self.update()

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        self._sync_timer()
        self.update()

    def set_accent(self, c):
        self._accent = QColor(c)
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self._timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._sync_timer()
        super().leaveEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _sync_timer(self):
        """可见就常驻漂移：只在悬停时动，用户根本看不到「星空」这回事。

        66ms、一条 4px 高的轨道，重绘面积很小；隐藏或 Reduce Motion 时停掉，
        不后台烧 CPU。
        """
        if (self.isVisible() or self._hover) and not reduce_motion():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def mousePressEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._squeeze)
        self._anim.setEndValue(1.0)
        self._anim.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._squeeze)
        self._anim.setEndValue(0.0)
        self._anim.start()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        cy = h / 2.0
        # 真机 1:1 看，16px 的钮配 6px 的槽太小，且贴着边缘的同色环会和描边
        # 挤成一圈——读出来是「空心圈」而不是一颗钮。钮放大到 19px，环去掉，
        # 身份改由槽里的主色条承担。
        knob_r = 9.5
        hor = self.orientation() == Qt.Horizontal
        span = (w - knob_r * 2) if hor else (h - knob_r * 2)
        lo, hi = self.minimum(), self.maximum()
        frac = 0.0 if hi == lo else (self.value() - lo) / float(hi - lo)
        x0 = knob_r if hor else cy
        kx = x0 + span * frac
        dark = self._theme is None or getattr(self._theme, "appearance",
                                              "dark") == "dark"
        # 和播放器那条进度杆同一套「刻槽 + 厚度钮」：4px 的平线只能算一根
        # 尺子，加粗到 5px 并把上缘收暗、下缘接光，才是一条能按进去的槽。
        track_h = 6.0
        tr = track_h / 2.0
        track = QRectF(x0, cy - tr, span, track_h)
        # 凹槽必须比它所在的面更深，才叫槽。浅色主题的 surface_sunken(#F3F3F3)
        # 比白卡还亮，照它画等于没画 —— 浅色单独压一档。
        groove = (_tok(self._theme, "surface_sunken", "#070709") if dark
                  else mix(QColor(255, 255, 255), QColor(0, 0, 0), 0.12))
        p.setPen(Qt.NoPen)
        p.setBrush(groove)
        p.drawRoundedRect(track, tr, tr)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tints.black(130 if dark else 40), 1.0))
        p.drawLine(QPointF(track.left() + 3.0, track.top() + 0.8),
                   QPointF(track.right() - 3.0, track.top() + 0.8))
        p.setPen(QPen(tints.white(30 if dark else 150), 1.0))
        p.drawLine(QPointF(track.left() + 3.0, track.bottom() - 0.8),
                   QPointF(track.right() - 3.0, track.bottom() - 0.8))

        # 已走部分：主色 + 顶部一道细高光 + 底部压暗，读成「嵌在槽里的实体条」
        fill_w = max(0.0, kx - x0)
        if fill_w > 1.0:
            fill = QRectF(track.left(), track.top(), fill_w, track_h)
            grad = QLinearGradient(fill.topLeft(), fill.bottomLeft())
            base = QColor(self._accent)
            grad.setColorAt(0.0, mix(ink_of(base, 240), QColor(255, 255, 255), 0.26))
            grad.setColorAt(0.45, ink_of(base, 225))
            grad.setColorAt(1.0, mix(ink_of(base, 225), QColor(0, 0, 0), 0.30))
            p.setBrush(grad)
            p.drawRoundedRect(fill, tr, tr)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink_of(QColor(255, 255, 255), 120), 1.0))
            p.drawLine(QPointF(fill.left() + tr, fill.top() + 1.0),
                       QPointF(fill.right() - tr, fill.top() + 1.0))

        # 星点铺满整条轨道：原来只在已走部分画，滑杆在最小值时 fill 宽 0，
        # 整条轨道是一根死板子——「星空」这个设计根本看不见。未走部分给暗星。
        # Reduce Motion 下相位固定为 0：定时器停了，但任何一次重绘都会按当前
        # 时间重新算位置，画面照样会跳。
        t = 0.0 if reduce_motion() else (time.monotonic() - self._t0) * 1.9
        p.setClipRect(track.adjusted(-2, -6, 2, 6))
        for i in range(22):
            span_x = max(1.0, track.width())
            sx = track.left() + ((i * 26 + (math.sin(t + i * 0.7) * 8)) % span_x)
            sy = cy + math.sin(i * 2.1 + t * 0.6) * (track_h * 0.30)
            lit = sx <= kx - 0.5
            a = int((70 + 145 * (0.5 + 0.5 * math.sin(t * 1.9 + i * 1.3)))
                    if lit else 46)
            p.setBrush(ink_of(QColor(255, 255, 255), a))
            rad_s = 1.05 if lit else 0.95
            p.drawEllipse(QPointF(sx, sy), rad_s, rad_s)
        p.setClipping(False)

        # 圆钮：按住时横向压扁（果冻）
        sq = self._squeeze
        rx = knob_r * (1.0 - 0.18 * sq)
        ry = knob_r * (1.0 + 0.12 * sq)
        if self._hover and sq < 0.5:
            rx *= 1.06
            ry *= 1.06
        # 厚度：贴地投影 + 侧壁 + 抬起来的面，三层层层错开 —— 舞台的键就是
        # 这么读出来的。原先只有「白圆 + 一圈描边」，所以整条滑杆看着最平。
        lift = 1.8 * (1.0 - 0.55 * sq)
        p.setPen(Qt.NoPen)
        p.setBrush(tints.black(120 if dark else 40))
        p.drawEllipse(QPointF(kx, cy + lift), rx * 0.94, ry * 0.94)
        wall = mix(QColor(255, 255, 255) if not dark else
                   _tok(self._theme, "surface_raised", "#ffffff"),
                   QColor(0, 0, 0), 0.24 if not dark else 0.45)
        p.setBrush(wall)
        p.drawEllipse(QPointF(kx, cy + lift * 0.5), rx, ry)
        # 钮面两种主题都走「亮键帽」：深色下若用主题的 surface_raised 会得到
        # 一个和黑槽几乎同色的暗圆，整条滑杆只剩一根红线，钮等于消失。
        cap = QLinearGradient(QPointF(kx, cy - ry), QPointF(kx, cy + ry))
        if dark:
            cap.setColorAt(0.0, tints.white(238))
            cap.setColorAt(1.0, tints.white(196))
        else:
            cap.setColorAt(0.0, QColor(255, 255, 255))
            cap.setColorAt(1.0, mix(QColor(255, 255, 255), QColor(self._accent),
                                    0.10))
        p.setBrush(cap)
        # 钮的描边和按钮同一套：上缘浅、下缘深，光从上面来。整圈同色的灰线
        # 会让钮读成「画了个圈」，不是一颗有厚度的钮。
        rim = QLinearGradient(QPointF(kx, cy - ry), QPointF(kx, cy + ry))
        rim.setColorAt(0.0, tints.black(24 if not dark else 40))
        rim.setColorAt(1.0, tints.black(104 if not dark else 96))
        p.setPen(QPen(QBrush(rim), 1.0))
        p.drawEllipse(QPointF(kx, cy), rx, ry)
        # 面的上缘受光：一段亮弧，别绕整圈（绕整圈就成了个白圈）
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ink_of(QColor(255, 255, 255), 160 if not dark else 60), 1.2))
        p.drawArc(QRectF(kx - rx + 1.4, cy - ry + 1.4, (rx - 1.4) * 2,
                         (ry - 1.4) * 2), 25 * 16, 130 * 16)
        if self.hasFocus():
            p.setPen(QPen(ink_of(self._accent, 130), 2))
            p.drawEllipse(QPointF(kx, cy), knob_r + 3.5, knob_r + 3.5)
        p.end()


# ---------------------------------------------------------------- 卡片

def paint_optical_disc(p: QPainter, center: QPointF, r: float, angle: float,
                       accent: QColor, *, alpha: int = 26):
    """3D 光学卡片的玻璃圆片/光学环：低 alpha 的同心环 + 一段高光弧。"""
    if r <= 2 or alpha <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    grad = QRadialGradient(center, r)
    base = QColor(accent)
    base.setAlpha(alpha)
    grad.setColorAt(0.0, ink_of(QColor(255, 255, 255), int(alpha * 0.9)))
    grad.setColorAt(0.55, base)
    grad.setColorAt(1.0, ink_of(base, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawEllipse(center, r, r)
    p.setBrush(Qt.NoBrush)
    for i, rr in enumerate((0.92, 0.72, 0.52)):
        ring = QColor(255, 255, 255)
        ring.setAlpha(int(alpha * (1.4 - i * 0.3)))
        p.setPen(QPen(ring, 1.0))
        p.drawEllipse(center, r * rr, r * rr)
    # 一段沿角度的高光弧（原组件的旋转光带）
    arc_col = QColor(255, 255, 255)
    arc_col.setAlpha(min(255, int(alpha * 3.2)))
    p.setPen(QPen(arc_col, 1.8))
    p.drawArc(QRectF(center.x() - r * 0.92, center.y() - r * 0.92, r * 1.84, r * 1.84),
              int(angle * 16) % (360 * 16), 70 * 16)
    p.restore()


class GlassCard(QFrame):
    """3D 光学卡片作为「卡片材质」：磨砂底 + 1px 边 + 右上角一枚慢转的光学圆片。

    ``disc=True`` 时画圆片（用在报告页 hero 这类大卡上）；设置页卡片只留
    磨砂与边缘高光，避免每张卡都在转圈。
    """

    def __init__(self, parent=None, *, disc: bool = False, radius: int = 14,
                 flat: bool = False):
        super().__init__(parent)
        self._theme = None
        self._accent = QColor("#c94322")
        self._disc = bool(disc)
        self._flat = bool(flat)
        self._radius = int(radius)
        self._angle = 0.0
        self._beam = 0.0
        self._timer = None
        self.setAttribute(Qt.WA_StyledBackground, False)

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        self.update()

    def set_accent(self, c):
        self._accent = QColor(c)
        self.update()

    def set_beam(self, on: bool):
        if on and self._timer is None:
            self._timer = QTimer(self)
            self._timer.setInterval(50)
            self._timer.timeout.connect(self._tick)
            self._timer.start()
        elif not on and self._timer is not None:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None
        self._beam = 1.0 if on else 0.0
        self.update()

    def _tick(self):
        self._angle = (self._angle + 0.55) % 360.0
        self._beam = (self._beam + 0.006) % 1.0
        self.update()

    def paintEvent(self, e):
        if self._flat:
            # 编辑排版式分组：不画底、不画边，只由行之间的发丝线分组，
            # 与 LyricDeck 设置页的「无卡片」版式一致。
            return
        theme = resolve_theme(self, self._theme)
        accent = _tok(theme, "accent_fill", "#c94322")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        rad = self._radius
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        base = _tok(theme, "surface_raised", "#ffffff")
        base.setAlpha(236 if (theme is not None and theme.appearance == "light") else 246)
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawPath(path)
        # 磨砂高光：左上斜向一层极淡白光，读成玻璃而不是纯色块
        sheen = QLinearGradient(r.topLeft(), r.bottomRight())
        sheen.setColorAt(0.0, ink_of(QColor(255, 255, 255), 14))
        sheen.setColorAt(0.45, ink_of(QColor(255, 255, 255), 0))
        p.setBrush(sheen)
        p.drawPath(path)
        if self._disc:
            # 圆片放在右缘外侧一半、半径收小：原组件是卡片里的主视觉，
            # 在这里只是「材质签名」，不能压到角标和折线。
            paint_optical_disc(p, QPointF(r.right() - r.height() * 0.12,
                                          r.center().y()),
                               r.height() * 0.34, self._angle, accent, alpha=11)
        edge = _tok(theme, "border", "#e7eee9")
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(edge, 1))
        p.drawPath(path)
        if self._beam > 0:
            paint_border_beam(p, r, rad, self._beam, ink_of(self._accent, 190))
        p.end()


class StampCard(QFrame):
    """齿孔邮票卡片：纸面 + 四周半圆齿孔 + 指针带出的纸面高光。"""

    HOLE = 5.0

    def __init__(self, parent=None, *, radius: int = 10):
        super().__init__(parent)
        self._theme = None
        self._hover_p = None
        self._radius = int(radius)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setMouseTracking(True)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def mouseMoveEvent(self, e):
        self._hover_p = e.position()
        self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._hover_p = None
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        theme = resolve_theme(self, self._theme)
        h = self.HOLE
        r = QRectF(h, h, self.width() - 2 * h, self.height() - 2 * h)
        rad = self._radius
        paper = _tok(theme, "surface_raised", "#ffffff")
        paper.setAlpha(240)
        p.setPen(Qt.NoPen)
        p.setBrush(paper)
        p.drawRoundedRect(r, rad, rad)

        if self._hover_p is not None:
            g = QRadialGradient(self._hover_p, max(60.0, r.width() * 0.6))
            g.setColorAt(0.0, ink_of(QColor(255, 255, 255), 26))
            g.setColorAt(1.0, ink_of(QColor(255, 255, 255), 0))
            p.setBrush(g)
            p.drawRoundedRect(r, rad, rad)

        # 描边先画，齿孔后打：齿孔要能咬断边线，否则读成「卡片里一圈虚线」。
        edge = _tok(theme, "border", "#e7eee9")
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(edge, 1))
        p.drawRoundedRect(r, rad, rad)

        # 齿孔：本控件的 backing store 不透明，Clear 会露白，只能填页面底色；
        # 压低对比（半透明 + 略小的孔）才不会读成一圈虚线。
        bgc = _tok(theme, "bg", "#0d0d10")
        bgc.setAlpha(150)
        p.setPen(Qt.NoPen)
        p.setBrush(bgc)
        step = 15.0
        hr = h * 0.70
        x = r.left() + rad + 2
        while x < r.right() - rad - 2:
            p.drawEllipse(QPointF(x, r.top()), hr, hr)
            p.drawEllipse(QPointF(x, r.bottom()), hr, hr)
            x += step
        y = r.top() + rad + 2
        while y < r.bottom() - rad - 2:
            p.drawEllipse(QPointF(r.left(), y), hr, hr)
            p.drawEllipse(QPointF(r.right(), y), hr, hr)
            y += step
        p.end()


class CrumpledPaper(QWidget):
    """揉皱纸张展开：纸团随出现进度摊平，折痕由一组三角面拼出。"""

    def __init__(self, parent=None, *, radius: int = 14):
        super().__init__(parent)
        self._theme = None
        self._radius = int(radius)
        self._unfold = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(520)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_unfold)

    def _set_unfold(self, v):
        self._unfold = float(v)
        self.update()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if self._unfold < 1.0:
            self._anim.stop()
            self._anim.setStartValue(self._unfold)
            self._anim.setEndValue(1.0)
            self._anim.start()

    def paintEvent(self, _e):
        theme = resolve_theme(self, self._theme)
        if getattr(theme, "appearance", "dark") != "dark":
            # 浅色纸面上再叠一张大白卡，会变回「满屏一个框」的老样子；
            # 空态内容直接落在页面上，和其它页的去卡片语言一致。
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        rad = self._radius
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        paper = _tok(theme, "surface_raised", "#ffffff")
        paper.setAlpha(238)
        p.setPen(Qt.NoPen)
        p.setBrush(paper)
        p.drawPath(path)

        k = self._unfold
        # 折痕：几条从中心放射的三角面，展开时逐渐变淡、变平
        p.setClipPath(path)
        import random
        rnd = random.Random(4096)
        cx, cy = r.center().x(), r.center().y()
        for i in range(9):
            a0 = rnd.uniform(0, math.tau)
            a1 = a0 + rnd.uniform(0.5, 1.2)
            reach = r.width() * rnd.uniform(0.5, 0.85)
            # 纸面明暗只能差几个灰阶：早先 alpha 到 24，整张卡变成了放射光海报。
            shade = rnd.choice((-1, 1)) * rnd.uniform(3, 7) * (1.0 - k * 0.75)
            col = QColor(0, 0, 0, int(abs(shade) * 1.6)) if shade < 0 else \
                QColor(255, 255, 255, int(shade * 1.6))
            tri = QPainterPath()
            tri.moveTo(cx, cy)
            tri.lineTo(cx + math.cos(a0) * reach, cy + math.sin(a0) * reach)
            tri.lineTo(cx + math.cos(a1) * reach, cy + math.sin(a1) * reach)
            tri.closeSubpath()
            p.setBrush(col)
            p.drawPath(tri)
        # 折痕线
        p.setBrush(Qt.NoBrush)
        for i in range(7):
            a = rnd.uniform(0, math.tau)
            col = QColor(0, 0, 0, int(13 * (1.0 - k * 0.7)))
            p.setPen(QPen(col, 1))
            p.drawLine(QPointF(cx, cy),
                       QPointF(cx + math.cos(a) * r.width() * 0.6,
                               cy + math.sin(a) * r.height() * 0.6))
        p.setClipping(False)
        edge = ink_of(_tok(resolve_theme(self, self._theme), "border_strong", "#c3cdc7"), 120)
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


class GlassFolderFrame(QFrame):
    """玻璃文件夹：磨砂文件夹底 + 顶部扇形抽出的文件角，用在歌单导入卡。"""

    def __init__(self, parent=None, *, radius: int = 14, flat: bool = False):
        super().__init__(parent)
        self._theme = None
        self._accent = QColor("#c94322")
        self._radius = int(radius)
        self._flat = bool(flat)
        self.setAttribute(Qt.WA_StyledBackground, False)

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        self.update()

    def paintEvent(self, e):
        if self._flat:
            return          # 编辑排版：只做容器，分组交给上下的发丝线
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        rad = self._radius
        theme = resolve_theme(self, self._theme)
        # 文件夹轮廓必须完全落在控件矩形内：早先让 tab 探出顶边，
        # 会和外面那层卡片的描边叠成一道豁口，比不画还难看。
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        fill = _tok(theme, "surface_raised", "#ffffff")
        fill.setAlpha(252)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawPath(path)
        edge = ink_of(_tok(theme, "border_strong", "#c3cdc7"), 130)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(edge, 1))
        p.drawPath(path)
        # 顶沿内高光：只留一条 1px，读作玻璃的接光。
        # 原来这里是一条 132×9 的「文件夹标签」色块，没有文字，浅色下就是
        # 一道脏横条（实拍被读成进度条残影），比不画更难看。
        light = tints.black() if theme is None or theme.appearance != "dark" \
            else tints.white()
        p.setPen(QPen(ink_of(light, 16), 1))
        p.drawLine(QPointF(r.left() + rad, r.top() + 1.5),
                   QPointF(r.right() - rad, r.top() + 1.5))
        p.end()


# ---------------------------------------------------------------- 胶囊下拉

class BlisterCombo(QComboBox):
    """胶囊弹出下拉（LeiBox blister-dropdown）：控件本体是一枚「铝箔+胶囊」字段。

    选中项读作嵌在药槽里的胶囊，右侧留一格空槽；点开后的弹层仍交给 QSS 列表，
    这里只重画关闭态，避免把整个 popup 也一起拆开。
    """

    def __init__(self, parent=None, *, height: int = 34):
        super().__init__(parent)
        self._theme = None
        self._accent = QColor("#c94322")
        self._h = int(height)
        self.setFixedHeight(self._h)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        # 关闭态自己整块重画，QSS 的 :hover 到不了这里，四态得手画。
        self.setAttribute(Qt.WA_Hover, True)
        self._key_focus = False
        # 弹层打开时 chevron 转 180°，作为「展开了」的唯一动效信号。
        self._open = 0.0
        self._open_anim = QVariantAnimation(self)
        self._open_anim.setDuration(150)
        self._open_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._open_anim.valueChanged.connect(self._set_open)

    def focusInEvent(self, event):
        # 与 _FocusRingByKeyboard 同一口径：只有键盘进入才留焦点环，
        # 鼠标点开下拉后焦点留在控件上，不然关掉弹层还挂一圈主色。
        self._key_focus = event.reason() in (Qt.TabFocusReason,
                                             Qt.BacktabFocusReason)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._key_focus = False
        self.update()
        super().focusOutEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def _set_open(self, v):
        self._open = float(v)
        self.update()

    def _animate_open(self, target: float):
        if reduce_motion():
            self._open_anim.stop()
            self._set_open(target)
            return
        self._open_anim.stop()
        self._open_anim.setStartValue(self._open)
        self._open_anim.setEndValue(target)
        self._open_anim.start()

    def showPopup(self):
        self._animate_open(1.0)
        super().showPopup()

    def hidePopup(self):
        self._animate_open(0.0)
        super().hidePopup()

    def set_theme(self, theme):
        self._theme = theme
        if theme is not None:
            self._accent = _tok(theme, "accent_fill", "#c94322")
        self.update()

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(max(s.width(), 140), self._h)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        # 参考稿的 select：内凹底 + 一道发丝边 + 8px 圆角，值就是一行左对齐正文；
        # 原来的「铝箔 + 胶囊值」是双层描边，读数像两个控件套在一起。
        rad = 8.0
        theme = resolve_theme(self, self._theme)
        if not self.isEnabled():
            p.setOpacity(0.45)
        hovered = self.underMouse() and self.isEnabled()
        active = hovered or self._open > 0.05
        fill = _tok(theme, "surface_hover" if active else "surface_sunken", "#eae7df")
        if active:
            p.setPen(QPen(ink_of(self._accent, 130), 1))
        else:
            p.setPen(QPen(_tok(theme, "border_strong", "#c3cdc7"), 1))
        p.setBrush(fill)
        p.drawRoundedRect(r, rad, rad)

        # 当前值：一行正文，左边距与其它控件对齐
        text = self.currentText()
        f = _font(self, 13, QFont.Medium)
        p.setFont(f)
        fm = p.fontMetrics()
        p.setPen(QPen(_tok(theme, "text", "#1b1a18"), 1))
        body = r.adjusted(12.0, 0, -30.0, 0)
        p.drawText(body, Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(text, Qt.ElideRight, int(body.width())))

        # 右侧 chevron：展开时旋转 180°，箭头朝上
        col = _tok(resolve_theme(self, self._theme), "text_muted", "#7b8a83")
        pen = QPen(col, 1.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx = r.right() - 13.0
        cy = r.center().y()
        p.save()
        p.translate(cx, cy)
        p.rotate(180.0 * self._open)
        # 顶点在 +2、两端在 -2：墨迹正好以控件中心为中心（原来 cy-1 整体偏高）。
        p.drawLine(QPointF(-4.0, -2.0), QPointF(0.0, 2.0))
        p.drawLine(QPointF(0.0, 2.0), QPointF(4.0, -2.0))
        p.restore()
        if self.hasFocus() and self._key_focus:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink_of(self._accent, 200), 1.6))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), rad - 1, rad - 1)
        p.end()


# ---------------------------------------------------------------- 空态 / Toast

class EmptyState(QFrame):
    """PRISM 空态卡：柔和表面 + 标题/描述 + 可选操作入口。

    用于报告/歌单/音乐库等页面在没有数据时替代空白区域，避免"一页空壳"。
    """

    action_clicked = Signal()

    def __init__(self, parent=None, *, title: str = "", description: str = "",
                 action_text: str = "", min_height: int = 200):
        super().__init__(parent)
        self._theme = None
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setMinimumHeight(int(min_height))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(8)
        root.addStretch(1)
        self._title_label = QLabel(title, self)
        self._title_label.setObjectName("emptyTitle")
        self._title_label.setAlignment(Qt.AlignCenter)
        self._title_label.setFont(_font(self, 17, QFont.DemiBold))
        root.addWidget(self._title_label)
        self._desc_label = QLabel(description, self)
        self._desc_label.setObjectName("emptyDesc")
        self._desc_label.setAlignment(Qt.AlignCenter)
        self._desc_label.setWordWrap(True)
        self._desc_label.setFont(_font(self, 13))
        self._desc_label.setVisible(bool(description))
        root.addWidget(self._desc_label)
        self._action = None
        if action_text:
            self._action = TactileButton(action_text, self)
            self._action.clicked.connect(self.action_clicked.emit)
            root.addSpacing(6)
            root.addWidget(self._action, 0, Qt.AlignHCenter)
        root.addStretch(1)
        self._apply_text_color()

    def set_text(self, title: str, description: str = "") -> None:
        self._title_label.setText(title)
        self._desc_label.setText(description)
        self._desc_label.setVisible(bool(description))

    def set_theme(self, theme) -> None:
        self._theme = theme
        if self._action is not None:
            self._action.set_theme(theme)
        self._apply_text_color()
        self.update()

    def _apply_text_color(self) -> None:
        theme = resolve_theme(self, self._theme)
        title = _tok(theme, "text", "#EDEDEF").name()
        desc = _tok(theme, "text_muted", "#8E8E9A").name()
        self._title_label.setStyleSheet("color: %s;" % title)
        self._desc_label.setStyleSheet("color: %s;" % desc)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        theme = resolve_theme(self, self._theme)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        rad = float(getattr(theme, "r_card", 14) if theme is not None else 14)
        p.setBrush(_tok(theme, "surface_raised", "#1E1E24"))
        p.setPen(QPen(_tok(theme, "border", "#33363D"), 1))
        p.drawRoundedRect(r, rad, rad)
        p.end()


class Toast(QFrame):
    """单条提示条：父窗口顶部浮层，淡入 → 停留 → 淡出。"""

    finished = Signal()

    def __init__(self, parent, text: str, *, duration: int = 2600):
        super().__init__(parent)
        self._text = str(text)
        self._duration = int(duration)
        self._theme = None
        self._opacity = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFont(_font(self, 13))
        width = min(460, max(180, self.fontMetrics().horizontalAdvance(self._text) + 56))
        self.resize(width, 42)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_opacity)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

    def set_theme(self, theme) -> None:
        self._theme = theme
        self.update()

    def _set_opacity(self, value) -> None:
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    def start(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.move(max(0, (parent.width() - self.width()) // 2), 16)
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer.start(self._duration)

    def _fade_out(self) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._opacity)
        self._anim.setEndValue(0.0)
        self._anim.start()
        self._anim.finished.connect(self._finish_once)

    def _finish_once(self) -> None:
        try:
            self._anim.finished.disconnect(self._finish_once)
        except (RuntimeError, TypeError):
            pass
        self.hide()
        self.finished.emit()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._opacity)
        theme = resolve_theme(self, self._theme)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        rad = min(21.0, r.height() / 2.0)
        p.setBrush(_tok(theme, "surface_raised", "#1E1E24"))
        p.setPen(QPen(_tok(theme, "border_strong", "#4A4A52"), 1))
        p.drawRoundedRect(r, rad, rad)
        p.setFont(self.font())
        p.setPen(QPen(_tok(theme, "text", "#EDEDEF"), 1))
        p.drawText(r.adjusted(20.0, 0.0, -20.0, 0.0),
                   Qt.AlignVCenter | Qt.AlignLeft, self._text)
        p.end()


class ToastStack(QObject):
    """提示队列：同一时刻只显示一条，自动排队消隐。"""

    def __init__(self, host, parent=None):
        super().__init__(parent or host)
        self._host = host
        self._queue: list = []
        self._active = None

    def push(self, text: str, duration: int = 2600) -> None:
        self._queue.append((str(text), int(duration)))
        self._next()

    def _next(self) -> None:
        if self._active is not None or not self._queue:
            return
        text, duration = self._queue.pop(0)
        toast = Toast(self._host, text, duration=duration)
        toast.finished.connect(lambda: self._on_finished(toast))
        self._active = toast
        toast.start()

    def _on_finished(self, toast) -> None:
        if self._active is toast:
            self._active = None
        toast.deleteLater()
        QTimer.singleShot(120, self._next)
