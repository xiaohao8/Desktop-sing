# -*- coding: utf-8 -*-
"""自适应封面墙：Model/View 绘制，只展示最近播放。

不再为每条曲目创建一个 QWidget；QListView + QStyledItemDelegate 直接
绘制可见项。封面缺失时用缓存的渐变音符占位，尺寸固定，避免布局跳变。
"""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass

from PySide6.QtCore import (
    QAbstractListModel, QEvent, QModelIndex, QPointF, QRect, QSize, Qt, QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap,
)
import ui_theme
from ui import tints
from PySide6.QtWidgets import (
    QLabel, QListView, QSizePolicy, QStyle, QStyledItemDelegate,
    QVBoxLayout, QWidget,
)

MIN_TILE_WIDTH = 132
TILE_GAP = 12
ART_SIZE = 132
TILE_HEIGHT = 174
TEXT_BLOCK = 44
# 封面墙最多铺几行：再多就超出「最近播放」的用途，也会把页面拉得过长。
MAX_ROWS = 3
_ZERO = 0
# 无封面时封套用的策展色相（H, S%）：都压在中低饱和，一墙看过去是同一套
# 唱片，而不是十二块各自为政的色卡。明度由主题决定（见 _sleeve_colors）。
_SLEEVE_HUES = ((168, 30), (186, 28), (202, 30), (218, 30),
                (238, 28), (268, 28), (300, 28), (330, 30),
                (12, 34), (32, 34), (74, 26), (148, 26))


@dataclass
class TrackItem:
    """封面墙的视图传输对象（VO），由本机数据映射而来。"""

    key: str
    title: str
    artist: str = ""
    duration: float = 0.0
    cover: object | None = None
    plays: int = 0

    @classmethod
    def from_mapping(cls, track) -> "TrackItem":
        track = track if isinstance(track, dict) else {}
        key = (track.get("k") or track.get("key") or track.get("title") or "")
        return cls(
            key=str(key),
            title=str(track.get("title") or track.get("t") or ""),
            artist=str(track.get("artist") or track.get("a") or ""),
            duration=float(track.get("duration") or track.get("seconds") or 0.0),
            cover=track.get("cover") or track.get("cover_path"),
            plays=int(track.get("plays") or 0),
        )


class _CoverModel(QAbstractListModel):
    ItemRole = Qt.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[TrackItem] = []

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == self.ItemRole:
            return item
        if role == Qt.DisplayRole:
            return item.title
        return None

    def set_items(self, items):
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()


