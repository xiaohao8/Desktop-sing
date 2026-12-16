# -*- coding: utf-8 -*-
"""「我的」个人听歌档案页：本机数据聚合展示，不含任何账号/会员属性。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

import ui_theme
from app.profile_service import ProfileService
from ui import leibox_widgets as lbw
from ui.cover_wall import CoverWall


_ZERO = 0


class ProfilePage(QWidget):
    """「我的」：本机听歌档案 + 统计卡片 + 最近播放封面墙。

    数据全部来自 ``ListeningStore``，页面不包含账号 / 会员 / 已购等属性。
    """

    def __init__(self, ov, tr, parent=None):
        super().__init__(parent)
        from lyrics_view import StatTile
        self._stat_tile_cls = StatTile
        self.ov = ov
        self._tr = tr
        self._theme = None
        self._service = None
        self._summary = None
        self.setObjectName("profilePage")
        outer = QVBoxLayout(self)
        # 外框边距与设置页 / 报告页逐字一致 (24,10,24,20)：宽度够时三页
        # 都被 940 上限居中，看不出差别；窗口收窄到上限不再生效时，
        # 边距不同就会让这页的左基线比另外两页偏几个像素。
        outer.setContentsMargins(24, 10, 24, 20)
        outer.setSpacing(_ZERO)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("profileScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self._build_body())
        # 与设置页 / 报告页同一条阅读栏：940 宽居中。这页原来是整宽铺开，
        # 1600 窗口下正文从 224 一直拉到 1367，和另外两页的左基线对不上。
        # 两侧 stretch 各 1、中间 stretch 20，避免三者等分把 scroll 挤窄。
        self.scroll.setMaximumWidth(940)
        self.scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        holder = QWidget()
        holder.setObjectName("profileHolder")
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(_ZERO, _ZERO, _ZERO, _ZERO)
        hl.setSpacing(_ZERO)
        hl.addStretch(1)
        hl.addWidget(self.scroll, 20)
        hl.addStretch(1)
        outer.addWidget(holder, 1)
        self.refresh()

    def _build_body(self):
        body = QWidget()
        body.setObjectName("profileBody")
        root = QVBoxLayout(body)
        _default = ui_theme.THEMES["ink"]["dark"]
        root.setContentsMargins(_default.s5, _default.s4,
                                _default.s5, _default.s5)
        root.setSpacing(_default.s4)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(_default.s1)
        self.title = QLabel(self._tr("我的"))
        self.title.setObjectName("profileTitle")
        self.subtitle = QLabel(self._tr("只属于这台电脑的听歌档案"))
        self.subtitle.setObjectName("profileSub")
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        head.addLayout(col)
        head.addStretch(1)
        self.nickname = QLineEdit()
        self.nickname.setObjectName("profileNickname")
        self.nickname.setFixedWidth(200)
        self.nickname.setPlaceholderText(self._tr("自定义昵称"))
        self.nickname.editingFinished.connect(self._save_nickname)
        head.addWidget(self.nickname, 0, Qt.AlignVCenter)
        root.addLayout(head)

        self.device = QLabel("")
        self.device.setObjectName("profileDevice")
        root.addWidget(self.device)

        grid = QGridLayout()
        grid.setHorizontalSpacing(_default.s3)
        grid.setVerticalSpacing(_default.s3)
        self.month = self._stat_tile_cls(self._tr("本月听歌时长"))
        self.today = self._stat_tile_cls(self._tr("今日听歌时长"))
        self.streak = self._stat_tile_cls(self._tr("连续听歌天数"))
        self.active = self._stat_tile_cls(self._tr("活跃天数"))
        for i, widget in enumerate((self.month, self.today,
                                    self.streak, self.active)):
            grid.addWidget(widget, 0, i)
        root.addLayout(grid)

        self.section = QLabel(self._tr("最近播放"))
        self.section.setObjectName("profileSection")
        root.addWidget(self.section)
        self.wall = CoverWall(self._tr)
        # 封面墙一直有 hover 高亮和 clicked→track_open，但这里从没接：
        # 卡片看着能点，点下去什么都不发生。现在点一张卡就展开它的
        # **本机收听详情**（次数 / 时长 / 活跃天数 / 最近一次），
        # 不承诺点播 —— 最近播放是本机记录，播放器不支持按曲目点播。
        self.wall.track_open.connect(self._show_track_detail)
        self.detail = QFrame()
        self.detail.setObjectName("profileDetail")
        self.detail.setAttribute(Qt.WA_StyledBackground, True)
        dl = QHBoxLayout(self.detail)
        dl.setContentsMargins(_default.s3, _default.s2,
                              _default.s2, _default.s2)
        dl.setSpacing(_default.s2)
        self.detail_text = QLabel("")
        self.detail_text.setObjectName("profileDetailText")
        self.detail_text.setWordWrap(True)
        dl.addWidget(self.detail_text, 1)
        self.detail_close = QPushButton(self._tr("收起"))
        self.detail_close.setObjectName("ghost")
        self.detail_close.setCursor(Qt.PointingHandCursor)
        self.detail_close.clicked.connect(self._hide_detail)
        dl.addWidget(self.detail_close, 0, Qt.AlignVCenter)
        self.detail.hide()
        # 详情条放在封面墙**上方**：放下方时点第一行卡片，详情落在
        # 视口外，用户以为没反应，还得手动往下滚。
        root.addWidget(self.detail)
        root.addWidget(self.wall)
        self.empty = lbw.EmptyState(
            title=self._tr("还没有听歌记录"),
            description=self._tr("播放满 20 秒才会开始统计；这里只展示本机数据。"),
            min_height=200)
        self.empty.setObjectName("profileEmpty")
        root.addWidget(self.empty)
        root.addStretch(1)
        return body

    def _store(self):
        tracker = getattr(self.ov, "listen_tracker", None)
        return getattr(tracker, "store", None)

    def refresh(self):
        cfg = getattr(self.ov, "cfg", None) or {}
        try:
            self._service = ProfileService(self._store(), cfg)
            summary = self._service.summary()
        except Exception:
            summary = None
        self._summary = summary
        if summary is not None:
            if not self.nickname.hasFocus():
                self.nickname.setText(summary.nickname)
            self.device.setText(self._tr("设备") + " · " + summary.device_label)
            self.month.set_value("%d %s" % (summary.month_minutes, self._tr("分钟")))
            self.today.set_value("%d %s" % (summary.today_minutes, self._tr("分钟")))
            self.streak.set_value("%d %s" % (summary.streak, self._tr("天")))
            self.active.set_value("%d %s" % (summary.active_days, self._tr("天")))
        tracks = []
        try:
            store = self._store()
            if store is not None:
                tracks = store.recent_tracks(limit=48) or []
        except Exception:
            tracks = []
        self.wall.set_tracks(tracks)
        self.wall.setVisible(bool(tracks))
        self.section.setVisible(bool(tracks))
        self.empty.setVisible(not tracks)

    def _show_track_detail(self, item):
        title = getattr(item, "title", "") or ""
        artist = getattr(item, "artist", "") or ""
        if not title:
            return
        store = self._store()
        data = None
        try:
            if store is not None:
                data = store.track_summary(title, artist)
        except Exception:
            data = None
        head = title if not artist else "%s · %s" % (title, artist)
        if not data:
            body = self._tr("这首歌还没有本机收听记录")
        else:
            parts = [self._tr("本机已听 %d 次") % int(data.get("plays") or 0),
                     self._tr("累计 %d 分钟") % int(data.get("minutes") or 0),
                     self._tr("活跃 %d 天") % int(data.get("days") or 0)]
            last = float(data.get("last") or 0.0)
            if last > 0:
                import datetime as _dt
                parts.append(self._tr("最近 %s") % _dt.datetime.fromtimestamp(
                    last).strftime("%Y-%m-%d"))
            body = " · ".join(parts)
        self.detail_text.setText("%s\n%s" % (head, body))
        self.detail.setVisible(True)

    def _hide_detail(self):
        self.detail.setVisible(False)
        self.wall.clear_active()

    def _save_nickname(self):
        cfg = getattr(self.ov, "cfg", None)
        if cfg is None:
            return
        cfg["profile_nickname"] = self.nickname.text().strip()
        try:
            import lyrics_overlay as lo
            lo.save_config(cfg)
        except Exception:
            pass
        self.refresh()

    def set_theme(self, theme):
        self._theme = theme

        self.wall.set_theme(theme)
        self.empty.set_theme(theme)
        for tile in (self.month, self.today, self.streak, self.active):
            tile.set_theme(theme)
        self.detail.setStyleSheet(
            "QFrame#profileDetail{background:%s;border:1px solid %s;"
            "border-radius:12px;}"
            "QLabel#profileDetailText{color:%s;font-size:13px;}"
            % (theme.surface_raised, theme.divider, theme.text))

    def retranslate(self):
        self.title.setText(self._tr("我的"))
        self.subtitle.setText(self._tr("只属于这台电脑的听歌档案"))
        self.nickname.setPlaceholderText(self._tr("自定义昵称"))
        self.section.setText(self._tr("最近播放"))
        self.detail_close.setText(self._tr("收起"))
        self.empty.set_text(self._tr("还没有听歌记录"),
                            self._tr("播放满 20 秒才会开始统计；这里只展示本机数据。"))
        self.refresh()
