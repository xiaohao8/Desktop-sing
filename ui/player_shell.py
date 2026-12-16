# -*- coding: utf-8 -*-
"""播放器外壳组件：右侧播放队列 + 底部播放条宿主。

只负责界面与信号，不碰播放逻辑与数据契约：队列数据由 ``MainPlayerWindow``
推入，点击只发 ``track_chosen``，由窗口决定走播放器队列还是本机通道。

布局令牌集中在本模块顶部（列宽 / 条高 / 间距），颜色一律取 ``ui_theme``
的 Theme 令牌，跟随深浅色与配色切换。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ui.acrylic import paint_glass
from ui.chrome import make_media_icon

QUEUE_W = 320           # 右栏宽度
BAR_H = 88             # 底部播放条高度（与舞台内的条一致）
PAD_X = 18             # 左右内边距
ROW_H = 54             # 队列行高


def fmt_time(seconds) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if not total:
        return ""
    return "%d:%02d" % (total // 60, total % 60)


def _track_title(track) -> str:
    return str((track or {}).get("title") or "")


def _track_artist(track) -> str:
    return str((track or {}).get("artist") or "")


_BRACKETS = "()（）[]【】<>《》"
_VERSION_WORDS = ("live", "remix", "伴奏", "纯音乐", "翻自", "cover", "demo",
                  "现场", "版", "instrumental", "inst")


def _norm_title(text: str) -> str:
    """曲名归一：去掉括号里的版本信息、空格与大小写差异。

    QQ 音乐的队列行常写「晴天 (Live)」「晴天（现场版）」，
    播放器上报的却是「晴天」；原来逐字比较就永远对不上高亮。
    """
    s = str(text or "").strip().casefold()
    out, depth = [], 0
    for ch in s:
        if ch in "([【<《（":
            depth += 1
            continue
        if ch in ")]】>》）":
            depth = max(0, depth - 1)
            continue
        if depth == 0:
            out.append(ch)
    s = "".join(out)
    for sep in (" - ", " – ", "-"):
        parts = s.split(sep, 1)
        if len(parts) != 2:
            continue
        head, tail = parts[0].strip(), parts[1]
        # 只切「标题 - 版本说明」这种尾巴，别把歌名里的连字符也吃掉
        if head and any(w in tail for w in _VERSION_WORDS):
            s = head
            break
    return "".join(s.split())


def same_track(a, b) -> bool:
    """两首歌是不是同一首：标题归一后相等，或一方是另一方的前缀。

    前缀规则只在长度 ≥3 时生效（「晴天」vs「晴天娃娃」不会被合并），
    并且两边都带时长时，差 4 秒以上就不算同一首。
    """
    ta, tb = _norm_title(_track_title(a)), _norm_title(_track_title(b))
    if not ta or not tb:
        return False
    da, db = float((a or {}).get("duration") or 0), float((b or {}).get("duration") or 0)
    if da > 0 and db > 0 and abs(da - db) > 4.0:
        return False
    hit = ta == tb or (min(len(ta), len(tb)) >= 3
                       and (ta.startswith(tb) or tb.startswith(ta)))
    if not hit:
        return False
    aa, ab = _norm_title(_track_artist(a)), _norm_title(_track_artist(b))
    # 歌手缺失就只看标题；都有歌手时要有一方包含另一方（合唱名单常被截断）
    if not aa or not ab:
        return True
    return aa == ab or aa in ab or ab in aa


class _BottomFade(QWidget):
    """列表底部的渐隐遮罩。

    队列视口高度不是行高的整数倍，最后一行总被切掉半截，硬边看起来像
    内容溢出。用一条「透明 → 面板底色」的渐变把硬边化掉，同时不挡鼠标。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._color = QColor(255, 255, 255)

    def set_color(self, color):
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        grad = QLinearGradient(0.0, 0.0, 0.0, float(max(1, self.height())))
        top = QColor(self._color)
        top.setAlpha(0)
        bottom = QColor(self._color)
        bottom.setAlpha(255)
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, bottom)
        p.fillRect(self.rect(), grad)
        p.end()


