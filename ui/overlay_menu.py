# -*- coding: utf-8 -*-
"""托盘菜单与右键菜单（``OverlayMenuMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第六刀）：托盘图标的创建、
左键行为、菜单勾选同步，以及右键菜单的构建与弹出。

这一层对其他 Mixin 是**单向依赖**：只读窗口状态来勾选 ``QAction``，点击时调
``self.set_*`` / ``self._toggle_*`` / ``self._open_*``；不持有任何跨模块的隐式状态。
"""

from __future__ import annotations

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

import media.capture as _capture
import media.lyrics_choice as _lyrics_choice
from app.win_process import STORE_MODE, autostart_enabled
from i18n import _tr
from ui.chrome import make_app_icon, make_menu_icon, menu_qss, theme_menu_icon
from ui.lyric_geometry import POS_FREE, STYLE_NAMES
from ui.winframe import open_startup_settings
from ui_theme import OVERLAY_COLOR_THEMES as COLOR_THEMES


class OverlayMenuMixin:
    """托盘与右键菜单。宿主需提供 ``self.accent1`` / ``self.cfg`` 等实例属性。"""

    def _build_tray(self):
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setToolTip(_tr("桌面歌词"))
        menu = QMenu()

        act_panel = QAction(make_menu_icon("gear"), _tr("设置面板…"), menu)
        act_panel.triggered.connect(lambda *_: self._open_settings())
        act_player = QAction(_tr("打开播放器"), menu)
        act_player.triggered.connect(self._open_player)
        act_report = QAction(_tr("听歌报告"), menu)
        act_report.triggered.connect(self._open_report)
        act_show = QAction(_tr("显示 / 隐藏歌词"), menu)
        act_show.triggered.connect(self._toggle_visible)
        act_refetch = QAction(make_menu_icon("refresh"), _tr("重新获取歌词"), menu)
        act_refetch.triggered.connect(self._refresh_lyrics)
        # 校准紧挨着「重新获取歌词」：用户遇到进度不对时，第一反应就是点这里，
        # 不该再翻「歌词偏移」二级菜单。只读一次 QQ 音乐窗口，不常驻、不轮询。
        act_calib = QAction(make_menu_icon("refresh"), _tr("按播放器界面校准进度"), menu)
        act_calib.triggered.connect(lambda *_: self._calibrate_from_qq())
        # 疑似错配时的补救入口：只认当前歌手这一版，宁可没歌词也不给同名歌的词
        act_refetch_strict = QAction(make_menu_icon("refresh"),
                                     _tr("重新获取（只认当前歌手）"), menu)
        act_refetch_strict.triggered.connect(
            lambda: self._refresh_lyrics(strict_artist=True))
        menu.addSeparator()

        # 播放控制（一键直达，不用多点）
        m_play = menu.addMenu(_tr("播放控制"))
        self._a_play = None
        for text, cmd, ico in ((_tr("上一首"), "prev", "prev"),
                               (_tr("播放 / 暂停"), "toggle",
                                "pause" if self.status == "PLAYING" else "play"),
                               (_tr("下一首"), "next", "next")):
            a = m_play.addAction(make_menu_icon(ico), text)
            a.triggered.connect(lambda _=False, c=cmd: self.media_command(c))
            if cmd == "toggle":
                self._a_play = a

        m_style = menu.addMenu(_tr("样式"))
        self._style_actions = {}
        for key, name in STYLE_NAMES.items():
            a = m_style.addAction(_tr(name))
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.set_style_mode(k))
            self._style_actions[key] = a

        # 配色主题（v2.0）：托盘快捷换肤，每项带自己的双色渐变小图标
        m_color = menu.addMenu(_tr("歌词强调色"))
        self._color_auto_action = m_color.addAction(_tr("封面取色（自动）"))
        self._color_auto_action.setCheckable(True)
        self._color_auto_action.triggered.connect(lambda: self.set_color_mode("auto"))
        m_color.addSeparator()
        self._color_actions = {}
        for tid, name, tc1, tc2 in COLOR_THEMES:
            a = m_color.addAction(theme_menu_icon(tc1, tc2), _tr(name))
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=tid: self.apply_color_theme(k))
            self._color_actions[tid] = a

        m_dm = menu.addMenu(_tr("显示模式"))
        self._a_desktop = m_dm.addAction(_tr("常驻桌面（不遮挡窗口）"))
        self._a_desktop.setCheckable(True)
        self._a_desktop.triggered.connect(lambda: self.set_display_mode("desktop"))
        self._a_top = m_dm.addAction(_tr("置顶悬浮（覆盖窗口）"))
        self._a_top.setCheckable(True)
        self._a_top.triggered.connect(lambda: self.set_display_mode("topmost"))

        act_fs = menu.addAction(_tr("全屏应用时隐藏歌词"))
        act_fs.setCheckable(True)
        act_fs.setChecked(self.hide_fullscreen)
        act_fs.triggered.connect(
            lambda _=False, a=act_fs: self.set_hide_fullscreen(a.isChecked()))
        self._a_fs = act_fs

        act_cap = menu.addAction(_tr("截屏/录屏时隐藏歌词"))
        act_cap.setCheckable(True)
        act_cap.setChecked(self.hide_from_capture)
        act_cap.triggered.connect(
            lambda _=False, a=act_cap: self.set_hide_from_capture(a.isChecked()))
        if not _capture.supported():
            act_cap.setEnabled(False)
            act_cap.setToolTip(_tr("当前系统不支持隐藏截图（需 Windows 10 2004 或更新）"))
        self._a_cap = act_cap

        # 歌词
        m_lyr = menu.addMenu(_tr("歌词"))
        act_cover = QAction(_tr("显示专辑封面"), menu)
        act_cover.setCheckable(True)
        act_cover.triggered.connect(self._toggle_cover)
        act_trans = QAction(_tr("显示翻译 / 音译"), menu)
        act_trans.setCheckable(True)
        act_trans.triggered.connect(lambda: self.set_show_trans(act_trans.isChecked()))
        act_roma = QAction(_tr("显示罗马音（日韩歌）"), menu)
        act_roma.setCheckable(True)
        act_roma.setChecked(self.show_roma)
        act_roma.triggered.connect(lambda: self.set_show_roma(act_roma.isChecked()))
        act_t2s = QAction(_tr("歌词繁体→简体"), menu)
        act_t2s.setCheckable(True)
        act_t2s.setChecked(self.lyric_t2s)
        act_t2s.triggered.connect(lambda: self.set_lyric_conv("t2s", act_t2s.isChecked()))
        act_s2t = QAction(_tr("歌词简体→繁体"), menu)
        act_s2t.setCheckable(True)
        act_s2t.setChecked(self.lyric_s2t)
        act_s2t.triggered.connect(lambda: self.set_lyric_conv("s2t", act_s2t.isChecked()))
        self._a_off_title = m_lyr.addAction(_tr("偏移 %+.1fs（正值为提前）") % self.offset)
        self._a_off_title.setEnabled(False)
        a_early = m_lyr.addAction(_tr("提前 0.5 秒"))
        a_early.triggered.connect(lambda: self.set_offset(self.offset + 0.5))
        a_late = m_lyr.addAction(_tr("延后 0.5 秒"))
        a_late.triggered.connect(lambda: self.set_offset(self.offset - 0.5))
        a_zero = m_lyr.addAction(_tr("偏移归零"))
        a_zero.triggered.connect(lambda: self.set_offset(0.0))
        m_lyr.addSeparator()
        m_lyr.addAction(act_cover)
        m_lyr.addAction(act_trans)
        m_lyr.addAction(act_roma)
        m_lyr.addSeparator()
        m_lyr.addAction(act_t2s)
        m_lyr.addAction(act_s2t)

        # 悬浮窗
        m_float = menu.addMenu(_tr("悬浮窗"))
        act_ct = QAction(_tr("鼠标点击穿透"), menu)
        act_ct.setCheckable(True)
        act_ct.triggered.connect(self._toggle_click_through)
        act_lock = QAction(_tr("锁定位置（禁止拖动）"), menu)
        act_lock.setCheckable(True)
        act_lock.triggered.connect(lambda: self.set_locked(act_lock.isChecked()))
        act_glow = QAction(_tr("氛围光晕"), menu)
        act_glow.setCheckable(True)
        act_glow.triggered.connect(lambda: self.set_glow(act_glow.isChecked()))
        act_pfade = QAction(_tr("暂停自动淡出"), menu)
        act_pfade.setCheckable(True)
        act_pfade.triggered.connect(lambda: self.set_pause_fade(act_pfade.isChecked()))
        act_time = QAction(_tr("显示进度时间"), menu)
        act_time.setCheckable(True)
        act_time.triggered.connect(lambda: self.set_show_time(act_time.isChecked()))
        for a in (act_ct, act_lock, act_glow, act_pfade, act_time):
            m_float.addAction(a)

        # 摆放位置（借鉴 FluentFlyout 的浮层位置定制）
        self._build_pos_menu(menu, track=True)

        # 氛围屏保
        m_saver = menu.addMenu(_tr("氛围屏保"))
        act_saver = QAction(_tr("立即进入（黑底）"), menu)
        act_saver.triggered.connect(lambda: self.open_saver())
        act_saver_auto = QAction(_tr("空闲自动进入"), menu)
        act_saver_auto.setCheckable(True)
        act_saver_auto.triggered.connect(lambda: self.set_idle_saver(act_saver_auto.isChecked()))
        m_saver.addAction(act_saver)
        m_saver.addAction(act_saver_auto)
        m_saver.addSeparator()
        # 屏保风格
        m_saver_style = m_saver.addMenu(_tr("风格"))
        self._saver_style_actions = {}
        for key, name in (("particle", _tr("3D 粒子（星云）")), ("minimal", _tr("极简时钟")),
                          ("bars", _tr("音浪")), ("orbits", _tr("星轨"))):
            a = m_saver_style.addAction(name)
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.set_saver_style(k))
            self._saver_style_actions[key] = a
        m_saver.addSeparator()
        for m in (3, 5, 10, 15, 20, 30, 45, 60):
            a = m_saver.addAction(_tr("空闲 %d 分钟触发") % m)
            a.triggered.connect(lambda _=False, mm=m: (self.set_idle_saver(True),
                                                       self.set_idle_min(mm)))

        # 系统
        m_sys = menu.addMenu(_tr("系统"))
        act_auto = QAction(_tr("开机自启（系统设置）") if STORE_MODE else _tr("开机自启"), menu)
        if STORE_MODE:
            # 商店版：自启由 startupTask + 系统「启动」设置页管理，这里只做跳转
            act_auto.triggered.connect(lambda: open_startup_settings())
        else:
            act_auto.setCheckable(True)
            act_auto.triggered.connect(self._toggle_autostart)
        act_keep = QAction(_tr("进程保活（崩溃自动拉起）"), menu)
        act_keep.setCheckable(True)
        act_keep.triggered.connect(lambda: self.set_keepalive(act_keep.isChecked()))
        if STORE_MODE:
            act_keep.setVisible(False)      # 商店版没有保活（见 spawn_supervisor 注释）
        act_hk = QAction(_tr("全局快捷键"), menu)
        act_hk.setCheckable(True)
        act_hk.triggered.connect(lambda: self.set_hotkeys(act_hk.isChecked()))
        act_about = QAction(_tr("关于…"), menu)
        act_about.triggered.connect(self._about)
        m_sys.addAction(act_auto)
        m_sys.addAction(act_keep)
        m_sys.addAction(act_hk)
        m_sys.addSeparator()
        m_sys.addAction(act_about)

        act_quit = QAction(make_menu_icon("quit"), _tr("退出"), menu)
        act_quit.triggered.connect(self._quit)

        menu.addAction(act_panel)
        menu.addAction(act_player)
        menu.addAction(act_report)
        menu.addAction(act_show)
        menu.addAction(act_refetch)
        menu.addAction(act_calib)
        # 只有当前确实是错配（已显示同名歌的词）时，才露出「只认这一版」——
        # 平时不加这个菜单项，避免「总是只有一版可选」的功能看起来像 bug。
        if getattr(self, "singer_mismatch", False):
            menu.addAction(act_refetch_strict)
        menu.addSeparator()
        menu.addMenu(m_play)
        menu.addMenu(m_style)
        menu.addMenu(m_dm)
        menu.addMenu(m_lyr)
        menu.addMenu(m_float)
        menu.addMenu(m_sys)
        menu.addSeparator()
        menu.addAction(act_quit)

        self._a_ct = act_ct
        self._a_cover = act_cover
        self._a_trans = act_trans
        self._a_lock = act_lock
        self._a_glow = act_glow
        self._a_pfade = act_pfade
        self._a_time = act_time
        self._a_auto = act_auto
        self._a_hk = act_hk
        self._a_keep = act_keep
        self._a_saver_auto = act_saver_auto
        menu.aboutToShow.connect(self._sync_tray_menu)
        menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        """左键点托盘：播放器缩在任务栏时先叫回它（否则用户怎么点都打不开）。"""
        if reason == QSystemTrayIcon.Trigger:
            player = self.main_player
            if player is not None and player.isMinimized():
                return self._open_player()
            self._toggle_visible()

    def _sync_tray_menu(self):
        """托盘菜单每次弹出前刷新勾选状态"""
        # 播放 / 暂停那一项的图标跟着状态走（托盘菜单是常驻对象，不重建）
        if getattr(self, "_a_play", None) is not None:
            self._a_play.setIcon(make_menu_icon(
                "pause" if self.status == "PLAYING" else "play"))
        for k, a in self._style_actions.items():
            a.setChecked(self.style_mode == k)
        self._a_desktop.setChecked(self.display_mode == "desktop")
        self._a_top.setChecked(self.display_mode == "topmost")
        self._a_ct.setChecked(self.click_through)
        if getattr(self, "_a_fs", None) is not None:
            self._a_fs.setChecked(self.hide_fullscreen)
        if getattr(self, "_a_cap", None) is not None:
            self._a_cap.setChecked(self.hide_from_capture)
        self._a_cover.setChecked(self.show_cover)
        self._a_trans.setChecked(self.show_trans)
        self._a_lock.setChecked(self.locked)
        self._a_glow.setChecked(self.glow)
        # 氛围光晕只有黑胶样式画得出来（其余卡片样式几乎铺满窗口，外圈光只会
        # 变成卡片边上一圈色边），置灰而不是留个勾了没反应的开关
        self._a_glow.setEnabled(self.glow_usable())
        self._a_pfade.setChecked(self.pause_fade)
        self._a_time.setChecked(self.show_time)
        if not STORE_MODE:      # 商店版该项不可勾选（跳转到系统设置），没有 checked 状态
            self._a_auto.setChecked(autostart_enabled())
        self._a_hk.setChecked(self.hotkeys_on)
        self._a_keep.setChecked(self.keepalive)
        self._a_saver_auto.setChecked(self.idle_saver)
        for k, a in self._saver_style_actions.items():
            a.setChecked(self.saver_style == k)
        cur_pos = self._current_position_key()
        for k, a in getattr(self, "_pos_actions", {}).items():
            a.setChecked(k == cur_pos)
        if getattr(self, "_a_pos_free", None) is not None:
            self._a_pos_free.setChecked(cur_pos == POS_FREE)
        self._a_off_title.setText(_tr("偏移 %+.1fs（正值为提前）") % self.offset)

    def _toggle_action(self, menu, text, checked, slot):
        a = menu.addAction(text)
        a.setCheckable(True)
        a.setChecked(checked)
        a.triggered.connect(lambda: slot(a.isChecked()))
        return a

    def _build_context_menu(self) -> QMenu:
        """构建右键菜单（与托盘菜单共用一套皮肤）。

        单独拆成一个方法是为了**可测**：`_show_menu` 里的 `exec()` 会阻塞，
        测试没法驱动，拆开后测试可以直接拿到菜单对象、断言它确实套了 `menu_qss`
        ——右键菜单曾经漏掉这一步，于是弹出的是系统原生白底菜单。
        """
        menu = QMenu(self)
        # 菜单项配图标（选中态自动换深色，见 make_menu_icon）：纯文字的菜单一眼扫不出
        # 类别，加了图标列之后"播放控制 / 刷新 / 退出"能瞬间分辨。
        act_panel = menu.addAction(make_menu_icon("gear"), _tr("设置面板…"))
        act_panel.triggered.connect(self._open_settings)
        menu.addSeparator()
        a_prev = menu.addAction(make_menu_icon("prev"), _tr("上一首"))
        a_prev.triggered.connect(lambda: self.media_command("prev"))
        _playing = self.status == "PLAYING"
        a_toggle = menu.addAction(make_menu_icon("pause" if _playing else "play"),
                                  "暂停" if _playing else "播放")
        a_toggle.triggered.connect(lambda: self.media_command("toggle"))
        a_next = menu.addAction(make_menu_icon("next"), _tr("下一首"))
        a_next.triggered.connect(lambda: self.media_command("next"))
        a_refetch = menu.addAction(make_menu_icon("refresh"), _tr("重新获取歌词"))
        a_refetch.triggered.connect(self._refresh_lyrics)
        a_calib = menu.addAction(make_menu_icon("refresh"), _tr("按播放器界面校准进度"))
        a_calib.triggered.connect(lambda *_: self._calibrate_from_qq())
        # 换源要排在校准项之后：菜单顺序有回归测试钉着（校准必须紧跟重新获取）
        a_cycle = menu.addAction(
            _tr("换一个歌词源（当前：%s）")
            % _lyrics_choice.label(_lyrics_choice.get(self.song or {},
                                                      self.duration)))
        a_cycle.triggered.connect(self.cycle_lyric_source)
        # 同上：只在真错配时露出「只认这一版」
        if getattr(self, "singer_mismatch", False):
            a_refetch_strict = menu.addAction(
                make_menu_icon("refresh"), _tr("重新获取（只认当前歌手）"))
            a_refetch_strict.triggered.connect(
                lambda: self._refresh_lyrics(strict_artist=True))
        menu.addSeparator()

        m_style = menu.addMenu(_tr("样式"))
        for key, name in STYLE_NAMES.items():
            a = m_style.addAction(_tr(name))
            a.setCheckable(True)
            a.setChecked(self.style_mode == key)
            a.triggered.connect(lambda _=False, k=key: self.set_style_mode(k))

        m_dm = menu.addMenu(_tr("显示模式"))
        for name, key in ((_tr("常驻桌面"), "desktop"), (_tr("置顶悬浮"), "topmost")):
            a = m_dm.addAction(name)
            a.setCheckable(True)
            a.setChecked(self.display_mode == key)
            a.triggered.connect(lambda _=False, k=key: self.set_display_mode(k))

        m_off = menu.addMenu(_tr("歌词偏移（当前 %+.1fs）") % self.offset)
        a_early = m_off.addAction(_tr("提前 0.5 秒"))
        a_early.triggered.connect(lambda: self.set_offset(self.offset + 0.5))
        a_late = m_off.addAction(_tr("延后 0.5 秒"))
        a_late.triggered.connect(lambda: self.set_offset(self.offset - 0.5))
        a_zero = m_off.addAction(_tr("偏移归零"))
        a_zero.triggered.connect(lambda: self.set_offset(0.0))
        m_off.addSeparator()
        # 单曲偏移：把当前偏移记到这首歌，以后播它自动套回来（不影响别的歌）。
        a_keep = m_off.addAction(
            _tr("把当前偏移记到本曲") if abs(self.song_offset) < 0.05
            else _tr("更新本曲偏移（当前 %+.1fs）") % self.song_offset)
        a_keep.triggered.connect(self.remember_song_offset)
        a_forget = m_off.addAction(_tr("清除本曲偏移"))
        a_forget.setEnabled(abs(self.song_offset) >= 0.05)
        a_forget.triggered.connect(self.clear_song_offset)
        m_float = menu.addMenu(_tr("悬浮窗"))
        self._toggle_action(m_float, _tr("显示专辑封面"), self.show_cover, self.set_show_cover)
        self._toggle_action(m_float, _tr("显示翻译 / 音译"), self.show_trans, self.set_show_trans)
        self._toggle_action(m_float, _tr("显示罗马音（日韩歌）"), self.show_roma, self.set_show_roma)
        m_float.addSeparator()
        self._toggle_action(m_float, _tr("歌词繁体→简体"), self.lyric_t2s,
                            lambda on: self.set_lyric_conv("t2s", on))
        self._toggle_action(m_float, _tr("歌词简体→繁体"), self.lyric_s2t,
                            lambda on: self.set_lyric_conv("s2t", on))
        m_float.addSeparator()
        self._toggle_action(m_float, _tr("显示进度时间"), self.show_time, self.set_show_time)
        self._toggle_action(m_float, _tr("氛围光晕"), self.glow, self.set_glow)
        self._toggle_action(m_float, _tr("暂停自动淡出"), self.pause_fade, self.set_pause_fade)
        self._toggle_action(m_float, _tr("鼠标点击穿透"), self.click_through, self.set_click_through)
        self._toggle_action(m_float, _tr("锁定位置（禁止拖动）"), self.locked, self.set_locked)
        m_float.addSeparator()
        act_clear = m_float.addAction(_tr("清空歌词缓存"))
        act_clear.triggered.connect(self._clear_cache)

        # 摆放位置（借鉴 FluentFlyout 的浮层位置定制）
        self._build_pos_menu(menu)
        menu.addSeparator()
        act_quit = menu.addAction(make_menu_icon("quit"), _tr("退出"))
        act_quit.triggered.connect(self._quit)
        # 右键菜单每次弹出重建，但**必须套皮肤**：不套就是系统原生白底菜单，
        # 和整套深色 UI 直接打架。子菜单（样式/显示模式/摆放位置…）会继承这份样式表。
        menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        return menu

    def _show_menu(self, global_pos):
        self._build_context_menu().exec(global_pos)
