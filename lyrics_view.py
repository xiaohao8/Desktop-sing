# -*- coding: utf-8 -*-
"""Main player window for Desktop-sing.

The desktop lyric bar stays available as mini mode. This module owns the larger
player experience: library navigation, a full lyric stage, local listening
history and the on-device report.
"""
from __future__ import annotations

import math
import os

import threading
import time
import re
from collections import OrderedDict
from datetime import datetime

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPropertyAnimation, QPoint, QPointF, QRectF, QSize, Qt,
    QThread, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter,
    QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QLineEdit, QFileDialog,
    QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
    QScrollArea, QSizeGrip, QSizePolicy, QSlider, QSpacerItem,
    QStackedWidget, QVBoxLayout,
    QWidget,
)

import ui_glass
import ui_theme
from ui import leibox
from ui import leibox_widgets as lbw
from i18n import UI_LANG_LABELS, UI_LANGS
from ui import tints
from ui.stage import chrome as stage_chrome, light_wash, placeholder as stage_placeholder
from ui.chrome import make_media_icon


INK = ui_theme.VIEW_INK
INK_SOFT = ui_theme.VIEW_INK_SOFT
PAPER = ui_theme.VIEW_PAPER
PAPER_DEEP = ui_theme.VIEW_PAPER_DEEP
VERMILION = ui_theme.VIEW_VERMILION
STAGE = ui_theme.VIEW_STAGE
STAGE_SOFT = ui_theme.VIEW_STAGE_SOFT
LINE = "rgba(24,28,34,18)"

_UI_FONT_FAMILY_CACHE = None


def _tc(value, fallback=ui_theme.VIEW_TEXT_FALLBACK):
    """主题令牌是 CSS 字符串（rgba(...)），QColor("rgba(...)") 会静默解析成
    纯黑（alpha=255）——浅色界面上那些「黑印」就是这么来的。绘制取色统一
    走这里，交给能解析 rgba 的解析器。"""
    return ui_glass.qcolor(value, fallback)


def _ui_font_family() -> str:
    global _UI_FONT_FAMILY_CACHE
    if _UI_FONT_FAMILY_CACHE:
        return _UI_FONT_FAMILY_CACHE
    try:
        from PySide6.QtGui import QFontDatabase
        fams = set(QFontDatabase.families())
        for name in ("Noto Sans SC", "DingTalk JinBuTi",
                     "Alibaba PuHuiTi 3.0", "LXGW WenKai"):
            if name in fams:
                _UI_FONT_FAMILY_CACHE = name
                return name
    except Exception:
        pass
    try:
        _UI_FONT_FAMILY_CACHE = QApplication.font().family()
    except Exception:
        _UI_FONT_FAMILY_CACHE = "Noto Sans SC"
    return _UI_FONT_FAMILY_CACHE


def reset_ui_font_cache():
    """Invalidate the font choice after bundled/downloaded fonts are loaded."""
    global _UI_FONT_FAMILY_CACHE
    _UI_FONT_FAMILY_CACHE = None


def _identity(s: str) -> str:
    return s


def _pick_ui_font(px: int, bold: bool = False, serif: bool = False) -> QFont:
    family = _ui_font_family()
    if serif:
        try:
            from PySide6.QtGui import QFontDatabase
            if "Georgia" in QFontDatabase.families():
                family = "Georgia"
        except Exception:
            pass
    f = QFont(family)
    # The offscreen Windows platform has no font database by default. Setting an
    # explicit family there would render every glyph as a box; fall back to the
    # application font when no family is actually available.
    try:
        from PySide6.QtGui import QFontDatabase
        if family not in QFontDatabase.families():
            f = QFont(QApplication.font())
    except Exception:
        pass
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def _format_duration(seconds: float, tr) -> str:
    """Human-friendly duration for rows and cards.

    A 20-second preview must not render as “0 分钟” in history: that looks like
    a broken counter. Show seconds below one minute, whole minutes above it.
    """
    sec = max(0.0, float(seconds or 0.0))
    if sec < 60.0:
        return "%d %s" % (int(round(sec)), tr("秒"))
    return "%d %s" % (int(round(sec / 60.0)), tr("分钟"))


def _format_clock(seconds: float) -> str:
    sec = max(0, int(float(seconds or 0.0)))
    return "%d:%02d" % (sec // 60, sec % 60)


def _format_last_played(timestamp, tr) -> str:
    try:
        moment = datetime.fromtimestamp(float(timestamp or 0.0))
        now = datetime.now()
        if moment.date() == now.date():
            return moment.strftime("%H:%M")
        if moment.year == now.year:
            return moment.strftime("%m-%d %H:%M")
        return moment.strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, TypeError, ValueError):
        return tr("仅本机记录")


def _history_track_adapter(track):
    """Map the local listening record into the history view model.

    Cover, duration, position and source/resume fields are intentionally kept
    optional until the backend contract is delivered. Missing fields remain
    absent instead of being replaced by mock values.
    """
    track = track or {}
    return {
        "title": track.get("title") or "",
        "artist": track.get("artist") or "",
        "seconds": max(0.0, float(track.get("seconds") or 0.0)),
        "plays": max(0, int(track.get("plays") or 0)),
        "days": max(0, int(track.get("days") or 0)),
        "last": track.get("last"),
        "cover": (track.get("cover") or "").strip(),
        "duration": max(0.0, float(track.get("duration") or 0.0)),
        "position": max(0.0, float(track.get("position") or 0.0)),
        "source": (track.get("source") or "").strip(),
        "resume_id": (track.get("resume_id") or "").strip(),
    }


from playlists import (  # noqa: F401
    _PinnedHTTPConnection,
    _PinnedHTTPSConnection,
    _decode_playlist,
    _extract_playlist_url,
    _fetch_kugou_playlist_tracks,
    _fetch_kuwo_playlist_tracks,
    _fetch_migu_playlist_tracks,
    _fetch_netease_playlist_tracks,
    _fetch_playlist_bytes,
    _fetch_qq_playlist_tracks,
    _host_matches,
    _is_playlist_source_line,
    _kugou_api_payload,
    _kugou_global_id_in_url,
    _kugou_playlist_global_id,
    _kugou_playlist_host,
    _kugou_playlist_id_in_url,
    _kugou_signature,
    _kuwo_playlist_host,
    _kuwo_playlist_id_in_url,
    _load_playlist_tracks,
    _migu_api_host,
    _migu_playlist_host,
    _migu_playlist_id_in_url,
    _netease_playlist_host,
    _netease_playlist_id_in_url,
    _parse_m3u,
    _parse_netease_playlist_payload,
    _parse_qq_playlist_payload,
    _platform_follow,
    _platform_playlist_id_from_url,
    _platform_request_once,
    _playlist_error_message,
    _playlist_host_is_public,
    _playlist_is_platform_url,
    _playlist_numeric_query_id,
    _playlist_platform_kind,
    _playlist_public_addresses,
    _playlist_query,
    _playlist_request_once,
    _qq_follow,
    _qq_playlist_host,
    _qq_playlist_id_from_url,
    _qq_playlist_id_in_url,
    _qq_request_once,
    _safe_playlist_url,
    _KUGOU_ANDROID_UA,
    _KUGOU_APP_ID,
    _KUGOU_CLIENT_VERSION,
    _KUGOU_MID,
    _KUGOU_MOBILE_UA,
    _KUGOU_PLAYLIST_HOSTS,
    _KUGOU_SIGN_SALT,
    _KUWO_PLAYLIST_HOSTS,
    _MAX_PLAYLIST_FILE_BYTES,
    _MAX_PLAYLIST_TRACKS,
    _MIGU_API_HOSTS,
    _MIGU_PLAYLIST_HOSTS,
    _NETEASE_PLAYLIST_HOSTS,
    _PLAYLIST_URL_RE,
    _QQ_PLAYLIST_HOSTS,
    parse_playlist_url,
)


def _history_cover_loader(track):
    """Read a cover produced by the shared local cover cache.

    The disk cache is populated by the backend cover pipeline; the UI only
    reads the contract path and never fabricates a hash or file.
    """
    cover_hash = (track.get("cover") or "").strip()
    if not cover_hash:
        return None
    cache = _history_cover_loader._cache
    if cover_hash in cache:
        cache.move_to_end(cover_hash)
        return cache[cover_hash][0]
    path = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                        "Desktop-sing", "covers", cover_hash + ".png")
    pixmap = QPixmap(path)
    if pixmap.isNull():
        return None
    estimated_bytes = pixmap.width() * pixmap.height() * 4
    cache[cover_hash] = (pixmap, estimated_bytes)
    while sum(item[1] for item in cache.values()) > 50 * 1024 * 1024:
        cache.popitem(last=False)
    return pixmap


_history_cover_loader._cache = OrderedDict()


def _is_current_history_track(track, song, current_resume_id=""):
    track = track or {}
    song = song or {}
    resume_id = (track.get("resume_id") or "").strip()
    current_resume_id = (current_resume_id or "").strip()
    if resume_id or current_resume_id:
        return bool(resume_id) and bool(current_resume_id) \
            and resume_id == current_resume_id
    source = (track.get("source") or "").strip()
    if source and song.get("source"):
        return source == (song.get("source") or "").strip()
    return ((track.get("title") or "").strip().lower()
            == (song.get("title") or "").strip().lower()
            and (track.get("artist") or "").strip().lower()
            == (song.get("artist") or "").strip().lower())


def _draw_icon(p: QPainter, kind: str, r: QRectF, color: QColor):
    """Small line icons drawn with primitives, so no icon font is required."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(color, max(1.4, r.width() * 0.085),
                  Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    if kind == "play":
        path = QPainterPath()
        path.moveTo(x + w * 0.34, y + h * 0.20)
        path.lineTo(x + w * 0.78, y + h * 0.50)
        path.lineTo(x + w * 0.34, y + h * 0.80)
        path.closeSubpath()
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawPath(path)
    elif kind == "pause":
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(x + w * 0.30, y + h * 0.22, w * 0.12, h * 0.56), 1.5, 1.5)
        p.drawRoundedRect(QRectF(x + w * 0.58, y + h * 0.22, w * 0.12, h * 0.56), 1.5, 1.5)
    elif kind == "prev":
        p.drawLine(QPoint(int(x + w * 0.28), int(y + h * 0.22)),
                   QPoint(int(x + w * 0.28), int(y + h * 0.78)))
        path = QPainterPath()
        path.moveTo(x + w * 0.72, y + h * 0.22)
        path.lineTo(x + w * 0.38, y + h * 0.50)
        path.lineTo(x + w * 0.72, y + h * 0.78)
        path.closeSubpath()
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawPath(path)
    elif kind == "next":
        p.drawLine(QPoint(int(x + w * 0.72), int(y + h * 0.22)),
                   QPoint(int(x + w * 0.72), int(y + h * 0.78)))
        path = QPainterPath()
        path.moveTo(x + w * 0.28, y + h * 0.22)
        path.lineTo(x + w * 0.62, y + h * 0.50)
        path.lineTo(x + w * 0.28, y + h * 0.78)
        path.closeSubpath()
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawPath(path)
    elif kind == "report":
        # 三根等宽圆头柱，不带基线：带基线时三条竖线在小尺寸下会被读成「山」。
        bar_w = w * 0.16
        for cx, top in ((0.22, 0.34), (0.42, 0.16), (0.62, 0.26)):
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(
                QRectF(x + w * cx, y + h * top,
                       bar_w, y + h * 0.80 - (y + h * top)),
                bar_w / 2.0, bar_w / 2.0)
    elif kind == "history":
        p.drawEllipse(QRectF(x + w * 0.18, y + h * 0.18, w * 0.64, h * 0.64))
        p.drawLine(QPoint(int(x + w * 0.50), int(y + h * 0.32)),
                   QPoint(int(x + w * 0.50), int(y + h * 0.52)))
        p.drawLine(QPoint(int(x + w * 0.50), int(y + h * 0.52)),
                   QPoint(int(x + w * 0.65), int(y + h * 0.62)))
    elif kind == "settings":
        # 三档推子：齿轮的辐条在 18px 下会被读成太阳，推子没有歧义。
        knob = w * 0.075
        for yy, xx in ((0.30, 0.38), (0.50, 0.64), (0.70, 0.46)):
            p.drawLine(QPointF(x + w * 0.16, y + h * yy),
                       QPointF(x + w * 0.84, y + h * yy))
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(x + w * xx, y + h * yy), knob, knob)
            p.setPen(QPen(color, max(1.4, w * 0.085),
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
    elif kind == "mini":
        p.drawRoundedRect(QRectF(x + w * 0.16, y + h * 0.28, w * 0.68, h * 0.44), 3, 3)
        p.drawLine(QPoint(int(x + w * 0.50), int(y + h * 0.82)),
                   QPoint(int(x + w * 0.50), int(y + h * 0.94)))
    elif kind == "expand":
        for sx, sy, dx, dy in ((0.18, 0.18, 0.42, 0.42),
                               (0.82, 0.18, 0.58, 0.42),
                               (0.18, 0.82, 0.42, 0.58),
                               (0.82, 0.82, 0.58, 0.58)):
            p.drawLine(QPoint(int(x + w * sx), int(y + h * sy)),
                       QPoint(int(x + w * dx), int(y + h * dy)))
    elif kind == "note":
        # 单音符：实心符头 + 右侧符干 + 向下弯的小符尾。
        # 早先是「细符干 + 向上折的一横 + 偏小的符头」，20px 下会被读成
        # 一根弯折的铁丝（播放条 54px 小封面尤其明显）。
        head_r = w * 0.135
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(x + w * 0.40, y + h * 0.69),
                      head_r, head_r * 0.80)
        stem_x = x + w * 0.515
        p.setPen(QPen(color, max(1.4, w * 0.085),
                      Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(stem_x, y + h * 0.69),
                   QPointF(stem_x, y + h * 0.23))
        flag = QPainterPath()
        flag.moveTo(stem_x, y + h * 0.23)
        flag.cubicTo(x + w * 0.70, y + h * 0.30,
                     x + w * 0.75, y + h * 0.44,
                     x + w * 0.65, y + h * 0.56)
        p.setBrush(Qt.NoBrush)
        p.drawPath(flag)
    p.restore()


def _app_icon_pixmap(size: int) -> QPixmap:
    """应用自己的品牌图标（icon.png），缺失时返回空图。

    与 lyrics_overlay.make_app_icon() 同源，但这里要的是**位图**（QLabel
    显示用），不是 QIcon。歌词覆盖层不能被 lyrics_view 在模块级 import
    （会循环），所以在运行时惰性导入 —— 此时两个模块都已加载完毕。
    """
    try:
        import lyrics_overlay as lo
        icon = lo.make_app_icon()
    except Exception:
        return QPixmap()
    if icon.isNull():
        return QPixmap()
    return icon.pixmap(size, size)


def _icon(kind: str, color: str = INK, size: int = 18) -> QIcon:
    # 2x 位图交给 Qt 自己缩：声明 devicePixelRatio(2) 后 QIcon.paint 只取到
    # 左上角一块，播放/上一首的图形会被裁掉半个（2.0.13 实测）。
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    _draw_icon(p, kind, QRectF(1, 1, size * 2 - 2, size * 2 - 2), QColor(color))
    p.end()
    return QIcon(pm)


class NavButton(lbw.GlassNavButton):
    """侧栏导航项（LeiBox glass-tab-menu 的 Qt 版）。

    自身只画图标+文字；选中块由 Sidebar 统一画，才能在条目之间滑动。
    """

    def __init__(self, text: str, icon_kind: str, parent=None):
        super().__init__(text, icon_kind, parent)
        self.setObjectName("nav")
        self.setMinimumHeight(44)

    def set_theme(self, theme):
        super().set_theme(theme)

    def _update_icon(self):
        # 图标改由 paintEvent 直接矢量绘制，不再维护位图 QIcon。
        self.update()


class _SizeGrip(QSizeGrip):
    """Transparent grip with three dots, kept inside the rounded shell."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: none;")
        self._dot = tints.white(92)

    def set_theme(self, theme):
        # 三点手柄在浅色下用半透明墨点，别做成三颗黑芝麻
        dot = _tc(theme.text_muted)
        dot.setAlpha(120 if theme.appearance == "light" else 96)
        self._dot = dot
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._dot)
        for x, y in ((11, 5), (5, 11), (11, 11)):
            p.drawEllipse(QPointF(x, y), 1.3, 1.3)
        p.end()


class TitleBar(QWidget):
    minimize_requested = Signal()
    maximize_requested = Signal()
    close_requested = Signal()
    report_requested = Signal()
    settings_requested = Signal()
    mini_requested = Signal()
    saver_requested = Signal()

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self._stats = {}
        self._drag = None
        self._theme = None
        self.setFixedHeight(52)
        self.setObjectName("titlebar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 6, 14, 6)
        lay.setSpacing(8)
        # 左上角固定是「应用身份」：自己的图标 + 应用名，永远显示，不随页面
        # 切换而变（2026-11-28 用户要求）。页面名降级成后面一条弱化的 crumb，
        # 只作辅助信息，不再占据左上角。
        self.app_icon = QLabel()
        self.app_icon.setObjectName("appicon")
        self.app_icon.setFixedSize(22, 22)
        self.app_icon.setAlignment(Qt.AlignCenter)
        self._apply_app_icon()
        lay.addWidget(self.app_icon)
        self.app_name = QLabel(tr("桌面歌词"))
        self.app_name.setObjectName("appname")
        lay.addWidget(self.app_name)
        self.app_tag = QLabel("DESKTOP PLAYER")
        self.app_tag.setObjectName("apptag")
        lay.addWidget(self.app_tag)
        self.page_label = QLabel(tr("正在播放"))
        self.page_label.setObjectName("pagecrumb")
        lay.addWidget(self.page_label)
        lay.addStretch(1)

        self.quick_buttons = {}

        b = ui_glass.GlassButton(tr("屏保模式"), variant=ui_glass.GLASS)
        b.setObjectName("quick")
        b.setCursor(Qt.PointingHandCursor)
        b.setIcon(make_media_icon("saver", self._quick_color(), 16))
        b.setIconSize(QSize(16, 16))
        b.clicked.connect(self.saver_requested.emit)
        lay.addWidget(b)
        self.quick_buttons["saver"] = b

        b = ui_glass.GlassButton(tr("迷你模式"), variant=ui_glass.GLASS)
        b.setObjectName("quick")
        b.setCursor(Qt.PointingHandCursor)
        b.setIcon(_icon("mini", self._quick_color(), 16))
        b.setIconSize(QSize(16, 16))
        b.clicked.connect(self.mini_requested.emit)
        lay.addWidget(b)
        self.quick_buttons["mini"] = b

        lay.addSpacing(8)
        self.b_min = self._win_button("min")
        self.b_max = self._win_button("max")
        self.b_close = self._win_button("close")
        self.b_min.clicked.connect(self.minimize_requested.emit)
        self.b_max.clicked.connect(self.maximize_requested.emit)
        self.b_close.clicked.connect(self.close_requested.emit)
        for b in (self.b_min, self.b_max, self.b_close):
            lay.addWidget(b)

    def _win_button(self, kind: str) -> QPushButton:
        b = ui_glass.GlassButton(variant=ui_glass.GHOST)
        b.setObjectName("winclose" if kind == "close" else "winbtn")
        b.setFixedSize(34, 28)
        b.setCursor(Qt.PointingHandCursor)
        b.setProperty("glyph", kind)
        label = {"min": "最小化", "max": "最大化", "close": "关闭"}.get(kind, kind)
        b.setToolTip(self._tr(label))
        b.setAccessibleName(self._tr(label))
        return b

    def _quick_color(self) -> str:
        return self._theme.text_secondary if self._theme is not None else ui_theme.VIEW_TEXT_DARK

    def _apply_app_icon(self):
        """把应用自己的品牌图标（icon.png）放进左上角的小方块。

        22px 是极限了：icon.png 里带 wordmark，缩到 18px 以下文字会糊成
        一团（实测）。所以这里保持 22px，并让方块本身跟着主题走。
        """
        pm = _app_icon_pixmap(22)
        if pm.isNull():
            # 拿不到 icon.png 时不要留一个空白方块，直接隐藏
            self.app_icon.hide()
            return
        self.app_icon.setPixmap(pm)
        self.app_icon.show()

    def set_theme(self, theme):
        self._theme = theme
        # 快速模式按钮和窗口按钮一样必须跟着主题走：默认深色调色板
        # (文字 #F3F0E9)，浅色玻璃底 rgba(255,255,255,.72) 上就是白上白。
        self.quick_buttons["saver"].set_theme(theme)
        self.quick_buttons["saver"].setIcon(
            make_media_icon("saver", self._quick_color(), 16))
        self.quick_buttons["saver"].update()
        self.quick_buttons["mini"].set_theme(theme)
        self.quick_buttons["mini"].setIcon(
            _icon("mini", self._quick_color(), 16))
        self.quick_buttons["mini"].update()
        for b in (self.b_min, self.b_max, self.b_close):
            b.set_theme(theme)
            b.update()

    def retranslate(self):
        self.app_name.setText(self._tr("桌面歌词"))
        self.page_label.setText(self._tr("正在播放"))
        self.quick_buttons["saver"].setText(self._tr("屏保模式"))
        self.quick_buttons["mini"].setText(self._tr("迷你模式"))
        self._win_button_labels()

    def _win_button_labels(self):
        labels = {"min": "最小化", "max": "最大化", "close": "关闭"}
        for kind, button in (("min", self.b_min), ("max", self.b_max),
                             ("close", self.b_close)):
            button.setToolTip(self._tr(labels[kind]))
            button.setAccessibleName(self._tr(labels[kind]))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.window().move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        self.maximize_requested.emit()


class Sidebar(QWidget):
    nav_requested = Signal(str)
    recent_requested = Signal(object)

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self._status_key = "正在读取系统媒体"
        self._status_live = False
        self.setObjectName("sidebar")
        self.setFixedWidth(228)
        self._panel_fill = None
        self._panel_edge = None
        self._divider = None
        self._active_key = "now"
        self._pill_y = None          # 选中块的当前 y（动画用）
        self._pill_anim = QVariantAnimation(self)
        self._pill_anim.setDuration(220)
        self._pill_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._pill_anim.valueChanged.connect(self._set_pill_y)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 22, 18, 20)
        root.setSpacing(8)

        # 应用身份（图标 + 应用名 + 英文副标）统一放在标题栏左上角，永远
        # 显示（2026-11-28 用户要求）。侧栏这里原本还有一份品牌块，现在会
        # 和标题栏里的重复 40px —— 删掉它，侧栏从状态行开始。
        # 状态行用 LeiBox「Dot 工作状态」的胶囊：三点呼吸 + 一句状态，
        # 比原来「● + 文本」的裸标签更容易读成「此刻在做什么」。
        self.status = lbw.DotStatus(tr("正在读取系统媒体"))
        self.status.setObjectName("sidestatus")
        root.addWidget(self.status)
        root.addSpacing(12)

        self.buttons = {}
        for key, text, icon_name in (
                ("now", tr("正在播放"), "play"),
                ("report", tr("听歌报告"), "report"),
                # ("history", tr("歌单"), "history"),
                ("settings", tr("桌面歌词设置"), "settings")):
            b = NavButton(text, icon_name)
            b.clicked.connect(lambda _=False, k=key: self.nav_requested.emit(k))
            self.buttons[key] = b
            root.addWidget(b)

        root.addSpacing(18)
        self.recent_host = QWidget()
        self.recent_host.setObjectName("recentHost")
        recent_root = QVBoxLayout(self.recent_host)
        recent_root.setContentsMargins(0, 0, 0, 0)
        recent_root.setSpacing(8)
        head = QHBoxLayout()
        lb = QLabel(tr("最近播放"))
        lb.setObjectName("sidehead")
        head.addWidget(lb)
        head.addStretch(1)
        self.count = QLabel("0")
        self.count.setObjectName("sidecount")
        head.addWidget(self.count)
        recent_root.addLayout(head)

        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(2)
        recent_root.addLayout(self.recent_box)
        self.recent_host.hide()
        root.addWidget(self.recent_host)
        root.addStretch(1)
        self.set_active("now")

    def set_theme(self, theme):
        # v3：侧栏不再是「窗里套的一块描边面板」，直接融入窗底。
        # 面板描边 + 22px 圆角在浅色主题下会读成「框中框」；现在只靠
        # 选中项的抬起面和留白来分区，右缘用一条 1px 分隔线（见 paintEvent）。
        self._theme = theme
        self._panel_fill = None
        self._panel_edge = None
        self._divider = _tc(theme.divider) if theme is not None else None
        for b in self.buttons.values():
            b.set_theme(theme)
        if hasattr(self, "status"):
            self.status.set_theme(theme)
        self.update()

    def _set_pill_y(self, v):
        self._pill_y = float(v)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        btn = self.buttons.get(getattr(self, "_active_key", ""))
        if btn is not None and self._pill_y is not None:
            accent = (QColor(self._theme.accent_fill)
                      if getattr(self, "_theme", None) is not None
                      else QColor(ui_theme.VIEW_ACCENT_WARM))
            # 悬停在选中项上把薄片再抬一档：选中项自己没有别的 hover 反馈，
            # 不给的话鼠标划过去是「死的」。
            lift = 1.16 if btn.underMouse() else 1.0
            # 选中块严格贴住导航行：以前是写死的 6 / width-30，整块比按钮
            # 左移 16px、右边还短 8px，图标就被推到了白块右侧，很别扭。
            lbw.paint_nav_pill(p, QRectF(btn.x(), self._pill_y, btn.width(),
                                         float(btn.height())), self._theme,
                               accent, active=lift)
        if self._divider is not None and self._divider.alpha() > 0:
            p.setPen(QPen(self._divider, 1))
            p.drawLine(QPointF(self.width() - 0.5, 18.0),
                       QPointF(self.width() - 0.5, self.height() - 18.0))
        p.end()

    def retranslate(self):
        labels = {"now": "正在播放", "report": "听歌报告",
                  "settings": "桌面歌词设置"}
        for key, label in labels.items():
            button = self.buttons.get(key)
            if button is not None:
                button.setText(self._tr(label))
        self._apply_status()

    def _apply_status(self):
        self.status.set_status(self._tr(self._status_key), self._status_live)

    def set_active(self, key: str):
        self._active_key = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
            b._update_icon()
        btn = self.buttons.get(key)
        if btn is None:
            return
        target = float(btn.y())
        if self._pill_y is None:
            # 首次布局还没跑完，等一帧再落位（直接读 geometry 会拿到 0）
            QTimer.singleShot(0, lambda: self._pill_to(self.buttons.get(key)))
            return
        self._pill_to(btn)

    def _pill_to(self, btn):
        if btn is None:
            return
        target = float(btn.y())
        start = self._pill_y if self._pill_y is not None else target
        if abs(target - start) < 0.5:
            self._set_pill_y(target)
            return
        self._pill_anim.stop()
        self._pill_anim.setStartValue(start)
        self._pill_anim.setEndValue(target)
        self._pill_anim.start()

    def set_status(self, text: str, live: bool = False):
        # 60fps 心跳里每帧都调这里；文案没变就别重新 polish 样式
        # （unpolish/polish 会触发整棵控件树的样式重算）。
        if text == self._status_key and bool(live) == self._status_live:
            return
        self._status_key = text
        self._status_live = bool(live)
        self._apply_status()

    def set_recent(self, tracks):
        while self.recent_box.count():
            item = self.recent_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.count.setText(str(len(tracks)))
        if not tracks:
            empty = QLabel(self._tr("暂无播放记录"))
            empty.setObjectName("sideempty")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(54)
            self.recent_box.addWidget(empty)
            return
        for t in tracks[:6]:
            row = QPushButton("%s\n%s" % (t.get("title") or self._tr("未知歌曲"),
                                         t.get("artist") or self._tr("未知歌手")))
            row.setObjectName("recent")
            row.setCursor(Qt.PointingHandCursor)
            row.setMinimumHeight(42)
            row.setToolTip("%s · %s" % (t.get("title", ""),
                                        _format_duration(t.get("seconds", 0), self._tr)))
            row.clicked.connect(lambda _=False, tr_=t: self.recent_requested.emit(tr_))
            self.recent_box.addWidget(row)


