# -*- coding: utf-8 -*-
"""设置面板：卡片式现代 UI（主题 / 歌词 / 桌面 / 屏保 / 系统）。"""
from __future__ import annotations

import io
import threading
import traceback

from PySide6.QtCore import (
    QEvent, QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetrics, QPainter, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QGraphicsOpacityEffect, QGridLayout,
    QHBoxLayout, QLabel, QListView, QPushButton, QScrollArea, QScrollBar,
    QSlider, QSystemTrayIcon, QToolTip, QVBoxLayout, QWidget,
)

import fonts as _fonts
import ui_glass
from app.cache import cache_size, prune_cache
from app.env import log
from fonts import (
    _font_family_match, _pick_family, download_font, font_library_state,
)
from i18n import UI_LANG_LABELS, UI_LANGS, _tr, ui_lang
from integrations import HOTKEY_DEFS
from lyrics_overlay import (
    ANIM_STYLES, APP_VERSION, COLOR_THEMES, COLOR_THEME_MAP, CURATED_FONTS,
    FONT_LIBRARY, IDLE_HINT, IDLE_HINT_EN, IDLE_TITLE, IDLE_TITLE_EN,
    LyricOverlay, OFFSET_LIMIT, STORE_MODE, STYLE_NAMES, _load_fonts,
    autostart_enabled, combo_arrow_url, fix_combo_popup, idle_texts,
    make_app_icon, make_card, make_media_icon, make_play_icon, make_row,
    open_startup_settings, round_pixmap, save_config, set_autostart,
)
from ui.saver import AmbientSaver, SaverPreview
from ui.widgets import Segmented, Switch, ThemeSwatches, _WheelToScroll
from ui_theme import (
    UI_CARD_BODY, UI_CARD_BOT, UI_CARD_TOP, UI_CTRL_BOT, UI_CTRL_TOP,
    UI_EDGE_HI, UI_EDGE_LO, UI_EDGE_MID, UI_GROOVE, UI_R_CARD, UI_R_CTRL,
    UI_R_ICONBTN, UI_R_PREVIEW,
)


