# -*- coding: utf-8 -*-
"""设置与外观开关（``OverlaySettingsMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第四刀）：设置页与托盘菜单
调的每一个 setter、配色模式与主题换肤、以及托盘上的快捷开关。

这一层是「配置写入 + 局部刷新」的边界：只动 ``self.cfg`` 与窗口自身状态，
歌词抓取/播放会话分别由 overlay_lyrics / overlay_session 负责。
"""

from __future__ import annotations

import traceback

import ui_theme
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSystemTrayIcon

import media.song_offset as _song_offset
from app.config import save_config
from app.env import log
from app.win_process import (autostart_enabled, set_autostart, spawn_supervisor,
                             stop_supervisor)
from i18n import UI_LANGS, _tr, set_ui_lang  # noqa: F401
from lyrics import extract_accent, to_simplified, to_traditional
from media import OFFSET_LIMIT
from ui.chrome import menu_qss
from ui.lyric_geometry import ANIM_STYLES, STYLE_NAMES, pill_bg_color
from ui_theme import OVERLAY_COLOR_THEMES as COLOR_THEMES  # noqa: F401
from ui_theme import OVERLAY_COLOR_THEME_MAP as COLOR_THEME_MAP  # noqa: F401


class OverlaySettingsMixin:
    """配置写入与外观开关。宿主需提供 ``self.cfg`` / ``self.accent`` 等实例属性。"""

    def set_hide_fullscreen(self, on: bool):
        self.hide_fullscreen = bool(on)
        if self.hide_fullscreen:
            self._fs_timer.start()
            self._poll_fullscreen_hide()      # 勾上就立刻生效，不等下一个 tick
        else:
            self._fs_timer.stop()
            self._fs_suppress = False
            if self._fs_hidden:
                self._fs_hidden = False
                self.show()
        self._save_position()


    def set_hide_from_capture(self, on: bool) -> bool:
        """截屏/录屏时隐藏歌词；系统不支持就回滚，不留下假开关。"""
        self.hide_from_capture = bool(on)
        ok = self._apply_capture_affinity()
        if self.hide_from_capture and not ok:
            self.hide_from_capture = False
            self._apply_capture_affinity()
            self._notify(_tr("截屏隐藏"),
                         _tr("当前系统不支持隐藏截图（需 Windows 10 2004 或更新）"))
            self._sync_tray_menu()
            return False
        self._save_position()
        return True


    def set_font_scale(self, v: float):
        self.font_scale = min(2.0, max(0.5, v))
        self._fit_cache.clear()
        self._save_position()
        self._relayout()


    def set_font_family(self, name: str):
        self.font_family = name or ""
        self._fit_cache.clear()      # 字体族变了，旧度量全部作废
        self._save_position()
        self._relayout()


    def set_opacity(self, v: float):
        self.opacity = min(1.0, max(0.3, v))
        self._apply_pause_opacity(anim=False)
        self._save_position()


    def set_offset(self, v: float):
        self.offset = min(OFFSET_LIMIT, max(-OFFSET_LIMIT, v))
        self._save_position()


    def remember_song_offset(self):
        """把「全局偏移」转存成「本曲偏移」。

        总偏移保持不变，但从此只对这一首生效 —— 换歌不会再被上一首的调整
        带偏。全局偏移同时归零，避免两处叠加成两倍。
        """
        song = self.song or {}
        if not song.get("title"):
            return
        dur = self.duration or song.get("duration")
        total = self.offset + self.song_offset
        if abs(total) < 0.05:
            self.clear_song_offset()
            return
        if not _song_offset.put(song, dur, total):
            self._notify(_tr("单曲偏移"), _tr("保存失败，检查磁盘权限"))
            return
        self.song_offset = total
        self.offset = 0.0
        self._save_position()
        self._notify(_tr("单曲偏移"),
                     _tr("%s：已记住 %+.1fs") % (song.get("title"), total))
        self.update()


    def clear_song_offset(self):
        song = self.song or {}
        if song.get("title"):
            _song_offset.clear(song, self.duration or song.get("duration"))
        self.song_offset = 0.0
        self.update()


    def set_anim_style(self, key: str):
        if key in ANIM_STYLES:
            self.anim_style = key
            self._line_t = 1.0
            self._save_position()
            self.update()


    def set_style_mode(self, mode: str):
        if mode in STYLE_NAMES and mode != self.style_mode:
            self.style_mode = mode
            self.cfg["ui_style_user_picked"] = True   # 用户主动选的样式，之后不再被默认迁移覆盖
            self._apply_shadow()
            # 切换主题后文字度量 / 可用宽度会变，旧缓存会让高亮错位或「只亮前几个字」；
            # 同时复位切行动画，避免上一行的入场动画卡在 0（整行透明 = 看似冻结）
            self._spans_cache.clear()
            self._line_t = 1.0
            if self.cur_idx >= 0 and self.lines:
                self._line_anim.stop()
                self._line_anim.start()
            self._save_position()
            self._relayout()
            self.update()


    def set_display_mode(self, mode: str):
        if mode in ("desktop", "topmost") and mode != self.display_mode:
            self.display_mode = mode
            self._apply_display_mode()
            self._save_position()


    def set_show_cover(self, on: bool):
        self.show_cover = bool(on)
        self._save_position()
        self._relayout()


    def set_click_through(self, on: bool):
        self.click_through = bool(on)
        self._apply_click_through()
        self._save_position()


    def set_show_trans(self, on: bool):
        self.show_trans = bool(on)
        self._trans_map = self._build_trans_map() if self.show_trans else {}
        self._save_position()
        self._relayout()


    def set_show_roma(self, on: bool):
        self.show_roma = bool(on)
        self._roma_map = self._build_roma_map()
        self._save_position()
        self._relayout()


    def set_ui_lang(self, lang: str):
        """界面语言切换：存配置 → 全局 _tr 换表 → 重建托盘菜单/设置面板。

        其余用户可见文本分三类自然刷新：右键菜单/消息框每次弹出重建、
        歌词占位文案每帧重算、常驻窗口（关于/更新/欢迎）重开即换新语言。
        """
        if lang not in UI_LANGS:
            lang = "auto"
        self.cfg["ui_lang"] = lang
        save_config(self.cfg)
        set_ui_lang(lang)
        self.retranslate_ui()
        self._notify(_tr("桌面歌词"), _tr("界面语言（立即生效）"),
                              QSystemTrayIcon.Information, 2600)


    def retranslate_ui(self):
        """语言切换后重建常驻 UI：托盘菜单重建 + 设置面板销毁待重建。"""
        old_menu = self.tray.contextMenu()
        self._build_tray()
        if old_menu is not None:
            old_menu.deleteLater()
        if self.panel is not None:
            try:
                self.panel.close()
                self.panel.deleteLater()
            except Exception:
                pass
            self.panel = None
        player = getattr(self, "main_player", None)
        if player is not None:
            try:
                player.retranslate_ui()
            except Exception:
                # 以前这里是静默 pass：某一页 retranslate 抛错，后面的页面
                # 就全部停在上一种语言（实测沉浸按钮切 en 后仍是中文）。
                log("player retranslate failed:\n" + traceback.format_exc())


    def set_lyric_conv(self, kind: str, on: bool):
        """繁简显示转换开关（t2s / s2t），两者互斥——开一个必关另一个。

        只影响显示层：缓存与 _lyric_raw 永远存原始文本，关闭/切换即还原。
        """
        if kind == "t2s":
            self.lyric_t2s = bool(on)
            if on:
                self.lyric_s2t = False
        else:
            self.lyric_s2t = bool(on)
            if on:
                self.lyric_t2s = False
        self._save_position()
        self._apply_lyric_conv()
        self._trans_map = self._build_trans_map()
        self._roma_map = self._build_roma_map()
        self._spans_cache.clear()
        self._reset_line_state()
        self._relayout()


    def _apply_lyric_conv(self):
        """按当前选项重算显示层文本（从 _lyric_raw 还原后再转换，幂等可逆）。"""
        raw = getattr(self, "_lyric_raw", None)
        if raw is None:
            return
        self.lines, self.words, self.trans, self.roma = raw
        if self.lyric_t2s == self.lyric_s2t:
            return
        conv = to_simplified if self.lyric_t2s else to_traditional
        self.lines = [[t, conv(txt)] for t, txt in self.lines]
        self.trans = [[t, conv(txt)] for t, txt in self.trans]
        self.roma = [[t, conv(txt)] for t, txt in self.roma]
        self.words = {i: [[t, d, conv(c)] for t, d, c in chunks]
                      for i, chunks in self.words.items()}


    def set_glow(self, on: bool):
        self.glow = bool(on)
        self._save_position()
        self.update()


    def set_pause_fade(self, on: bool):
        self.pause_fade = bool(on)
        self._apply_pause_opacity(anim=False)
        self._save_position()


    def set_show_time(self, on: bool):
        self.show_time = bool(on)
        self._save_position()
        self._relayout()


    def set_locked(self, on: bool):
        self.locked = bool(on)
        if self.locked:
            self._drag_offset = None
        self._save_position()
        self.update()


    def set_hotkeys(self, on: bool):
        self.hotkeys_on = bool(on)
        self._save_position()
        self._setup_hotkeys(notify=True)


    def set_keepalive(self, on: bool):
        self.keepalive = bool(on)
        self._save_position()
        if self.keepalive:
            spawn_supervisor()      # 拉起守护进程（已存在则是空操作）
        else:
            stop_supervisor()       # 写停机哨兵，守护进程自然退出


    def set_idle_saver(self, on: bool):
        self.idle_saver = bool(on)
        self._save_position()


    def set_idle_min(self, minutes: int):
        self.idle_min = min(60, max(3, int(minutes)))
        self._save_position()


    def set_saver_idle_only(self, on: bool):
        self.saver_idle_only = bool(on)
        self._save_position()


    def set_saver_style(self, key: str):
        if key in ("particle", "minimal", "bars", "orbits") and key != self.saver_style:
            self.saver_style = key
            self._save_position()
            # 切换即时生效：屏保若正显示则立刻按新风格重绘（不依赖下一帧定时器）
            if self.saver is not None:
                self.saver.update()
            # 同步托盘「风格」子菜单的单选勾选（QAction 自动 toggle 会多选，这里强制唯一）
            for k, a in getattr(self, "_saver_style_actions", {}).items():
                a.setChecked(k == key)


    def _resolve_accent(self):
        """按配色模式决定主副色：auto=封面取色 / fixed=固定主题色板（v2.0）。

        封面更新与设置面板的主题切换统一走这一个出口，保证 bg_color / 光晕 /
        面板 / 托盘菜单的联动只有一条路径，不会出现两处各改各的。
        """
        if self.color_mode == "fixed":
            t = COLOR_THEME_MAP.get(self.color_theme) or COLOR_THEMES[0]
            self.color_theme = t[0]
            self.accent1 = QColor(t[2])
            self.accent2 = QColor(t[3])
        else:
            self.accent1, self.accent2 = extract_accent(self.cover_pix)
        self.bg_color = pill_bg_color(self.accent1)
        self._apply_accent_ui()
        self._sync_color_menu()


    def _sync_color_menu(self):
        """托盘「配色主题」子菜单的勾选态跟随当前配色（托盘未建好时静默跳过）"""
        acts = getattr(self, "_color_actions", None)
        auto = getattr(self, "_color_auto_action", None)
        if not acts or auto is None:
            return
        fixed = self.color_mode == "fixed"
        auto.setChecked(not fixed)
        for tid, a in acts.items():
            a.setChecked(fixed and tid == self.color_theme)


    def set_color_mode(self, mode: str):
        """切换配色来源：auto（封面取色）/ fixed（固定主题）"""
        if mode in ("auto", "fixed") and mode != self.color_mode:
            self.color_mode = mode
            self._resolve_accent()
            self._save_position()


    def apply_color_theme(self, tid: str):
        """点选色板 = 想用这个颜色：直接切到固定主题模式并应用"""
        if tid not in COLOR_THEME_MAP:
            return
        self.color_mode = "fixed"
        self.color_theme = tid
        self._resolve_accent()
        self._save_position()


    def _apply_accent_ui(self):
        """封面主色变化后，同步面板与托盘菜单的配色"""
        if getattr(self, "panel", None) is not None:
            self.panel.set_content_accent(self.accent1)
        # The embedded settings page owns a second panel instance; without this
        # its switches/segments keep the previous accent after cover recoloring.
        player = getattr(self, "main_player", None)
        embedded = getattr(player, "settings_page", None)
        if embedded is not None and getattr(embedded, "panel", None) is not None:
            embedded.panel.set_content_accent(self.accent1)
        try:
            self._tray_menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        except Exception:
            pass


    def _setup_theme_manager(self):
        """Create the process-wide theme source before any window exists."""
        from shiboken6 import isValid

        manager = getattr(self, "theme_manager", None)
        if manager is not None and not isValid(manager):
            manager = None
        if manager is None:
            theme_id = str(self.cfg.get("theme_id") or "aurora")
            appearance = str(self.cfg.get("appearance") or "system")
            if theme_id not in ui_theme.THEMES:
                theme_id = "ink"
            if appearance not in ui_theme.APPEARANCES:
                appearance = "system"
            manager = ui_theme.ThemeManager(
                theme_id,
                appearance,
                self,
                reduce_motion=None,      # None = 跟随系统「减少动画」设置
            )
            manager.changed.connect(self._on_theme_changed)
            self.theme_manager = manager
        return manager


    def _on_theme_changed(self, theme):
        """Refresh chrome that exists without a player window."""
        try:
            self._tray_menu.setStyleSheet(menu_qss(self.accent1, theme))
        except Exception:
            pass
        panel = getattr(self, "panel", None)
        if panel is not None:
            try:
                panel.set_theme(theme)
            except (RuntimeError, AttributeError):
                pass


    def _current_theme(self):
        """Active ui_theme.Theme for chrome surfaces (menus/dialogs/panels).

        Returns None when no ThemeManager has been attached yet (very early
        startup); callers fall back to the classic dark literal QSS then.
        """
        manager = getattr(self, "theme_manager", None)
        if manager is None:
            return None
        try:
            return manager.current()
        except Exception:
            return None


    def _toggle_click_through(self):
        self.click_through = not self.click_through
        self._apply_click_through()
        self._save_position()


    def _toggle_cover(self):
        self.show_cover = not self.show_cover
        self._save_position()
        self._relayout()


    def _toggle_style(self):
        order = list(STYLE_NAMES.keys())
        self.style_mode = order[(order.index(self.style_mode) + 1) % len(order)]
        self._apply_shadow()
        self._save_position()
        self._relayout()


    def _toggle_autostart(self):
        on = not autostart_enabled()
        if set_autostart(on):
            self._notify(_tr("桌面歌词"), _tr("已开启开机自启") if on else _tr("已关闭开机自启"),
                                  QSystemTrayIcon.Information, 1500)


    def _toggle_lock(self):
        self.set_locked(not self.locked)
        self._notify(_tr("桌面歌词"), _tr("已开启位置锁定") if self.locked else _tr("已关闭位置锁定"),
                              QSystemTrayIcon.Information, 1200)