class TrackRow(QFrame):
    """队列/搜索结果共用的一行：序号 + 标题/歌手 + 时长。"""

    clicked = Signal(object)

    def __init__(self, track, index, tr, parent=None):
        super().__init__(parent)
        self._track = dict(track or {})
        self.setObjectName("trackRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(ROW_H)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(10)
        # 当前曲目在行首有一道 2px 强调色竖条：只靠底色区分，滚到深处看不清。
        self.mark = QFrame(self)
        self.mark.setObjectName("trackMark")
        self.mark.setFixedSize(2, 20)
        self.mark.hide()
        row.addWidget(self.mark)
        self.num = QLabel("" if index is None else "%02d" % index)
        self.num.setObjectName("trackNum")
        self.num.setFixedWidth(24)
        self.num.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if index is None:
            self.num.hide()
        row.addWidget(self.num)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.title = QLabel(_track_title(track) or tr("未知曲目"))
        self.title.setObjectName("trackTitle")
        self.title.setFixedHeight(18)
        self.artist = QLabel(_track_artist(track))
        self.artist.setObjectName("trackArtist")
        self.artist.setFixedHeight(14)
        # 每行都占满「标题 18 + 歌手 14」两行槽位，歌手为空也留白：
        # 行高此前由内容撑开，有歌手的行比没歌手的高一截，30 行滚下来
        # 节奏是乱的（实测行距 40 / 50 交替）。固定行高 + 固定槽位后，
        # 标题基线逐行等距，扫读才像一张列表而不是一堆卡片。
        col.addWidget(self.title)
        col.addWidget(self.artist)
        row.addLayout(col, 1)

        self.dur = QLabel(fmt_time((track or {}).get("duration")))
        self.dur.setObjectName("trackDur")
        self.dur.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._playable = True
        # 悬停时把时长换成播放三角：行本身没有按钮，这就是「可以点」的暗示。
        # 两者叠在同一个固定宽度的容器里，切换时行宽不会跳。
        self.trailing = QWidget(self)
        self.trailing.setObjectName("trackTrailing")
        self.trailing.setFixedWidth(44)
        trail = QHBoxLayout(self.trailing)
        trail.setContentsMargins(0, 0, 0, 0)
        trail.setSpacing(0)
        self.play = QLabel("▶")
        self.play.setObjectName("trackPlay")
        self.play.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.play.hide()
        trail.addWidget(self.dur, 1)
        trail.addWidget(self.play, 1)
        row.addWidget(self.trailing)

    def enterEvent(self, e):
        if self.property("current") != "true" and self._playable:
            self.dur.hide()
            self.play.show()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.play.hide()
        self.dur.show()
        super().leaveEvent(e)

    def track(self):
        return dict(self._track)

    def set_playable(self, on: bool, reason: str = ""):
        """这一行能不能真的点播。

        最近播放是本机统计，不是播放器队列 —— 点它播放器不会跳歌。
        以前所有行 hover 都冒播放三角，等于对一半的行撒谎。
        """
        self._playable = bool(on)
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)
        self.setToolTip("" if on else reason)
        if not on:
            self.play.hide()
            self.dur.show()

    def set_trailing(self, text: str):
        self.dur.setText(text or "")

    def set_current(self, on: bool):
        self.setProperty("current", "true" if on else "false")
        self.mark.setVisible(bool(on))
        if on:
            self.play.hide()
            self.dur.show()
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.track())
            e.accept()
            return
        super().mousePressEvent(e)


