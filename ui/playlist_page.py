# -*- coding: utf-8 -*-
"""歌单导入页（商店版无入口，仅供内部调用与历史测试）。

原先整段住在 lyrics_view.py 里，占掉近 700 行；搬出来之后主视图只留
三栏外壳、歌词与报告，行数预算也就松了。
"""
import os
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import ui_glass
import ui_theme
from ui import leibox
from ui import leibox_widgets as lbw
from ui import tints
from ui.widget_utils import format_clock as _format_clock
from ui.widget_utils import soft_appear as _soft_appear
from playlists import (  # noqa: F401
    _MAX_PLAYLIST_FILE_BYTES,
    _MAX_PLAYLIST_TRACKS,
    _decode_playlist,
    _extract_playlist_url,
    _load_playlist_tracks,
    _parse_m3u,
    _playlist_error_message,
    _playlist_is_platform_url,
    _playlist_platform_kind,
    parse_playlist_url,
)

__all__ = ["HistoryPage", "PlaylistFetchThread", "PlaylistPage",
           "PlaylistRowButton", "SkeletonList"]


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
    BATCH_SIZE = 50

    def __init__(self, tr, parent=None, cover_loader=None, lyrics_loader=None):
        super().__init__(parent)
        self._tr = tr
        self._cover_loader = cover_loader
        self._lyrics_loader = lyrics_loader
        self._theme = None
        self._tracks = []
        self._rows = []
        self._loaded = 0
        self._loading_batch = False
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(140)
        self._load_timer.timeout.connect(self._load_more_now)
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
        self.scroll.verticalScrollBar().valueChanged.connect(self._maybe_load_more)
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda _lo, _hi: self._maybe_load_more(
                self.scroll.verticalScrollBar().value()))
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
        self._load_timer.stop()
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
        self._rows = []
        self._loaded = 0
        self._append_batch(first=True)
        if was_loading:
            # 骨架 → 列表不能硬切：曲目依次落位（每行错 18ms），
            # 让人看到「骨架被真实条目替换」，而不是页面闪了一下。
            for i, row in enumerate(self._rows[:14]):
                _soft_appear(row, 160, 18 * i)

    def _append_batch(self, first: bool = False) -> int:
        """只构建下一批 50 行；滚动到底再追加，避免 1000 首全量建控件。"""
        if self._loading_batch:
            return 0
        start = self._loaded
        if start >= len(self._tracks):
            return 0
        end = min(len(self._tracks), start + self.BATCH_SIZE)
        self._loading_batch = True
        try:
            if first:
                self.list_lay.addStretch(1)
            for track in self._tracks[start:end]:
                row = PlaylistRowButton(track, self._tr, self._cover_loader,
                                        self._lyrics_loader)
                row.setChecked(self._row_is_selected(track))
                row.clicked.connect(lambda checked=False, row_=row:
                                    self._select_row(row_))
                # 插到末尾的 stretch 前面，保持列表顺序。
                self.list_lay.insertWidget(self.list_lay.count() - 1, row)
                self._rows.append(row)
            self._loaded = end
            return end - start
        finally:
            self._loading_batch = False

    def _maybe_load_more(self, value: int) -> None:
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() <= 0 or self._loaded >= len(self._tracks):
            return
        if value >= max(0, bar.maximum() - 8):
            # 滚动中不建控件：停手 140ms 再补下一批，避免把帧率拖到 50 以下。
            self._load_timer.start()

    def _load_more_now(self) -> None:
        if not self._append_batch():
            return
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() > 0 and bar.value() >= max(0, bar.maximum() - 8):
            self._load_timer.start()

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