class _CoverDelegate(QStyledItemDelegate):
    def __init__(self, tr, parent=None):
        super().__init__(parent)
        self._tr = tr
        self._theme = None
        self._placeholder = None
        self._initials = {}
        self._art = ART_SIZE
        self._active = -1

    def set_active(self, row: int) -> None:
        """记住最后点开的那张卡：上方的详情条属于谁，墙里要能对得上。"""
        if row == self._active:
            return
        self._active = int(row)
        parent = self.parent()
        if parent is not None:
            parent.viewport().update()

    def set_tile(self, tile_width: int) -> None:
        """按列宽算出封面边长：卡片铺满整行，右侧不留一条空带。"""
        art = max(96, int(tile_width) - TILE_GAP)
        if art == self._art:
            return
        self._art = art
        self._initials = {}

    @property
    def cell_height(self) -> int:
        return self._art + TEXT_BLOCK

    def set_theme(self, theme):
        self._theme = theme
        self._placeholder = None
        self._initials = {}
        self.parent().viewport().update()

    def sizeHint(self, option, index):
        return QSize(self._art + TILE_GAP, self.cell_height)

    def _palette(self):
        theme = self._theme or ui_theme.THEMES["ink"]["dark"]
        return (QColor(theme.surface_raised), QColor(theme.surface_sunken),
                QColor(theme.text_muted), QColor(theme.text))

    @staticmethod
    def _seed(item):
        """曲目指纹：crc32 而不是逐字求和，同前缀的曲名也能散开。"""
        title = (item.title or "").strip()
        artist = (item.artist or "").strip()
        return zlib.crc32((title + "\x1f" + artist).encode("utf-8"))

    def _sleeve_colors(self, item, row: int = 0):
        """按曲目哈希选一个色相，再按主题压到统一的明度档。

        旧做法是「主题色掺 35% 表面色」，浅色主题下等于把颜色兑成灰绿、
        灰紫、米白，一墙看过去像坏掉的色卡。现在色相来自策展表，
        明度只有两档（浅主题偏深、深主题偏亮），饱和压在中低。
        行号参与一次偏移：相邻两张不会撞成同色，整墙才有色轮般的节奏。
        """
        theme = self._theme or ui_theme.THEMES["ink"]["dark"]
        dark = theme.appearance != "light"
        idx = (self._seed(item) + row) % len(_SLEEVE_HUES)
        hue, sat = _SLEEVE_HUES[idx]
        seed = self._seed(item)
        # 每四张左右放一张浅色封套：一墙才有明暗呼吸，不至于整片发沉。
        pale = ((seed >> 11) & 3) == 0
        level = (74 if pale else 48) if dark else (84 if pale else 62)
        base = QColor()
        base.setHsl(hue, int(sat * 2.55) if not pale else int(sat * 1.7),
                    level)
        return base, dark

    def _initial_pixmap(self, item, row: int = 0):
        """无封面时画一张「唱片封套」：底色 + 探出的黑胶 + 曲名首字。

        本机统计不存封面，而十二张一模一样的灰音符扫一眼分不出哪张是哪首；
        纯色块 + 居中大字又像色卡。这里画成封套，并且让黑胶的朝向、大小、
        探出深度、字标所在的角都由曲目指纹决定 —— 同一套模板换个角度，
        一墙才不会像十二张复写纸。
        """
        title = (item.title or "").strip()
        ch = title[0].upper() if title else "♪"
        base, dark = self._sleeve_colors(item, row)
        seed = self._seed(item)
        side = self._art
        cache_key = (ch, base.rgb(), dark, side)
        cached = self._initials.get(cache_key)
        if cached is not None:
            return cached
        pix = QPixmap(side, side)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRect(0, 0, side, side)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.setClipPath(path)
        # 斜向底色方向也跟着指纹转，避免所有卡的光从左上来
        flip = bool(seed & 1)
        gradient = QLinearGradient(0, 0, side, side)
        if flip:
            gradient = QLinearGradient(side, 0, 0, side)
        gradient.setColorAt(0.0, base.lighter(110))
        gradient.setColorAt(1.0, base.darker(112))
        painter.fillRect(rect, gradient)
        # 一侧只探出一小片黑胶：封套感靠这道弧，太大就变成「唱片图标」
        disc_r = side * (0.30 + ((seed >> 2) & 3) * 0.03)
        cx = side * (0.04 if flip else 0.96)
        cy = side * (0.40 + ((seed >> 5) & 3) * 0.06)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tints.black(104))
        painter.drawEllipse(QPointF(cx, cy), disc_r, disc_r)
        # 盘面两道同心细环 + 中心标签：远看就知道是唱片
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(tints.white(34), 1))
        painter.drawEllipse(QPointF(cx, cy), disc_r * 0.93, disc_r * 0.93)
        painter.setPen(QPen(tints.white(20), 1))
        painter.drawEllipse(QPointF(cx, cy), disc_r * 0.70, disc_r * 0.70)
        painter.setPen(Qt.NoPen)
        painter.setBrush(base.lighter(172))
        painter.drawEllipse(QPointF(cx, cy), disc_r * 0.22, disc_r * 0.22)
        painter.setBrush(tints.black(120))
        painter.drawEllipse(QPointF(cx, cy), disc_r * 0.045, disc_r * 0.045)
        # 一道很淡的斜光，避免整块死平
        sheen = QLinearGradient(0, 0, side * 0.9, side * 0.9)
        sheen.setColorAt(0.0, tints.white(26))
        sheen.setColorAt(0.5, tints.white(0))
        painter.fillRect(rect, sheen)
        # 字标放在黑胶对侧的下角，永远不跟盘面打架
        font = QFont()
        font.setPixelSize(int(side * (0.22 + ((seed >> 7) & 1) * 0.02)))
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        # 按底色亮度选墨色；浅主题的封套是深色，字一律近白。
        painter.setPen(tints.white(240) if base.lightness() < 150
                       else tints.black(205))
        inset = int(side * 0.085)
        box = QRect(inset if flip else int(side * 0.10), int(side * 0.46),
                    int(side * 0.62), int(side * 0.44))
        align = Qt.AlignLeft | Qt.AlignBottom
        if flip:
            box = QRect(int(side * 0.28), int(side * 0.46),
                        int(side * 0.62), int(side * 0.44))
            align = Qt.AlignRight | Qt.AlignBottom
        painter.drawText(box, align, ch)
        painter.end()
        self._initials[cache_key] = pix
        return pix

    @staticmethod
    def _blend(a: QColor, b: QColor, ratio: float) -> QColor:
        r = max(0.0, min(1.0, float(ratio)))
        return QColor(
            int(a.red() * r + b.red() * (1 - r)),
            int(a.green() * r + b.green() * (1 - r)),
            int(a.blue() * r + b.blue() * (1 - r)))

    def paint(self, painter, option, index):
        item = index.data(_CoverModel.ItemRole)
        if item is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        _top, _bottom, ink, text = self._palette()
        x = option.rect.x()
        y = option.rect.y()
        art = self._art
        art_rect = QRect(x, y, art, art)
        if option.state & QStyle.State_MouseOver and index.row() != self._active:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(ink))
            painter.setOpacity(0.08)
            painter.drawRoundedRect(art_rect.adjusted(2, 2, -2, -2), 12, 12)
            painter.setOpacity(1.0)
        cover = item.cover
        if isinstance(cover, QPixmap) and not cover.isNull():
            painter.drawPixmap(art_rect, cover.scaled(
                art_rect.size(), Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation))
        else:
            painter.drawPixmap(art_rect.topLeft(),
                               self._initial_pixmap(item, index.row()))
        if index.row() == self._active:
            # 描边必须画在封面之后，否则被 pixmap 盖掉。只框封面本身，
            # 不套到下方的标题文字上。
            theme = self._theme or ui_theme.THEMES["ink"]["dark"]
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme.accent_fill), 2))
            painter.drawRoundedRect(art_rect.adjusted(1, 1, -1, -1), 14, 14)
            painter.setPen(Qt.NoPen)

        title_font = QFont()
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(text)
        metrics = QFontMetrics(title_font)
        title = metrics.elidedText(item.title or self._tr("未知歌曲"),
                                   Qt.ElideRight, art)
        painter.drawText(QRect(x, y + art + 8, art, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, title)
        # 歌手为空就不画「未知歌手」：最近播放里大半没有歌手，
        # 一墙重复四遍同样的占位词，比留白更丑。
        artist = (item.artist or "").strip()
        meta_font = QFont()
        meta_font.setPixelSize(11)
        meta = "×%d" % item.plays if item.plays > 1 else ""
        meta_w = 0
        if meta:
            meta_w = QFontMetrics(meta_font).horizontalAdvance(meta) + 8
        if artist:
            artist_font = QFont()
            artist_font.setPixelSize(11)
            painter.setFont(artist_font)
            painter.setPen(ink)
            metrics = QFontMetrics(artist_font)
            painter.drawText(QRect(x, y + art + 28, art - meta_w, 16),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             metrics.elidedText(artist, Qt.ElideRight,
                                                art - meta_w))
        # 同一行右端：本机播放次数（只报真实次数，超过 1 次才出现）
        if meta:
            painter.setFont(meta_font)
            painter.setPen(ink)
            painter.drawText(QRect(x + art - meta_w, y + art + 28,
                                   meta_w, 16),
                             Qt.AlignRight | Qt.AlignVCenter, meta)
        painter.restore()


class CoverWall(QWidget):
    """自适应封面网格（Model/View，最小 2 列，随宽度重排）。"""

    track_open = Signal(object)

    def __init__(self, tr, parent=None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._items: list[TrackItem] = []
        self._theme = None
        self._columns = 0
        self._last_width = -1
        self._press_pos = None
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(100)
        self._resize_timer.timeout.connect(self._relayout)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(_ZERO, _ZERO, _ZERO, _ZERO)
        lay.setSpacing(_ZERO)
        self._view = QListView(self)
        self._view.setObjectName("coverWallView")
        self._view.setViewMode(QListView.IconMode)
        self._view.setFlow(QListView.LeftToRight)
        self._view.setWrapping(True)
        self._view.setResizeMode(QListView.Adjust)
        self._view.setUniformItemSizes(True)
        self._view.setSelectionMode(QListView.NoSelection)
        self._view.setFocusPolicy(Qt.NoFocus)
        # 卡片现在真的能点开本机收听详情，光标要给出「可点」的暗示
        self._view.viewport().setCursor(Qt.PointingHandCursor)
        # 悬停高亮需要 viewport 上报 hover，默认 IconMode 下不亮
        self._view.setMouseTracking(True)
        self._view.viewport().setAttribute(Qt.WA_Hover, True)
        self._view.viewport().installEventFilter(self)
        self._view.setFrameShape(QListView.NoFrame)
        self._view.setSpacing(_ZERO)
        self._view.setGridSize(QSize(MIN_TILE_WIDTH + TILE_GAP,
                                     TILE_HEIGHT + TILE_GAP))
        self._view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._view.setStyleSheet(
            "QListView#coverWallView{background:transparent;border:none;}")
        self._model = _CoverModel(self._view)
        self._delegate = _CoverDelegate(tr, self._view)
        self._view.setModel(self._model)
        self._view.setItemDelegate(self._delegate)
        lay.addWidget(self._view)
        self._empty = QLabel(self._tr("暂无最近播放"), self)
        self._empty.setObjectName("coverWallEmpty")
        self._empty.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(self._empty)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    @staticmethod
    def columns_for(width: int) -> int:
        """可用宽度对应的列数：向下取整，至少 2 列。"""
        return max(2, int(max(0, int(width)) // (MIN_TILE_WIDTH + TILE_GAP)))

    def eventFilter(self, obj, event):
        """自己判点击：QListView 在 NoSelection + 无 flags 的模型上不一定发
        clicked，实测真机点卡片毫无反应，详情条永远打不开。这里用 viewport
        的按下/抬起坐标判定，位移超过 6px 就当拖动忽略。
        """
        if obj is self._view.viewport():
            kind = event.type()
            if kind == QEvent.MouseButtonPress and \
                    event.button() == Qt.LeftButton:
                self._press_pos = event.position().toPoint()
            elif kind == QEvent.MouseButtonRelease and \
                    event.button() == Qt.LeftButton:
                pos = event.position().toPoint()
                press, self._press_pos = self._press_pos, None
                if press is not None and \
                        (pos - press).manhattanLength() <= 6:
                    index = self._view.indexAt(pos)
                    if index.isValid():
                        self._emit_open(index)
        return super().eventFilter(obj, event)

    def set_tracks(self, items) -> None:
        self._items = [
            item if isinstance(item, TrackItem) else TrackItem.from_mapping(item)
            for item in (items or [])
        ]
        self._model.set_items(self._items)
        has_items = bool(self._items)
        self._view.setVisible(has_items)
        self._empty.setVisible(not has_items)
        self._columns = 0
        self._relayout()

    def set_theme(self, theme) -> None:
        self._theme = theme
        self._delegate.set_theme(theme)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # 首次显示前布局宽度还是 100px，等真实宽度落定后再按列数排版。
        self._last_width = -1
        self._resize_timer.start(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.width() == self._last_width:
            return
        self._last_width = self.width()
        self._resize_timer.start()

    def _relayout(self) -> None:
        width = max(0, self.width())
        columns = self.columns_for(width)
        # 列宽取整后把余量摊给每张卡，封面跟着变宽，右侧不再留一条空带。
        tile = max(MIN_TILE_WIDTH, width // columns) if columns else \
            MIN_TILE_WIDTH + TILE_GAP
        self._delegate.set_tile(tile)
        cell_h = self._delegate.cell_height
        # 只在「整行」内铺：columns × MAX_ROWS 张，末行不会只剩一两个孤零零
        # 的卡片，也避免一页拉出十几行没有尽头的墙。
        shown = self._items[:columns * MAX_ROWS]
        if len(shown) != self._model.rowCount():
            self._model.set_items(shown)
        rows = max(1, math.ceil(len(shown) / float(columns))) if shown else 0
        height = rows * (cell_h + TILE_GAP) - TILE_GAP if rows else 0
        self._columns = columns
        self._view.setFixedHeight(max(0, height))
        self.setFixedHeight(max(0, height))
        self._view.setGridSize(QSize(tile, cell_h + TILE_GAP))

    def _emit_open(self, index):
        item = index.data(_CoverModel.ItemRole)
        if item is not None:
            self._delegate.set_active(index.row())
            self.track_open.emit(item)

    def clear_active(self) -> None:
        """收起详情条时把描边一起收掉，免得卡片一直「亮着」。"""
        self._delegate.set_active(-1)