class StageBackdrop(QWidget):
    """Paints the cover-tinted wash for the entire now-playing stage."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.accent = QColor(ui_theme.VIEW_ACCENT_WARM)
        self.theme_accent = QColor(ui_theme.VIEW_ACCENT_WARM)
        self.cover = None
        self._base = QColor(STAGE)
        self._scrim = tints.STAGE_SCRIM
        self._dark = True
        self._immersive = False
        self._wash_cache_key = None
        self._wash_pix = None
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        # 四角圆角卡片外侧不绘制：不能再声明「整块不透明」，否则圆角处会留残影。
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)

    def set_theme(self, theme):
        # 浅色走暖白编辑排版，深色保留暖黑舞台；歌词配色在 _lyric_ink 里分档。
        self._dark = theme.appearance == "dark"
        self._base = tints.STAGE_BASE if self._dark else QColor(theme.bg)
        self._scrim = tints.STAGE_SCRIM_WARM if self._dark else tints.white(0)
        self.update()

    def set_cover(self, cover):
        self.cover = cover
        self.update()

    def set_accent(self, color):
        self.accent = QColor(color)
        self.update()

    def set_immersive(self, on: bool):
        on = bool(on)
        if on == self._immersive:
            return
        self._immersive = on
        self._wash_cache_key = None
        self.update()

    def paintEvent(self, e):
        pix = self.render_bg(self.width(), self.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # 舞台是一张内嵌的圆角卡片（与设置页/报告页同一层级关系）。
        # 内嵌卡片：四角统一圆角，外侧露出一圈壳底（浅绿/白）。
        _rr = QPainterPath()
        _rr.addRoundedRect(QRectF(self.rect()), 16, 16)
        p.setClipPath(_rr)
        p.drawPixmap(0, 0, pix)
        # 轨道与点阵（LeiBox cosmic-panels）：在封面染底之上叠一层极淡结构，
        # 舞台不再是一整块纯色；alpha 很低，不跟歌词抢注意力。
        leibox.paint_cosmic(p, QRectF(self.rect()), time.monotonic() * 0.35,
                            self.accent, alpha=0.9)

    def render_bg(self, w: int, h: int) -> QPixmap:
        """渲染专辑纯色舞台背景，缓存后复用。"""
        w, h = max(1, int(w)), max(1, int(h))
        key = (w, h, round(self.devicePixelRatioF(), 2),
               self.accent.rgb(), self._base.rgb(), self._scrim.rgb(),
               self._dark, self._immersive)
        if self._wash_cache_key != key or self._wash_pix is None:
            self._wash_pix = self._render_wash(w, h)
            self._wash_cache_key = key
        return self._wash_pix

    def _render_wash(self, w: int, h: int):
        """舞台底：深色是「暖黑 + 封面光晕」，浅色交给 ui.stage.light_wash。

        旧版把专辑主色整块铺满舞台：无歌时 accent 回落到默认浅蓝，于是
        「蓝背景 + 棕色封面占位 + 棕色播放条」三块颜色互相打架。现在底色
        固定、主色只以低透明度参与，任何封面取色都落在同一条视觉基线上。
        """
        dpr = max(1.0, self.devicePixelRatioF())
        pix = QPixmap(int(w * dpr), int(h * dpr))
        pix.setDevicePixelRatio(dpr)
        p = QPainter(pix)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self._dark:
            light_wash(p, w, h, self._base, QColor(self.accent))
            p.end()
            return pix

        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(0.0, tints.STAGE_BASE_TOP)
        base.setColorAt(0.46, tints.STAGE_BASE_MID)
        base.setColorAt(1.0, tints.STAGE_BASE_BOTTOM)
        p.fillRect(0, 0, w, h, base)

        c = QColor(self.accent)
        wash = QRadialGradient(QPointF(w * 0.29, h * 0.42),
                               max(w, h) * 0.64)
        wash.setColorAt(0.0, tints.with_alpha(c, 48))
        wash.setColorAt(0.50, tints.with_alpha(c, 13))
        wash.setColorAt(1.0, tints.with_alpha(c, 0))
        p.fillRect(0, 0, w, h, wash)

        halo = QRadialGradient(QPointF(w * 0.82, h * 0.30),
                               max(w, h) * 0.40)
        halo.setColorAt(0.0, tints.with_alpha(tints.STAGE_GLOW, 14))
        halo.setColorAt(1.0, tints.with_alpha(tints.STAGE_GLOW, 0))
        p.fillRect(0, 0, w, h, halo)

        vignette = QRadialGradient(QPointF(w * 0.50, h * 0.46),
                                   max(w, h) * 0.74)
        vignette.setColorAt(0.0, tints.black(0))
        vignette.setColorAt(0.66, tints.black(20))
        vignette.setColorAt(1.0, tints.black(100))
        p.fillRect(0, 0, w, h, vignette)

        top = QLinearGradient(0, 0, 0, h * 0.22)
        top.setColorAt(0.0, tints.black(40))
        top.setColorAt(1.0, tints.black(0))
        p.fillRect(QRectF(0, 0, w, h * 0.22), top)
        bottom = QLinearGradient(0, h * 0.70, 0, h)
        bottom.setColorAt(0.0, tints.black(0))
        bottom.setColorAt(1.0, tints.black(104))
        p.fillRect(QRectF(0, h * 0.70, w, h * 0.30), bottom)

        if self._dark:
            # 2-3% 同心唱片纹：围绕唱片的低调签名。透明度随半径衰减，
            # 别让远处的圆弧变成横穿歌词区的生硬大圆；沉浸模式封面已隐藏，
            # 圆心改到舞台中心，纹理仍像从内容里荡开的涟漪。
            p.setBrush(Qt.NoBrush)
            if self._immersive:
                cx, cy = w * 0.5, h * 0.5
            else:
                cx, cy = w * 0.26, h * 0.47
            radius = 46
            limit = max(w, h) * 0.55
            while radius < limit:
                fade = max(0.0, 1.0 - radius / limit)
                p.setPen(QPen(tints.white(int(round(6 * fade))), 1))
                p.drawEllipse(QPointF(cx, cy), radius, radius)
                radius += 16

        # 细颗粒：大面积深色渐变最容易出现色带，一层 3% 噪点把它抹平。
        p.drawTiledPixmap(QRectF(0, 0, w, h), self._grain_pixmap())
        p.end()
        return pix

    _grain_tile = None

    @classmethod
    def _grain_pixmap(cls):
        if cls._grain_tile is None:
            import random

            pm = QPixmap(96, 96)
            pm.fill(Qt.transparent)
            gp = QPainter(pm)
            rng = random.Random(20261130)
            for y in range(96):
                for x in range(96):
                    if rng.random() < 0.12:
                        v = rng.randint(120, 255)
                        gp.setPen(tints.gray(v, 9))
                        gp.drawPoint(x, y)
            gp.end()
            cls._grain_tile = pm
        return cls._grain_tile

class LyricsCanvas(QWidget):
    seek_requested = Signal(float)

    # ---- 手动滚动的时序常量 ----
    SCROLL_RETURN_DELAY = 2.4   # 停手多久后滑回当前句（秒）
    SCROLL_FOLLOW_TAU = 0.075   # 跟随/回弹的指数时间常数（秒，帧率无关）
    SCROLL_FRICTION = 0.22      # 惯性速度衰减时间常数（秒）
    SCROLL_NOTCH_UNITS = 120.0  # Windows 滚轮一格 = 120 angleDelta units
    SCROLL_MIN_VEL = 0.05       # 低于此线速度（行/秒）不再惯性滑行
    SCROLL_MAX_LINES_PER_FRAME = 0.6   # 单帧最多移动多少行（防瞬移）

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.lines = []
        self.trans = {}
        self.cur_idx = -1
        self.pos = 0.0
        self.accent = QColor(ui_theme.VIEW_ACCENT_WARM)
        self.theme_accent = QColor(ui_theme.VIEW_ACCENT_WARM)
        self.cover = None
        self.playing = False
        self.song = {}
        self.empty_message_key = "等待播放"
        self.empty_description_key = (
            "在任意播放器中开始播放即可显示歌词")
        # 滚动模型：_focus 是「锚点上那一行的小数行号」。
        #   _follow=True  → 锚点跟着当前播放行走（听歌时的常态）
        #   _follow=False → 用户手动滚动，锚点由 _focus_target 决定
        # 用**行号**而不是像素做基准：滚动范围天然可夹（不会滚进空白），
        # 换行时的位移也连续（原来按行号重排会整块跳一格）。
        self._focus = 0.0
        self._focus_target = 0.0
        self._focus_vel = 0.0
        self._follow = True
        self._focus_snap = True       # 换歌/首帧：直接落位，不做滑动
        self._last_input_t = 0.0
        self._last_step_t = 0.0
        self._last_anim_t = 0.0
        self._reduce_motion = False
        self._line_h = 64.0
        self._cover_cache_key = None
        self._cover_cache_pix = None
        self.setMinimumHeight(280)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        # 四角圆角卡片外侧不绘制：不能再声明「整块不透明」，否则圆角处会留残影。
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self._stage_bg_key = None
        self._stage_bg_pix = None
        self._font_family = ""
        self._font_cache = {}
        self._content_rect = None
        self._immersive = False
        self._dark = True
        self._bg = QColor(ui_theme.VIEW_STAGE_BG)
        # 深色舞台默认就是暖棕，墨色跟着用暖白，避免冷灰在棕底上发青。
        self._text = tints.STAGE_TEXT
        self._text2 = tints.STAGE_TEXT2
        self.backdrop = None
        # 滚动动画的专用时钟：只在有动画时跑（settled 就停表），与主窗口的
        # 刷新节奏解耦 —— 主窗口在非播放页只有 90ms 一拍，靠它驱动滚动会顿。
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._anim_tick)
        # 手动滚动停手后，_anim_timer 在弹簧到位时会先停；单靠它永远等不到
        # SCROLL_RETURN_DELAY，_follow 会一直保持 False（歌词从此不再跟随）。
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.timeout.connect(self._resume_follow)
        # 空状态呼吸：只在「没有歌词且画布可见」时跑，50ms 只重绘一个圆盘，
        # 开销可以忽略，但能让等待播放的静止画面有生命感。
        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(80)
        self._idle_timer.timeout.connect(self._idle_tick)
        self._idle_clock = time.monotonic()

    def _idle_tick(self):
        if self.lines or not self.isVisible():
            self._idle_timer.stop()
            return
        self.update()

    def _ensure_idle_anim(self):
        if self.lines:
            self._idle_timer.stop()
        elif self.isVisible() and not self._idle_timer.isActive():
            self._idle_clock = time.monotonic()
            self._idle_timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._ensure_idle_anim()

    def hideEvent(self, e):
        self._idle_timer.stop()
        super().hideEvent(e)

    def _schedule_follow_resume(self):
        self._follow_timer.start(int(self.SCROLL_RETURN_DELAY * 1000) + 40)

    def _resume_follow(self):
        if self._follow or not self._last_input_t:
            return
        if time.monotonic() - self._last_input_t < self.SCROLL_RETURN_DELAY - 0.05:
            self._schedule_follow_resume()
            return
        self._follow = True
        self._focus_vel = 0.0
        self._focus_target = float(max(0, self.cur_idx))
        self._ensure_anim()

    # ---------------- 滚动模型 ----------------

    def _anchor_ratio(self) -> float:
        """锚点在歌词区里的相对高度：普通态偏上，沉浸态居中。"""
        return 0.42 if self._immersive else 0.20

    def _focus_limits(self) -> tuple:
        """可滚动范围（焦点行号）：[0, 末行]。

        焦点 = 锚点上那一行的小数行号。夹到 [0, n-1] 保证「锚点永远落在
        一句真实的歌词上」—— 旧实现没有夹取，往上滚可以一直滚到整屏空白。
        """
        n = len(self.lines)
        if n <= 0:
            return 0.0, 0.0
        return 0.0, float(n - 1)

    def _anchor_effective(self, focus: float, h: float = None) -> float:
        """锚点实际落在内容区的哪个 y。

        锚点默认在 20%（沉浸态 42%），但歌词不够长时下方会空一大块。
        这里把锚点夹到「最后一行贴着视口底 / 第一行贴着视口顶」之间，
        于是：往歌尾滚，最后一句会停在底部；往歌头滚，第一句会停在顶部；
        中间段落保持「当前句在上方 1/5 处」的聚光灯布局。
        """
        n = len(self.lines)
        if n <= 0:
            return 0.0
        if h is None:
            h = self._content_h()
        desired = h * self._anchor_ratio()
        # 行框（当前行含 30px 上伸部）必须完整落在视口里：
        # 末行留出当前行下伸空间，首行留出当前行上伸的 30px，避免首末句被裁。
        lower = h - (n - 1 - focus) * self._line_h
        upper = focus * self._line_h
        if focus >= n - 1:
            lower -= 34.0
        if focus <= 0:
            upper += 30.0
        if lower > upper:
            return desired        # 歌词比视口还短：居中即可
        return max(lower, min(upper, desired))

    def _content_h(self) -> float:
        if self._content_rect is not None:
            return float(self._content_rect[3])
        return float(self.height())

    def _clamp_focus(self, value: float) -> float:
        lo, hi = self._focus_limits()
        if lo > hi:
            lo, hi = hi, lo
        return max(lo, min(hi, value))

    def _ensure_anim(self):
        """有未完成的动画就把 16ms 时钟拉起来，settled 后自动停。"""
        if not self._anim_timer.isActive():
            # 表停了很久再启动时，_last_anim_t 是陈的：第一拍按固定 16ms 算，
            # 否则会按「停表时长」跳一大步（看着像瞬移）。
            self._last_anim_t = 0.0
            self._anim_timer.start()

    def _anim_tick(self, dt=None):
        """滚动动画的一拍：惯性衰减 → 弹簧追目标 → 需要时回到跟随。

        帧率无关：位移用「距上次一拍的秒数」算，不看这一帧渲染了多久。
        以前衰减写在 paintEvent 里（``self._manual *= 0.86``），高刷屏和
        60Hz 屏的回弹速度完全不一样，而且是一格一格的硬跳。

        dt 可外部传入（测试用），默认按真实时钟算。
        """
        now = time.monotonic()
        if dt is None:
            dt = 0.016
            if self._last_anim_t:
                dt = max(0.0, min(0.05, now - self._last_anim_t))
        self._last_anim_t = now

        # 1) 惯性：松手后继续滑行，速度按指数衰减（只触控板有）
        if abs(self._focus_vel) > self.SCROLL_MIN_VEL:
            self._focus_target += self._focus_vel * dt
            self._focus_vel *= pow(2.0, -dt / self.SCROLL_FRICTION)
        else:
            self._focus_vel = 0.0

        # 2) 停手够久 ⇒ 回到「跟随当前句」
        if (not self._follow and self._last_input_t
                and now - self._last_input_t > self.SCROLL_RETURN_DELAY):
            self._follow = True
            self._focus_vel = 0.0
        if self._follow:
            self._focus_target = float(max(0, self.cur_idx))

        self._focus_target = self._clamp_focus(self._focus_target)

        # 3) 弹簧逼近目标：位置连续，不跳格
        if self._reduce_motion:
            self._focus = self._focus_target
        else:
            k = 1.0 - pow(2.0, -dt / self.SCROLL_FOLLOW_TAU)
            step = (self._focus_target - self._focus) * k
            # 单帧位移上限：seek 跳很远时也不许一帧硬跳（那会看着像瞬移）
            limit = self.SCROLL_MAX_LINES_PER_FRAME
            if step > limit:
                step = limit
            elif step < -limit:
                step = -limit
            self._focus += step

        if (abs(self._focus - self._focus_target) < 0.004
                and abs(self._focus_vel) <= self.SCROLL_MIN_VEL):
            self._focus = self._focus_target
            self._focus_vel = 0.0
            self._anim_timer.stop()
        self.update()

    def set_reduce_motion(self, enabled: bool):
        """「减少动态效果」开启时：滚动直接落位，不做惯性与回弹。"""
        self._reduce_motion = bool(enabled)
        if self._reduce_motion:
            self._focus = self._focus_target
            self._focus_vel = 0.0
            self._anim_timer.stop()

    def set_content_rect(self, x, y, w, h):
        self._content_rect = (int(x), int(y), max(1, int(w)), max(1, int(h)))
        self.update()

    def set_backdrop(self, backdrop):
        """让歌词面板直接持有舞台背景渲染器。

        歌词面板不透明且覆盖整个舞台：滚动时只重绘歌词文本，舞台背景
        由缓存位图直接贴上，不再触发父舞台整块重绘（原来透明歌词层会
        迫使 Qt 每帧重画整屏背景，是上下滑动卡顿的主因）。
        """
        self.backdrop = backdrop
        self._stage_bg_key = None
        self._stage_bg_pix = None
        self.update()

    def _paint_stage_bg(self, p: QPainter):
        if self.backdrop is None:
            return
        w, h = self.width(), self.height()
        key = (w, h, round(self.devicePixelRatioF(), 2),
               self.accent.rgb(), self.backdrop.accent.rgb(),
               self.backdrop._immersive)
        if self._stage_bg_key != key or self._stage_bg_pix is None \
                or self._stage_bg_pix.width() != w \
                or self._stage_bg_pix.height() != h:
            self._stage_bg_pix = self.backdrop.render_bg(w, h)
            self._stage_bg_key = key
        p.drawPixmap(0, 0, self._stage_bg_pix)

    def set_immersive(self, on: bool):
        on = bool(on)
        if on == getattr(self, "_immersive", False):
            return
        self._immersive = on
        self._line_h = 96.0 if on else 64.0
        # 沉浸切换会改变舞台背景（刻痕圆心移动），背景位图要重渲。
        self._stage_bg_key = None
        self.update()

    def set_theme(self, theme):
        # 浅色主题：歌词落在暖白纸面，用主题墨色；深色保持深底可读配色。
        self._dark = theme.appearance == "dark"
        self._bg = tints.STAGE_BASE if self._dark else QColor(theme.bg)
        self._text = tints.STAGE_TEXT if self._dark else QColor(theme.text)
        self._text2 = tints.STAGE_TEXT2 if self._dark else QColor(theme.text_secondary)
        self.accent = _tc(theme.accent_fill)
        self.theme_accent = _tc(theme.accent_fill)
        self._accent_text = _tc(theme.accent_fill)
        self._stage_bg_key = None
        self.update()

    def _readable_accent(self, color: QColor) -> QColor:
        """Cover-derived accent must stay legible on the light stage.

        A pastel album cover can hand us a salmon accent, which only reaches 2.6:1 on
        the pale pink wash — the karaoke line then reads as a ghost. Dark
        appearances keep the raw colour because a bright accent on near-black
        is already above 6:1.
        """
        if self._dark:
            base = QColor(color)
            if ui_theme.contrast_ratio(base, self._bg) >= 4.5:
                return base
            # 封面色偶有偏暗（暗红 / 深棕），直接拿来当深色高亮会比未唱行还难看清；
            # 朝白色提亮、保住色相，够 4.5:1 就停。
            for step in range(1, 13):
                t = step / 12.0
                mix = QColor(
                    int(round(base.red() * (1 - t) + 255 * t)),
                    int(round(base.green() * (1 - t) + 255 * t)),
                    int(round(base.blue() * (1 - t) + 255 * t)))
                if ui_theme.contrast_ratio(mix, self._bg) >= 4.5:
                    return mix
            return QColor(ui_theme.VIEW_WHITE)
        # 浅色不要直接把封面色一路混黑（会变成脏棕色），而是朝主题的
        # 深主色收，保住色相，够 4.5:1 就停。
        target = QColor(getattr(self, "_accent_text", ui_theme.VIEW_ACCENT_TEXT_FALLBACK))
        # 先从 45% 起混，别让封面色一路原样压到 4.5:1 才变成暗棕。
        for step in range(5, 13):
            t = step / 12.0
            mix = QColor(
                int(round(color.red() * (1 - t) + target.red() * t)),
                int(round(color.green() * (1 - t) + target.green() * t)),
                int(round(color.blue() * (1 - t) + target.blue() * t)))
            if ui_theme.contrast_ratio(mix, self._bg) >= 4.5:
                return mix
        return target

    def _dim_alpha(self, dist: int) -> int:
        """Opacity for a non-current lyric line.

        Dark keeps the 150→46 falloff that fades lines into the stage. Light
        needs a much higher floor: 46/255 of dark ink on a pale wash is
        ~1.5:1, i.e. invisible. The light curve stays above 3:1 for five
        lines out.
        """
        if self._dark:
            return max(72, 158 - abs(dist) * 9)
        return max(145, 168 - abs(dist) * 10)

    def _ghost_ink(self) -> QColor:
        """Un-sung part of the current line: 3:1-ish, never dimmer than the wash."""
        return self._lyric_ink(124 if self._dark else 150)

    def _trans_ink(self, alpha: int) -> QColor:
        """Translation colour for the current appearance.

        Was a hard-coded light grey (206,209,215), which is invisible on a
        light stage (1.05–1.11:1). Light now uses the secondary text token
        and never drops below 200/255.
        """
        if self._dark:
            return tints.with_alpha(tints.STAGE_TEXT3, max(180, alpha - 10))
        color = QColor(self._text2)
        color.setAlpha(min(255, max(210, alpha + 40)))
        return color

    def _lyric_ink(self, alpha=255, secondary=False):
        if self._dark:
            color = tints.STAGE_TEXT2 if secondary else tints.STAGE_TEXT
        else:
            color = QColor(self._text2 if secondary else self._text)
        color.setAlpha(int(alpha))
        return color

    def set_lyrics(self, lines, trans, song=None, *, empty_message_key=None,
                   empty_description_key=None):
        self.lines = list(lines or [])
        self.trans = dict(trans or {})
        self.song = dict(song or self.song or {})
        self.cur_idx = -1
        # 换歌 ⇒ 复位滚动状态（否则新歌会继承上一首的滚动位置）
        self._focus = 0.0
        self._focus_target = 0.0
        self._focus_vel = 0.0
        self._follow = True
        self._focus_snap = True
        self.empty_message_key = empty_message_key or "等待播放"
        self.empty_description_key = (
            empty_description_key
            or "在任意播放器中开始播放即可显示歌词")
        self._ensure_idle_anim()
        self.update()

    def set_playback(self, pos, cur_idx, playing, accent=None, cover=None,
                     song=None, font_family=""):
        self.pos = float(pos or 0.0)
        self.cur_idx = int(cur_idx)
        self.playing = bool(playing)
        if accent is not None:
            self.accent = self._readable_accent(QColor(accent))
        if cover is not None:
            self.cover = cover
            self._cover_cache_key = None
        if song is not None:
            self.song = dict(song)
        if font_family and font_family != self._font_family:
            self._font_family = font_family
            self._font_cache.clear()
        # 兜底：即使跟随恢复定时器没赶上（例如主窗口刚从后台恢复），
        # 只要停手超过阈值，下一次播放心跳就重新贴回当前句。
        if (not self._follow and self._last_input_t
                and time.monotonic() - self._last_input_t
                >= self.SCROLL_RETURN_DELAY):
            self._follow = True
            self._focus_vel = 0.0
            self._follow_timer.stop()
        # 跟随模式：锚点跟着当前行走。**用弹簧追**，不要直接赋值 ——
        # 直接赋值会让整块歌词在换行瞬间硬跳一格（原来就是这样）。
        if self._follow:
            self._focus_target = float(max(0, self.cur_idx))
            if self._focus_snap or self._reduce_motion:
                # 换歌/首帧/减少动态效果：直接落位
                self._focus = self._focus_target
                self._focus_snap = False
            elif abs(self._focus - self._focus_target) > 0.001:
                self._ensure_anim()
        self.update()

    def _font(self, px: int, bold: bool = False) -> QFont:
        key = (px, bold, self._font_family)
        f = self._font_cache.get(key)
        if f is None:
            f = _pick_ui_font(px, bold=bold)
            if self._font_family:
                f.setFamily(self._font_family)
            self._font_cache[key] = f
        return f

    def wheelEvent(self, e):
        """滚轮/触控板：手动浏览歌词。

        两条关键修正：
        1) **方向**：滚轮向上（angleDelta.y() > 0）应该往**过去**看。
           旧代码是 ``_manual -= delta``，而 _manual 是「往下加」的，
           实际把上下滚反了 —— 往下滚看到的是过去的歌词。
        2) **触控板**：精确式触控板只给 pixelDelta（angleDelta 为 0），
           旧代码只看 angleDelta，触控板在部分驱动下完全不动。两条都取，
           pixelDelta 优先（它才是高分辨率的真实位移）。

        触控板（pixelDelta）额外带惯性：松手后继续滑行再缓缓停下；
        鼠标滚轮是离散的，不给惯性，用弹簧到位即可。
        """
        if not self.lines:
            return
        pixels = e.pixelDelta().y()
        angle = e.angleDelta().y()
        if not pixels and not angle:
            return
        now = time.monotonic()
        if pixels:
            step_lines = pixels / self._line_h
        else:
            # 120 units ≈ Windows 滚轮一格；一格走 3 行歌词
            step_lines = (angle / self.SCROLL_NOTCH_UNITS) * 3.0
        # 向上滚（delta > 0）→ 往过去看 → 焦点行号变小
        self._focus_target = self._clamp_focus(self._focus_target - step_lines)
        self._follow = False
        self._last_input_t = now
        self._schedule_follow_resume()
        # 触控板惯性：用连续两次事件的位移/间隔估速度
        if pixels and self._last_step_t:
            dt = now - self._last_step_t
            if 0.001 < dt < 0.2:
                inst = -step_lines / dt          # 行/秒，负=往过去
                self._focus_vel = (self._focus_vel * 0.4 + inst * 0.6)
        else:
            self._focus_vel = 0.0
        self._last_step_t = now
        if self._reduce_motion:
            # 减少动态效果：直接落位，不做弹簧/惯性
            self._focus = self._focus_target
            self._focus_vel = 0.0
            self._anim_timer.stop()
        else:
            self._ensure_anim()
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or not self.lines:
            return
        _cx, cy, _cw, ch = self._content_geometry()
        idx = self._index_at(e.position().y() - cy, ch)
        if 0 <= idx < len(self.lines):
            self.seek_requested.emit(float(self.lines[idx][0]))

    def _content_geometry(self):
        if self._content_rect is None:
            return 0, 0, self.width(), self.height()
        return self._content_rect

    def _index_at(self, y: float, content_h: float | None = None) -> int:
        """把内容区里的 y 坐标换算成歌词行号。

        旧实现用 ``content_h * 0.20`` + cur_idx 反推，既没考虑沉浸模式
        的 0.42 锚点，也没考虑用户手动滚动后的偏移 —— 手动滚过之后
        点某一行，跳到的是**另一行**。现在和绘制共用同一套几何。
        """
        h = float(content_h) if content_h is not None else self._content_h()
        anchor_y = self._anchor_effective(self._focus, h)
        idx = int(round(self._focus + (y - anchor_y) / self._line_h))
        return max(0, min(len(self.lines) - 1, idx))

    def _line_fraction(self, idx: int) -> float:
        if idx < 0 or idx >= len(self.lines):
            return 0.0
        t0 = float(self.lines[idx][0])
        if idx + 1 < len(self.lines):
            t1 = float(self.lines[idx + 1][0])
        else:
            # 最后一句没有“下一句”可参考：按 8 秒唱完，并夹在歌曲结束前。
            # 旧实现把整首时长加到 t0 上，末句高亮会慢到肉眼以为卡住。
            end = float(self.song.get("duration") or 0.0)
            t1 = min(t0 + 8.0, end) if end > t0 else t0 + 8.0
        return max(0.0, min(1.0, (self.pos - t0) / max(0.35, t1 - t0)))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        # 舞台是一张内嵌的圆角卡片（与设置页/报告页同一层级关系）。
        # 内嵌卡片：四角统一圆角，外侧露出一圈壳底（浅绿/白）。
        _rr = QPainterPath()
        _rr.addRoundedRect(QRectF(self.rect()), 16, 16)
        p.setClipPath(_rr)
        # 舞台背景先整块铺好（缓存位图，直接贴），滚动重绘时不再碰父舞台。
        self._paint_stage_bg(p)
        cx, cy, cw, ch = self._content_geometry()
        p.save()
        p.setClipRect(QRectF(cx, cy, cw, ch))
        p.translate(cx, cy)
        w, h = cw, ch

        if not self.lines:
            self._paint_empty(p, w, h)
            p.restore()
            p.end()
            return

        # The now-playing layout puts the active line near the upper quarter,
        # like a desktop player's lyric pane, not in the vertical centre.
        # Immersive mode is the opposite: centre the block and scale it up.
        # h 是内容区高度（不是整个控件），锚点与点选换算都用它，保证一致。
        anchor_y = self._anchor_effective(self._focus, h)
        focus = self._focus

        # 画「焦点行」上下够覆盖视口的整段歌词。旧代码固定只画
        # cur_idx-2 .. cur_idx+6 —— 用户手动滚出去以后，上下都是空白，
        # 看着像「滚不动」。
        above = anchor_y / self._line_h
        below = (h - anchor_y) / self._line_h
        first = max(0, int(focus - above) - 1)
        last = min(len(self.lines), int(focus + below) + 2)
        for i in range(first, last):
            dist = i - focus
            y = anchor_y + dist * self._line_h
            if y < -40 or y > h + 40:
                continue
            text = str(self.lines[i][1] or "")
            if not text.strip():
                continue
            # 前奏期 cur_idx 还是 -1：第一句仍按当前行的大字号占位（未唱态），
            # 与桌面歌词条一致，否则首句会先以普通行小字出现、开唱时突然放大。
            current = (i == self.cur_idx) or (self.cur_idx < 0 and i == 0)
            if current:
                self._paint_current(p, text, i, y, w)
            elif self._immersive:
                alpha = self._edge_alpha(self._dim_alpha(dist), y, 22.0, h)
                f = self._font(26, bold=False)
                p.setFont(f)
                p.setPen(self._lyric_ink(alpha))
                fm = QFontMetrics(f)
                p.drawText(QRectF(0, y - 22, w, 44),
                           Qt.AlignHCenter | Qt.AlignVCenter,
                           fm.elidedText(text, Qt.ElideRight, max(120, w - 80)))
                tr = self.trans.get(i, "")
                if tr and abs(dist) <= 1:
                    tf = self._font(16)
                    p.setFont(tf)
                    p.setPen(self._trans_ink(alpha))
                    fm2 = QFontMetrics(tf)
                    p.drawText(QRectF(0, y + 26, w, 24),
                               Qt.AlignHCenter | Qt.AlignVCenter,
                               fm2.elidedText(tr, Qt.ElideRight, max(120, w - 80)))
            else:
                alpha = self._edge_alpha(self._dim_alpha(dist), y, 16.0, h)
                f = self._font(20, bold=False)
                p.setFont(f)
                p.setPen(self._lyric_ink(alpha))
                fm = QFontMetrics(f)
                p.drawText(QRectF(0, y - 16, w, 32),
                           Qt.AlignHCenter | Qt.AlignVCenter,
                           fm.elidedText(text, Qt.ElideRight, max(80, w - 48)))
                tr = self.trans.get(i, "")
                if tr and abs(dist) <= 1:
                    tf = self._font(13)
                    p.setFont(tf)
                    p.setPen(self._trans_ink(alpha))
                    fm2 = QFontMetrics(tf)
                    p.drawText(QRectF(0, y + 20, w, 20),
                               Qt.AlignHCenter | Qt.AlignVCenter,
                               fm2.elidedText(tr, Qt.ElideRight, max(80, w - 48)))

        p.restore()
        p.end()

    def _edge_alpha(self, alpha: int, y: float, half_h: float, h: float) -> int:
        return int(round(alpha * self._edge_fade(y, half_h, h)))

    def _edge_fade(self, y: float, half_h: float, h: float) -> float:
        """贴边行的文字透明度系数（0~1）。

        早先的做法是在内容区上下沿盖一条底色渐变蒙版，但它要 copy 舞台底图再
        改 alpha，实际会在窗口上开出一条真正的透明带（别的应用窗口直接透出来，
        歌词也看不见）。这里改成只降**文字**的透明度：背景一个像素都不动，
        被切到边缘的那些行自然淡出。
        """
        fade = 44.0
        top = max(0.0, (y - half_h) / fade)
        bottom = max(0.0, (h - (y + half_h)) / fade)
        return min(1.0, top, bottom)

    def _translation_rect(self, y: float, w: float) -> QRectF:
        """Keep the current-line translation clear of the next lyric box.

        Non-current lines paint from ``y + 48`` (their box top is
        ``next_y - 16`` with ``_line_h == 64``). The translation therefore has
        to end at ``y + 46`` so there is a 2px visual gap.
        """
        return QRectF(0, y + 24, w, 22)

    def _paint_current(self, p, text, idx, y, w):
        # 语音浮光（LeiBox voice-glow）：当前行后面铺一层从底部升起的柔光，
        # 在唱的强度 1.0、暂停 0.35，跟歌词进度一起呼吸。alpha 很低，
        # 只把「这一行在唱」这件事做得有形状。
        try:
            _level = 1.0 if getattr(self, "_playing", True) else 0.35
            leibox.paint_voice_glow(p, QRectF(0, y - 18, w, 86), self.accent,
                                    _level, alpha=1.0)
        except Exception:
            pass
        if self._immersive:
            limit = max(200.0, w - 120)
            size = 58
            while size > 30:
                fm = QFontMetrics(self._font(size, bold=True))
                if fm.horizontalAdvance(text) <= limit:
                    break
                size -= 2
            f = self._font(size, bold=True)
            fm = QFontMetrics(f)
            shown = fm.elidedText(text, Qt.ElideRight, limit)
            rect = QRectF(0, y - 46, w, 92)
            p.setFont(f)
            p.setPen(self._ghost_ink())
            p.drawText(rect, Qt.AlignCenter, shown)
            frac = self._line_fraction(idx)
            if frac > 0.0:
                txt_w = fm.horizontalAdvance(shown)
                left = max(0.0, (w - txt_w) / 2.0)
                p.save()
                p.setClipRect(QRectF(left, rect.top(), txt_w * frac, rect.height()))
                p.setPen(self.accent)
                p.drawText(rect, Qt.AlignCenter, shown)
                p.restore()
            tr = self.trans.get(idx, "")
            if tr:
                tf = self._font(18)
                p.setFont(tf)
                p.setPen(self._trans_ink(170))
                fm2 = QFontMetrics(tf)
                p.drawText(QRectF(0, y + 34, w, 26), Qt.AlignCenter,
                           fm2.elidedText(tr, Qt.ElideRight, max(120, w - 120)))
            return
        limit = max(160.0, w - 48)
        size = 34
        while size > 22:
            fm = QFontMetrics(self._font(size, bold=True))
            if fm.horizontalAdvance(text) <= limit:
                break
            size -= 2
        f = self._font(size, bold=True)
        fm = QFontMetrics(f)
        shown = fm.elidedText(text, Qt.ElideRight, limit)
        rect_h = 62 if size >= 30 else 54
        rect = QRectF(0, y - 30, w, rect_h)
        p.setFont(f)
        p.setPen(self._ghost_ink())
        p.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, shown)
        frac = self._line_fraction(idx)
        if frac > 0.0:
            p.save()
            txt_w = fm.horizontalAdvance(shown)
            txt_left = rect.center().x() - txt_w / 2.0
            p.setClipRect(QRectF(txt_left, rect.top(), txt_w * frac, rect.height()))
            p.setPen(self.accent)
            p.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, shown)
            p.restore()
        tr = self.trans.get(idx, "")
        if tr:
            tf = self._font(14)
            p.setFont(tf)
            p.setPen(self._trans_ink(170))
            fm2 = QFontMetrics(tf)
            p.drawText(self._translation_rect(y, w),
                       Qt.AlignHCenter | Qt.AlignVCenter,
                       fm2.elidedText(tr, Qt.ElideRight, max(80, w - 48)))

    def _paint_empty(self, p, w, h):
        """Idle stage: a breathing glass disc, one title, one hint.

        空状态只保留一颗会呼吸的玻璃圆盘：圆盘与音符以 4.2s / 5.6s 两个
        周期轻微浮动，标题下方一条主色渐变短线收住视线。没有卡片边框，
        因为这块舞台本身就是一张大留白。
        """
        cx = w / 2.0
        cy = h * 0.36
        now = time.monotonic() - self._idle_clock
        pulse = 0.5 + 0.5 * math.sin(
            now * (2.0 * math.pi / 4.2) - math.pi / 2.0)
        float_y = math.sin(now * (2.0 * math.pi / 5.6)) * 2.4
        disc = 124.0 + pulse * 1.6
        disc_cy = cy + float_y
        # 中性暖白光晕：不跟主题 accent 走，避免浅色主题的绿色强调色
        # 在暖棕舞台上泛出一圈绿光。
        glow = QRadialGradient(QPointF(cx, disc_cy), disc * 1.45)
        glow.setColorAt(0.0, tints.with_alpha(tints.STAGE_GLOW, 28 + int(18 * pulse)))
        glow.setColorAt(0.55, tints.with_alpha(tints.STAGE_GLOW, 9 + int(5 * pulse)))
        glow.setColorAt(1.0, tints.with_alpha(tints.STAGE_GLOW, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, disc_cy), disc * 1.45, disc * 1.45)

        rr = QRectF(cx - disc / 2.0, disc_cy - disc / 2.0, disc, disc)
        # 浅玻璃球：中心透光、边缘收暗，和左侧实体黑胶形成一虚一实的对比。
        body = QRadialGradient(QPointF(cx, disc_cy - disc * 0.32),
                               disc * 1.05)
        body.setColorAt(0.0, tints.with_alpha(tints.STAGE_BODY_TOP, 30))
        body.setColorAt(0.48, tints.with_alpha(tints.STAGE_BODY_MID, 12))
        body.setColorAt(1.0, tints.with_alpha(tints.STAGE_BODY_BOTTOM, 96))
        p.setBrush(body)
        p.drawEllipse(rr)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tints.white(36), 1))
        p.drawEllipse(rr.adjusted(0.5, 0.5, -0.5, -0.5))
        inner = QRadialGradient(QPointF(cx, disc_cy - disc * 0.38),
                                disc * 0.62)
        inner.setColorAt(0.0, tints.white(20))
        inner.setColorAt(1.0, tints.white(0))
        p.setBrush(inner)
        p.setPen(Qt.NoPen)
        p.drawEllipse(rr)
        _draw_icon(p, "note", QRectF(cx - 26, disc_cy - 26, 52, 52),
                   self._lyric_ink(196))

        title_y = cy + 62.0 + 30
        p.setPen(self._lyric_ink(236))
        p.setFont(self._font(32, bold=True))
        p.drawText(QRectF(0, title_y, w, 46),
                   Qt.AlignHCenter | Qt.AlignTop,
                   self._tr(self.empty_message_key))
        # 主色渐变短线：Apple 式的克制装饰，不写出任何额外文案。
        accent = QColor(self.theme_accent)
        line_w = 30.0
        line_y = title_y + 48.0
        grad = QLinearGradient(cx - line_w / 2.0, 0, cx + line_w / 2.0, 0)
        edge = QColor(accent)
        edge.setAlpha(0)
        mid = QColor(accent)
        mid.setAlpha(220)
        grad.setColorAt(0.0, edge)
        grad.setColorAt(0.5, mid)
        grad.setColorAt(1.0, edge)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(cx - line_w / 2.0, line_y, line_w, 3.0), 1.5, 1.5)

        f = self._font(14)
        p.setFont(f)
        fm = QFontMetrics(f)
        hint = fm.elidedText(self._tr(self.empty_description_key),
                             Qt.ElideRight, max(120, w - 64))
        p.setPen(self._trans_ink(160))
        p.drawText(QRectF(0, line_y + 16.0, w, 24),
                   Qt.AlignHCenter | Qt.AlignTop, hint)


class CoverArt(QWidget):
    def __init__(self, size=64, parent=None):
        super().__init__(parent)
        self._size = size
        self.pix = None
        self._placeholder_top = QColor(ui_theme.VIEW_PLACEHOLDER_TOP)
        self._placeholder_bottom = QColor(ui_theme.VIEW_PLACEHOLDER_BOTTOM)
        self._placeholder_icon = tints.white(150)
        self._ring = tints.white(28)
        self._accent = QColor(ui_theme.VIEW_ACCENT_WARM)
        self.setFixedSize(size, size)

    def set_accent(self, color):
        self._accent = QColor(color)
        self.update()

    def set_theme(self, theme):
        dark = theme.appearance != "light"
        self._placeholder_top = _tc(theme.surface_raised)
        self._placeholder_bottom = _tc(theme.surface_sunken)
        self._placeholder_icon = _tc(theme.text_muted)
        self._ring = _tc(theme.text)
        self._ring.setAlpha(28 if dark else 40)
        self.update()

    def set_stage_appearance(self, theme):
        # 舞台翻面时封面占位跟着换材质：深色玻璃板 ↔ 浅色纸封套。
        (self._placeholder_top, self._placeholder_bottom,
         self._placeholder_icon, self._ring) = stage_placeholder(theme)
        self.update()

    def set_cover(self, pix):
        self.pix = pix
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        path = QPainterPath()
        path.addRoundedRect(r, self.width() * 0.15, self.width() * 0.15)
        p.setClipPath(path)
        if self.pix is not None and not self.pix.isNull():
            p.drawPixmap(r.toRect(), self.pix)
        else:
            g = QLinearGradient(0, 0, self.width(), self.height())
            g.setColorAt(0, self._placeholder_top)
            g.setColorAt(1, self._placeholder_bottom)
            p.fillRect(r, g)
            _draw_icon(p, "note", QRectF(self.width() * 0.31, self.height() * 0.31,
                                        self.width() * 0.38, self.height() * 0.38),
                       self._placeholder_icon)
        p.setClipping(False)
        p.setPen(QPen(self._ring, 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


class StageCover(CoverArt):
    """正在播放页的大封面：纸质封套 + 抽出三分之一的黑胶，配一圈羽化投影。"""

    SHADOW_PAD = 12

    def __init__(self, parent=None):
        super().__init__(64, parent)
        self.setMinimumSize(260, 260)
        self.setMaximumSize(460, 460)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._shadow_pix = None
        self._shadow_key = None
        self._caption = ("", "")

    @property
    def title(self):
        return self._caption[0]

    @property
    def artist(self):
        return self._caption[1]

    def resizeEvent(self, e):
        side = max(120, min(self.width(), self.height()))
        self.setFixedSize(side, side)
        super().resizeEvent(e)

    def set_caption(self, title: str, artist: str):
        """空封面时，封套上要印歌名与歌手（LeiBox deadwax 的封套排版）。"""
        cap = ((title or "").strip(), (artist or "").strip())
        if cap != self._caption:
            self._caption = cap
            self.update()

    def _shadow_pixmap(self, w: int, h: int) -> QPixmap:
        pad = self.SHADOW_PAD
        dpr = max(1.0, self.devicePixelRatioF())
        key = (w, h, round(dpr, 2))
        if self._shadow_key != key or self._shadow_pix is None:
            pm = QPixmap(int((w + 2 * pad) * dpr), int((h + 2 * pad) * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            # 由外向内逐层加浓：每层 2~3 alpha，叠出高斯味儿的羽化边缘
            for i in range(pad, 0, -1):
                t = 1.0 - i / pad
                c = tints.black(int(round(4 + 14 * t * t)))
                p.setBrush(c)
                radius = w * 0.15 + i * 0.8
                p.drawRoundedRect(QRectF(pad - i, pad - i, w + 2 * i, h + 2 * i),
                                  radius, radius)
            p.end()
            self._shadow_pix = pm
            self._shadow_key = key
        return self._shadow_pix

    def paintEvent(self, e):
        """舞台封面：纸质封套 + 从右侧抽出的黑胶（LeiBox deadwax 的移植）。

        空封面不再是渐变色板：封套上直接印歌手与歌名，读起来像一张唱片，
        而不是一块占位色块。黑胶只露三分之二，保持「抽片途中」的克制。
        """
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pad = self.SHADOW_PAD
        side = max(120, min(self.width(), self.height()) - 2 * pad)
        block = QRectF(pad, pad + (self.height() - 2 * pad - side) / 2.0,
                       side, side)
        sleeve_side = side * leibox.SLEEVE_RATIO
        # 阴影必须贴着封套（不是 block）画：封套在 block 里垂直居中，
        # 按 block 左上角贴会整体上浮七十来像素，看着像一团鬼影。
        shadow = self._shadow_pixmap(int(sleeve_side), int(sleeve_side))
        sx = block.left()
        sy = block.center().y() - sleeve_side / 2.0
        p.drawPixmap(int(sx - self.SHADOW_PAD), int(sy - self.SHADOW_PAD), shadow)
        cover = self.pix if (self.pix is not None and not self.pix.isNull()) else None
        paper = self._placeholder_top.lightness() > 160
        leibox.paint_vinyl_sleeve(
            p, block, cover, accent=self._accent,
            title=self._caption[0], artist=self._caption[1],
            font_family=_ui_font_family(),
            text_color=tints.ink(23, 22, 26) if paper else tints.white(234),
            muted_color=tints.ink(78, 76, 86) if paper else tints.white(158),
            sleeve_light=paper, sleeve_top=self._placeholder_top,
            sleeve_bottom=self._placeholder_bottom)
        p.end()


class ProgressRibbon(QWidget):
    """播放进度：一条用**歌词时间戳**做刻度的窄带，不是滑条。

    为什么不放滑条：QQ 音乐根本不接受系统 seek（日志实测「seek 未生效：
    reason=ignored」），带圆钮、能拖的滑条在这个应用里是**假的** —— 用户拖完
    歌词不动，只会以为坏了。这里换成一段「歌词刻度带」：

      · 2px 轨道（不铺底槽，只留一条极细的线）；
      · 每句歌词一根 1px × 5px 的刻度，密集处按 2.5px 间距自动跳过（首末保留）；
      · 播放头是一颗 7px 实心圆点 + 一圈 60% 光晕，播放中再加一层会呼吸的环。

    形状上就不承诺「可拖」（默认箭头光标、无 hover-grab、无拖动状态机），
    但点一下仍会试着跳转一次，播放器不接受时由上层已有的提示兜住。

    配色全部走主题 token：结构色取**深色外观**那一套 —— 播放条恒为深玻璃
    （playbar 固定 rgba(20,15,11,.70)），浅色主题的 divider 压在上面等于没画，
    这和 NowStage 里 set_stage_appearance 的取舍是同一条理由。
    """

    seek_requested = Signal(float)

    MIN_TICK_GAP = 2.5      # 相邻刻度小于这个像素间距就跳过（密集副歌会糊成一片）
    TICK_H = 5.0            # 刻度高
    DOT_R = 3.5             # 播放头半径（直径 7px）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("progressRibbon")
        self.setFixedHeight(16)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        # 不设 PointingHandCursor：形状上不承诺可拖，光标也别暗示
        self._pos = 0.0
        self._duration = 0.0
        self._playing = False
        self._hover = False
        self._ticks = []
        self._lines_key = None
        self._theme = None
        self._track = tints.white(24)
        self._track_hover = tints.white(41)
        self._tick_future = tints.white(150)
        self._accent = QColor(VERMILION)

    # ---------------- 数据 ----------------

    def set_theme(self, theme):
        self._theme = theme
        dark = None
        if theme is not None:
            dark = (ui_theme.THEMES.get(getattr(theme, "id", ""), {}) or {}).get("dark")
        dark = dark or theme
        if dark is not None:
            self._track = _tc(dark.divider)
            self._track_hover = _tc(dark.border_strong)
            self._tick_future = _tc(dark.text_muted)
            self._accent = _tc(theme.accent_fill)
        self.update()

    def set_lines(self, lines, duration):
        """喂歌词算刻度；文本不参与绘制，只用时间戳。变了才重算。"""
        try:
            dur = max(0.0, float(duration or 0.0))
        except (TypeError, ValueError):
            dur = 0.0
        rows = lines or ()
        key = (id(rows), len(rows), round(dur, 1))
        if key == self._lines_key:
            return
        self._lines_key = key
        ticks = []
        if dur > 0:
            for row in rows:
                try:
                    t = float(row[0])
                except (TypeError, ValueError, IndexError):
                    continue
                if 0.0 <= t <= dur:
                    ticks.append(t)
        ticks.sort()
        self._ticks = ticks
        self.update()

    def set_progress(self, pos, duration):
        try:
            pos = max(0.0, float(pos or 0.0))
            dur = max(0.0, float(duration or 0.0))
        except (TypeError, ValueError):
            pos, dur = 0.0, 0.0
        if dur <= 0:
            # 时长未知（纯音乐 / 还没拿到元数据）：不画刻度、不画播放头
            pos, dur = 0.0, 0.0
            if self._ticks:
                self._ticks = []
                self._lines_key = None
        if abs(pos - self._pos) < 0.01 and abs(dur - self._duration) < 0.01:
            return
        self._pos, self._duration = pos, dur
        self.update()

    def set_playing(self, playing):
        playing = bool(playing)
        if playing == self._playing:
            return
        self._playing = playing
        self.update()

    # ---------------- 几何 ----------------

    def _geometry(self):
        w, h = float(self.width()), float(self.height())
        inset = self.DOT_R + 1.0          # 让播放头在两端也完整可见
        return w, h, inset, max(1.0, w - inset * 2.0)

    def _frac_at(self, x):
        w, _h, inset, span = self._geometry()
        if w <= 0:
            return 0.0
        return min(1.0, max(0.0, (float(x) - inset) / span))

    # ---------------- 交互 ----------------

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        # 单击试一试跳转（不做拖动：拖动在这个播放器上必然是假动作）
        if e.button() == Qt.LeftButton and self._duration > 0:
            self.seek_requested.emit(self._frac_at(e.position().x()) * self._duration)
            e.accept()
            return
        super().mousePressEvent(e)

    # ---------------- 绘制 ----------------

    def paintEvent(self, _e):
        w, h, inset, span = self._geometry()
        if w < 8.0 or h <= 0.0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        cy = h / 2.0
        dur = self._duration
        frac = min(1.0, max(0.0, self._pos / dur)) if dur > 0 else 0.0
        head_x = inset + span * frac

        # 轨道：只画一条 2px 圆角细线，不铺底槽
        p.setPen(Qt.NoPen)
        p.setBrush(self._track_hover if self._hover else self._track)
        p.drawRoundedRect(QRectF(inset, cy - 1.0, span, 2.0), 1.0, 1.0)
        if dur > 0 and frac > 0.0:
            p.setBrush(self._accent)
            p.drawRoundedRect(QRectF(inset, cy - 1.0, span * frac, 2.0), 1.0, 1.0)

        # 刻度：每句歌词一根
        if dur > 0 and self._ticks:
            past = QColor(self._accent)
            past.setAlphaF(0.60)
            future = QColor(self._tick_future)
            future.setAlphaF(0.35)
            x_prev = None
            n = len(self._ticks)
            for i, t in enumerate(self._ticks):
                x = inset + span * (t / dur)
                if x_prev is not None and (x - x_prev) < self.MIN_TICK_GAP:
                    # 密集处跳过；但最后一根留着（结尾的信息量最大）
                    if i != n - 1 or (x - x_prev) < 1.0:
                        continue
                x_prev = x
                p.setPen(QPen(past if t <= self._pos else future, 1.0,
                              Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x, cy - self.TICK_H / 2.0),
                           QPointF(x, cy + self.TICK_H / 2.0))

        # 播放头
        if dur > 0:
            if self._playing:
                # 呼吸环：半径按 pos 的小数部分 0.55→1.0 循环（用 tick 的节拍
                # 驱动，不新建定时器），越扩越淡，收尾不突兀
                k = self._pos - math.floor(self._pos)
                ring = QColor(self._accent)
                ring.setAlphaF(max(0.04, 0.20 * (1.0 - 0.6 * k)))
                p.setPen(Qt.NoPen)
                p.setBrush(ring)
                r = 5.5 * (0.55 + 0.45 * k)
                p.drawEllipse(QPointF(head_x, cy), r, r)
            halo = QColor(self._accent)
            halo.setAlphaF(0.60)
            p.setPen(QPen(halo, 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(head_x, cy), self.DOT_R + 0.9, self.DOT_R + 0.9)
            p.setPen(Qt.NoPen)
            p.setBrush(self._accent)
            p.drawEllipse(QPointF(head_x, cy), self.DOT_R, self.DOT_R)
        p.end()


def _stage_accent(color) -> QColor:
    """Lift a lyric accent until the play key still reads on the dark stage.

    The stage is near-black, so a deep cover accent (near-black violet) would
    turn the main key into a dark blob. Raise lightness (and a little
    saturation) while keeping the hue, so key and lyrics stay the same colour.
    """
    c = QColor(color)
    if not c.isValid():
        return c
    h, l, s, a = c.getHslF()
    if l >= 0.36:
        return c
    s = s if s < 0.05 else max(s, 0.35)
    return QColor.fromHslF(max(0.0, h), s, 0.46 if l >= 0.18 else 0.54, a)


class NowStage(QWidget):
    play_toggle = Signal()
    prev_requested = Signal()
    next_requested = Signal()
    seek_requested = Signal(float)
    report_requested = Signal()
    immersive_requested = Signal()

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self._theme = None
        self.setObjectName("stage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.backdrop = StageBackdrop(self)
        self.backdrop.setGeometry(0, 0, self.width(), self.height())
        self.backdrop.lower()
        self.canvas = LyricsCanvas(tr)
        self.canvas.setObjectName("lyricCanvas")
        self.canvas.setAutoFillBackground(False)
        self.canvas.setStyleSheet(
            "QWidget#lyricCanvas{background:transparent;border:none;}")
        self.canvas.set_backdrop(self.backdrop)
        self.canvas.setParent(self)
        self.canvas.seek_requested.connect(self.seek_requested.emit)
        self.canvas.setGeometry(0, 0, self.width(), self.height())
        self.canvas.raise_()
        self.canvas.show()
        self._stage_cover = None
        self._song = {}

        self.source = QLabel(tr("NOW PLAYING"))
        self.source.setObjectName("stageeyebrow")
        self.source.setParent(self)
        self.track_title = QLabel(tr("等待播放"))
        self.track_title.setObjectName("stagetrack")
        self.track_title.setParent(self)
        self.track_artist = QLabel(tr("播放音乐后自动显示歌词"))
        self.track_artist.setObjectName("stageartist")
        self.track_artist.setParent(self)
        self.immersive_btn = ui_glass.GlassButton(
            tr("沉浸歌词"), variant=ui_glass.GLASS)
        self.immersive_btn.setObjectName("stageghost")
        self.immersive_btn.setCursor(Qt.PointingHandCursor)
        self.immersive_btn.setIcon(make_media_icon("expand", self._icon_color(), 18))
        self.immersive_btn.clicked.connect(self.immersive_requested.emit)
        self.immersive_btn.setParent(self)

        # Match the reference: a smaller square artwork, leaving the majority
        # of the right-hand region to the lyrics.
        self.hero_cover = StageCover(self)
        self.hero_cover.setParent(self)

        self.bar = QFrame(self)
        self.bar.setObjectName("playbar")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(20, 16, 20, 10)
        bl.setSpacing(12)
        self.cover = CoverArt(54)
        bl.addWidget(self.cover)
        meta = QVBoxLayout()
        meta.setSpacing(2)
        self.title = QLabel(tr("等待播放"))
        self.title.setObjectName("bartitle")
        self.artist = QLabel(tr("播放音乐后自动显示歌词"))
        self.artist.setObjectName("barartist")
        meta.addWidget(self.title)
        meta.addWidget(self.artist)
        bl.addLayout(meta, 1)
        self.b_prev = self._round_button("prev", label="上一首")
        self.b_toggle = self._round_button("play", primary=True, label="播放")
        self._accent = None
        self.b_next = self._round_button("next", label="下一首")
        self.b_prev.clicked.connect(self.prev_requested.emit)
        self.b_toggle.clicked.connect(self.play_toggle.emit)
        self.b_next.clicked.connect(self.next_requested.emit)
        for b in (self.b_prev, self.b_toggle, self.b_next):
            bl.addWidget(b)
        self.time = QLabel("0:00")
        self.time.setObjectName("bartime")
        self.time.setFixedWidth(84)
        self.time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bl.addWidget(self.time)

        # 进度条是「歌词刻度带」，不是滑条：QQ 音乐不接受系统 seek，
        # 带圆钮可拖的滑条在这里只能是假动作（拖完歌词不动）。
        # 它必须是 bar 的子控件，否则会被放到舞台坐标系里、在常规窗口尺寸下
        # 藏到 bar 后面。
        self.ribbon = ProgressRibbon(self.bar)
        self.ribbon.setFixedHeight(16)
        self.ribbon.seek_requested.connect(self.seek_requested.emit)
        self.ribbon.setAccessibleName(tr("播放进度"))
        self.ribbon.setToolTip(tr("这个播放器通常不支持拖动，点一下可以试着跳转"))
        self._duration = 0.0
        self._playing = False
        self._immersive = False
        self._toggle_icon_key = None
        self._time_text = ""

    def set_immersive(self, on: bool):
        on = bool(on)
        # 不提前 return：退出沉浸时即使状态标记已经是 False，也必须把
        # 封面/标题/播放条重新 show 出来并重排一次，防止状态与可见性脱节。
        self._immersive = on
        for widget in (self.hero_cover, self.source, self.bar):
            widget.setVisible(not on)
        self._sync_idle_chrome()
        self.canvas.set_immersive(on)
        self.backdrop.set_immersive(on)
        self.immersive_btn.raise_()
        self._apply_layout()

    def _round_button(self, icon_name: str, primary: bool = False,
                      label: str = "") -> QPushButton:
        # 播放条三个键走 LeiBox tactile-push-button：按压时真的「陷」下去一点。
        # 舞台恒深色，所以玻璃键显式给深色底，不跟浅色主题翻白。
        size = 46 if primary else 38
        if primary:
            b = lbw.TactileButton(glyph=icon_name, variant="primary", size=size,
                                  circle=True)
        else:
            b = lbw.TactileButton(glyph=icon_name, variant="icon", size=size,
                                  circle=True,
                                  bg_color=tints.ink(33, 36, 44, 236),
                                  ink_color=tints.STAGE_ICON)
        b.setObjectName("playprimary" if primary else "playround")
        b.setCursor(Qt.PointingHandCursor)
        if label:
            b.setToolTip(self._tr(label))
            b.setAccessibleName(self._tr(label))
        return b

    def _icon_color(self) -> str:
        # 舞台跟着主题翻面：浅色纸面用墨色图标，深色舞台用米白。
        theme = getattr(self, "_theme", None)
        if theme is not None and theme.appearance != "dark":
            return theme.text
        return tints.STAGE_ICON

    def _on_accent_color(self) -> str:
        # 主播放键在深色舞台的强调色按钮上，图标始终用浅色。
        return tints.STAGE_ICON_ON_ACCENT

    def _refresh_toggle_icon(self):
        key = (self._playing,)
        if key == self._toggle_icon_key:
            return
        self.b_toggle.set_glyph("pause" if self._playing else "play")
        # 播放中给主键挂一圈流光，暂停就收掉：这是唯一「在动」的信号。
        self.b_toggle.set_beam(self._playing)
        self._toggle_icon_key = key

    _SOURCE_TRACKING = 2

    def _fit_source_label(self):
        text = self.source.text()
        fm = self.source.fontMetrics()
        width = (fm.horizontalAdvance(text)
                 + self._SOURCE_TRACKING * max(0, len(text) - 1) + 8)
        self.source.resize(width, self.source.sizeHint().height())

    def _fit_immersive_button(self):
        """Size the ghost capsule from its actual content.

        ``adjustSize()`` used to land exactly on the text + icon width, so at
        125%/150% display scaling the last glyph was clipped ("沉浸歌...")。
        """
        btn = self.immersive_btn
        fm = btn.fontMetrics()
        text_w = fm.horizontalAdvance(btn.text())
        icon_w = btn.iconSize().width() if not btn.icon().isNull() else 0
        gap = 8 if (text_w and icon_w) else 0
        btn.setFixedSize(max(96, text_w + gap + icon_w + 30),
                         max(30, btn.sizeHint().height()))

    def _sync_idle_chrome(self):
        """Empty stage: let the canvas own the only large idle title.

        The header used to repeat「等待播放 / 播放音乐后自动显示歌词」right
        above the canvas, and the play bar repeated it again — three copies
        of the same words around the largest empty area of the window.
        """
        has_track = bool((self._song or {}).get("title"))
        for widget in (self.track_title, self.track_artist):
            widget.setVisible(has_track and not self._immersive)

    def set_theme(self, theme):
        self._theme = theme
        self.backdrop.set_theme(theme)
        # 舞台与封面占位按主题翻面：深色玻璃舞台 ↔ 浅色纸面。
        self.cover.set_stage_appearance(theme)
        self.hero_cover.set_stage_appearance(theme)
        self.canvas.set_theme(theme)
        stage_text, stage_muted, glass_theme = stage_chrome(theme)
        self.source.setStyleSheet("color:%s;" % stage_muted.name())
        self.track_title.setStyleSheet("color:%s;" % stage_text.name())
        self.track_artist.setStyleSheet("color:%s;" % stage_muted.name())
        # 浅色舞台上的上一首/下一首与沉浸胶囊跟主题走（白纸上不能是黑玻璃），
        # 主播放键继续用主题强调色。
        self.immersive_btn.set_theme(glass_theme)
        self.immersive_btn.setIcon(make_media_icon("expand", self._icon_color(), 18))
        self.b_prev.set_theme(theme)
        self.b_next.set_theme(theme)
        self.b_toggle.set_theme(theme)
        # 刻度带跟着主题走（结构色在 ProgressRibbon 内部取主题外观那一套，
        # 因为播放条与舞台同一底色）；不要喂 canvas.accent（那是封面取色）。
        self.ribbon.set_theme(theme)
        if self._accent is not None:
            self.set_accent(self._accent)
        self._refresh_toggle_icon()
        # The lyric canvas is translucent: repaint it so it does not keep a
        # stale copy of the previous backdrop baked into its backing store.
        self.canvas.update()
        self.update()
        self._fit_source_label()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_layout()

    def _raise_stage_chrome(self):
        # 沉浸模式下 canvas.raise_() 会盖住封面/标题/播放条；退出沉浸后
        # 必须把它们重新抬到 canvas 之上，否则控件虽然 visible 却看不见。
        for w in (self.source, self.track_title, self.track_artist,
                  self.hero_cover, self.bar, self.immersive_btn):
            if not w.isHidden():
                w.raise_()

    def _apply_layout(self):
        self.backdrop.setGeometry(0, 0, self.width(), self.height())
        if self._immersive:
            w, h = self.width(), self.height()
            self.canvas.setGeometry(0, 0, w, h)
            pad_x = max(28, int(w * 0.05))
            pad_y = max(30, int(h * 0.07))
            self.canvas.set_content_rect(
                pad_x, pad_y, max(240, w - 2 * pad_x), max(200, h - 2 * pad_y))
            self.canvas.show()
            self.canvas.raise_()
            self._fit_immersive_button()
            self.immersive_btn.move(max(12, w - self.immersive_btn.width() - 24), 18)
            self.immersive_btn.raise_()
            return
        # The right-hand stage mirrors a full player layout: artwork on the
        # left, lyrics on the right, transport along the bottom. The lyric
        # canvas owns only the text column; it is never covered by artwork.
        if self.width() < 780:
            # Narrow layouts: give lyrics the full stage and put the artwork
            # behind the translucent lyric layer instead of squeezing the text.
            self.hero_cover.hide()
            self.source.move(24, 18)
            self._fit_source_label()
            self.track_title.move(24, 52)
            self.track_title.resize(max(220, self.width() - 48), 38)
            self.track_artist.move(24, 90)
            self.track_artist.resize(max(220, self.width() - 48), 24)
            self.canvas.setGeometry(0, 0, self.width(), self.height())
            self.canvas.set_content_rect(
                12, 112, max(220, self.width() - 24),
                max(180, self.height() - 112 - 118))
            self.canvas.show()
            self._fit_immersive_button()
            self.immersive_btn.move(self.width() - self.immersive_btn.width() - 24, 16)
            bar_h = 88
            self.bar.setGeometry(20, self.height() - bar_h - 16,
                                 self.width() - 40, bar_h)
            self.ribbon.setGeometry(16, 1, max(80, self.bar.width() - 32), 16)
            self.ribbon.raise_()
            self._raise_stage_chrome()
            return
        self.hero_cover.show()
        top = 58
        bottom = 118
        gap = 38
        side_margin = 32
        available_h = max(220, self.height() - top - bottom)
        max_cover = max(180, min(440, available_h - 40))
        cover_side = max(180, min(max_cover,
                                  int(self.width() * 0.34), available_h))
        self.hero_cover.setFixedSize(cover_side, cover_side)
        self.hero_cover.move(side_margin + 20,
                             top + max(0, (available_h - cover_side) // 2))
        lyrics_left = side_margin * 2 + cover_side + gap
        # eyebrow 与封面左边缘对齐（原来在 32、封面在 52，差 20px 看着像没对齐）
        self.source.move(side_margin + 20, top + 12)
        self._fit_source_label()
        header_y = top + 48
        self.track_title.move(lyrics_left, header_y)
        self.track_title.resize(max(180, self.width() - lyrics_left - 30), 38)
        self.track_artist.move(lyrics_left, header_y + 38)
        self.track_artist.resize(max(180, self.width() - lyrics_left - 30), 24)
        # 歌词区下移 12px：上边界切在半行字上时，被切的那半行不会紧贴着
        # 歌手名，读起来不会像标题下面糊了一行字。
        lyric_top = top + 136
        self.canvas.setGeometry(0, 0, self.width(), self.height())
        self.canvas.set_content_rect(
            lyrics_left, lyric_top,
            max(220, self.width() - lyrics_left - side_margin),
            max(130, available_h - 136))
        self.canvas.setStyleSheet(
            "QWidget#lyricCanvas{background:transparent;border:none;}")
        self.canvas.show()
        self._fit_immersive_button()
        self.immersive_btn.move(self.width() - self.immersive_btn.width() - 24, 16)
        bar_h = 88
        # 播放条与舞台内容对齐同一条左基线（side_margin + 20），底部封面才不会左出。
        self.bar.setGeometry(side_margin, self.height() - bar_h - 16,
                             self.width() - 2 * side_margin, bar_h)
        self.ribbon.setGeometry(20, 1, max(80, self.bar.width() - 40), 16)
        self.ribbon.raise_()
        self._raise_stage_chrome()

    def paintEvent(self, e):
        """The full-stage canvas owns the backdrop.

        Drawing the cover wash here as well creates a visible seam where the
        two independently scaled pixmaps meet. The canvas now covers the whole
        stage and paints it once; the parent only needs an opaque base colour.
        """
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # 内嵌卡片：四角统一圆角，外侧露出一圈壳底（浅绿/白）。
        _rr = QPainterPath()
        _rr.addRoundedRect(QRectF(self.rect()), 16, 16)
        p.setClipPath(_rr)
        if self._theme is not None:
            p.fillRect(self.rect(), QColor(self._theme.bg))
        else:
            p.fillRect(self.rect(), QColor(STAGE))
        p.end()

    def ov_cover_for_paint(self):
        return self._stage_cover

    def update_track(self, song, cover, reset_progress: bool = True):
        song = song or {}
        self._song = dict(song)
        self.title.setText(song.get("title") or self._tr("等待播放"))
        artist = song.get("artist") or self._tr("播放音乐后自动显示歌词")
        self.artist.setText(artist)
        self.track_title.setText(self.title.text())
        self.track_artist.setText(artist)
        self.cover.set_cover(cover)
        self.hero_cover.set_cover(cover)
        # 封面缺失时封套上印真实歌名与歌手，而不是一块空白占位
        self.hero_cover.set_caption(song.get("title") or "",
                                    song.get("artist") or "")
        self.backdrop.set_cover(cover)
        self._stage_cover = cover
        self._duration = float(song.get("duration") or 0.0)
        # 只有「换歌」才把进度归零；异步歌词/封面到达只是补内容，
        # 不能把正在走的进度条打回 0（否则看着像「进度不对 / 不同步」）。
        if reset_progress:
            self.ribbon.set_progress(0.0, self._duration)
            self.time.setText("0:00")
        self.update()
        self.canvas.set_playback(self.canvas.pos, self.canvas.cur_idx,
                                 self.canvas.playing, cover=cover, song=song)
        self._sync_idle_chrome()

    def retranslate(self):
        self.source.setText(self._tr("NOW PLAYING"))
        self._fit_source_label()
        song = self._song or {}
        title = song.get("title") or self._tr("等待播放")
        artist = song.get("artist") or self._tr("播放音乐后自动显示歌词")
        self.title.setText(title)
        self.artist.setText(artist)
        self.track_title.setText(title)
        self.track_artist.setText(artist)

    def update_progress(self, pos, duration, playing):
        self._duration = max(0.0, float(duration or 0.0))
        self.canvas.set_playback(pos, self.canvas.cur_idx, playing)
        # 刻度带：进度 + 呼吸环都靠这一次 set_progress 驱动（不新建 QTimer）
        self.ribbon.set_progress(pos, self._duration)
        self.ribbon.set_playing(playing)
        self._playing = bool(playing)
        self._refresh_toggle_icon()
        self.b_toggle.setToolTip(self._tr("暂停") if playing else self._tr("播放"))
        cur = int(max(0, pos))
        if self._duration > 0:
            dur = int(self._duration)
            label = "%d:%02d / %d:%02d" % (cur // 60, cur % 60,
                                           dur // 60, dur % 60)
        else:
            label = "%d:%02d" % (cur // 60, cur % 60)
        # 60fps 心跳下每秒只变一次；同文案别再触发 QLabel 重排
        if label != self._time_text:
            self._time_text = label
            self.time.setText(label)

    def set_accent(self, color):
        """整个舞台共用一个主色：歌词、印染、播放键。"""
        theme = self._theme
        light = theme is not None and theme.appearance == "light"
        # 浅色纸面上，封面主色提亮后常变成荧光色（如青蓝），整舞台改用主题强调色。
        if light:
            color = theme.accent_fill
        self._accent = QColor(color)
        self.canvas.accent = QColor(color)
        self.backdrop.set_accent(color)
        self.hero_cover.set_accent(color)
        self.b_toggle.set_accent(QColor(color) if light else _stage_accent(color))
        self.canvas.update()
        self.hero_cover.setStyleSheet("")
        self.update()


class MiniSparkline(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.values = [0] * 7
        self.labels = [""] * 7
        self._line = QColor(VERMILION)
        self._dot = QColor(VERMILION)
        self._dot_ring = QColor(ui_theme.VIEW_DOT_RING)
        self._label = tints.white(158)
        # 网格线必须跟主题走：旧实现写死 rgba(28,32,38,.07)，在深色卡片
        # （#1A231D）上等于没有，折叠线看起来像悬空的折角。
        self._grid = tints.with_alpha(tints.GRID_LINE, 18)
        self._label_px = 12
        # 报告 hero 卡的实际可用高度约 278px；占位太大会让 sparkline
        # 溢出卡片底部，零值点/日期标签被裁掉。110px 足够画 7 天曲线+日期。
        self.setMinimumHeight(110)

    def set_theme(self, theme):
        self._line = _tc(theme.accent_fill)
        self._dot = _tc(theme.accent_fill)
        self._dot_ring = _tc(theme.surface)
        self._label = _tc(theme.text_muted)
        self._grid = _tc(theme.divider)
        self._label_px = max(12, int(getattr(theme, "fs_caption", 12)))
        self.update()

    def set_data(self, daily):
        # Plot seconds so a valid 20-second session does not collapse to 0.
        self.values = [max(0, int(d.get("seconds", d.get("minutes", 0)) or 0))
                       for d in (daily or [])] or [0]
        self.labels = [str(d.get("label") or "") for d in (daily or [])] or [""]
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        left, right, top, bottom = 14, 20, 24, 28
        maxv = max(1, max(self.values))
        n = max(1, len(self.values) - 1)
        # 数据点太少（少于 2 天）时画一条落在数据高度的水平线，
        # 别让孤点和提示线各画各的。
        if len(self.values) < 2:
            y = top + (h - top - bottom) * (1.0 - self.values[0] / float(maxv))
            p.setPen(QPen(self._line, 2.0))
            p.drawLine(int(left), int(y), int(w - right), int(y))
            p.setPen(QPen(self._dot_ring, 2))
            p.setBrush(self._dot)
            p.drawEllipse(QRectF(left - 4, y - 4, 8, 8))
            return
        pts = []
        for i, v in enumerate(self.values):
            # 留出右侧 2px 内边距，避免最后一点贴边
            x = left + (w - left - right - 2) * i / n
            y = top + (h - top - bottom) * (1.0 - v / float(maxv))
            pts.append((x, y))
        p.setPen(QPen(self._grid, 1))
        for i in range(4):
            y = top + (h - top - bottom) * i / 3.0
            p.drawLine(QPoint(int(left), int(y)), QPoint(int(w - right), int(y)))
        if len(pts) >= 2:
            path = QPainterPath()
            path.moveTo(pts[0][0], h - bottom)
            for x, y in pts:
                path.lineTo(x, y)
            path.lineTo(pts[-1][0], h - bottom)
            path.closeSubpath()
            g = QLinearGradient(0, top, 0, h - bottom)
            fill_top = QColor(self._line)
            fill_top.setAlpha(48)
            fill_bottom = QColor(self._line)
            fill_bottom.setAlpha(0)
            g.setColorAt(0.0, fill_top)
            g.setColorAt(1.0, fill_bottom)
            p.fillPath(path, g)
            line = QPainterPath()
            line.moveTo(pts[0][0], pts[0][1])
            for x, y in pts[1:]:
                line.lineTo(x, y)
            p.setPen(QPen(self._line, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(line)
            for x, y in pts:
                p.setPen(QPen(self._dot_ring, 2))
                p.setBrush(self._dot)
                p.drawEllipse(QRectF(x - 4, y - 4, 8, 8))
        p.setFont(_pick_ui_font(self._label_px))
        p.setPen(self._label)
        for i, label in enumerate(self.labels):
            x = left + (w - left - right) * i / n
            # 首尾日期框按 44px 居中会各自越界几像素（"12/01" 末位被裁），
            # 夹回控件内部。
            box = max(0.0, min(x - 22, w - 44.0))
            p.drawText(QRectF(box, h - 24, 44, 18), Qt.AlignCenter, label)
        p.end()


class SettingsPage(QWidget):
    """Embeds the existing settings surface as a first-class player page."""

    def __init__(self, ov, tr, parent=None):
        super().__init__(parent)
        self.ov = ov
        self._tr = tr
        self.setObjectName("settingsPage")
        import lyrics_overlay as lo
        self.appearance = AppearanceSection(ov, tr)
        self.panel = lo.SettingsPanel(ov, flags=Qt.Widget, embedded=True)
        self.panel.setObjectName("settingsSurface")
        self.panel.set_theme(self._current_theme())
        self.panel.insert_top_widget(self.appearance)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 10, 24, 20)
        lay.setSpacing(0)
        lay.addWidget(self.panel)
        self.appearance.refresh()

    def _current_theme(self):
        manager = getattr(self.ov, "theme_manager", None)
        if manager is not None:
            try:
                return manager.current()
            except Exception:
                pass
        getter = getattr(self.ov, "_current_theme", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return None

    def rebuild(self):
        import lyrics_overlay as lo
        old_panel = self.panel
        self.appearance.setParent(None)
        self.layout().removeWidget(old_panel)
        self.panel = lo.SettingsPanel(self.ov, flags=Qt.Widget, embedded=True)
        self.panel.setObjectName("settingsSurface")
        self.panel.set_theme(self._current_theme())
        self.panel.insert_top_widget(self.appearance)
        self.layout().addWidget(self.panel)
        old_panel.deleteLater()
        self.retranslate()

    def retranslate(self):
        self.appearance.retranslate()

    def set_theme(self, theme):
        # The embedded legacy panel builds its stylesheet once at construction;
        # refresh it whenever the app theme changes.
        self.appearance.refresh()
        self.panel.set_theme(theme)


class AppearanceSection(QFrame):
    """「外观」section: appearance mode (system/light/dark) + theme swatches.

    Sits at the top of the settings page, above the embedded legacy panel.
    Applies instantly through the shared ThemeManager and persists to cfg.
    """

    _APPEARANCES = ("system", "light", "dark")
    _THEMES = ("ink", "celadon")

    def __init__(self, ov, tr, parent=None):
        super().__init__(parent)
        self.ov = ov
        self._tr = tr
        # v3：顶部工具条改成与下方一致的「分组卡片」——一行一个设置，
        # 不再把分段 / 色卡 / 语言三种控件挤在同一条 52px 的栏里。
        from ui.chrome import make_row
        self.setObjectName("appearanceSection")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("cardtitle")
        root.addWidget(self.title)
        card = QFrame(self)
        card.setObjectName("appearanceCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        root.addWidget(card)

        seg_track = QFrame()
        seg_track.setObjectName("segTrack")
        seg_track.setFixedHeight(30)
        # QFrame 默认 Preferred 策略，会跟着卡片一起长，把同行控件顶出卡片
        # （2026-12-02 实拍）。钉成「不超过 sizeHint」。
        seg_track.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        seg_box = QHBoxLayout(seg_track)
        seg_box.setContentsMargins(3, 3, 3, 3)
        seg_box.setSpacing(3)
        self.seg_buttons = {}
        for key in self._APPEARANCES:
            b = ui_glass.GlassButton(variant=ui_glass.SEG_GLASS)
            b.setObjectName("appearanceSeg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(24)
            b.setMinimumWidth(64)
            b.clicked.connect(lambda _=False, k=key: self._pick_appearance(k))
            seg_box.addWidget(b, 1)
            self.seg_buttons[key] = b
        self.mode_row = make_row("", seg_track)
        lay.addWidget(self.mode_row)

        swatch_host = QWidget()
        swatch_box = QHBoxLayout(swatch_host)
        swatch_box.setContentsMargins(0, 0, 0, 0)
        swatch_box.setSpacing(8)
        self.swatch_buttons = {}
        for theme_id in self._THEMES:
            b = _ThemeSwatchButton(theme_id, tr)
            b.clicked.connect(lambda _=False, t=theme_id: self._pick_theme(t))
            swatch_box.addWidget(b)
            self.swatch_buttons[theme_id] = b
        self.swatch_row = make_row("", swatch_host)
        lay.addWidget(self.swatch_row)

        self.lang_combo = lbw.BlisterCombo()
        # 顶部分组用短标签；完整语言名仍保留在独立设置面板的下拉里。
        _top_lang = {"auto": "自动", "zh-CN": "简体", "zh-TW": "繁体",
                     "en": "English", "ja": "日本語"}
        self.lang_combo.setMinimumWidth(132)
        self.lang_combo.setFixedHeight(32)
        for _code in UI_LANGS:
            self.lang_combo.addItem(_top_lang.get(_code, UI_LANG_LABELS[_code]), _code)
        _ci = self.lang_combo.findData(self.ov.cfg.get("ui_lang", "auto"))
        self.lang_combo.setCurrentIndex(_ci if _ci >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(
            lambda _i: self.ov.set_ui_lang(self.lang_combo.itemData(_i)))
        self.lang_row = make_row("", self.lang_combo)
        lay.addWidget(self.lang_row)

        # 说明文案保留供 retranslate / 无障碍使用，不再占用设置页高度。
        self.hint = QLabel()
        self.hint.setObjectName("appearanceHint")
        self.hint.hide()
        self.retranslate()

    def _manager(self):
        return getattr(self.ov, "theme_manager", None)

    def _pick_appearance(self, key):
        manager = self._manager()
        if manager is not None:
            manager.set_appearance(key)
        self.ov.cfg["appearance"] = key
        self._save()
        self.refresh()

    def _pick_theme(self, theme_id):
        manager = self._manager()
        if manager is not None:
            manager.set_theme(theme_id)
        self.ov.cfg["theme_id"] = theme_id
        self._save()
        self.refresh()

    def _save(self):
        try:
            import lyrics_overlay as lo
            lo.save_config(self.ov.cfg)
        except Exception:
            pass

    def refresh(self):
        manager = self._manager()
        appearance = manager.appearance() if manager is not None else \
            str(self.ov.cfg.get("appearance") or "system")
        theme_id = manager.theme_id() if manager is not None else \
            str(self.ov.cfg.get("theme_id") or "ink")
        if appearance not in self._APPEARANCES:
            appearance = "system"
        for key, button in self.seg_buttons.items():
            button.setChecked(key == appearance)
        effective = manager.current().appearance if manager is not None else \
            ("dark" if appearance == "dark" else "light")
        for tid, button in self.swatch_buttons.items():
            button.setChecked(tid == theme_id)
            button.set_appearance(effective)
        theme = manager.current() if manager is not None else None
        for button in self.seg_buttons.values():
            if theme is not None:
                button.set_theme(theme)
            button.update()

    def retranslate(self):
        tr = self._tr
        self.title.setText(tr("应用主题"))
        self.mode_row._label.setText(tr("深浅模式"))
        self.swatch_row._label.setText(tr("应用配色"))
        self.lang_row._label.setText(tr("语言"))
        if hasattr(self, "lang_combo"):
            self.lang_combo.blockSignals(True)
            _ci = self.lang_combo.findData(self.ov.cfg.get("ui_lang", "auto"))
            self.lang_combo.setCurrentIndex(_ci if _ci >= 0 else 0)
            self.lang_combo.blockSignals(False)
        self.hint.setText(tr("选择应用配色；跟随系统会随 Windows 深浅色切换"))
        for key, label in (("system", "跟随系统"), ("light", "浅色"),
                           ("dark", "深色")):
            self.seg_buttons[key].setText(tr(label))
        for button in self.swatch_buttons.values():
            button.retranslate()


class _ThemePreview(QWidget):
    """Mini player mock: one cover block + one accent lyric line.

    2026-11-28 重做：旧版画了顶栏分割线、侧栏分割线、双层描边封面、
    三条歌词横线，十几根 1px 线条挤在 148x64 里 —— 用户反馈「线框看着
    很杂乱」。现在只用**圆角色块**表达结构（底色 / 侧栏 / 封面 / 主色
    歌词 / 次级歌词），一条描边都不画（只有最外框），靠明度层次而不是
    线框来区分区块。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(148, 64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._theme = None

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        theme = self._theme
        if theme is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        rect = QRectF(0.5, 0.5, w - 1, h - 1)
        radius = 10.0
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.setClipPath(path)
        p.fillRect(rect, _tc(theme.bg))

        # 侧栏：只是一块更沉的底色，不再画分隔线
        side = max(26.0, w * 0.22)
        p.fillRect(QRectF(0, 0, side, h), _tc(theme.surface))

        # 舞台：铺一层极淡的主色，让每套主题的性格能一眼看出来
        stage = QRectF(side, 0, w - side, h)
        tint = _tc(theme.accent_fill)
        tint.setAlpha(40 if theme.appearance == "dark" else 22)
        p.setPen(Qt.NoPen)
        p.fillRect(stage, tint)

        # 侧栏内容：品牌点 + 一条高亮项，其余留白
        p.setBrush(_tc(theme.accent_fill))
        p.drawRoundedRect(QRectF(7, 9, 7, 7), 2.5, 2.5)
        p.setBrush(_tc(theme.text_muted))
        p.drawRoundedRect(QRectF(8, h - 13, side - 16, 3), 1.5, 1.5)

        # 舞台：封面 + 当前句（主色）+ 一行次级歌词
        size = min(30.0, h - 20.0)
        cover = QRectF(side + (w - side - size) / 2.0 - 34.0,
                       (h - size) / 2.0, size, size)
        p.setBrush(_tc(theme.accent_fill))
        p.drawRoundedRect(cover, size * 0.24, size * 0.24)
        text_x = cover.right() + 12
        text_w = max(24.0, w - text_x - 14)
        p.setBrush(_tc(theme.accent_fill))
        p.drawRoundedRect(QRectF(text_x, h / 2.0 - 5, text_w * 0.9, 4), 2, 2)
        soft = _tc(theme.text_muted)
        p.setBrush(soft)
        p.drawRoundedRect(QRectF(text_x, h / 2.0 + 5, text_w * 0.6, 3), 1.5, 1.5)

        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_tc(theme.border), 1))
        p.drawRoundedRect(rect, radius, radius)
        p.end()