class QueuePanel(QWidget):
    """右栏「播放队列」：读取播放器队列、点行切歌。"""

    track_chosen = Signal(object)
    refresh_requested = Signal()

    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self._tracks = []
        self._current = {}
        # 自动跟随：用户最近动过滚动条就别抢他的手（见 _follow_current）。
        self._user_scroll_at = 0.0
        self._auto_scrolling = False
        self.setObjectName("queuePanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(QUEUE_W)

        root = QVBoxLayout(self)
        root.setContentsMargins(PAD_X + 4, 18, PAD_X, 12)
        root.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(tr("播放队列"))
        self.title.setObjectName("queueHead")
        head.addWidget(self.title)
        self.count = QLabel("")
        self.count.setObjectName("queueCount")
        head.addWidget(self.count)
        head.addStretch(1)
        # 滚到第 20 行看历史时，想回到「正在放的那首」原来只能手动往回拖。
        # 这个按钮直接把当前行滚进视野（居中），没有当前行时隐藏。
        self.locate_btn = QPushButton()
        self.locate_btn.setObjectName("queueRefresh")
        self.locate_btn.setCursor(Qt.PointingHandCursor)
        self.locate_btn.setFixedSize(30, 30)
        self.locate_btn.setIcon(make_media_icon("locate", None, 14))
        self.locate_btn.setToolTip(tr("定位到正在播放"))
        self.locate_btn.clicked.connect(self.scroll_to_current)
        self.locate_btn.hide()
        head.addWidget(self.locate_btn)
        self.refresh_btn = QPushButton()
        self.refresh_btn.setObjectName("queueRefresh")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.setFixedSize(30, 30)
        self.refresh_btn.setIcon(make_media_icon("refresh", None, 14))
        self.refresh_btn.clicked.connect(self.refresh_requested.emit)
        head.addWidget(self.refresh_btn)
        root.addLayout(head)

        self.hint = QLabel(tr("来自播放器队列"))
        self.hint.setObjectName("queueHint")
        self._hint_key = "来自播放器队列"
        root.addWidget(self.hint)
        root.addSpacing(8)

        # 队列顶部固定一张「正在播放」卡：右栏不是一串裸列表，也让人一眼看到
        # 当前曲目 —— Spotify 的队列同样是「当前曲目 + 后续」两层。
        self.now_card = QFrame()
        self.now_card.setObjectName("queueNowCard")
        self.now_card.setAttribute(Qt.WA_StyledBackground, True)
        card = QHBoxLayout(self.now_card)
        card.setContentsMargins(8, 8, 10, 8)
        card.setSpacing(10)
        self.now_cover = QLabel()
        self.now_cover.setObjectName("queueNowCover")
        self.now_cover.setFixedSize(46, 46)
        self.now_cover.setAlignment(Qt.AlignCenter)
        card.addWidget(self.now_cover)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.now_title = QLabel("")
        self.now_title.setObjectName("queueNowTitle")
        self.now_artist = QLabel("")
        self.now_artist.setObjectName("queueNowArtist")
        col.addWidget(self.now_title)
        col.addWidget(self.now_artist)
        card.addLayout(col, 1)
        root.addWidget(self.now_card)
        self.now_card.hide()
        root.addSpacing(4)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("queueScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("queueBody")
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        self.rows.addStretch(1)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)
        # 判断「这次滚动是用户干的还是程序干的」：程序滚动（定位、重建还原）
        # 不该记成用户操作，否则自动跟随会把自己挡住。
        bar = self.scroll.verticalScrollBar()
        if bar is not None:
            bar.valueChanged.connect(self._note_scroll)
        # 视口底部半行用面板底色渐隐收口（见 _BottomFade）。
        self.fade = _BottomFade(self)
        self.fade.hide()

        self.empty_host = QWidget()
        self.empty_host.setObjectName("queueEmptyHost")
        eh = QVBoxLayout(self.empty_host)
        eh.setContentsMargins(0, 0, 0, 0)
        eh.addStretch(1)
        self.empty = QLabel(tr("队列为空"))
        self.empty.setObjectName("queueEmpty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        eh.addWidget(self.empty)
        eh.addStretch(1)
        root.addWidget(self.empty_host, 1)
        self.empty_host.hide()
        self._theme = None

    # ---------------- data ----------------
    def set_tracks(self, tracks, current=None):
        rows = list(tracks or [])
        self._current = dict(current or {})
        # 队列每 8s 会随最近播放一起刷新一次。列表没变就别重建：
        # 重建会先删光所有行再重新布局，抓帧/肉眼都能看到一次空白闪断。
        sig = tuple((str(t.get("title") or ""), str(t.get("artist") or ""),
                     round(float(t.get("duration") or 0.0), 1)) for t in rows)
        changed = sig != getattr(self, "_tracks_sig", None)
        self._tracks = rows
        self._tracks_sig = sig
        if changed:
            self._rebuild()
            self._mark_current()
        else:
            self._mark_current()
        has = bool(self._tracks)
        self.count.setText(str(len(self._tracks)) if has else "")
        self.scroll.setVisible(has)
        self.fade.setVisible(has)
        self.empty_host.setVisible(not has)
        self._place_fade()

    def _place_fade(self):
        try:
            geo = self.scroll.geometry()
        except RuntimeError:
            return
        h = 30
        self.fade.setGeometry(geo.x(), geo.y() + geo.height() - h,
                              max(0, geo.width() - 10), h)
        self.fade.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_fade()

    def set_hint(self, text):
        self._hint_key = text or ""
        self.hint.setText(self._tr(text) if text else "")
        self.hint.setVisible(bool(text))

    def set_sources(self, queue_tracks, recent_loader, current, cover=None):
        """队列只有两个来源：播放器队列 → 最近播放；来源说明跟着变。"""
        tracks, hint = list(queue_tracks or []), "来自播放器队列"
        if not tracks:
            try:
                tracks = list(recent_loader() or [])
            except Exception:
                tracks = []
            hint = "最近播放"
        self.set_hint(hint if tracks else "")
        self.set_tracks(tracks, current)
        self._sync_now_card(current, cover)

    def _sync_now_card(self, current, cover=None):
        track = dict(current or {})
        title = _track_title(track)
        self._current = track
        self.now_card.setVisible(bool(title))
        if not title:
            return
        self.now_title.setText(title)
        self.now_artist.setText(_track_artist(track))
        self.now_artist.setVisible(bool(_track_artist(track)))
        size = 46
        pix = cover if cover is not None else None
        if pix is not None and not getattr(pix, "isNull", lambda: True)():
            self.now_cover.setPixmap(
                pix.scaled(size, size, Qt.KeepAspectRatioByExpanding,
                           Qt.SmoothTransformation))
        else:
            self.now_cover.setPixmap(
                make_media_icon("library", None, 18).pixmap(18, 18))
        self._mark_current()

    def tracks(self):
        return list(self._tracks)

    def set_current_track(self, song):
        was = _track_title(self._current)
        self._current = dict(song or {})
        self._mark_current()
        if _track_title(self._current) != was:
            self._follow_current()

    def _note_scroll(self, _value=0):
        """滚动条动了：除非是我们自己滚的，就记成「用户刚动过」。"""
        if not self._auto_scrolling:
            self._user_scroll_at = time.monotonic()

    def _follow_current(self):
        """换歌后把队列跟到新的当前曲。用户 3 秒内刚滚过就不抢他的手。"""
        if not self.isVisible() or self.height() <= 0:
            return          # 右栏收起时行还没布局，滚了也是错位
        if time.monotonic() - self._user_scroll_at < 3.0:
            return
        self.scroll_to_current()

    def showEvent(self, e):
        """右栏重新出现时定位到当前曲，而不是从第 1 行开始。"""
        super().showEvent(e)
        if self._current:
            QTimer.singleShot(0, self.scroll_to_current)

    def _is_current(self, track) -> bool:
        cur = self._current or {}
        if not cur:
            return False
        return same_track(track, cur)

    def _rebuild(self):
        # 列表内容变了（换歌单来源、听到新歌）才走到这里。用户可能正滚在
        # 第 20 行看历史，重建后若回到顶部，等于每次刷新都把人手里的位置抢走。
        bar = self.scroll.verticalScrollBar()
        keep = bar.value() if bar is not None else 0
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for i, track in enumerate(self._tracks[:200], 1):
            row = TrackRow(track, i, self._tr, self.body)
            row.clicked.connect(self.track_chosen.emit)
            current = self._is_current(track)
            row.set_current(current)
            # 播放器队列的行能按上/下一首真切过去；最近播放只是本机记录，
            # 除了当前这首（可续播），其余点不动，就别给播放三角。
            row.set_playable(
                current or track.get("source") == "qqqueue",
                self._tr("这是本机播放记录，播放器不支持直接点播"))
            plays = int(track.get("plays") or 0)
            if not (track.get("duration") or 0) and plays > 0:
                row.set_trailing(self._tr("×%d 次") % plays)
            self.rows.addWidget(row)
        self.rows.addStretch(1)
        if keep and bar is not None:
            QTimer.singleShot(0, self._restore_scroll)

    def _restore_scroll(self, keep):
        """重建后把滚动位置放回去；这属于程序滚动，不算用户主动翻页。"""
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        self._auto_scrolling = True
        try:
            bar.setValue(min(keep, bar.maximum()))
        finally:
            self._auto_scrolling = False

    def _mark_current(self):
        target = None
        for index in range(self.rows.count()):
            widget = self.rows.itemAt(index).widget()
            if isinstance(widget, TrackRow):
                current = self._is_current(widget.track())
                widget.set_current(current)
                if current:
                    target = widget
                widget.set_playable(
                    current or widget.track().get("source") == "qqqueue",
                    self._tr("这是本机播放记录，播放器不支持直接点播"))
        # 只有当前曲目真的在队列里时才给「定位」按钮；
        # 否则点了没反应，比没有按钮更糟。
        self.locate_btn.setVisible(target is not None)

    def scroll_to_current(self):
        """把正在播放的行滚到视口中央；长队列里找回当前曲目。"""
        target = None
        for index in range(self.rows.count()):
            widget = self.rows.itemAt(index).widget()
            if isinstance(widget, TrackRow) and self._is_current(widget.track()):
                target = widget
                break
        if target is None:
            return
        viewport = self.scroll.viewport()
        margin = max(0, (viewport.height() - target.height()) // 2)
        self._auto_scrolling = True
        try:
            self.scroll.ensureWidgetVisible(target, 0, margin)
        finally:
            self._auto_scrolling = False
        self.locate_btn.setVisible(True)

    # ---------------- theme ----------------
    def set_theme(self, theme):
        self._theme = theme
        if theme is None:
            return
        accent = theme.accent_fill
        self.locate_btn.setIcon(make_media_icon("locate", theme.text_secondary, 14))
        self.refresh_btn.setIcon(make_media_icon("refresh", theme.text_secondary, 14))
        self.fade.set_color(theme.surface)
        self.setStyleSheet(
            "QWidget#queuePanel{background:%(surface)s;"
            "border-left:1px solid %(divider)s;}"
            "QLabel#queueHead{color:%(text)s;font-size:13px;font-weight:600;}"
            "QLabel#queueCount{color:%(muted)s;font-size:11px;}"
            "QLabel#queueHint{color:%(muted)s;font-size:11px;}"
            "QLabel#queueEmpty{color:%(muted)s;font-size:12px;padding:24px 8px;}"
            "QFrame#queueNowCard{background:%(raised)s;"
            "border:1px solid %(divider)s;border-radius:10px;}"
            "QLabel#queueNowCover{background:%(sunken)s;border-radius:6px;}"
            "QLabel#queueNowTitle{color:%(text)s;font-size:13px;font-weight:600;}"
            "QLabel#queueNowArtist{color:%(muted)s;font-size:11px;}"
            "QPushButton#queueRefresh{border:none;background:transparent;border-radius:15px;}"
            "QPushButton#queueRefresh:hover{background:%(hover)s;}"
            "QScrollArea#queueScroll{background:transparent;border:none;}"
            "QWidget#queueBody{background:transparent;}"
            "QFrame#trackRow{background:transparent;border-radius:8px;}"
            "QFrame#trackRow:hover{background:%(hover)s;}"
            "QFrame#trackRow[current=\"true\"]{background:%(soft)s;}"
            "QLabel#trackNum{color:%(muted)s;font-size:11px;}"
            "QLabel#trackTitle{color:%(text)s;font-size:13px;font-weight:600;}"
            "QLabel#trackArtist{color:%(muted)s;font-size:11px;}"
            "QLabel#trackDur{color:%(muted)s;font-size:11px;}"
            "QWidget#trackTrailing{background:transparent;}"
            "QLabel#trackPlay{color:%(accent)s;font-size:9px;}"
            "QFrame#trackMark{background:%(accent)s;border-radius:1px;}"
            "QFrame#trackRow[current=\"true\"] QLabel#trackTitle{color:%(accent)s;}"
            "QFrame#trackRow[current=\"true\"] QLabel#trackNum{color:%(accent)s;}"
            % {"surface": theme.surface, "divider": theme.divider,
               "text": theme.text, "muted": theme.text_muted,
               "hover": theme.surface_hover, "soft": theme.accent_soft,
               "accent": accent, "raised": theme.surface_raised,
               "sunken": theme.surface_sunken,
               "scroll": theme.scrollbar_handle})

    def retranslate(self):
        self.title.setText(self._tr("播放队列"))
        self.set_hint(self._hint_key)
        self.empty.setText(self._tr("队列为空"))
        self.refresh_btn.setToolTip(self._tr("读取播放队列"))
        self.locate_btn.setToolTip(self._tr("定位到正在播放"))
        self._rebuild()


class BottomBar(QWidget):
    """底部播放条宿主：承载舞台原有的播放条，横跨三栏。

    2026-12-10：升级为悬浮毛玻璃条——圆角、半透明、左右与底部内缩；
    ``safe_area()`` 给列表页提供底部安全区高度，避免最后一项被遮挡。
    """

    INSET_X = 16
    INSET_TOP = 6
    INSET_BOTTOM = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("bottomBar")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedHeight(BAR_H)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._bar = None
        self._stage = None
        self._theme = None
        self._glass = True
        self._cache = {}
        self._version = 0
        root.addStretch(0)

    def set_glass(self, enabled: bool) -> None:
        """开启/关闭毛玻璃悬浮外观（默认开启）。"""
        self._glass = bool(enabled)
        self._version += 1
        self.update()

    def safe_area(self) -> int:
        """列表底部应预留的高度：条高 + 下方悬浮内缩。"""
        return int(BAR_H + self.INSET_BOTTOM)

    def attach(self, bar, stage=None):
        self._bar = bar
        self._stage = stage
        bar.setParent(self)
        bar.show()
        bar.raise_()
        self._layout_inner()

    def _layout_inner(self):
        if self._bar is None:
            return
        width = max(0, self.width() - self.INSET_X * 2)
        height = max(0, BAR_H - self.INSET_TOP - self.INSET_BOTTOM)
        self._bar.setGeometry(self.INSET_X, self.INSET_TOP, width, height)
        layout = getattr(getattr(self, "_stage", None), "layout_bar", None)
        if callable(layout):
            layout(width, height)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # 播放条内部（封面 / 三键 / 刻度带）由舞台负责排版，这里只转达宽度。
        self._layout_inner()

    def paintEvent(self, event):
        if not self._glass or self._theme is None:
            super().paintEvent(event)
            return
        radius = float(getattr(self._theme, "r_card", 20))
        rect = self.rect().adjusted(self.INSET_X, self.INSET_TOP,
                                    -self.INSET_X, -self.INSET_BOTTOM)
        p = QPainter(self)
        paint_glass(self, p, rect, self._theme, self._cache,
                    radius=radius, version=self._version)
        p.end()

    def set_theme(self, theme):
        self._theme = theme
        self._version += 1
        if theme is None:
            return
        if self._bar is not None:
            self._bar.setStyleSheet(
                "QFrame#playbar{background:transparent;border:none;}")
        self.update()


def _rgba(value: str, fallback: QColor) -> QColor:
    """把主题令牌里的 ``rgba(r,g,b,a)`` 字符串转成 QColor。"""
    try:
        text = str(value).strip()
        if text.startswith("rgba(") and text.endswith(")"):
            parts = [p.strip() for p in text[5:-1].split(",")]
            if len(parts) == 4:
                r, g, b = (int(float(parts[i])) for i in range(3))
                alpha = parts[3]
                a = int(round(float(alpha) * 255)) if "." in alpha else int(alpha)
                return QColor(r, g, b, max(0, min(255, a)))
        if text.startswith("#"):
            color = QColor(text)
            if color.isValid():
                return color
    except Exception:
        pass
    return fallback