class SettingsPanel(QWidget):
    """设置面板：卡片式现代 UI（开关 / 分段选择器 / 字体库 / 屏保 / 系统）"""

    font_prog = Signal(str, int, int)  # 字体下载进度：(条目id, 已下载字节, 总字节)
    font_done = Signal(str, object)  # 字体下载完成：(条目 id, 族名列表 或 异常)

    def __init__(self, ov: LyricOverlay,
                 flags=Qt.Window | Qt.WindowStaysOnTopHint,
                 embedded: bool = False):
        super().__init__(None, flags)
        self.ov = ov
        self.embedded = bool(embedded)
        self.setWindowTitle(_tr("桌面歌词 · 设置"))
        self.setWindowIcon(make_app_icon())
        self.setMinimumWidth(0 if self.embedded else 520)
        # 面板本身可获焦：打开时把焦点收在面板上，避免第一个按钮一进来就顶着
        # 焦点描边（看着像"预设选中了某个操作"）。Tab 仍然能在控件间走。
        self.setFocusPolicy(Qt.StrongFocus)
        if not self.embedded:
            self.resize(548, 760)
        self._content_accent = QColor(ov.accent1)
        self._theme = self._current_theme()
        self._chrome_accent = (QColor(self._theme.accent_fill)
                               if self._theme is not None
                               else QColor(ov.accent1))
        self._accent = self._chrome_accent
        self._switches = []
        self._segs = []
        self._fontrows = {}
        self._dl_ids = set()   # 正在下载的字体条目 id 集合（支持并发下载多个字体）
        self._build()
        if self._theme is not None:
            for seg in self._segs:
                seg.set_theme(self._theme)
        self._apply_qss()
        self.refresh()
        self.font_prog.connect(self._on_font_prog)
        self.font_done.connect(self._on_font_done)
        # 打开时的淡入动画。效果只在独立窗口显示时临时挂载，
        # 嵌入设置页由主窗口的页面动画负责，避免两层淡入叠加。
        self._fx = None
        self._fade = QVariantAnimation(self)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(self._set_fade_opacity)
        self._fade.finished.connect(self._finish_fade)
        self._rt = QTimer(self)
        self._rt.timeout.connect(self._refresh_play_state)
        self._rt.start(500)

    def insert_top_widget(self, widget):
        """在滚动内容顶部插入一个外部组件（嵌入设置页的「应用主题」小条）。"""
        self._content_layout.insertWidget(0, widget)

    def _fade_duration(self) -> int:
        manager = getattr(self.ov, "theme_manager", None)
        if manager is not None:
            try:
                return max(0, int(manager.duration("m_base")))
            except (RuntimeError, AttributeError):
                pass
        theme = getattr(self, "_theme", None)
        return max(0, int(getattr(theme, "m_base", 180))) if theme else 180

    def _current_theme(self):
        getter = getattr(self.ov, "_current_theme", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return None

    def _set_fade_opacity(self, value):
        if self._fx is not None:
            self._fx.setOpacity(float(value))

    def _finish_fade(self):
        self._clear_fade()

    def _clear_fade(self):
        self._fade.stop()
        self.setGraphicsEffect(None)
        self._fx = None

    def showEvent(self, e):
        super().showEvent(e)
        if self.isWindow():
            if not getattr(self, "_w_fit", False):
                self._w_fit = True
                need = max(self.minimumSizeHint().width(),
                           self._content.minimumSizeHint().width() + 28)
                scr = self.screen()
                avail = scr.availableGeometry().width() if scr is not None else 1280
                if need > self.width():
                    self.resize(min(need, max(520, avail - 80)), self.height())
        duration = self._fade_duration()
        if not self.isWindow() or duration <= 0:
            self._clear_fade()
        else:
            if self._fx is None:
                self._fx = QGraphicsOpacityEffect(self)
                self.setGraphicsEffect(self._fx)
            self._fade.stop()
            self._fade.setDuration(duration)
            self._fx.setOpacity(0.0)
            self._fade.start()
        # 焦点落在面板本身，而不是自动落到第一个按钮上（否则首个按钮一开面板就带焦点环）
        if self.isWindow():
            self.setFocus()

    # ---------- 控件工厂 ----------

    def _switch(self, checked: bool, slot, tip: str = "") -> Switch:
        sw = Switch(checked)
        sw.set_accent(self._chrome_accent)
        sw.toggled.connect(slot)
        if tip:
            sw.setToolTip(tip)
        self._switches.append(sw)
        return sw

    def _pair(self, grid, row, col, label, widget):
        """两列网格里的「标签 + 控件」对，避免开关跑到下一列标签旁边。"""
        lb = QLabel(label)
        lb.setObjectName("rowlabel")
        lb.setBuddy(widget)
        base = 0 if col == 0 else 3
        grid.addWidget(lb, row, base, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(widget, row, base + 1,
                       Qt.AlignLeft | Qt.AlignVCenter)

    def _slider(self, lo: int, hi: int, val: int, slot, w: int = 180) -> QSlider:
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        s.setFixedWidth(w)
        s.valueChanged.connect(slot)
        return s

    def _hold_button(self, text: str, step: float, slider: QSlider) -> QPushButton:
        """点一下走 step 秒，按住连续走——偏移偏得多时不用狂点 30 下。"""
        btn = QPushButton(text)
        timer = QTimer(btn)
        timer.setInterval(110)
        timer.setSingleShot(False)
        ticks = max(1, int(round(abs(step) / 0.5)))
        sign = 1 if step >= 0 else -1

        def _bump():
            slider.setValue(slider.value() + sign * ticks)

        timer.timeout.connect(_bump)
        btn.pressed.connect(lambda: (_bump(), timer.start()))
        btn.released.connect(timer.stop)
        btn.setToolTip(_tr("单击 %+.1fs；按住连续调整") % step)
        return btn

    def _val_label(self) -> QLabel:
        lb = QLabel()
        lb.setObjectName("value")
        lb.setFixedWidth(62)
        lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return lb

    # ---------- UI ----------

    def _build(self):
        ov = self.ov
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ===== 顶部标题栏 =====
        head = QWidget()
        head.setObjectName("head")
        head.setAttribute(Qt.WA_StyledBackground, True)
        hl = QVBoxLayout(head)
        hl.setContentsMargins(18, 14, 18, 13)
        hl.setSpacing(9)
        tr_ = QHBoxLayout()
        tr_.setSpacing(8)
        title = QLabel(_tr("桌面歌词"))
        title.setObjectName("title")
        vertag = QLabel("v%s" % APP_VERSION)
        vertag.setObjectName("vertag")
        tr_.addWidget(title)
        tr_.addWidget(vertag)
        tr_.addStretch(1)
        hl.addLayout(tr_)
        self.song_label = QLabel("")
        self.song_label.setObjectName("song")
        hl.addWidget(self.song_label)

        ctl = QHBoxLayout()
        ctl.setSpacing(9)
        self.b_prev = QPushButton()
        self.b_toggle = QPushButton()
        self.b_next = QPushButton()
        self.b_saver = QPushButton()
        self.b_refetch = QPushButton(_tr("重新获取歌词"))
        self.b_refetch.setObjectName("ghost")
        self.b_refetch.setCursor(Qt.PointingHandCursor)
        self.b_calib = QPushButton(_tr("校准进度"))
        self.b_calib.setObjectName("ghost")
        self.b_calib.setCursor(Qt.PointingHandCursor)
        self.b_calib.setToolTip(_tr("从 QQ 音乐校准进度"))
        for b, tip, obj, ic, sz in ((self.b_prev, _tr("上一首"), "ctl", "prev", 19),
                                    (self.b_toggle, _tr("播放 / 暂停"), "ctlplay", "play", 30),
                                    (self.b_next, _tr("下一首"), "ctl", "next", 19),
                                    (self.b_saver, _tr("氛围屏保"), "ctl", "saver", 19)):
            b.setToolTip(tip)
            b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            if obj == "ctlplay":
                b.setIcon(make_play_icon(bg=self._chrome_accent, glyph="play"))
            else:
                b.setIcon(make_media_icon(ic))
            b.setIconSize(QSize(sz, sz))
            ctl.addWidget(b)
        self.b_prev.clicked.connect(lambda: ov.media_command("prev"))
        self.b_toggle.clicked.connect(lambda: ov.media_command("toggle"))
        self.b_next.clicked.connect(lambda: ov.media_command("next"))
        self.b_saver.clicked.connect(lambda: ov.open_saver())
        self.b_refetch.clicked.connect(ov._refresh_lyrics)
        self.b_calib.clicked.connect(lambda *_: ov._calibrate_from_qq())
        ctl.addStretch(1)
        if not self.embedded:
            ctl.addWidget(self.b_calib)
            ctl.addWidget(self.b_refetch)
        hl.addLayout(ctl)
        self._head = head
        root.addWidget(head)
        if self.embedded:
            head.hide()

        # ===== 疑似错配提示条 =====
        # 找不到当前歌手的版本、暂用同名歌歌词时出现。给用户一个「只认这一版」
        # 的按钮（宁可显示暂无歌词也不显示错歌），并说明为什么。
        self.mismatch_bar = QWidget()
        self.mismatch_bar.setObjectName("mismatchbar")
        ml = QHBoxLayout(self.mismatch_bar)
        ml.setContentsMargins(12, 8, 12, 8)
        ml.setSpacing(10)
        ml.addWidget(QLabel(_tr("⚠ 没找到这首歌的当前歌手版本，暂用同名歌歌词")), 1)
        self.b_strict = QPushButton(_tr("只认当前歌手"))
        self.b_strict.setObjectName("ghost")
        self.b_strict.setCursor(Qt.PointingHandCursor)
        self.b_strict.setToolTip(_tr("重新搜索并只接受该歌手的版本；找不到就显示「暂无歌词」"))
        self.b_strict.clicked.connect(lambda: ov._refresh_lyrics(strict_artist=True))
        ml.addWidget(self.b_strict)
        self.mismatch_bar.setVisible(False)
        root.addWidget(self.mismatch_bar)

        # ===== 滚动内容区 =====
        scroll = QScrollArea()
        scroll.setObjectName("scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("content")
        cv = QVBoxLayout(content)
        self._content_layout = cv
        if self.embedded:
            # 右边留出滚动条的槽位：否则 2px 手柄会压在卡片右边缘上
            cv.setContentsMargins(0, 0, 10, 0)
        else:
            cv.setContentsMargins(14, 12, 14, 24)
        cv.setSpacing(14)
        scroll.setWidget(content)
        self._content = content
        root.addWidget(scroll, 1)

        # ---- 歌词同步 ----
        c1, l1 = make_card(_tr("歌词同步"))
        self._sync_card = c1
        if self.embedded:
            ops = QHBoxLayout()
            ops.setSpacing(8)
            ops.addStretch(1)
            ops.addWidget(self.b_calib)
            ops.addWidget(self.b_refetch)
            l1.addLayout(ops)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.off_slider = self._slider(-int(OFFSET_LIMIT * 10), int(OFFSET_LIMIT * 10),
                                       int(round(ov.offset * 10)), self._on_offset, 200)
        self.off_label = self._val_label()
        row.addWidget(self.off_slider)
        row.addStretch(1)
        row.addWidget(self.off_label)
        l1.addLayout(row)
        hb = QHBoxLayout()
        hb.setSpacing(8)
        hb.addWidget(self._hold_button(_tr("提前 0.1s"), 0.1, self.off_slider))
        hb.addWidget(self._hold_button(_tr("延后 0.1s"), -0.1, self.off_slider))
        btn_zero = QPushButton(_tr("归零"))
        btn_zero.clicked.connect(lambda: self.off_slider.setValue(0))
        hb.addWidget(btn_zero)
        hb.addStretch(1)
        l1.addLayout(hb)
        hint = QLabel(_tr("歌词比歌声慢 → 点「提前」；比歌声快 → 点「延后」。正值为提前。"))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        l1.addWidget(hint)
        cv.addWidget(c1)

        # ---- 配色主题（v2.0）----
        c7, l7 = make_card(_tr("歌词强调色"))
        self.color_seg = Segmented([("auto", _tr("封面取色")), ("fixed", _tr("固定主题"))],
                                   ov.color_mode, h=30)
        self.color_seg.set_accent(self._chrome_accent)
        self.color_seg.changed.connect(self._on_color_mode)
        self._segs.append(self.color_seg)
        l7.addWidget(self.color_seg)
        self.swatches = ThemeSwatches(ov.color_theme)
        self.swatches.set_mode(ov.color_mode)
        self.swatches.changed.connect(self._on_color_theme)
        l7.addWidget(self.swatches)
        self.color_hint = QLabel()
        self.color_hint.setObjectName("hint")
        self.color_hint.setWordWrap(True)
        l7.addWidget(self.color_hint)
        self._sync_color_hint()
        cv.addWidget(c7)

        # ---- 歌词外观 ----
        c2, l2 = make_card(_tr("歌词外观"))
        self.style_combo = QComboBox()
        for key, name in STYLE_NAMES.items():
            self.style_combo.addItem(_tr(name), key)
        i = self.style_combo.findData(ov.style_mode)
        if i >= 0:
            self.style_combo.setCurrentIndex(i)
        self.style_combo.currentIndexChanged.connect(self._on_style)
        l2.addWidget(make_row(_tr("悬浮样式"), self.style_combo))

        self.font_combo = QComboBox()
        self.font_combo.setMinimumWidth(230)
        self._rebuild_font_combo()
        self.font_combo.currentIndexChanged.connect(self._on_font)
        l2.addWidget(make_row(_tr("字体"), self.font_combo, hint=_tr("字体库字体 / 系统字体")))

        self.scale_slider = self._slider(6, 18, int(round(ov.font_scale * 10)), self._on_scale)
        self.scale_label = self._val_label()
        l2.addWidget(make_row(_tr("字号"), self.scale_slider, self.scale_label))

        self.op_slider = self._slider(3, 10, int(round(ov.opacity * 10)), self._on_opacity)
        self.op_label = self._val_label()
        l2.addWidget(make_row(_tr("透明度"), self.op_slider, self.op_label))

        self.anim_combo = QComboBox()
        for key, name in ANIM_STYLES.items():
            self.anim_combo.addItem(_tr(name), key)
        i = self.anim_combo.findData(ov.anim_style)
        if i >= 0:
            self.anim_combo.setCurrentIndex(i)
        self.anim_combo.currentIndexChanged.connect(self._on_anim)
        l2.addWidget(make_row(_tr("逐字动画"), self.anim_combo))

        self.fade_slider = self._slider(0, 6, int(round(ov.edge_fade_px / 10.0)), self._on_fade, 120)
        self.fade_check = self._switch(ov.edge_fade, self._on_fade)
        l2.addWidget(make_row(_tr("边缘虚化"), self.fade_slider, self.fade_check))

        group = QLabel(_tr("显示内容"))
        group.setObjectName("groupLabel")
        l2.addWidget(group)

        self.cover_check = self._switch(ov.show_cover, ov.set_show_cover)
        self.trans_check = self._switch(ov.show_trans, ov.set_show_trans)
        self.roma_check = self._switch(ov.show_roma, ov.set_show_roma)
        self.time_check = self._switch(ov.show_time, ov.set_show_time)
        g2 = QGridLayout()
        g2.setHorizontalSpacing(16)
        g2.setVerticalSpacing(8)
        g2.addWidget(make_row(_tr("专辑封面"), self.cover_check), 0, 0)
        g2.addWidget(make_row(_tr("翻译歌词"), self.trans_check), 0, 1)
        g2.addWidget(make_row(_tr("罗马音"), self.roma_check), 1, 0)
        g2.addWidget(make_row(_tr("进度时间"), self.time_check), 1, 1)
        l2.addLayout(g2)
        cv.addWidget(c2)

        # ---- 字体库 ----
        c3, l3 = make_card(_tr("字体库 · 免费商用一键下载"))
        tip3 = QLabel(_tr("下载后自动装入并立即生效；字体保存在本机字体目录。"))
        tip3.setObjectName("hint")
        tip3.setWordWrap(True)
        tip3.setToolTip(_tr("字体保存在 %APPDATA%\\Desktop-sing\\fonts；非系统字体也能用，不局限于电脑自带字体。"))
        l3.addWidget(tip3)
        for ent in FONT_LIBRARY:
            roww = QWidget()
            rowl = QHBoxLayout(roww)
            rowl.setContentsMargins(0, 2, 0, 2)
            rowl.setSpacing(10)
            col = QVBoxLayout()
            col.setSpacing(1)
            nm = QLabel("%s   ·   %.1f MB" % (_tr(ent["name"]), ent["mb"]))
            nm.setObjectName("fontname")
            nt = QLabel(_tr(ent["note"]))
            nt.setObjectName("fontnote")
            nt.setWordWrap(True)
            col.addWidget(nm)
            col.addWidget(nt)
            rowl.addLayout(col, 1)
            btn = QPushButton(_tr("下载"))
            btn.setObjectName("dl")
            self._set_font_button_text(btn, _tr("下载"))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, e=ent: self._on_font_action(e))
            rowl.addWidget(btn)
            self._fontrows[ent["id"]] = (btn, nm)
            l3.addWidget(roww)
        self.font_status = QLabel("")
        self.font_status.setObjectName("hint")
        self.font_status.setWordWrap(True)
        l3.addWidget(self.font_status)
        cv.addWidget(c3)

        # ---- 悬浮窗 ----
        c4, l4 = make_card(_tr("悬浮窗"))
        self.dm_seg = Segmented([("desktop", _tr("常驻桌面")), ("topmost", _tr("置顶悬浮"))],
                                ov.display_mode, h=32)
        self.dm_seg.set_accent(self._chrome_accent)
        self.dm_seg.changed.connect(self._on_display_seg)
        self._segs.append(self.dm_seg)
        l4.addWidget(make_row(_tr("显示模式"), self.dm_seg, expand=True))
        self.glow_check = self._switch(ov.glow, ov.set_glow)
        self.pfade_check = self._switch(ov.pause_fade, ov.set_pause_fade)
        self.lock_check = self._switch(ov.locked, ov.set_locked)
        self.ct_check = self._switch(ov.click_through, ov.set_click_through)
        g4 = QGridLayout()
        g4.setHorizontalSpacing(16)
        g4.setVerticalSpacing(8)
        self._pair(g4, 0, 0, _tr("氛围光晕"), self.glow_check)
        self._pair(g4, 0, 1, _tr("暂停淡出"), self.pfade_check)
        self._pair(g4, 1, 0, _tr("锁定位置"), self.lock_check)
        self._pair(g4, 1, 1, _tr("点击穿透"), self.ct_check)
        g4.setColumnStretch(2, 1)
        l4.addLayout(g4)
        hb4 = QHBoxLayout()
        hb4.setSpacing(8)
        b_reset = QPushButton(_tr("重置位置"))
        b_reset.clicked.connect(ov._reset_position)
        b_test = QPushButton(_tr("预览屏保"))
        b_test.clicked.connect(lambda: ov.open_saver())
        hb4.addWidget(b_reset)
        hb4.addWidget(b_test)
        hb4.addStretch(1)
        l4.addLayout(hb4)
        cv.addWidget(c4)

        # ---- 氛围屏保 ----
        c5, l5 = make_card(_tr("氛围屏保 · 黑底防烧屏"))
        self.saver_check = self._switch(ov.idle_saver, ov.set_idle_saver)
        l5.addWidget(make_row(_tr("空闲自动进入"), self.saver_check))
        self.idle_combo = QComboBox()
        for m in (3, 5, 10, 15, 20, 30, 45, 60):
            self.idle_combo.addItem(_tr("%d 分钟") % m, m)
        i = self.idle_combo.findData(ov.idle_min)
        if i >= 0:
            self.idle_combo.setCurrentIndex(i)
        self.idle_combo.currentIndexChanged.connect(self._on_idle_min)
        l5.addWidget(make_row(_tr("空闲阈值"), self.idle_combo))
        self.saver_idle_check = self._switch(ov.saver_idle_only, ov.set_saver_idle_only)
        l5.addWidget(make_row(_tr("仅空闲时自动启动"), self.saver_idle_check))
        self.saver_seg = Segmented([("particle", _tr("3D 粒子")), ("minimal", _tr("极简")),
                                    ("bars", _tr("音浪")), ("orbits", _tr("星轨"))],
                                   ov.saver_style, h=30)
        self.saver_seg.set_accent(self._chrome_accent)
        self.saver_seg.changed.connect(self._on_saver_style)
        self._segs.append(self.saver_seg)
        l5.addWidget(make_row(_tr("屏保风格"), self.saver_seg, expand=True))
        # 当前风格的实时预览缩略图（点击可立即进入屏保）——给切换一个即时可见的反馈
        self.saver_preview = SaverPreview()
        self.saver_preview.setObjectName("saverpreview")
        self.saver_preview.setFixedSize(252, 142)
        self.saver_preview.setAlignment(Qt.AlignCenter)
        self.saver_preview.setStyleSheet(f"border-radius:{UI_R_PREVIEW}px;background:#000;")
        self.saver_preview.setCursor(Qt.PointingHandCursor)
        self.saver_preview.setToolTip(_tr("当前选择的屏保风格预览（点击可立即进入屏保）"))
        self.saver_preview.setAccessibleName(
            _tr("当前选择的屏保风格预览（点击可立即进入屏保）"))
        self.saver_preview.set_accent(self._content_accent)
        self.saver_preview.activated.connect(ov.open_saver)
        self.saver_preview.mousePressEvent = lambda _e: ov.open_saver()
        l5.addWidget(self.saver_preview)
        h5 = QLabel(_tr("四种风格均极慢、低亮度、居中对称；按任意键或点击退出。"))
        h5.setObjectName("hint")
        h5.setWordWrap(True)
        h5.setToolTip(_tr("3D 粒子 = 星云随乐缓缓流转；极简 = 纯黑 + 大时钟；"
                          "音浪 = 底部居中的对称音条；星轨 = 同心圆星轨公转。"
                          "四种都极慢、低亮度、居中对称，适合写作业/挂机当氛围感，长时间也不烧屏。"
                          "系统锁屏期间不重复启动，按任意键或点一下鼠标即可退出。"))
        l5.addWidget(h5)
        b_saver = QPushButton(_tr("立即进入屏保"))
        b_saver.setObjectName("saver")
        b_saver.setCursor(Qt.PointingHandCursor)
        b_saver.clicked.connect(lambda: ov.open_saver())
        l5.addWidget(b_saver)
        cv.addWidget(c5)

        # ---- 系统 ----
        c6, l6 = make_card(_tr("系统"))
        # 语言（多语言商店版：下拉即切，立即生效）
        self.lang_combo = QComboBox()
        for _code in UI_LANGS:
            self.lang_combo.addItem(UI_LANG_LABELS[_code], _code)
        _ci = self.lang_combo.findData(ov.cfg.get("ui_lang", "auto"))
        self.lang_combo.setCurrentIndex(_ci if _ci >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(
            lambda _i: ov.set_ui_lang(self.lang_combo.itemData(_i)))
        if not self.embedded:
            l6.addWidget(make_row(_tr("语言"), self.lang_combo,
                                  hint=_tr("界面语言（立即生效）")))
        if STORE_MODE:
            # 商店版：注册表 Run 项在 MSIX 里是私有视图，系统看不到；
            # 自启交给 startupTask 扩展，开关在系统「启动」设置页里
            b_auto = QPushButton(_tr("打开「启动」设置"))
            b_auto.setObjectName("ghost")
            b_auto.setCursor(Qt.PointingHandCursor)
            b_auto.clicked.connect(open_startup_settings)
            l6.addWidget(make_row(_tr("开机自启"), b_auto, hint=_tr("商店版由系统统一管理")))
            # 占位开关：refresh() 会同步它的状态，商店版下隐藏不展示
            self.auto_check = self._switch(False, lambda _on: None)
            self.auto_check.hide()
        else:
            self.auto_check = self._switch(autostart_enabled(), self._on_autostart)
            l6.addWidget(make_row(_tr("开机自启"), self.auto_check, hint=_tr("随登录启动")))
        self.keep_check = self._switch(ov.keepalive, ov.set_keepalive)
        if STORE_MODE:
            # 商店版没有保活（MSIX 不允许拉包内 exe），开关不展示以免误导
            self.keep_check.hide()
        else:
            l6.addWidget(make_row(_tr("进程保活"), self.keep_check, hint=_tr("崩溃自动拉起")))
        self.hk_check = self._switch(ov.hotkeys_on, ov.set_hotkeys)
        l6.addWidget(make_row(_tr("全局快捷键"), self.hk_check, hint=_tr("默认关闭")))

        # 缓存清理：让用户看得见占用了多少、并且能一键清掉。
        # 商店政策 10.2.7/10.5.1 要求用户对自己的本地数据有完整控制权，
        # 光在隐私政策里写「删目录即可」是不够的——界面里得给得出口。
        self.cache_btn = QPushButton(self._cache_btn_text())
        self.cache_btn.setObjectName("ghost")
        self.cache_btn.setCursor(Qt.PointingHandCursor)
        self.cache_btn.clicked.connect(self._on_clear_cache)
        l6.addWidget(make_row(_tr("歌词缓存"), self.cache_btn, hint=_tr("按需增长，可随时清理")))

        # 听歌统计与报告：默认开启，只在本机累计真实播放秒数。
        # 用户可随时关闭或清空，符合商店对本地数据控制权的要求。
        self.listen_check = self._switch(bool(ov.cfg.get("listen_stats", True)),
                                         self._on_listen_stats)
        l6.addWidget(make_row(_tr("听歌报告"), self.listen_check,
                              hint=_tr("仅本机统计，不上传")))
        self.listen_clear_btn = QPushButton(_tr("清空听歌数据"))
        self.listen_clear_btn.setObjectName("ghost")
        self.listen_clear_btn.setCursor(Qt.PointingHandCursor)
        self.listen_clear_btn.clicked.connect(self._on_clear_listening)
        l6.addWidget(make_row(_tr("听歌记录"), self.listen_clear_btn,
                              hint=_tr("删除本机全部统计")))
        self.open_player_btn = QPushButton(_tr("打开播放器"))
        self.open_player_btn.setObjectName("primary")
        self.open_player_btn.setCursor(Qt.PointingHandCursor)
        self.open_player_btn.clicked.connect(ov._open_player)
        l6.addWidget(self.open_player_btn)
        if self.embedded:
            self.open_player_btn.hide()
        self.player_start_check = self._switch(
            bool(ov.cfg.get("open_player_on_start", True)),
            self._on_player_start)
        l6.addWidget(make_row(_tr("启动时打开播放器"), self.player_start_check,
                              hint=_tr("关闭后仅显示桌面歌词条")))

        keys_box = QWidget()
        keys_box.setObjectName("keys")
        keys_box.setAttribute(Qt.WA_StyledBackground, True)
        kb = QGridLayout(keys_box)
        kb.setContentsMargins(12, 9, 12, 9)
        kb.setHorizontalSpacing(16)
        kb.setVerticalSpacing(4)
        for i, (_a, desc, combo, _m, _v) in enumerate(HOTKEY_DEFS):
            lb = QLabel("%s   %s" % (combo, _tr(desc)))
            lb.setObjectName("keyitem")
            kb.addWidget(lb, i // 2, i % 2)
        l6.addWidget(keys_box)
        cv.addWidget(c6)

        # 「悬浮窗」「氛围屏保」是最高频入口，提到卡片区最前（应用主题工具条之后）。
        for _card in (c4, c5):
            cv.removeWidget(_card)
        cv.insertWidget(0, c5)
        cv.insertWidget(0, c4)

        cv.addStretch(1)
        foot = QLabel(_tr("桌面歌词 v%s · 本地运行，不上传任何数据") % APP_VERSION)
        foot.setObjectName("footer")
        foot.setAlignment(Qt.AlignCenter)
        cv.addWidget(foot)

        # 面板里所有下拉框统一修一次弹层白边（原因见 fix_combo_popup 的注释）
        for cb in self.findChildren(QComboBox):
            fix_combo_popup(cb)

        # 滚轮守卫：**必须在所有控件建完之后装**（findChildren 拿的是当前快照）。
        # 2026-11-11 用户实测：滚动设置页时指针滑过「字体」「透明度」，
        # 字体被换、透明度被改，页面还滚不动 —— QSlider / QComboBox 默认
        # 吞掉滚轮直接改值。装守卫后滚轮一律转给页面滚动条，值纹丝不动。
        self._scroll_area = scroll
        self._wheel_guard = _WheelToScroll(scroll)
        for w in self.findChildren(QSlider) + self.findChildren(QComboBox):
            w.installEventFilter(self._wheel_guard)

    # ---------- 字体库 ----------

    def _rebuild_font_combo(self):
        ov = self.ov
        self.font_combo.blockSignals(True)
        self.font_combo.clear()
        self.font_combo.addItem(_tr("默认（Noto Sans SC）"), "")
        for fam in _fonts.LOADED_FAMILIES:                       # 字体库（已下载 / 自带）
            # MiSans 只允许调用系统已装版本，绝不能出现在字体库/下载项里。
            if "misans" in fam.lower():
                continue
            self.font_combo.addItem(_tr("%s   · 字体库") % fam, fam)
        sys_fams = set(QFontDatabase.families())
        for fam in CURATED_FONTS:                         # 系统已装精选
            if fam in sys_fams and self.font_combo.findData(fam) < 0:
                self.font_combo.addItem(fam, fam)
        if (ov.font_family and "misans" not in ov.font_family.lower()
                and self.font_combo.findData(ov.font_family) < 0):
            self.font_combo.addItem(ov.font_family, ov.font_family)   # 保留历史选择
        j = self.font_combo.findData(ov.font_family or "")
        if j >= 0:
            self.font_combo.setCurrentIndex(j)
        self.font_combo.blockSignals(False)

    def _on_font_action(self, ent: dict):
        """字体库按钮：未装 → 下载；已装 → 直接使用。支持多个字体同时下载。"""
        if font_library_state().get(ent["id"]):
            fams = [f for f in _fonts.LOADED_FAMILIES if _font_family_match(f, ent["id"])]
            if not fams:
                _load_fonts()
                fams = [f for f in _fonts.LOADED_FAMILIES if _font_family_match(f, ent["id"])]
            fam = _pick_family(fams)
            if fam:
                self.ov.set_font_family(fam)
                self._rebuild_font_combo()
                self._sync_fontlib()
                self.font_status.setText(_tr("已切换到「%s」") % fam)
            return
        eid = ent["id"]
        if eid in self._dl_ids:          # 该字体已在下载，忽略重复点击
            return
        self._dl_ids.add(eid)
        btn = self._fontrows[eid][0]
        btn.setEnabled(False)
        self._set_font_button_text(btn, "0%")
        self._refresh_dl_status()

        def prog(done, total, _name=None):
            # download_font 的 on_progress 会传 (done, total, name)，这里带上条目 id
            self.font_prog.emit(eid, done, total)

        def work():
            try:
                self.font_done.emit(eid, download_font(ent, on_progress=prog))
            except Exception as ex:      # 网络失败不崩面板，回主线程提示
                self.font_done.emit(eid, ex)

        threading.Thread(target=work, daemon=True).start()

    def _refresh_dl_status(self):
        """根据正在下载的集合刷新状态栏（支持并发进度提示）"""
        if not self._dl_ids:
            return
        names = []
        for eid in self._dl_ids:
            nm = eid
            for e in FONT_LIBRARY:
                if e["id"] == eid:
                    nm = _tr(e["name"])
                    break
            names.append(nm)
        self.font_status.setText(_tr("正在下载：%s …") % "、".join(names))

    def _on_font_prog(self, eid: str, done: int, total: int):
        if eid not in self._dl_ids:
            return
        btn = self._fontrows[eid][0]
        if total > 0:
            btn.setText("%d%%" % int(done * 100 / total))
        else:
                self._set_font_button_text(
                    btn, "%.1fM" % (done / 1048576.0))

    def _on_font_done(self, eid: str, result):
        self._dl_ids.discard(eid)
        btn = self._fontrows[eid][0]
        btn.setEnabled(True)
        name = eid
        for e in FONT_LIBRARY:
            if e["id"] == eid:
                name = _tr(e["name"])
                break
        if isinstance(result, Exception) or not result:
            self._set_font_button_text(btn, _tr("重试"))
            # 失败：若还有其它字体在下载，状态栏继续提示；否则提示失败
            if self._dl_ids:
                self._refresh_dl_status()
            else:
                self.font_status.setText(_tr("「%s」下载失败，请检查网络后重试。") % name)
            return
        _load_fonts()                                    # 重新扫描并加载
        self._rebuild_font_combo()
        fam = _pick_family([f for f in result if f] or
                           [f for f in _fonts.LOADED_FAMILIES if _font_family_match(f, eid)])
        if fam:
            self.ov.set_font_family(fam)
            self._rebuild_font_combo()
            j = self.font_combo.findData(fam)
            if j >= 0:
                self.font_combo.blockSignals(True)
                self.font_combo.setCurrentIndex(j)
                self.font_combo.blockSignals(False)
            done_msg = _tr("已下载并启用「%s」") % fam
        else:
            done_msg = _tr("字体已下载，可在字体列表里选择。")
        # 并发：若还有其它字体在下载，状态栏提示剩余；否则给出本条目结果
        if self._dl_ids:
            self._refresh_dl_status()
        else:
            self.font_status.setText(done_msg)
        self._sync_fontlib()

    def _sync_fontlib(self):
        """按「已装 / 使用中」刷新字体库按钮的文字与配色"""
        state = font_library_state()
        cur = self.ov.font_family or ""
        for ent in FONT_LIBRARY:
            btn, _nm = self._fontrows[ent["id"]]
            if not state.get(ent["id"]):
                self._set_font_button_text(
                    btn, _tr("下载 %.0fM") % ent["mb"])
                obj = "dl"
            else:
                fam = _pick_family([f for f in _fonts.LOADED_FAMILIES
                                    if _font_family_match(f, ent["id"])])
                if fam and fam == cur:
                    self._set_font_button_text(btn, _tr("使用中"))
                    obj = "dlon"
                else:
                    self._set_font_button_text(btn, _tr("使用"))
                    obj = "dluse"
            if btn.objectName() != obj:
                btn.setObjectName(obj)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

    def _set_font_button_text(self, btn, text):
        btn.setText(text)
        minimum = max(92, btn.fontMetrics().horizontalAdvance(text) + 18)
        btn.setMinimumWidth(minimum)

    # ---------- 槽 ----------

    def _on_offset(self, v):
        self.ov.set_offset(v * 0.1)
        self.off_label.setText("%+.1fs" % (v * 0.1))

    def _on_font(self, i):
        self.ov.set_font_family(self.font_combo.itemData(i) or "")
        self._sync_fontlib()

    def _on_scale(self, v):
        self.ov.set_font_scale(v / 10.0)
        self.scale_label.setText("%d%%" % (v * 10))

    def _on_opacity(self, v):
        self.ov.set_opacity(v / 10.0)
        self.op_label.setText("%d%%" % (v * 10))

    def _on_anim(self, i):
        k = self.anim_combo.itemData(i)
        if k:
            self.ov.set_anim_style(k)

    def _on_style(self, i):
        k = self.style_combo.itemData(i)
        if k:
            self.ov.set_style_mode(k)

    # ---- 配色主题（v2.0）----

    def _on_color_mode(self, mode):
        self.ov.set_color_mode(mode)
        self.swatches.set_mode(mode)
        self._sync_color_hint()

    def _on_color_theme(self, tid):
        # 点色板 = 想用这个颜色：悬浮窗切到固定主题，分段器同步显示（不 emit 防回环）
        self.ov.apply_color_theme(tid)
        self.color_seg.setValue("fixed", animate=True)
        self.swatches.set_mode("fixed")
        self._sync_color_hint()

    def _sync_color_hint(self):
        if self.ov.color_mode == "fixed":
            t = COLOR_THEME_MAP.get(self.ov.color_theme) or COLOR_THEMES[0]
            self.color_hint.setText(
                _tr("当前歌词强调色：%s —— 歌词高亮与氛围光晕已同步") % _tr(t[1]))
        else:
            self.color_hint.setText(
                _tr("跟随专辑封面主色自动为歌词与氛围取色，换歌即换色；"
                    "点选下方色板可固定歌词强调色。"))

    def _on_display_seg(self, key):
        self.ov.set_display_mode(key)

    def _on_fade(self, *_):
        self.ov.set_edge_fade(self.fade_check.isChecked(), self.fade_slider.value() * 10)

    def _on_idle_min(self, i):
        self.ov.set_idle_min(self.idle_combo.itemData(i))

    def _on_saver_style(self, key):
        self.ov.set_saver_style(key)
        self._update_saver_preview()

    def _cache_btn_text(self):
        """按钮上直接显示缓存占用量，用户不必去翻目录才知道占了多少"""
        try:
            n, total = cache_size()
        except Exception:
            return _tr("清理缓存")
        if n <= 0:
            return _tr("暂无缓存")
        # 不足 0.1 MB 时用整数 KB，否则会显示成「0.0 MB」——
        # 那看起来像坏了（明明有 6 首却占 0.0 MB），审核/用户都会当成 bug。
        if total < 100 * 1024:
            size = "%d KB" % max(1, int(round(total / 1024.0)))
        else:
            size = "%.1f MB" % (total / 1048576.0)
        return _tr("清理缓存（%d 首 / %s）") % (n, size)

    def _on_clear_cache(self):
        failed = 0
        try:
            failed = prune_cache(force=True) or 0
        except Exception:
            log("prune_cache(force) failed: " + traceback.format_exc())
        self.cache_btn.setText(self._cache_btn_text())
        # 如实反映结果：删不掉的文件要告诉用户，否则「显示成功其实没清干净」
        # 会让人以为功能坏了（实测只读文件/被占用文件就会残留）。
        try:
            n_left, _bytes = cache_size()
            if failed or n_left:
                self.ov._notify(
                    _tr("桌面歌词"),
                    _tr("已清理大部分歌词缓存，%d 个文件删不掉（可能正被占用）。\n重启程序后再试一次即可。") % n_left,
                    QSystemTrayIcon.Warning, 5000)
            else:
                self.ov._notify(
                    _tr("桌面歌词"), _tr("歌词缓存已清理"),
                    QSystemTrayIcon.Information, 2000)
        except Exception:
            pass

    def _on_listen_stats(self, on: bool):
        was_on = bool(self.ov.cfg.get("listen_stats", True))
        self.ov.cfg["listen_stats"] = bool(on)
        save_config(self.ov.cfg)
        if not on and was_on:
            try:
                self.ov.listen_tracker.flush(final=True, force=True)
            except Exception:
                pass

    def _on_player_start(self, on: bool):
        self.ov.open_player_on_start = bool(on)
        self.ov.cfg["open_player_on_start"] = bool(on)
        save_config(self.ov.cfg)

    def _on_clear_listening(self):
        try:
            # Settle and reset the tracker before deleting the store. Calling a
            # non-final flush here leaves the old session in memory, so the next
            # report refresh can silently write it back after the user cleared.
            self.ov.listen_tracker.flush(final=True, force=True)
            self.ov.listen_store.clear()
            self.ov.listen_tracker.reset()
            if self.ov.main_player is not None:
                self.ov.main_player.refresh_all()
            self.ov._notify(_tr("桌面歌词"), _tr("听歌数据已清空"),
                                     QSystemTrayIcon.Information, 1800)
        except Exception:
            log("clear listening data failed:\n" + traceback.format_exc())

    def _update_saver_preview(self):
        """把当前屏保风格渲染成小预览图，给面板里的切换提供即时可见反馈"""
        ov = self.ov
        s = AmbientSaver(ov)
        s._timer.stop()                 # 只取一帧静态预览，不启动动画定时器
        w, h = 252, 142
        s.resize(w, h)
        pm = QPixmap(w, h)
        pm.fill(QColor(0, 0, 0))
        s.render(pm)
        pm = round_pixmap(pm, UI_R_PREVIEW)       # QLabel 的 border-radius 不裁子级 pixmap，得自己圆
        self.saver_preview.setPixmap(
            pm.scaled(self.saver_preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        s.deleteLater()

    def _on_autostart(self, on):
        if not set_autostart(bool(on)):
            self.auto_check.setChecked(not on, animate=True)   # 写注册表失败则回弹
        else:
            self.ov._notify(_tr("桌面歌词"), _tr("已%s开机自启") % (_tr("开启") if on else _tr("关闭")),
                                     QSystemTrayIcon.Information, 1500)

    # ---------- 刷新 / 换肤 ----------

    def refresh(self):
        """从 overlay 重新同步（面板外改动后调用）"""
        ov = self.ov
        # 错配提示条随抓取结果显隐
        if hasattr(self, "mismatch_bar"):
            self.mismatch_bar.setVisible(bool(getattr(ov, "singer_mismatch", False)))
        for sl, val, lb, txt in (
                (self.off_slider, int(round(ov.offset / 0.5)), self.off_label, "%+.1fs" % ov.offset),
                (self.scale_slider, int(round(ov.font_scale * 10)), self.scale_label,
                 "%d%%" % int(round(ov.font_scale * 100))),
                (self.op_slider, int(round(ov.opacity * 10)), self.op_label,
                 "%d%%" % int(round(ov.opacity * 100)))):
            sl.blockSignals(True)
            sl.setValue(val)
            sl.blockSignals(False)
            lb.setText(txt)
        for combo, key in ((self.anim_combo, ov.anim_style),
                           (self.style_combo, ov.style_mode)):
            i = combo.findData(key)
            if i >= 0 and combo.currentIndex() != i:
                combo.blockSignals(True)
                combo.setCurrentIndex(i)
                combo.blockSignals(False)
        j = self.font_combo.findData(ov.font_family or "")
        if j >= 0 and self.font_combo.currentIndex() != j:
            self.font_combo.blockSignals(True)
            self.font_combo.setCurrentIndex(j)
            self.font_combo.blockSignals(False)
        self.fade_check.blockSignals(True)
        self.fade_check.setChecked(ov.edge_fade)
        self.fade_check.blockSignals(False)
        self.fade_slider.blockSignals(True)
        self.fade_slider.setValue(int(round(ov.edge_fade_px / 10.0)))
        self.fade_slider.blockSignals(False)
        self.dm_seg.setValue(ov.display_mode, animate=False)
        self.saver_seg.setValue(ov.saver_style, animate=False)
        self.color_seg.setValue(ov.color_mode, animate=False)
        self.swatches.set_selection(ov.color_theme)
        self.swatches.set_mode(ov.color_mode)
        self._sync_color_hint()
        self._update_saver_preview()
        i = self.idle_combo.findData(ov.idle_min)
        if i < 0:
            i = 0
        self.idle_combo.blockSignals(True)
        self.idle_combo.setCurrentIndex(i)
        self.idle_combo.blockSignals(False)
        for chk, val in ((self.cover_check, ov.show_cover),
                         (self.trans_check, ov.show_trans),
                         (self.roma_check, ov.show_roma),
                         (self.time_check, ov.show_time),
                         (self.glow_check, ov.glow),
                         (self.pfade_check, ov.pause_fade),
                         (self.lock_check, ov.locked),
                         (self.ct_check, ov.click_through),
                         (self.hk_check, ov.hotkeys_on),
                         (self.keep_check, ov.keepalive),
                         (self.saver_check, ov.idle_saver),
                         (self.saver_idle_check, ov.saver_idle_only),
                         (self.listen_check, bool(ov.cfg.get("listen_stats", True))),
                         (self.player_start_check,
                          bool(ov.cfg.get("open_player_on_start", True))),
                         (self.auto_check, autostart_enabled())):
            chk.blockSignals(True)
            chk.setChecked(val)
            chk.blockSignals(False)
        self._sync_fontlib()
        self._refresh_play_state()

    def _refresh_play_state(self):
        if self.ov.song:
            t = self.ov._title_text()
            if self.ov.status != "PLAYING":
                t += _tr("（已暂停）")
        else:
            # 这里只描述「需要播放器配合」，不点名任何品牌：
            # 商店政策 10.1.1 禁止暗示与第三方存在关联、11.2 要求不侵犯第三方权利。
            # 文案必须是「就绪」语义（见 IDLE_* 常量注释）。
            _t, _s, _l, _h = idle_texts()
            t = (IDLE_TITLE + "：" + IDLE_HINT + "（" + IDLE_TITLE_EN
                 + " — " + IDLE_HINT_EN + "）") if ui_lang() == "zh-CN" \
                else (_t + " · " + _h)
        self.song_label.setText(t)
        theme = getattr(self, "_theme", None)
        self.b_toggle.setIcon(make_play_icon(
            bg=self._chrome_accent,
            glyph="pause" if self.ov.status == "PLAYING" else "play",
            color=(QColor(theme.on_accent) if theme is not None
                   else QColor(255, 255, 255, 250))))

    def _style_combo_popups(self, theme):
        """给 QComboBox 的弹出列表单独套主题样式。

        弹出列表（QComboBox 的 view）是**独立顶层窗口**，不继承 SettingsPanel 自己的
        stylesheet；不单独设就落回系统调色板——深色系统下是一块黑、字也看不见，
        浅色下又发白。这里把列表本体的背景/文字/悬停/选中都按当前主题重设一遍
        （外层容器透明交给 fix_combo_popup，避免四周白边）。
        """
        list_qss = (
            "QListView { background:%s; color:%s; border:1px solid %s;"
            " border-radius:10px; outline:none; padding:5px;"
            " selection-background-color:%s; selection-color:%s; }"
            " QListView::item { min-height:28px; padding:3px 9px; border-radius:7px; }"
            " QListView::item:hover { background:%s; }"
            % (theme.surface_raised, theme.text, theme.border,
               theme.accent_fill, theme.on_accent, theme.surface_hover))
        for cb in self.findChildren(QComboBox):
            try:
                view = cb.view()
                if view is not None:
                    view.setStyleSheet(list_qss)
                    view.setTextElideMode(Qt.ElideNone)   # 选项名完整显示，不省略成「专…片」
                # 下拉弹层宽度默认等于控件宽度；控件太窄时长选项会被截断。
                # 下面把控件最小宽度按「最长选项 + 内边距 + 箭头」撑开。
                fm = cb.fontMetrics()
                longest = max((fm.horizontalAdvance(cb.itemText(i))
                               for i in range(cb.count())), default=0)
                need = longest + 56
                if cb.minimumWidth() < need:
                    cb.setMinimumWidth(need)
                fix_combo_popup(cb)
            except Exception:
                pass

    def set_theme(self, theme):
        """Chrome accent follows the app theme; cover colour is content-only."""
        if theme is None:
            theme = self._current_theme()
        if theme is None:
            return
        self._theme = theme
        self._chrome_accent = ui_glass.qcolor(theme.accent_fill)
        self._accent = self._chrome_accent
        for sw in self._switches:
            sw.set_accent(self._chrome_accent)
        for sg in self._segs:
            sg.set_accent(self._chrome_accent)
            sg.set_theme(theme)
        self._apply_qss()
        self._refresh_media_icons()
        self._refresh_play_state()

    def _refresh_media_icons(self):
        """上一首/下一首/屏保图标按主题重画：默认色 #D6DCE8 是给深色面板的，
        放到浅色卡片上只有 1.6:1，几乎看不见。"""
        theme = getattr(self, "_theme", None)
        color = (QColor(theme.text_secondary) if theme is not None
                 else QColor(214, 220, 232))
        for name, kind in (("b_prev", "prev"), ("b_next", "next"),
                           ("b_saver", "saver")):
            button = getattr(self, name, None)
            if button is not None:
                button.setIcon(make_media_icon(kind, color=color))

    def set_content_accent(self, accent: QColor):
        """Album-cover accent: lyric preview / ambience only, never chrome."""
        self._content_accent = QColor(accent)
        if getattr(self, "saver_preview", None) is not None:
            self.saver_preview.set_accent(self._content_accent)
        # 屏保缩略图是用当时的主色现渲的，换歌后不改就会一直显示旧配色
        self._update_saver_preview()

    def update_accent(self, accent: QColor):
        # Kept for callers that still speak the pre-theme API.
        self.set_content_accent(accent)

    def _apply_qss(self):
        a = self._chrome_accent.name()
        al = self._chrome_accent.lighter(132).name()  # 主色提亮：按钮 / 进度条的渐变顶色
        arrow = combo_arrow_url()
        arrow_rule = ("QComboBox::down-arrow { image: url(%s); width: 12px; height: 12px; }\n"
                      "        QComboBox::down-arrow:on { image: url(%s); }" % (arrow, arrow)) \
            if arrow else "QComboBox::down-arrow { image: none; width: 0; height: 0; }"
        theme = getattr(self, "_theme", None)
        if theme is None:
            theme_getter = getattr(self.ov, "_current_theme", None)
            if callable(theme_getter):
                try:
                    theme = theme_getter()
                except Exception:
                    theme = None
        if theme is not None:
            try:
                from ui_theme import build_qss
                base = build_qss(theme, "overlay")
                extra = """
        QWidget#settingsSurface, QWidget#content { background: __BG__; }
        QWidget#head { background: __SURF__;
                       border-bottom: 1px solid __DIVIDER__; }
        QScrollArea#scroll { background: __BG__; border: none; }
        QScrollArea#scroll > QWidget > QWidget { background: __BG__; }
        QLabel#title { color: __TEXT__; font-size: 19px; font-weight: 700; }
        QLabel#song  { color: __TEXT2__; font-size: 12px; }
        QLabel#hint  { color: __MUTED__; font-size: 13px; }
        QLabel#groupLabel { color: __MUTED__; font-size: 12px; font-weight: 600;
                            padding-top: 4px; }
        QWidget#divider { background: __DIVIDER__; max-height: 1px; }
        QLabel#footer { color: __MUTED__; font-size: 12px; padding: 4px 0 2px 0; }
        QLabel#value { color: __TEXT2__; font-size: 12px; }
        QLabel#rowlabel { color: __TEXT2__; font-size: 14px; }
        QLabel#rowhint { color: __MUTED__; font-size: 12px; }
        QLabel#cardtitle { color: __TEXT__; font-size: 16px; font-weight: 700;
                           padding-left: 0; }
        QWidget#card { background: __SURF__;
                       border: 1px solid __BORDER__;
                       border-radius: __R_CARD__px; }
        QWidget#keys { background: __SUNKEN__;
                       border: 1px solid __BORDER__;
                       border-radius: 14px; }
        QLabel#keyitem { color: __MUTED__; font-size: 12px;
                         font-family: "Consolas", monospace; }
        QPushButton#primary { background: __ACCENT__; color: __ONACCENT__;
                              border: none; font-weight: 700; padding: 8px 12px; }
        QPushButton#primary:hover { background: __ACCENTH__; }
        QPushButton#primary:pressed { background: __ACCENTP__; }
        QPushButton#primary:focus { border: 2px solid __FOCUS__; }
        QPushButton#ctl:focus { border-color: __FOCUS__; }
        QPushButton#ctlplay:focus { border: 2px solid __FOCUS__; border-radius: 17px; }
        QPushButton#ghost:focus, QPushButton#saver:focus,
        QPushButton#dl:focus, QPushButton#dluse:focus, QPushButton#dlon:focus {
            border: 2px solid __FOCUS__; }
        QScrollBar::handle:vertical { background: __SBH__; border-radius: 5px;
                                      min-height: 38px; }
        QScrollBar::handle:vertical:hover { background: __BSTRONG__; }
        /* 通用滑块（歌词校准等）：不写就会掉回 Windows 默认高亮蓝 + 方钮。
           轨道用凹槽色、已填充段用主色、手柄用页面底色 + 强边界。 */
        QSlider::groove:horizontal { height: 6px; border-radius: 3px;
                                     background: __SUNKEN__;
                                     border: 1px solid __BORDER__; }
        QSlider::sub-page:horizontal { background: __ACCENT__;
                                       border-radius: 3px; }
        QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0;
                                     border-radius: 7px; background: __SURF__;
                                     border: 1px solid __BSTRONG__; }
        QSlider::handle:horizontal:hover { border-color: __ACCENT__; }
        /* 嵌入设置页时，头部不再是整窗通栏，收成和下面卡片同一套圆角卡片 */
        QWidget#settingsSurface QWidget#head { background: __SURF__;
                                     border: 1px solid __BORDER__;
                                     border-radius: __R_CARD__px; }
        """
                extra = (extra
                         .replace("__BG__", theme.bg)
                         .replace("__SURF__", theme.surface_raised)
                         .replace("__SUNKEN__", theme.surface_sunken)
                         .replace("__DIVIDER__", theme.divider)
                         .replace("__TEXT__", theme.text)
                         .replace("__TEXT2__", theme.text_secondary)
                         .replace("__MUTED__", theme.text_muted)
                         .replace("__A2__", theme.accent_text)
                         .replace("__A__", theme.accent_fill)
                         .replace("__ACCENT__", theme.accent_fill)
                         .replace("__ACCENTH__", theme.accent_hover)
                         .replace("__ACCENTP__", theme.accent_pressed)
                         .replace("__ONACCENT__", theme.on_accent)
                         .replace("__FOCUS__", theme.focus)
                         .replace("__BORDER__", theme.border)
                         .replace("__BSTRONG__", theme.border_strong)
                         .replace("__SBH__", theme.scrollbar_handle)
                         .replace("__R_CARD__", str(UI_R_CARD)))
                self.setStyleSheet(base + "\n" + extra + "\n" + arrow_rule)
                self._style_combo_popups(theme)
                return
            except Exception:
                pass
        qss = """
        QWidget { background: transparent; color: #dfe4ee; font-size: 13px;
                  font-family: "Noto Sans SC"; }
        /* 头部比内容区略亮一档 + 下边缘一条落影线：滚动内容往上顶时能读出层次 */
        QWidget#head { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #1b202a, stop:1 #131720);
                       border-bottom: 1px solid rgba(0,0,0,150); }
        QWidget#content { background: #0c0f15; }
        QScrollArea#scroll { background: #0f1116; border: none; }
        QScrollArea#scroll > QWidget > QWidget { background: #0f1116; }
        QScrollBar:vertical { background: transparent; width: 10px; margin: 3px 2px; }
        QScrollBar::handle:vertical { background: rgba(255,255,255,40); border-radius: 5px;
                                      min-height: 38px; }
        QScrollBar::handle:vertical:hover { background: rgba(255,255,255,86); }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        QLabel#title { color: #f2f5fa; font-size: 19px; font-weight: 700; }
        QLabel#vertag { color: #7f8798; font-size: 12px; padding: 2px 7px;
                        border: 1px solid rgba(255,255,255,26); border-radius: 8px; }
        QLabel#song  { color: #98a0b2; font-size: 12px; }
        QLabel#hint  { color: #79808f; font-size: 13px; }
        QLabel#groupLabel { color: #838a99; font-size: 12px; font-weight: 600;
                            padding-top: 4px; }
        QWidget#divider { background: #2a2f3a; max-height: 1px; }
        QLabel#footer { color: #79808f; font-size: 12px; padding: 4px 0 2px 0; }
        QLabel#value { color: #cfd6e4; font-size: 12px; }
        QLabel#rowlabel { color: #c6cddb; font-size: 14px; }
        QLabel#rowhint { color: #838a99; font-size: 12px; }
        /* 分区标题：主色文字 + 左侧 3px 主色小竖条。比单纯染色更容易一眼定位分区，
           竖条也把标题和卡片左内边距对齐成一条视觉轴。 */
        QLabel#cardtitle { color: #dfe4ee; font-size: 17px; font-weight: 700;
                           border-left: 3px solid __A__;
                           padding-left: 8px; }
        QLabel#fontname { color: #d6dbe6; font-size: 13px; font-weight: 600; }
        QLabel#fontnote { color: #7d8595; font-size: 12px; }
        /* 卡片：顶部一条受光带 + 上亮下暗的分层描边。原来只有一层平描边 + 微渐变，
           读起来还是"贴在面板上的一张色纸"；补上「上缘接光 / 下缘落影」之后，
           它才成为一块"微微抬起的板"。 */
        QWidget#card { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0    __CARD_TOP__,
                                                   stop:0.04 __CARD_BODY__,
                                                   stop:1    __CARD_BOT__);
                       border: 1px solid __MID__;
                       border-top-color: __HI__;
                       border-bottom-color: __LO__;
                       border-radius: __R_CARD__px; }
        /* 快捷键表做成「凹槽」（比卡片更深、上暗下亮），与"凸起"的卡片形成对照 */
        QWidget#keys { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #0d1015, stop:1 #141821);
                       border: 1px solid __MID__;
                       border-top-color: __LO__;
                       border-bottom-color: rgba(255,255,255,30);
                       border-radius: 14px; }
        QLabel#keyitem { color: #96a0b3; font-size: 12px; font-family: "Consolas", monospace; }
        QComboBox { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                stop:0 __CTRL_TOP__, stop:1 __CTRL_BOT__);
                    border: 1px solid __MID__;
                    border-top-color: __HI__;
                    border-radius: __R_CTRL__px; padding: 5px 10px; min-height: 16px; }
        QComboBox:hover { border-color: __A__; border-top-color: __A__; }
        QComboBox::drop-down { border: none; width: 22px; }
        __ARROW__
        /* 下拉弹层是独立的弹出窗口，不会继承面板的内边距，得自己给 ——
           否则选项会紧贴边框，和已经打磨过的菜单观感对不上。 */
        QComboBox QAbstractItemView { background: #1e222b; color: #dfe4ee; outline: none;
                                      border: 1px solid rgba(255,255,255,24);
                                      border-radius: 12px; padding: 5px;
                                      selection-background-color: __A__;
                                      selection-color: #10131a; }
        QComboBox QAbstractItemView::item { padding: 6px 10px; border-radius: 6px;
                                            min-height: 20px; }
        /* 按钮：液态玻璃质感——半透明磨砂底 + 顶部高光边缘 + 细描边。
           按下时把受光方向反转（顶部变暗）= "被按进去"。 */
        QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                  stop:0 rgba(255,255,255,16), stop:1 rgba(255,255,255,6));
                      border: 1px solid rgba(255,255,255,16);
                      border-top-color: rgba(255,255,255,36);
                      border-radius: __R_CTRL__px; padding: 6px 12px; color: #e6ebf4; }
        QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                        stop:0 rgba(255,255,255,28), stop:1 rgba(255,255,255,10));
                            border-color: rgba(255,255,255,28);
                            border-top-color: rgba(255,255,255,58); color: #ffffff; }
        QPushButton:pressed { background: rgba(255,255,255,5);
                              border-color: rgba(255,255,255,12);
                              border-top-color: rgba(255,255,255,16); }
        /* 键盘 Tab 到按钮时给个描边反馈；边框宽度不变，所以不会有布局跳动 */
        QPushButton:focus { border-color: __A__; border-top-color: __A__; }
        QPushButton#ctl:focus { border-color: __A__; border-top-color: __A__; }
        QPushButton#ctlplay:focus { border: 2px solid __A__; border-radius: 17px; }
        QPushButton#ghost:focus, QPushButton#saver:focus,
        QPushButton#dl:focus, QPushButton#dluse:focus, QPushButton#dlon:focus {
            border: 2px solid __A__; }
        QPushButton:disabled { color: #6b7280; border-color: rgba(255,255,255,14); }
        /* 头部控制键：软图标按钮——去掉硬边框感（半透明填充 + 大圆角），
           和下面卡片的圆润语言对齐。原来是棱角分明的方盒，像系统默认控件。 */
        QPushButton#ctl { padding: 6px 11px; min-width: 30px;
                          border-radius: __R_ICON__px;
                          background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                    stop:0 rgba(255,255,255,20), stop:1 rgba(255,255,255,7));
                          border: 1px solid rgba(255,255,255,20);
                          border-top-color: rgba(255,255,255,44); }
        QPushButton#ctl:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                          stop:0 rgba(255,255,255,32), stop:1 rgba(255,255,255,12));
                                border-color: rgba(255,255,255,34);
                                border-top-color: rgba(255,255,255,62); }
        QPushButton#ctl:pressed { background: rgba(255,255,255,7);
                                  border-top-color: rgba(255,255,255,14); }
        QPushButton#ctlplay { padding: 2px; border: none; background: transparent;
                              border-radius: 17px; }
        QPushButton#ctlplay:hover { background: rgba(255,255,255,20); }
        QPushButton#ghost { background: transparent; color: #98a0b2; }
        QPushButton#ghost:hover { color: __A__; border-color: __A__; }
        /* 疑似错配提示条：琥珀色描边，醒目但不刺眼（深色面板上等宽一行的细条） */
        QWidget#mismatchbar { background: rgba(251, 191, 36, 26);
                              border: 1px solid rgba(251, 191, 36, 96);
                              border-radius: 14px; }
        QWidget#mismatchbar QLabel { color: #fcd34d; font-size: 12px; }
        QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                          stop:0 __AL__, stop:1 __A__);
                              color: #10131a; border: none;
                              font-weight: 700; padding: 8px 12px; }
        QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                                stop:0 #ffffff, stop:1 #eef1f7);
                                    color: #10131a; }
        QPushButton#primary:pressed { background: __A__; color: #10131a; }
        /* 屏保入口：原先是通栏高饱和主色按钮，视觉上像"危险操作"。屏保本身只是个
           可逆的展示态（上方缩略图也能点进去），降级成描边式操作更贴合"精致柔和"。 */
        QPushButton#saver { background: rgba(255,255,255,9); color: __A__;
                            border: 1px solid __A__; border-radius: 14px;
                            font-weight: 600; padding: 9px 12px; }
        QPushButton#saver:hover { background: __A__; color: #10131a; }
        QPushButton#saver:pressed { background: __A__; color: #10131a; }
        QPushButton#dl { background: transparent; color: __A__; border: 1px solid __A__;
                         padding: 5px 8px; font-size: 12px; }
        QPushButton#dl:hover { background: __A__; color: #10131a; }
        QPushButton#dluse { background: transparent; color: #9aa3b5;
                            border: 1px solid rgba(255,255,255,30); padding: 5px 8px;
                            font-size: 12px; }
        QPushButton#dluse:hover { color: #fff; border-color: __A__; }
        QPushButton#dlon { background: rgba(120,130,150,60); color: #cfd6e4; border: none;
                           padding: 5px 8px; font-size: 12px; }
        QPushButton#dl:disabled, QPushButton#dlon:disabled { color: #8b93a5; }
        /* 轨道做成凹槽（顶部更暗）；滑块白钮加一圈 1px 暗环——白钮在亮卡片 / 浅色壁纸上
           没有环会"糊"进背景，加环才有边界。 */
        QSlider::groove:horizontal { height: 6px; border-radius: 3px;
                                     background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                                 stop:0 __GROOVE__, stop:1 #191d26); }
        QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                                   stop:0 __AL__, stop:1 __A__);
                                       border-radius: 3px; }
        /* 圆钮：15px 配 radius 8 在 Qt 里会渲染成圆角方块，14px 配 radius 7 才是正圆 */
        QSlider::handle:horizontal { width: 14px; height: 14px; margin: -4px 0;
                                     border-radius: 7px; background: #f2f6fc;
                                     border: 1px solid rgba(0,0,0,70); }
        QSlider::handle:horizontal:hover { background: #ffffff; border-color: rgba(0,0,0,95); }
        QToolTip { background: #1e222b; color: #dfe4ee; border: 1px solid rgba(255,255,255,30);
                   padding: 4px 6px; }
        """
        # 令牌 → 占位符一次替换。集中替换而不是各写各的，是为了让「光从上方来」这套
        # 假设在面板/控件/菜单里永远是同一组数值（见文件顶部 UI_* 令牌）。
        toks = {
            "__R_CARD__": str(UI_R_CARD), "__R_CTRL__": str(UI_R_CTRL),
            "__R_ICON__": str(UI_R_ICONBTN), "__GROOVE__": UI_GROOVE,
            "__CARD_TOP__": UI_CARD_TOP, "__CARD_BODY__": UI_CARD_BODY,
            "__CARD_BOT__": UI_CARD_BOT, "__CTRL_TOP__": UI_CTRL_TOP,
            "__CTRL_BOT__": UI_CTRL_BOT, "__HI__": UI_EDGE_HI,
            "__LO__": UI_EDGE_LO, "__MID__": UI_EDGE_MID,
            "__AL__": al, "__A__": a, "__ARROW__": arrow_rule,
        }
        for k, v in toks.items():
            qss = qss.replace(k, v)
        self.setStyleSheet(qss)