class _CheckBadge(QWidget):
    """14px 实心圆形对勾徽章（矢量绘制）。

    旧实现是一个 `QLabel("\\u2713")`：字形的粗细、基线、左右留白全跟着
    系统字体走，12px 下深浅两套外观里要么糊成一团、要么和名字对不齐，
    而且没法控制「勾」在圆点里的位置。这里改成自己画：一个填充圆 + 一条
    挖空折线，线宽、圆角、三点坐标全部显式给出，抗锯齿 + RoundCap，高 DPI
    和不同缩放下都是同一形状。

    未选中时**不隐藏**（`setVisible(False)` 会让名字左右跳动），只是不画，
    尺寸由 QWidget 自身占位，名字位置永远稳定。
    """

    DIAMETER = 14          # 见方直径；30px 高的 pill 里留足上下呼吸
    _TICK = ((0.23, 0.50), (0.42, 0.68), (0.77, 0.33))   # 折线三点（按直径取比例）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("themeSwatchCheck")
        self.setFixedSize(self.DIAMETER, self.DIAMETER)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._checked = False
        self._fill = tints.black(0)
        self._mark = tints.white()

    def set_colors(self, fill, mark):
        """fill: 圆底色（主题 accent_fill）；mark: 对勾色（主题 on_accent）。"""
        self._fill = QColor(fill)
        self._mark = QColor(mark)
        self.update()

    def set_checked(self, checked: bool):
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self.update()

    def is_checked(self) -> bool:
        return self._checked

    def paintEvent(self, _event):
        if not self._checked:
            # 未选中就什么都不画（pill 底色由父级 QSS 铺好），控件本身照样占位。
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        d = float(self.DIAMETER)
        # 内缩 0.5px：抗锯齿边缘不会被控件边界切掉，圆看起来才是正圆
        p.setPen(Qt.NoPen)
        p.setBrush(self._fill)
        p.drawEllipse(QRectF(0.5, 0.5, d - 1.0, d - 1.0))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(self._mark, max(1.4, d * 0.13),
                      Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        path.moveTo(d * self._TICK[0][0], d * self._TICK[0][1])
        path.lineTo(d * self._TICK[1][0], d * self._TICK[1][1])
        path.lineTo(d * self._TICK[2][0], d * self._TICK[2][1])
        p.drawPath(path)
        p.end()


class _ThemeSwatchButton(QPushButton):
    """Theme pill: name + check badge（不只靠颜色表达选中）。"""

    _NAMES = {"ink": "墨", "celadon": "霜白"}
    _SIDE_PAD = 5          # 内容两侧最小留白（随内容宽度增长，不裁字）

    def __init__(self, theme_id, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.theme_id = theme_id
        self._appearance = "dark"
        self._theme = ui_theme.THEMES[theme_id]["dark"]
        self.setObjectName("themeSwatch")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(30)
        self.setMinimumWidth(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        lay.setAlignment(Qt.AlignCenter)
        self.name = QLabel()
        self.name.setObjectName("themeSwatchName")
        self.name.setAlignment(Qt.AlignCenter)
        # 徽章常驻（未选中时只是不画）：名字宽度不变，切换主题不会左右跳。
        self.check = _CheckBadge()
        lay.addWidget(self.name)
        lay.addWidget(self.check)
        self.set_appearance("dark")
        self.retranslate()

    def set_appearance(self, appearance):
        self._appearance = "light" if appearance == "light" else "dark"
        self.set_theme(ui_theme.THEMES[self.theme_id][self._appearance])

    def sizeHint(self):
        """按子布局算宽度：QPushButton 只看自己的文字，英文「Celadon」会被裁。"""
        hint = super().sizeHint()
        lay = self.layout()
        if lay is None:
            return hint
        need = lay.totalSizeHint()
        width = max(self.minimumWidth(), need.width() + self._SIDE_PAD * 2 + 2)
        return QSize(max(hint.width(), width), 30)

    def set_theme(self, theme):
        """胶囊自绘：面板/外壳两套 QSS 的 ID 规则会压掉按钮自己的样式表，
        不自绘就掉回通用 QPushButton 的白底方块（实测）。"""
        self._theme = theme
        self.check.set_colors(theme.accent_fill, theme.on_accent)
        self._sync_name_color()
        self.update()

    def _sync_name_color(self):
        if self._theme is not None:
            c = self._theme.text if self.isChecked() else self._theme.text_secondary
            self.name.setStyleSheet("background: transparent; color: %s;" % c)

    def paintEvent(self, _event):
        if self._theme is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lbw.paint_pill_chip(
            p, QRectF(self.rect()), self._theme, checked=self.isChecked(),
            hover=self.underMouse(),
            focus=self.hasFocus() and self.focusPolicy() != Qt.NoFocus)
        p.end()

    def event(self, e):
        if e.type() in (QEvent.Enter, QEvent.Leave):
            self.update()
        return super().event(e)

    def setChecked(self, checked):
        super().setChecked(checked)
        self.check.set_checked(bool(checked))
        self._sync_name_color()
        self.update()

    def retranslate(self):
        self.name.setText(self._tr(self._NAMES[self.theme_id]))


class StatTile(QFrame):
    """一行统计（编辑排版）：大数字 + 说明，靠上方发丝线与相邻列分组，不再套穿孔卡。"""

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self.setObjectName("statTile")
        self._theme = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 18, 16)
        lay.setSpacing(2)
        self.value = QLabel("0")
        self.value.setObjectName("statValue")
        self.caption = QLabel(caption)
        self.caption.setObjectName("statCaption")
        lay.addWidget(self.value)
        lay.addWidget(self.caption)

    def set_theme(self, theme):
        self._theme = theme

    def set_value(self, text: str):
        # 数字大、单位小；单位随语言变（tracks / 曲 / 回），判据是末尾短词。
        m = re.match(r"^(.+?)\s+([^\s\d]{1,8})$", text.strip())
        if m:
            self.value.setText(
                f'<span style="font-size:27px;font-weight:700;">{m.group(1)}</span>'
                f'<span style="font-size:14px;font-weight:500;">&nbsp;{m.group(2)}</span>')
        else:
            self.value.setText(text)


class _EmptyGlyph(QWidget):
    """Outlined note inside a hairline circle for the report empty state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(76, 76)
        self._line = QColor(ui_theme.VIEW_SPARK_LINE)
        self._ink = QColor(ui_theme.VIEW_SPARK_INK)

    def set_theme(self, theme):
        self._line = _tc(theme.border_strong)
        self._ink = _tc(theme.text_muted)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(self._line, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(1.5, 1.5, 73, 73))
        # 自己画音符：图标集里的 note 在 26px 下只剩一根歪线，像坏图。
        p.setPen(Qt.NoPen)
        p.setBrush(self._ink)
        p.drawEllipse(QRectF(24, 40, 15, 11))
        p.setPen(QPen(self._ink, 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(38, 45), QPointF(38, 24))
        p.drawLine(QPointF(38, 24), QPointF(49, 28))
        p.end()


class _RankList(QWidget):
    """Ranked list with real columns: 序号 / 名称·歌手 / 时长。

    A single QLabel joined with spaces produced ragged columns (CJK and Latin
    names have different widths), so long titles drifted into the duration
    column. This widget elides the name and right-aligns a tabular duration.
    """

    ROW_H = 26
    # 撑满时行距的上限：只剩两三行时若把整张卡片的高度平均下去，行距会
    # 变成 80px，比卡片标题还高，反而不像列表了。
    MAX_ROW_H = 40

    def __init__(self, tr, show_artist=False, parent=None, rank_start=1,
                 fill=False):
        super().__init__(parent)
        self._tr = tr
        self._show_artist = bool(show_artist)
        # fill=True：行距按控件实际高度均分（有上限），让两张榜单卡的最后
        # 一行落在同一条基线上。右侧热门歌曲只有标题+六行，卡片却被左侧
        # 「大名字 + 五行」拉到同样高，底部原本空着 56px。
        self._fill = bool(fill)
        self._rows = []
        # 歌手榜的冠军单独做成大标题，列表里只剩第 2 名起的条目；序号若
        # 仍从 01 开始，就会出现「大标题 周杰伦 23 分钟」+「01 王力宏
        # 23 分钟」两个并列第一的错觉。
        self._rank_start = max(1, int(rank_start))
        self._text = QColor(ui_theme.VIEW_STAGE_TEXT)
        self._muted = QColor(ui_theme.VIEW_STAGE_MUTED)
        self._secondary = QColor(ui_theme.VIEW_STAGE_SECONDARY)
        self.setSizePolicy(QSizePolicy.Expanding,
                           QSizePolicy.Preferred if self._fill
                           else QSizePolicy.Fixed)
        self.setMinimumHeight(self.ROW_H)

    def set_theme(self, theme):
        self._text = _tc(theme.text)
        self._muted = _tc(theme.text_muted)
        self._secondary = _tc(theme.text_secondary)
        self.update()

    def set_rows(self, rows):
        self._rows = list(rows or [])[:6]
        self.setMinimumHeight(max(self.ROW_H, self.ROW_H * max(1, len(self._rows))))
        self.updateGeometry()
        self.update()

    def set_rank_start(self, rank: int):
        rank = max(1, int(rank))
        if rank != self._rank_start:
            self._rank_start = rank
            self.update()

    def _row_height(self) -> float:
        n = len(self._rows)
        if not self._fill or n <= 0:
            return float(self.ROW_H)
        return max(float(self.ROW_H),
                   min(float(self.MAX_ROW_H), self.height() / float(n)))

    def paintEvent(self, _event):
        if not self._rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = _pick_ui_font(12)
        p.setFont(font)
        fm = QFontMetrics(font)
        w = self.width()
        dur_w = 58
        rank_w = 24
        row_h = self._row_height()
        for i, row in enumerate(self._rows):
            name, artist, seconds = row[0], row[1], row[2]
            # 第 4 项可传预格式化右列（如「3 次」）：热门歌曲按播放次数排序时，
            # 右列若还显示时长，会出现「2 次 5 分钟」排在「1 次 8 分钟」前面
            # 的“乱序”观感。歌手榜仍传时长。
            right_text = (row[3] if len(row) > 3 and row[3]
                          else _format_duration(seconds, self._tr))
            y = i * row_h
            p.setPen(self._muted)
            p.drawText(QRectF(0, y, rank_w, row_h),
                       Qt.AlignLeft | Qt.AlignVCenter,
                       "%02d" % (i + self._rank_start))
            p.setPen(self._secondary)
            p.drawText(QRectF(w - dur_w, y, dur_w, row_h),
                       Qt.AlignRight | Qt.AlignVCenter, right_text)
            name_w = w - rank_w - dur_w - 10
            p.setPen(self._text)
            p.drawText(QRectF(rank_w, y, name_w, row_h),
                       Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(name, Qt.ElideRight,
                                     max(40, int(name_w)))
                       if not (artist and self._show_artist)
                       else fm.elidedText(name, Qt.ElideRight,
                                          max(40, int(name_w * 0.56)))
                       )
            if artist and self._show_artist:
                meta_w = name_w * 0.44
                p.setPen(self._muted)
                p.drawText(QRectF(rank_w + name_w * 0.58, y,
                                  max(10, meta_w), row_h),
                           Qt.AlignLeft | Qt.AlignVCenter,
                           # 不要再加 "· " 前缀：歌手列是独立左边界，
                           # 前面那个点会被读成残留的列表符号。
                           fm.elidedText(artist, Qt.ElideRight,
                                         max(10, int(meta_w)))
                           )
        p.end()


class ReportPage(QWidget):
    play_requested = Signal()

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.setObjectName("reportPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("reportScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.report_body = QWidget()
        self.report_body.setObjectName("reportBody")
        # 不要写死最小高度：原来写 720，而布局实际需要 749。窗口收到最小尺寸
        # （1060×680）时 body 仍被按 720 摆，多出的 29px 从 hero 里挤，折线图
        # 被压到卡片外面，日期标签被底边切掉。让布局自己的 minimumSizeHint
        # 决定：够高就铺满，不够高就出现滚动条。
        self.scroll.setWidget(self.report_body)
        outer.addWidget(self.scroll)
        root = QVBoxLayout(self.report_body)
        root.setContentsMargins(28, 22, 28, 26)
        root.setSpacing(14)
        # 这里原本还有 10px 的顶部留白，使 body 最小高度 775 > 默认窗口的
        # 视口 766，默认尺寸下页面就有一条 9px 的滚动余量、底边距被切掉。
        # 22px 的上边距本身已经和设置页对齐，多出的 10px 是纯溢出。
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel(tr("听歌报告"))
        self.title.setObjectName("reportTitle")
        self.subtitle = QLabel(tr("只统计这台电脑上的真实播放时长"))
        self.subtitle.setObjectName("reportSub")
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        head.addLayout(col)
        head.addStretch(1)
        root.addLayout(head)

        # 有数据才出现的整块内容：空态时整块换成一张居中卡片，而不是留一堆
        # 隐藏了子控件的空壳（旧实现里 hero 带 stretch，空态会撑出 480px 空白）。
        self.data_box = QWidget()
        self.data_box.setObjectName("reportData")
        dl = QVBoxLayout(self.data_box)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(14)

        hero = lbw.GlassCard(disc=True, flat=True)
        hero.setObjectName("reportHero")
        self.hero = hero
        hl = QVBoxLayout(hero)
        # 三张卡片（hero / 统计块 / 榜单）叠在一条中轴线上，左右内边距必须
        # 一致：原来 22 / 16 / 18，文字左边缘差了 7px，一眼能看出没对齐。
        hl.setContentsMargins(20, 18, 20, 12)
        hl.setSpacing(4)
        top = QHBoxLayout()
        self.month_label = QLabel(tr("本月已听"))
        self.month_label.setObjectName("heroCaption")
        top.addWidget(self.month_label)
        top.addStretch(1)
        self.track_count = QLabel("0 " + tr("首"))
        self.track_count.setObjectName("heroChip")
        top.addWidget(self.track_count)
        hl.addLayout(top)
        self.month_value = QLabel("0")
        self.month_value.setObjectName("heroValue")
        # 数值与单位共用一行基线。旧版把「分钟」单独排一行，56px 数字下面
        # 吊着一个 12px 的孤立单位，读起来像两个不相干的标签。
        hl.addWidget(self.month_value)
        self.spark = MiniSparkline()
        hl.addWidget(self.spark, 1)
        dl.addWidget(hero, 1)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.today = StatTile(tr("今日听歌时长"))
        self.peak = StatTile(tr("本月最爱时段"))
        # 「连续听歌 / 活跃天数」对本地歌词工具没有指导意义（用户反馈），
        # 换成当月口径下更有信息量的两项。
        self.plays = StatTile(tr("本月播放次数"))
        self.artists = StatTile(tr("本月听过的歌手"))
        for i, w in enumerate((self.today, self.peak, self.plays, self.artists)):
            grid.addWidget(w, 0, i)
        dl.addLayout(grid)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.artist_card = QFrame()
        self.artist_card.setObjectName("reportCard")
        al = QVBoxLayout(self.artist_card)
        al.setContentsMargins(20, 15, 20, 15)
        al.setSpacing(7)
        self.artist_title = QLabel(tr("最常听歌手"))
        self.artist_title.setObjectName("cardHead")
        al.addWidget(self.artist_title)
        self.artist_big = QLabel("—")
        self.artist_big.setObjectName("artistBig")
        al.addWidget(self.artist_big)
        self.artist_meta = QLabel("")
        self.artist_meta.setObjectName("artistMeta")
        al.addWidget(self.artist_meta)
        self.artist_rank = _RankList(tr, show_artist=False, fill=True)
        # 榜单撑满卡片剩余高度（行距有上限）：原来末尾跟一个 Expanding 空白，
        # 右侧卡片底部会空出 56px，像内容没加载完。
        al.addWidget(self.artist_rank, 1)
        bottom.addWidget(self.artist_card, 1)

        self.track_card = QFrame()
        self.track_card.setObjectName("reportCard")
        tl = QVBoxLayout(self.track_card)
        tl.setContentsMargins(20, 15, 20, 15)
        tl.setSpacing(7)
        self.track_title = QLabel(tr("热门歌曲"))
        self.track_title.setObjectName("cardHead")
        tl.addWidget(self.track_title)
        self.track_rank = _RankList(tr, show_artist=True, fill=True)
        tl.addWidget(self.track_rank, 1)
        bottom.addWidget(self.track_card, 1)
        dl.addLayout(bottom, 1)
        root.addWidget(self.data_box, 1)

        # ---- 空态：一张居中的卡片，而不是底部一条孤立的提示 ----
        self.empty_card = lbw.CrumpledPaper()
        self.empty_card.setObjectName("reportEmptyCard")
        el = QVBoxLayout(self.empty_card)
        el.setContentsMargins(32, 30, 32, 34)
        el.setSpacing(10)
        el.addStretch(1)
        self.empty_glyph = _EmptyGlyph()
        el.addWidget(self.empty_glyph, 0, Qt.AlignHCenter)
        self.empty_title = QLabel(tr("还没有听歌记录"))
        self.empty_title.setObjectName("reportEmptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        el.addWidget(self.empty_title)
        self.empty_hint = QLabel(
            tr("播放满 20 秒才会开始统计；报告只在本机计算，不上传。"))
        self.empty_hint.setObjectName("reportEmptyHint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        el.addWidget(self.empty_hint)
        self.empty_go = ui_glass.GlassButton(tr("去听一首"), variant=ui_glass.ACCENT)
        self.empty_go.setObjectName("emptyGo")
        self.empty_go.setFixedHeight(34)
        self.empty_go.setCursor(Qt.PointingHandCursor)
        self.empty_go.clicked.connect(self.play_requested.emit)
        el.addWidget(self.empty_go, 0, Qt.AlignHCenter)
        el.addStretch(1)
        root.addWidget(self.empty_card, 1)
        self.empty_card.setVisible(False)

    def set_theme(self, theme):
        self.empty_go.set_theme(theme)
        self.empty_glyph.set_theme(theme)
        self.hero.set_theme(theme)
        self.empty_card.set_theme(theme)
        for tile in (self.today, self.peak, self.plays, self.artists):
            tile.set_theme(theme)
        self.artist_rank.set_theme(theme)
        self.track_rank.set_theme(theme)

    def retranslate(self):
        self.title.setText(self._tr("听歌报告"))
        self.subtitle.setText(self._tr("只统计这台电脑上的真实播放时长"))
        self.month_label.setText(self._tr("本月已听"))
        self.artist_title.setText(self._tr("最常听歌手"))
        self.track_title.setText(self._tr("热门歌曲"))
        self.today.caption.setText(self._tr("今日听歌时长"))
        self.peak.caption.setText(self._tr("本月最爱时段"))
        self.plays.caption.setText(self._tr("本月播放次数"))
        self.artists.caption.setText(self._tr("本月听过的歌手"))
        self.empty_title.setText(self._tr("还没有听歌记录"))
        self.empty_hint.setText(
            self._tr("播放满 20 秒才会开始统计；报告只在本机计算，不上传。"))
        self.empty_go.setText(self._tr("去听一首"))
        if self._stats:
            self.set_stats(self._stats)
        else:
            self._render_hero("0", self._tr("分钟"))

    def _render_hero(self, number: str, unit: str) -> None:
        """大数字 + 小单位共享基线（富文本的两个 span 天然对齐基线）。"""
        self.month_value.setText(
            '<span style="font-size:56px;font-weight:700;">%s</span>'
            '<span style="font-size:15px;font-weight:600;">&nbsp;%s</span>'
            % (number, unit))

    def set_stats(self, s: dict):
        self._stats = s or {}
        has_data = bool(s.get("total_seconds", s.get("total_minutes")))
        month = int(s.get("month_minutes") or 0)
        if month > 0:
            self._render_hero(str(month), self._tr("分钟"))
        else:
            self._render_hero(str(int(s.get("month_seconds") or 0)),
                              self._tr("秒"))
        month_tracks = int(s.get("month_tracks") or 0)
        self.track_count.setText(
            self._tr("1 首") if month_tracks == 1
            else "%d %s" % (month_tracks, self._tr("首")))
        self.today.set_value(_format_duration(s.get("today_seconds", 0), self._tr))
        self.peak.set_value(str(s.get("peak_hour") or "--:--"))
        plays = int(s.get("month_plays") or 0)
        self.plays.set_value(
            self._tr("1 次") if plays == 1 else "%d %s" % (plays, self._tr("次")))
        artist_n = int(s.get("month_artists") or 0)
        self.artists.set_value(
            self._tr("1 位") if artist_n == 1
            else "%d %s" % (artist_n, self._tr("位")))
        self.spark.set_data(s.get("daily") or [])
        top = s.get("top_artists") or []
        if top:
            self.artist_big.setText(top[0]["name"])
            self.artist_meta.setText(_format_duration(
                top[0].get("seconds", 0), self._tr))
        else:
            self.artist_big.setText("—")
            self.artist_meta.setText(self._tr("暂无数据"))
        self.artist_rank.set_rows(
            [(a.get("name") or "", "", a.get("seconds", 0)) for a in top[1:6]])
        # 大标题已占用第 1 名，列表从 02 起编号。
        self.artist_rank.set_rank_start(2 if top else 1)
        tracks = s.get("top_tracks") or []
        # 热门歌曲按播放次数排序 → 右列同步显示次数，排序依据肉眼可核对。
        self.track_rank.set_rows(
            [(t.get("title") or "", t.get("artist") or "", t.get("seconds", 0),
              "%d %s" % (int(t.get("plays") or 0), self._tr("次")))
             for t in tracks[:6]])
        self.data_box.setVisible(has_data)
        self.empty_card.setVisible(not has_data)


class HistoryRow(QWidget):
    playbackRequested = Signal(object)

    def __init__(self, track, tr, cover_loader=None, playback_controller=None):
        super().__init__()
        self._tr = tr
        self._cover_loader = cover_loader
        self._track = track
        self._current = False
        self._availability = "unknown"
        self.setObjectName("historyRow")
        self.setProperty("current", "0")
        self.setProperty("external", "0")
        self.setFixedHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 0, 12, 0)
        root.setSpacing(12)

        self.cover = QLabel("♪")
        self.cover.setObjectName("historyCover")
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setFixedSize(40, 40)
        root.addWidget(self.cover)

        meta = QVBoxLayout()
        meta.setSpacing(2)
        self.title = QLabel(track.get("title") or tr("未知歌曲"))
        self.title.setObjectName("historyTitle")
        self.artist = QLabel(track.get("artist") or tr("未知歌手"))
        self.artist.setObjectName("historyArtist")
        meta.addWidget(self.title)
        meta.addWidget(self.artist)
        root.addLayout(meta, 1)

        self.progress = QLabel("")
        self.progress.setObjectName("historyMeta")
        self.progress.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.progress.setFixedWidth(112)
        root.addWidget(self.progress)
        self.last_played = QLabel("")
        self.last_played.setObjectName("historyMeta")
        self.last_played.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.last_played.setFixedWidth(112)
        root.addWidget(self.last_played)
        self.plays = QLabel("")
        self.plays.setObjectName("historyMeta")
        self.plays.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.plays.setFixedWidth(56)
        root.addWidget(self.plays)

        self.action = QPushButton()
        self.action.setObjectName("historyAction")
        self.action.setFixedSize(28, 28)
        self.action.setIcon(_icon("play", ui_theme.VIEW_WHITE, 14))
        self.action.setIconSize(QSize(14, 14))
        self.action.setVisible(False)
        self.action.clicked.connect(self._request_playback)
        root.addWidget(self.action)

        self._set_cover()
        self.update_playback({"song": {}, "pos": 0.0, "duration": 0.0,
                              "playing": False})

    @property
    def track(self):
        return self._track

    def _set_cover(self):
        pixmap = None
        if callable(self._cover_loader):
            try:
                pixmap = self._cover_loader(self._track)
            except Exception:
                pixmap = None
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            self.cover.setPixmap(pixmap.scaled(
                40, 40, Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation))
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText("♪")

    def _meta_text(self, pos, duration, playing):
        position = float(self._track.get("position") or 0.0)
        track_duration = float(self._track.get("duration") or 0.0)
        if track_duration > 0.0 and position > 0.0:
            progress = "%s / %s" % (_format_clock(position),
                                    _format_clock(track_duration))
        elif track_duration > 0.0 and position == 0.0:
            progress = self._tr("从头播放")
        elif self._current:
            if duration > 0.0 and pos > 0.0:
                progress = "%s / %s" % (_format_clock(pos),
                                        _format_clock(duration))
            elif pos == 0.0:
                progress = self._tr("从头播放")
            else:
                progress = _format_clock(pos)
        else:
            progress = "—"
        return progress

    def update_playback(self, playback):
        song = playback.get("song") or {}
        current_resume_id = playback.get("current_resume_id") or ""
        current = _is_current_history_track(self._track, song,
                                            current_resume_id)
        external = bool(self._track.get("resume_id")) and not current
        availability = "current" if current else ("external" if external
                                                  else "unknown")
        if availability != self._availability:
            self._availability = availability
            self.setProperty("external", "1" if external else "0")
            self.style().unpolish(self)
            self.style().polish(self)
        self.setEnabled(not external)
        self.cover.setEnabled(not external)
        self.title.setEnabled(not external)
        self.artist.setEnabled(not external)
        self.progress.setEnabled(not external)
        self.last_played.setEnabled(not external)
        self.plays.setEnabled(not external)
        if current != self._current:
            self._current = current
            self.setProperty("current", "1" if current else "0")
            self.style().unpolish(self)
            self.style().polish(self)
            self.setCursor(Qt.PointingHandCursor if current else Qt.ArrowCursor)
        self.action.setVisible(current)
        self.setAccessibleName("%s %s" % (self.title.text(), self.artist.text()))
        if current:
            self.action.setIcon(_icon(
                "pause" if playback.get("playing") else "play",
                ui_theme.VIEW_WHITE, 14))
            self.action.setToolTip(self._tr("播放 / 暂停"))
            self.action.setAccessibleName(self._tr("播放 / 暂停"))
            self.setToolTip("%s · %s" % (self.title.text(), self.artist.text()))
        elif external:
            self.setToolTip(self._tr("在对应播放器中继续"))
        else:
            self.setToolTip("")
        self.progress.setText(self._meta_text(playback.get("pos", 0.0),
                                              playback.get("duration", 0.0),
                                              playback.get("playing", False)))
        self.last_played.setText(_format_last_played(self._track.get("last"),
                                                    self._tr))
        plays = int(self._track.get("plays") or 0)
        self.plays.setText(
            self._tr("1 次") if plays == 1
            else "%d %s" % (plays, self._tr("次")))

    def mousePressEvent(self, e):
        if self._current and e.button() == Qt.LeftButton:
            self._request_playback()
            return
        super().mousePressEvent(e)

    def _request_playback(self):
        if self._current:
            self.playbackRequested.emit(self._track)


class PlaylistFetchThread(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, url, parent=None):
        super().__init__(parent)
        self.url = url

    def run(self):
        try:
            tracks = _load_playlist_tracks(self.url)
            if len(tracks) > _MAX_PLAYLIST_TRACKS:
                raise ValueError("playlist-too-many-tracks")
            self.completed.emit(tracks)
        except Exception as exc:
            self.failed.emit(str(exc))


class PlaylistRowButton(QPushButton):
    def __init__(self, track, tr, cover_loader=None, lyrics_loader=None):
        super().__init__()
        self._tr = tr
        self.track = track
        self._cover_loader = cover_loader
        self._lyrics_loader = lyrics_loader

        self.setObjectName("playlistRow")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(56)
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 0, 12, 0)
        root.setSpacing(12)
        self.cover = QLabel("♪")
        self.cover.setObjectName("playlistCover")
        self.cover.setFixedSize(40, 40)
        self.cover.setAlignment(Qt.AlignCenter)
        root.addWidget(self.cover)
        meta = QVBoxLayout()
        meta.setSpacing(2)
        self._full_title = track.get("title") or tr("未知歌曲")
        self._full_artist = track.get("artist") or tr("未知歌手")
        self.title = QLabel(self._full_title)
        self.title.setObjectName("playlistTitle")
        self.artist = QLabel(self._full_artist)
        self.artist.setObjectName("playlistArtist")
        self.title.setToolTip(self._full_title)
        self.artist.setToolTip(self._full_artist)
        meta.addWidget(self.title)
        meta.addWidget(self.artist)
        root.addLayout(meta, 1)
        self.duration = QLabel(_format_clock(track.get("duration") or 0.0))
        self.duration.setObjectName("playlistMeta")
        self.duration.setFixedWidth(56)
        self.duration.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        root.addWidget(self.duration)
        # 状态文字与 matched 属性必须同一步写入：构造时只设文字会让 QSS 的
        # [matched="1"] 选不中，「歌词已就绪」在首次重译前一直是灰的。
        self.status = QLabel()
        self.status.setObjectName("playlistStatus")
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        root.addWidget(self.status)
        self._set_cover()
        self._update_status_state()

    def _status_width_texts(self):
        return ("✓ " + self._tr("歌词已就绪"), self._tr("未找到歌词"))

    def _apply_status_width(self):
        metrics = QFontMetrics(self.status.font())
        widest = max(metrics.horizontalAdvance(text)
                     for text in self._status_width_texts())
        self.status.setMinimumWidth(widest + 8)

    def _update_metadata_elide(self):
        for label, full in ((self.title, self._full_title),
                            (self.artist, self._full_artist)):
            metrics = QFontMetrics(label.font())
            label.setText(metrics.elidedText(
                full, Qt.ElideMiddle, max(1, label.width())))

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_status_width()
        self._update_metadata_elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._apply_status_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_metadata_elide()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def _set_cover(self):
        pixmap = None
        if callable(self._cover_loader):
            try:
                pixmap = self._cover_loader(self.track)
            except Exception:
                pixmap = None
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            self.cover.setPixmap(pixmap.scaled(
                40, 40, Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation))
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText("♪")

    def _has_lyrics(self):
        if not callable(self._lyrics_loader):
            return False
        try:
            lines, _ = self._lyrics_loader(self.track.get("title", ""),
                                           self.track.get("artist", ""))
        except Exception:
            lines = []
        return bool(lines)

    def _status_text(self):
        if self.track.get("source") == "qqqueue":
            return self._tr("跟随播放器")
        if self._has_lyrics():
            return "✓ " + self._tr("歌词已就绪")
        return self._tr("未找到歌词")

    def _update_status_state(self):
        matched = self._has_lyrics()
        self.status.setProperty("matched", "1" if matched else "0")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(self._status_text())
        self.status.setToolTip(self.status.text())
        self._apply_status_width()
        self._set_accessible_name()

    def _set_accessible_name(self):
        self.setAccessibleName("%s，%s，%s，%s" % (
            self._full_title, self._full_artist,
            self.duration.text(), self.status.text()))

    def retranslate(self):
        self._full_title = self.track.get("title") or self._tr("未知歌曲")
        self._full_artist = self.track.get("artist") or self._tr("未知歌手")
        self.title.setToolTip(self._full_title)
        self.artist.setToolTip(self._full_artist)
        self._update_metadata_elide()
        self.duration.setText(_format_clock(self.track.get("duration") or 0.0))
        self._update_status_state()
        self._set_accessible_name()


def _soft_appear(widget, ms: int = 170, delay: int = 0):
    """让刚出现的控件淡入。

    加载态切到列表、骨架出现、取消键冒出来——这些原本都是硬 show()，
    屏幕上就是「啪」一下换掉，读起来像界面卡了一帧。淡入把变化交代清楚。
    Reduce Motion 下直接落到位；对象已销毁时静默跳过。
    """
    if widget is None:
        return
    if leibox.reduce_motion() or ms <= 0:
        return

    def _start():
        try:
            if not widget.isVisible():
                return
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", widget)
            anim.setDuration(ms)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)

            def _done():
                # 动画结束必须摘掉 effect：留着会让整个控件走离屏合成，
                # 阴影、滚动都变慢。
                try:
                    widget.setGraphicsEffect(None)
                except RuntimeError:
                    pass

            anim.finished.connect(_done)
            anim.finished.connect(anim.deleteLater)
            anim.start()
        except RuntimeError:
            pass

    if delay > 0:
        QTimer.singleShot(delay, _start)
    else:
        _start()


class SkeletonList(QWidget):
    """歌单导入等待态：三行骨架 + 一道从左扫到右的高光。

    静态骨架读起来像「列表就长这样」，用户分不清是加载中还是卡死；
    扫光明确回答「正在取数据」，而且只重绘 3×56 的区域。
    """

    def __init__(self, parent=None, *, rows: int = 3, row_h: int = 56):
        super().__init__(parent)
        self._rows = max(1, int(rows))
        self._row_h = int(row_h)
        self._theme = None
        self._t0 = time.monotonic()
        self.setFixedHeight(self._rows * self._row_h)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if not leibox.reduce_motion():
            self._t0 = time.monotonic()
            self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e):
        w = self.width()
        if w <= 8 or self.height() <= 8:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        base = lbw._tok(self._theme, "surface_hover", ui_theme.VIEW_TEXT_FALLBACK)
        path = QPainterPath()
        for r in range(self._rows):
            cy = r * self._row_h + self._row_h / 2.0
            path.addRoundedRect(QRectF(12, cy - 20, 40, 40), 9, 9)
            path.addRoundedRect(QRectF(64, cy - 15, w * 0.40, 12), 6, 6)
            path.addRoundedRect(QRectF(64, cy + 3, w * 0.24, 12), 6, 6)
        p.setBrush(base)
        p.drawPath(path)
        phase = 0.0 if leibox.reduce_motion() else \
            ((time.monotonic() - self._t0) % 1.35) / 1.35
        if phase > 0:
            x0 = -0.4 * w + 1.8 * w * phase
            grad = QLinearGradient(x0, 0, x0 + w * 0.3, 0)
            glow = tints.white(255)
            grad.setColorAt(0.0, lbw.ink_of(glow, 0))
            grad.setColorAt(0.5, lbw.ink_of(glow, 26))
            grad.setColorAt(1.0, lbw.ink_of(glow, 0))
            p.setClipPath(path)
            p.fillRect(self.rect(), grad)
        p.end()


class PlaylistPage(QWidget):
    track_selected = Signal(object)
    queue_requested = Signal()
    prev_requested = Signal()
    next_requested = Signal()

    def __init__(self, tr, parent=None, cover_loader=None, lyrics_loader=None):
        super().__init__(parent)
        self._tr = tr
        self._cover_loader = cover_loader
        self._lyrics_loader = lyrics_loader
        self._theme = None
        self._tracks = []
        self._state = "empty"
        self._selected_track = None
        self._fetch_thread = None
        self._cancelled = False
        self._fetch_generation = 0
        self.setObjectName("playlistPage")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 28)
        root.setSpacing(16)

        self.title = QLabel(tr("歌单"))
        self.title.setObjectName("playlistPageTitle")
        self.subtitle = QLabel(tr("导入歌单或读取播放列表；用上一首 / 下一首切歌。"))
        self.subtitle.setObjectName("playlistSubtitle")
        root.addWidget(self.title)
        root.addWidget(self.subtitle)

        panel = lbw.GlassFolderFrame(flat=True)
        panel.setObjectName("playlistPanel")
        panel_lay = QVBoxLayout(panel)
        panel_lay.setContentsMargins(16, 16, 16, 12)
        panel_lay.setSpacing(12)
        form = QHBoxLayout()
        form.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setObjectName("playlistInput")
        self.url_input.setPlaceholderText(tr("粘贴歌单链接或 M3U/M3U8"))
        self.url_input.setAccessibleName(self.url_input.placeholderText())
        self.url_input.setAccessibleDescription(
            self.url_input.placeholderText())
        self.url_input.setFixedHeight(40)
        self.url_input.returnPressed.connect(self._import_url)
        form.addWidget(self.url_input, 1)
        self.import_btn = ui_glass.GlassButton(
            tr("导入歌单"), variant=ui_glass.ACCENT)
        self.import_btn.setObjectName("primary")
        self.import_btn.setFixedHeight(40)
        self.import_btn.clicked.connect(self._import_url)
        form.addWidget(self.import_btn)
        self.file_btn = ui_glass.GlassButton(
            tr("从文件导入…"), variant=ui_glass.GLASS)
        self.file_btn.setObjectName("ghost")
        self.file_btn.setFixedHeight(40)
        self.file_btn.clicked.connect(self._import_file)
        form.addWidget(self.file_btn)
        self.cancel_btn = ui_glass.GlassButton(
            tr("取消"), variant=ui_glass.GLASS)
        self.cancel_btn.setObjectName("ghost")
        self.cancel_btn.setFixedHeight(40)
        self.cancel_btn.clicked.connect(self._cancel_import)
        self.cancel_btn.hide()
        form.addWidget(self.cancel_btn)
        panel_lay.addLayout(form)
        # 第二行：左「读取 QQ 音乐列表」，右侧留白；合规说明单独占一行靠左，
        # 不再和按钮抢同一行的宽度（原来会被挤成两行孤字）。
        queue_row = QHBoxLayout()
        queue_row.setSpacing(8)
        self.queue_btn = ui_glass.GlassButton(
            tr("读取播放列表"), variant=ui_glass.GLASS)
        self.queue_btn.setObjectName("ghost")
        self.queue_btn.setFixedHeight(34)
        self.queue_btn.clicked.connect(self.queue_requested.emit)
        queue_row.addWidget(self.queue_btn)
        queue_row.addStretch(1)
        panel_lay.addLayout(queue_row)
        self.compliance = QLabel(tr("仅导入歌单信息，不获取音乐音频或版权歌词。"))
        self.compliance.setObjectName("playlistCompliance")
        self.compliance.setWordWrap(True)
        panel_lay.addWidget(self.compliance)
        self.error = QLabel("")
        self.error.setObjectName("playlistError")
        self.error.setWordWrap(True)
        self.error.hide()
        panel_lay.addWidget(self.error)
        self.success = QLabel("")
        self.success.setObjectName("playlistSuccess")
        self.success.setWordWrap(True)
        self.success.hide()
        panel_lay.addWidget(self.success)
        root.addWidget(panel)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.section = QLabel(tr("我的歌单"))
        self.section.setObjectName("playlistSection")
        head.addWidget(self.section)
        # 曲目数量跟着标题走：放在最右边的按钮之后，孤零零一个「3」
        # 会被读成分页页码。
        self.count = QLabel(tr("共 0 首"))
        self.count.setObjectName("playlistCount")
        head.addWidget(self.count)
        head.addStretch(1)
        self.prev_btn = ui_glass.GlassButton(
            tr("上一首"), variant=ui_glass.GLASS)
        self.prev_btn.setObjectName("ghost")
        self.prev_btn.setFixedHeight(30)
        self.prev_btn.clicked.connect(self.prev_requested.emit)
        self.next_btn = ui_glass.GlassButton(
            tr("下一首"), variant=ui_glass.GLASS)
        self.next_btn.setObjectName("ghost")
        self.next_btn.setFixedHeight(30)
        self.next_btn.clicked.connect(self.next_requested.emit)
        head.addWidget(self.prev_btn)
        head.addWidget(self.next_btn)
        root.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(0)
        self.scroll.setWidget(self.list_host)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.scroll, 1)

        self.setTabOrder(self.url_input, self.import_btn)
        self.setTabOrder(self.import_btn, self.file_btn)
        self._show_empty()

    def _clear_list(self):
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _show_empty(self):
        card = QFrame()
        card.setObjectName("playlistEmpty")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 36, 24, 36)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignCenter)
        icon = QLabel("♪")
        icon.setObjectName("playlistEmptyIcon")
        icon.setAlignment(Qt.AlignCenter)
        title = QLabel(self._tr("还没有歌单"))
        title.setObjectName("playlistEmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        desc = QLabel(self._tr("导入你自己的播放列表，选择曲目后进入歌词页。"))
        desc.setObjectName("playlistEmptyDesc")
        desc.setAlignment(Qt.AlignCenter)
        desc.setWordWrap(True)
        # wordWrap 的 QLabel 在 AlignCenter 布局里会被 sizeHint 压窄，
        # 断成「…歌词 / 页。」孤字行；给定最小宽度让整句一行放下。
        desc.setMinimumWidth(340)
        button = ui_glass.GlassButton(
            self._tr("导入歌单"), variant=ui_glass.ACCENT)
        button.setObjectName("primary")
        button.setFixedHeight(40)
        button.clicked.connect(self._import_file)
        if self._theme is not None:
            button.set_theme(self._theme)
        lay.addWidget(icon)
        lay.addWidget(title)
        lay.addWidget(desc)
        lay.addWidget(button, 0, Qt.AlignHCenter)
        self.list_lay.addWidget(card)
        self.list_lay.addStretch(1)

    @staticmethod
    def _track_key(track):
        track = track or {}
        return ((track.get("source") or "").strip(),
                track.get("title") or "",
                track.get("artist") or "",
                float(track.get("duration") or 0.0))

    def _set_selected(self, track):
        self._selected_track = track

    def _row_is_selected(self, track):
        if self._selected_track is None:
            return False
        return self._track_key(track) == self._track_key(self._selected_track)

    def set_queue_loading(self, loading: bool):
        self.queue_btn.setEnabled(not loading)
        self.queue_btn.setText(
            self._tr("正在读取播放列表…") if loading
            else self._tr("读取播放列表"))

    def set_theme(self, theme):
        self._theme = theme
        for button in (self.import_btn, self.file_btn, self.cancel_btn,
                       self.queue_btn, self.prev_btn, self.next_btn):
            button.set_theme(theme)
        self.refresh()

    def show_notice(self, text: str, error: bool = False):
        if not text:
            self.error.hide()
            self.success.hide()
            return
        label = self.error if error else self.success
        label.setText(text)
        (self.success if not error else self.error).hide()
        label.show()

    def _set_import_ready(self):
        self.url_input.setProperty("error", "0")
        self.url_input.style().unpolish(self.url_input)
        self.url_input.style().polish(self.url_input)
        self.url_input.setEnabled(True)
        self.import_btn.setEnabled(True)
        self.file_btn.setEnabled(True)
        self.import_btn.setText(self._tr("导入歌单"))
        self.cancel_btn.hide()

    def set_tracks(self, tracks):
        self._tracks = list(tracks or [])
        was_loading = self._state == "loading"
        self._state = "tracks" if self._tracks else "empty"
        self.error.hide()
        self._set_import_ready()
        self._clear_list()
        self.count.setText(self._tr("共 %d 首") % len(self._tracks))
        if self._tracks:
            if len(self._tracks) == 1:
                self.success.setText(self._tr("已导入 1 首曲目"))
            else:
                self.success.setText(
                    self._tr("已导入 %d 首曲目") % len(self._tracks))
            self.success.show()
        else:
            self.success.hide()
        if not self._tracks:
            self._show_empty()
            return
        rows = []
        for track in self._tracks:
            row = PlaylistRowButton(track, self._tr, self._cover_loader,
                                    self._lyrics_loader)
            row.setChecked(self._row_is_selected(track))
            row.clicked.connect(lambda checked=False, row_=row:
                                self._select_row(row_))
            self.list_lay.addWidget(row)
            rows.append(row)
        self.list_lay.addStretch(1)
        if was_loading:
            # 骨架 → 列表不能硬切：曲目依次落位（每行错 18ms），
            # 让人看到「骨架被真实条目替换」，而不是页面闪了一下。
            for i, row in enumerate(rows[:14]):
                _soft_appear(row, 160, 18 * i)

    def _select_row(self, row):
        self._set_selected(row.track)
        for item_index in range(self.list_lay.count()):
            sibling = self.list_lay.itemAt(item_index).widget()
            if isinstance(sibling, PlaylistRowButton):
                sibling.setChecked(sibling is row)
        self.track_selected.emit(row.track)

    def set_loading(self):
        self._state = "loading"
        self.error.hide()
        self.success.hide()
        self.url_input.setEnabled(False)
        self.url_input.setProperty("error", "0")
        self.url_input.style().unpolish(self.url_input)
        self.url_input.style().polish(self.url_input)
        self.import_btn.setEnabled(False)
        self.file_btn.setEnabled(False)
        self.import_btn.setText(self._tr("正在导入…"))
        self._clear_list()
        # 三行骨架 + 扫光：静态骨架读不出「正在加载」，扫光才读得出。
        skeleton = SkeletonList(self, rows=3, row_h=56)
        skeleton.set_theme(self._theme)
        self.list_lay.addWidget(skeleton)
        self.list_lay.addStretch(1)
        # 骨架淡入而不是顶掉旧列表：否则一眼看过去像「列表没了」。
        _soft_appear(skeleton, 160)
        if self.cancel_btn.isHidden():
            self.cancel_btn.show()
            _soft_appear(self.cancel_btn, 130)

    def set_error(self, text):
        self.set_tracks([])
        self._state = "error"
        self.url_input.setProperty("error", "1")
        self.url_input.style().unpolish(self.url_input)
        self.url_input.style().polish(self.url_input)
        self.error.setText(text)
        if self.error.isHidden():
            self.error.show()
            _soft_appear(self.error, 140)
        # 失败后把光标放回输入框：用户下一步要么改链接、要么直接回车重试，
        # 不该再让他自己找一遍那个框。
        self.url_input.setFocus(Qt.OtherFocusReason)

    def _cancel_import(self):
        self._cancelled = True
        self._fetch_generation += 1
        if self._fetch_thread is not None:
            try:
                self._fetch_thread.completed.disconnect()
                self._fetch_thread.failed.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._fetch_thread = None
        self.set_tracks([])

    def refresh(self):
        if self._state == "loading":
            self.set_loading()
        elif self._state == "tracks":
            self.set_tracks(self._tracks)
        elif self._state == "error":
            self.set_error(self.error.text())
        else:
            self._clear_list()
            self._show_empty()

    def retranslate(self):
        self.title.setText(self._tr("歌单"))
        self.subtitle.setText(self._tr("导入歌单信息，选择曲目后进入歌词页。"))
        self.url_input.setPlaceholderText(self._tr("粘贴歌单链接或 M3U/M3U8"))
        self.url_input.setAccessibleName(self.url_input.placeholderText())
        self.url_input.setAccessibleDescription(self.url_input.placeholderText())
        self.import_btn.setText(self._tr("导入歌单"))
        self.file_btn.setText(self._tr("从文件导入…"))
        self.cancel_btn.setText(self._tr("取消"))
        self.compliance.setText(self._tr(
            "仅导入歌单信息，不获取音乐音频或版权歌词。"))
        self.section.setText(self._tr("我的歌单"))
        if self._state == "loading":
            self.set_loading()
        elif self._state == "tracks":
            self.set_tracks(self._tracks)
        elif self._state == "error":
            self.set_error(self.error.text())
        else:
            self._clear_list()
            self._show_empty()

    def _import_url(self):
        if self._state == "loading":
            return
        raw = self.url_input.text().strip()
        url = _extract_playlist_url(raw) or raw
        if url != raw:
            self.url_input.setText(url)
        if not url:
            self.set_error(self._tr(
                "无法读取这个歌单。请使用 M3U/M3U8 或支持平台的公开歌单链接。"))
            return
        try:
            parsed = parse_playlist_url(url)
        except ValueError:
            self.set_error(self._tr(
                "无法读取这个歌单。请使用 M3U/M3U8 或支持平台的公开歌单链接。"))
            return
        host = parsed.hostname or ""
        if _playlist_is_platform_url(host) and not _playlist_platform_kind(host):
            self.set_error(self._tr(
                "这个平台链接暂不支持，请导出为 M3U/M3U8 后再导入。"))
            return
        self._cancelled = False
        self._fetch_generation += 1
        generation = self._fetch_generation
        self.set_loading()
        self._fetch_thread = PlaylistFetchThread(url, self)
        self._fetch_thread.completed.connect(
            lambda tracks, g=generation: self._on_fetch_completed(g, tracks))
        self._fetch_thread.failed.connect(
            lambda message, g=generation: self._on_fetch_failed(g, message))
        self._fetch_thread.start()

    def _import_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self._tr("选择歌单文件"), "",
            "M3U playlist (*.m3u *.m3u8);;All files (*)")
        if not path:
            return
        try:
            if os.path.getsize(path) > _MAX_PLAYLIST_FILE_BYTES:
                self.set_error(self._tr(
                    "歌单文件超过大小限制，请导入 2MB 以内的 M3U/M3U8。"))
                return
        except OSError:
            pass
        try:
            with open(path, "rb") as handle:
                tracks = _parse_m3u(_decode_playlist(handle.read()))
        except OSError:
            tracks = []
        if len(tracks) > _MAX_PLAYLIST_TRACKS:
            self.set_error(self._tr("歌单曲目超过 1000 首，请精简后再导入。"))
            return
        if not tracks:
            self.set_error(self._tr("无法读取这个歌单。请使用 M3U 或 M3U8 链接。"))
            return
        self.set_tracks(tracks)

    def _on_fetch_completed(self, generation, tracks):
        if generation != self._fetch_generation:
            return
        self._fetch_thread = None
        self._set_import_ready()
        if self._cancelled:
            return
        if not tracks:
            self.set_error(self._tr(
                "无法读取这个歌单。请使用 M3U/M3U8 或支持平台的公开歌单链接。"))
            return
        self.set_tracks(tracks)

    def _on_fetch_failed(self, generation, message):
        if generation != self._fetch_generation:
            return
        self._fetch_thread = None
        self._set_import_ready()
        if self._cancelled:
            return
        self.set_error(_playlist_error_message(message, self._tr))


HistoryPage = PlaylistPage


class MainPlayerWindow(QWidget):
    closed = Signal()
    qq_queue_ready = Signal(object)

    def __init__(self, overlay):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Window)
        self.ov = overlay
        self.setAttribute(Qt.WA_TranslucentBackground)
        try:
            import lyrics_overlay as _lo
            self._tr = _lo._tr
        except Exception:
            self._tr = _identity
        self._setup_theme_manager()
        self.setWindowTitle(self._tr("桌面歌词 · 正在播放"))
        self.setMinimumSize(1060, 680)
        self.resize(1260, 820)
        self._page = "now"
        self._immersive = False
        self._last_track = None
        self._last_lines_id = None
        self._last_recent = 0.0
        self._playlist_track = None
        self._drag = None
        # 歌词刻度带的缓存键：(id(lines), len(lines), int(duration))
        self._ticks_key = None
        self._build()
        self._apply_style()
        self.refresh_all()
        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _setup_theme_manager(self):
        from shiboken6 import isValid

        manager = getattr(self.ov, "theme_manager", None)
        if manager is not None and not isValid(manager):
            manager = None
        reduce_motion = False
        if manager is None:
            theme_id = str(self.ov.cfg.get("theme_id") or "ink")
            appearance = str(self.ov.cfg.get("appearance") or "system")
            if theme_id not in ui_theme.THEMES:
                theme_id = "ink"
            if appearance not in ui_theme.APPEARANCES:
                appearance = "system"
            # The overlay outlives the player window, so it owns the manager.
            # Parenting to the window makes overlay.theme_manager a dangling
            # wrapper after close/deleteLater, breaking the next open.
            manager = ui_theme.ThemeManager(
                theme_id, appearance, self.ov, reduce_motion=reduce_motion)
            self.ov.theme_manager = manager
        else:
            manager.set_reduce_motion(reduce_motion)
        self._theme_manager = manager
        manager.changed.connect(self._apply_theme)

    def _release_theme_manager(self):
        manager = getattr(self, "_theme_manager", None)
        if manager is not None:
            try:
                manager.changed.disconnect(self._apply_theme)
            except (RuntimeError, TypeError):
                pass

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.shell = QFrame(self)
        self.shell.setObjectName("shell")
        self.shell.setAttribute(Qt.WA_StyledBackground, True)
        root.addWidget(self.shell)
        sl = QVBoxLayout(self.shell)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)

        self.titlebar = TitleBar(self._tr)
        self.titlebar.minimize_requested.connect(self.showMinimized)
        self.titlebar.maximize_requested.connect(self._toggle_max)
        self.titlebar.close_requested.connect(self.close)
        self.titlebar.mini_requested.connect(self.enter_mini)
        self.titlebar.saver_requested.connect(self.ov.open_saver)
        sl.addWidget(self.titlebar)

        body = QWidget()
        body.setObjectName("body")
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        self.sidebar = Sidebar(self._tr)
        self.sidebar.nav_requested.connect(self.navigate)
        self.sidebar.recent_requested.connect(self.open_history_track)
        bl.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("stack")
        self.now = NowStage(self._tr)
        self.now.play_toggle.connect(lambda: self.ov.media_command("toggle"))
        self.now.prev_requested.connect(lambda: self.ov.media_command("prev"))
        self.now.next_requested.connect(lambda: self.ov.media_command("next"))
        self.now.seek_requested.connect(self._seek)
        self.now.immersive_requested.connect(self.toggle_immersive)
        self.report = ReportPage(self._tr)
        self.report.play_requested.connect(lambda: self.navigate("now"))
        self.playlist = PlaylistPage(
            self._tr,
            cover_loader=_history_cover_loader,
            lyrics_loader=self._playlist_lyrics_loader)
        self.history = self.playlist
        self.playlist.track_selected.connect(self._open_playlist_track)
        self.playlist.queue_requested.connect(self._load_qq_queue)
        self.playlist.prev_requested.connect(
            lambda: self.ov.media_command("prev"))
        self.playlist.next_requested.connect(
            lambda: self.ov.media_command("next"))
        self.qq_queue_ready.connect(self._on_qq_queue)
        self.settings_page = SettingsPage(self.ov, self._tr)
        # 与设置页/报告页同一层级：外层是壳底（浅绿/白），舞台是内嵌的圆角卡片。
        self.now_host = QWidget()
        self.now_host.setObjectName("nowHost")
        _nhl = QVBoxLayout(self.now_host)
        _nhl.setContentsMargins(16, 16, 16, 16)
        _nhl.setSpacing(0)
        _nhl.addWidget(self.now)
        self.stack.addWidget(self.now_host)
        self.stack.addWidget(self.report)
        self.stack.addWidget(self.history)
        self.stack.addWidget(self.settings_page)
        bl.addWidget(self.stack, 1)
        sl.addWidget(body, 1)

        self.grip = _SizeGrip(self.shell)
        self.grip.raise_()

    def _apply_style(self):
        manager = getattr(self.ov, "theme_manager", None)
        theme = manager.current() if manager is not None else ui_theme.THEMES["ink"]["dark"]
        self.shell.setStyleSheet(ui_theme.build_qss(theme, "main"))
        self._push_theme(theme)

    def _push_theme(self, theme):
        for widget in (self.titlebar, self.sidebar, self.now, self.grip,
                       self.settings_page, self.report, self.playlist):
            setter = getattr(widget, "set_theme", None)
            if callable(setter):
                setter(theme)
        self.report.spark.set_theme(theme)
        self._sync_glass_motion(theme)

    def _sync_glass_motion(self, theme):
        """Glass buttons animate; reduced-motion switch was removed on purpose."""
        # 「减少动态效果」开关已移除：动效始终开启，不再跟随系统/配置关闭。
        duration = int(getattr(theme, "m_fast", 140))
        for button in self.findChildren(ui_glass.GlassButton):
            button.set_motion(duration)
        # 歌词滚动同样始终保留动效。
        try:
            self.now.canvas.set_reduce_motion(False)
        except (AttributeError, RuntimeError):
            pass

    def _apply_theme(self, theme):
        # 自绘动画（呼吸点、星空、流光、点阵）统一读这个开关；系统「减少动画」
        # 打开时它们必须静止，否则等于绕过了无障碍设置。
        manager = getattr(self, "_theme_manager", None)
        if manager is not None:
            try:
                leibox.set_reduce_motion(bool(manager.reduce_motion()))
            except (RuntimeError, AttributeError):
                pass
        self._apply_style()
        self._refresh_now(force=True)
        # The standalone overlay settings window is a separate top-level
        # widget; refresh it too if it is currently open.
        panel = getattr(self.ov, "panel", None)
        if panel is not None:
            try:
                panel.set_theme(theme)
            except (RuntimeError, AttributeError):
                pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "grip"):
            self.grip.move(self.shell.width() - 28, self.shell.height() - 28)
            self.grip.raise_()

    def _toggle_max(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def retranslate_ui(self):
        self.setWindowTitle(self._tr("桌面歌词 · 正在播放"))
        self.titlebar.retranslate()
        self.sidebar.retranslate()
        self.now.retranslate()
        self.report.retranslate()
        self.history.retranslate()
        self.settings_page.rebuild()
        self.settings_page.retranslate()
        self.now.immersive_btn.setText(
            self._tr("退出沉浸") if self._immersive else self._tr("沉浸歌词"))
        self.now._fit_immersive_button()
        self.now.immersive_btn.move(
            self.now.width() - self.now.immersive_btn.width() - 24, 16)
        self.navigate(self._page)

    def navigate(self, key: str):
        self._page = key
        self.sidebar.set_active(key)
        # 标题栏左上角永远是「图标 + 应用名」，页面名只作弱化 crumb。
        self.titlebar.page_label.setVisible(key != "report")
        _names = {"now": "正在播放", "report": "听歌报告", "history": "歌单", "settings": "设置"}
        self.setWindowTitle(self._tr("桌面歌词") + " · " + self._tr(_names.get(key, "正在播放")))
        if key == "now":
            self.stack.setCurrentWidget(self.now_host)
            self.titlebar.page_label.setText(self._tr("正在播放"))
        elif key == "report":
            self.stack.setCurrentWidget(self.report)
            try:
                self.ov.listen_tracker.flush()
            except Exception:
                pass
            self._refresh_report()
        elif key == "history":
            self.stack.setCurrentWidget(self.history)
            self.titlebar.page_label.setText(self._tr("歌单"))
            self.playlist.refresh()
            self._refresh_history()
        elif key == "settings":
            self.stack.setCurrentWidget(self.settings_page)
            self.titlebar.page_label.setText(self._tr("桌面歌词设置"))

    def open_report(self):
        try:
            self.ov.listen_tracker.flush()
        except Exception:
            pass
        self.navigate("report")

    def open_history_track(self, track):
        self.navigate("now")

    def _open_settings(self):
        self.navigate("settings")

    def enter_mini(self):
        shell = getattr(self.ov, "window_shell", None)
        if shell is not None:
            shell.show_mini()
            return
        self.hide()
        self.ov.show()
        try:
            self.ov._notify(self._tr("桌面歌词"), self._tr("已切换到迷你歌词"))
        except Exception:
            pass

    def toggle_immersive(self):
        self._immersive = not self._immersive
        if self._immersive:
            self.navigate("now")
            self.sidebar.hide()
            self.titlebar.hide()
            if not self.isFullScreen():
                self.showFullScreen()
        else:
            # 先恢复舞台内部控件，再退出全屏，避免 showNormal 触发的 resize
            # 仍按沉浸布局排版，把封面和播放条压在隐藏状态。
            self.now.set_immersive(False)
            self.sidebar.show()
            self.titlebar.show()
            if self.isFullScreen():
                self.showNormal()
            else:
                self.show()
            self.now.set_immersive(False)
            self.now._apply_layout()
            self.sidebar.raise_()
            self.titlebar.raise_()
        self.now.set_immersive(self._immersive)
        self.now.immersive_btn.setText(self._tr("退出沉浸") if self._immersive
                                       else self._tr("沉浸歌词"))
        self.now._fit_immersive_button()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self._immersive:
            self.toggle_immersive()
            return
        if e.key() == Qt.Key_Space:
            self.ov.media_command("toggle")
            return
        if e.key() == Qt.Key_F11:
            self.toggle_immersive()
            return
        super().keyPressEvent(e)

    def _seek(self, seconds):
        try:
            self.ov.seek(seconds)
        except Exception:
            pass

    def _current_resume_id(self):
        provider = getattr(self.ov, "current_resume_id", None)
        try:
            return str(provider() or "") if callable(provider) else ""
        except Exception:
            return ""

    def _playlist_lyrics_loader(self, title: str, artist: str):
        service = getattr(self.ov, "lyrics_service", None)
        if callable(getattr(service, "load_cached", None)):
            return service.load_cached(title, artist)
        return [], {}

    def _load_qq_queue(self):
        self.playlist.set_queue_loading(True)
        self.playlist.show_notice("")

        def work():
            try:
                res = self.ov.read_qq_queue()
            except Exception:
                res = {"ok": False, "reason": "exception"}
            self.qq_queue_ready.emit(res)

        threading.Thread(target=work, daemon=True, name="qq-queue-ui").start()

    def _on_qq_queue(self, res):
        self.playlist.set_queue_loading(False)
        res = res or {}
        if not res.get("ok"):
            self.playlist.show_notice(
                self._tr("请先打开播放器的「播放队列」"), error=True)
            return
        rows = res.get("rows") or []
        tracks = [{"title": row["title"], "artist": row.get("artist") or "",
                   "duration": 0.0, "cover": "", "source": "qqqueue"}
                  for row in rows]
        self.playlist.set_tracks(tracks)
        self.playlist.show_notice(
            self._tr("已读取 %d 首（仅展示，切歌请用上/下一首）") % len(tracks))

    def _open_playlist_track(self, track):
        self._playlist_track = track
        self.navigate("now")
        self._refresh_now(force=True)

    def _resume_current_session(self, track):
        track = track or {}
        resume_id = (track.get("resume_id") or "").strip()
        if resume_id:
            current_resume_id = self._current_resume_id()
            if not current_resume_id or resume_id != current_resume_id:
                return
            position = max(0.0, float(track.get("position") or 0.0))
            if position > 0.0:
                self.ov.seek(position)
            if self.ov.status != "PLAYING":
                self.ov.media_command("toggle")
            return
        if _is_current_history_track(track, self.ov.song or {}):
            self.ov.media_command("toggle")

    def _clear_listening(self):
        from PySide6.QtWidgets import QMessageBox
        # A Qt test harness may monkeypatch QMessageBox with a plain stub; use
        # the real modal only when the standard-button API is available.
        try:
            box = QMessageBox(self)
        except Exception:
            box = QMessageBox()
        box.setWindowTitle(self._tr("清空听歌数据"))
        box.setText(self._tr("确定删除本机全部听歌统计吗？"))
        box.setInformativeText(self._tr("此操作不可恢复，但不会影响歌词缓存与播放设置。"))
        box.setStandardButtons(QMessageBox.Cancel | QMessageBox.Yes)
        box.setDefaultButton(QMessageBox.Cancel)
        manager = getattr(self.ov, "theme_manager", None)
        theme = manager.current() if manager is not None else \
            ui_theme.THEMES["ink"]["dark"]
        box.setStyleSheet(ui_theme.build_qss(theme, "overlay"))
        if box.exec() != QMessageBox.Yes:
            return
        try:
            self.ov.listen_tracker.flush(final=True, force=True)
            self.ov.listen_store.clear()
            self.ov.listen_tracker.reset()
            self.refresh_all()
        except Exception:
            pass

    def refresh_all(self):
        self._refresh_now(force=True)
        self._refresh_recent()
        self._refresh_report()
        self._refresh_history()

    def _refresh_recent(self):
        try:
            tracks = self.ov.listen_store.recent_tracks(30)
            self.sidebar.set_recent(tracks)
            self._last_recent = time.monotonic()
        except Exception:
            pass

    def _refresh_report(self):
        try:
            # Report is a snapshot, not a session boundary. ListeningTracker
            # persists only the uncommitted delta and counts one play per track.
            self.ov.listen_tracker.flush()
            self.report.set_stats(self.ov.listen_store.stats())
        except Exception:
            pass

    def _refresh_history(self):
        try:
            self.playlist.refresh()
        except Exception:
            pass

    def on_track_changed(self):
        self._last_track = None
        self._playlist_track = None
        self._refresh_now(force=True)

    def _refresh_now(self, force: bool = False):
        song = self._playlist_track or self.ov.song or {}
        title = song.get("title") or ""
        artist = song.get("artist") or ""
        song_key = (title, artist)
        # 歌词 / 封面也算进 key：异步到达时能立刻刷新到主窗口，
        # 不需要用户手动去点「重新获取」。
        key = (song_key, id(self.ov.cover_pix),
               id(self.ov.lines), len(self.ov.lines))
        if not force and key == self._last_track:
            return
        # 只有真正换歌才重置进度；只是歌词/封面补到达时，进度条保持不动。
        changed_song = force or song_key != getattr(self, "_last_song_key", None)
        self._last_song_key = song_key
        self._last_track = key
        self.now.update_track(song, self.ov.cover_pix, reset_progress=changed_song)
        self.now.set_accent(self.ov.accent1)
        trans = {}
        try:
            trans = self.ov._trans_map or {}
        except Exception:
            pass
        if self._playlist_track:
            lines, trans = self._playlist_lyrics_loader(title, artist)
            if lines:
                empty_message_key = "正在播放"
                empty_description_key = ""
            else:
                empty_message_key = "未找到歌词"
                empty_description_key = "换个歌名或稍后重试。"
            self.now.canvas.set_lyrics(lines, trans, song,
                                       empty_message_key=empty_message_key,
                                       empty_description_key=empty_description_key)
        else:
            self.now.canvas.set_lyrics(
                self.ov.lines or [], trans, song,
                empty_message_key="等待播放",
                empty_description_key="在任意播放器中开始播放即可显示歌词")

    def _sync_ribbon_ticks(self, lines, duration):
        """把歌词时间戳喂给底部刻度带。

        16ms 心跳下这个方法每帧都会跑，所以必须尽早短路：只有歌词列表身份、
        行数或整秒时长变了才重算（排序 200 行不贵，但每秒 60 次就是白烧）。
        """
        try:
            dur = max(0.0, float(duration or 0.0))
        except (TypeError, ValueError):
            dur = 0.0
        key = (id(lines), len(lines), int(dur))
        if key == self._ticks_key:
            return
        self._ticks_key = key
        self.now.ribbon.set_lines(lines, dur)

    def _tick(self):
        try:
            # 歌词逐字高亮跟着 90ms 心跳走只有 11fps，肉眼看就是"卡"。
            # 播放中且停在歌词页时提到 ~60fps；其它页面回到低频巡检，
            # 避免空转整窗重绘。
            want = 16 if (self._page == "now"
                          and self.ov.status == "PLAYING") else 90
            if self._timer.interval() != want:
                self._timer.setInterval(want)
            song = self.ov.song or {}
            title = song.get("title") or ""
            if not title:
                self.sidebar.set_status(self._tr("等待系统媒体播放"), False)
                self.now.update_progress(0, 0, False)
                if time.monotonic() - self._last_recent > 8.0:
                    self._refresh_recent()
                return
            self._refresh_now()
            pos = self.ov._current_pos()
            duration = float(self.ov.duration or 0.0)
            playing = self.ov.status == "PLAYING"
            self.now.update_progress(pos, duration, playing)
            idx = -1
            lines = self.ov.lines or []
            self._sync_ribbon_ticks(lines, duration)
            lyric_pos = self.ov._lyric_pos()
            for i, (t, _txt) in enumerate(lines):
                if float(t) <= lyric_pos:
                    idx = i
                else:
                    break
            if not lines:
                idx = -1
            if (self.now.canvas.cur_idx != idx or not self.now.canvas.playing
                    or self._page == "now"):
                self.now.canvas.set_playback(lyric_pos, idx, playing,
                                             accent=self.ov.accent1,
                                             cover=self.ov.cover_pix,
                                             song=song,
                                             font_family=self.ov.font_family)
            self.sidebar.set_status(
                "%s · %s" % (self._tr("正在播放") if playing else self._tr("已暂停"),
                             self._tr("歌词已同步")), playing)
            if time.monotonic() - self._last_recent > 10.0:
                self._refresh_recent()
                if self._page == "history":
                    self._refresh_history()
                if self._page == "report":
                    self._refresh_report()

        except Exception:
            pass

    def closeEvent(self, e):
        try:
            self.ov.listen_tracker.flush(final=True)
        except Exception:
            pass
        self._release_theme_manager()
        self.closed.emit()
        super().closeEvent(e)
