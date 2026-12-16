# -*- coding: utf-8 -*-
"""窗口几何、摆放位置与显示模式（``OverlayWindowMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第七刀）：位置预设的换算、
存取与夹回工作区，常驻桌面/置顶悬浮的窗口标志切换，全屏自动隐藏的巡检，
以及截屏隐藏与点击穿透。

边界：只做「窗口自己」的事——不读歌词、不碰会话、不写托盘。setter 与事件处理器
留在入口当薄胶水，调用这里的公开方法；因此不会和 overlay_settings 互相嵌套。
"""

from __future__ import annotations

import ctypes
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QAction
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import media.capture as _capture
import media.fullscreen as _fullscreen
from app.config import save_config
from i18n import _tr
from ui.lyric_geometry import (POS_FREE, POSITION_MARGIN, POSITION_PRESET_NAMES,
                               POSITION_PRESETS)


class OverlayWindowMixin:
    """窗口几何与显示模式。宿主需提供 ``self.cfg`` / ``self.tray`` 等实例属性。"""

    def _preset_point(self, key: str):
        """按预设算出窗口左上角坐标（相对屏幕安全区，任务栏/分辨率变了也贴得住）

        ⚠️ 用 self.screen() 而不是 primaryScreen()：多显示器下窗口当前在哪块屏，
        预设就该在哪块屏上算。
        旧实现写死 primaryScreen，导致用户在副屏用贴边/居中预设时，窗口会被
        move 回主屏（「自己跳回主屏」）；而 _current_position_key() 又按主屏坐标
        反查，副屏上的位置恒判为 free → 用户拖到副屏后位置也存不住语义。
        窗口未 show() 时 self.screen() 可能为 None，此时退到「鼠标所在屏」再退主屏。
        """
        scr = self.screen()
        if scr is None:
            scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        w, h, m = self.width(), self.height(), POSITION_MARGIN
        if key == "top":
            return g.x() + (g.width() - w) // 2, g.y() + m
        if key == "center":
            return g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2
        if key == "top_left":
            return g.x() + m, g.y() + m
        if key == "top_right":
            return g.x() + g.width() - w - m, g.y() + m
        if key == "bottom_left":
            return g.x() + m, g.y() + g.height() - h - m
        if key == "bottom_right":
            return g.x() + g.width() - w - m, g.y() + g.height() - h - m
        return g.x() + (g.width() - w) // 2, g.y() + g.height() - h - m   # bottom

    def _apply_position_preset(self, key: str):
        """套用一个位置预设（借鉴 FluentFlyout 的浮层位置定制）"""
        if key not in POSITION_PRESET_NAMES:
            return
        self.pos_preset = key
        self.move(*self._preset_point(key))
        self._restore_position_done = True
        self._save_position()

    def _current_position_key(self) -> str:
        """当前窗口位置对应哪个预设；对不上就是 free（用户自己拖的）"""
        p = self.pos()
        for key, _name in POSITION_PRESETS:
            x, y = self._preset_point(key)
            if abs(p.x() - x) <= 4 and abs(p.y() - y) <= 4:
                return key
        return POS_FREE

    def _restore_position(self):
        preset = self.cfg.get("pos_preset")
        if preset in POSITION_PRESET_NAMES:      # 预设位置优先：跟着当前屏幕重新算
            self.pos_preset = preset
            self.move(*self._preset_point(preset))
            return True
        self.pos_preset = POS_FREE
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if isinstance(x, int) and isinstance(y, int):
            self.move(x, y)
            self._clamp_into_screen()            # 换显示器/分辨率后存的坐标可能在屏幕外
            return True
        return False

    def _place_default_if_needed(self):
        if self._restore_position_done:
            return
        self.pos_preset = "bottom"
        self.move(*self._preset_point("bottom"))
        self._restore_position_done = True

    def _save_position(self):
        self.cfg.update(x=self.x(), y=self.y(), click_through=self.click_through,
                        show_cover=self.show_cover, style=self.style_mode,
                        display_mode=self.display_mode, font_scale=self.font_scale,
                        font_family=self.font_family, opacity=self.opacity,
                        offset=self.offset, anim_style=self.anim_style,
                        show_trans=self.show_trans, glow=self.glow,
                        pause_fade=self.pause_fade, show_time=self.show_time,
                        locked=self.locked, hotkeys=self.hotkeys_on,
                        keepalive=self.keepalive, idle_saver=self.idle_saver,
                        idle_min=self.idle_min, saver_idle_only=self.saver_idle_only,
                        saver_style=self.saver_style, pos_preset=self.pos_preset,
                        color_mode=self.color_mode, color_theme=self.color_theme,
                        hide_fullscreen=self.hide_fullscreen,
                        hide_from_capture=self.hide_from_capture,
                        listen_stats=bool(self.cfg.get("listen_stats", True)),
                        open_player_on_start=bool(
                            self.cfg.get("open_player_on_start", True)))
        save_config(self.cfg)

    # ---------------- 显示模式：常驻桌面 / 置顶悬浮 ----------------

    def _apply_display_mode(self):
        # setWindowFlag 会隐式隐藏窗口，必须先记录可见状态再恢复，否则切换后直接消失
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.display_mode == "topmost")
        if was_visible:
            self.show()

    def _toggle_display_mode(self):
        self.display_mode = "topmost" if self.display_mode == "desktop" else "desktop"
        self._apply_display_mode()
        self._save_position()
        self._notify(_tr("桌面歌词"),
                              "已切换为：%s" % (_tr("置顶悬浮（覆盖窗口）") if self.display_mode == "topmost"
                                              else _tr("常驻桌面（不遮挡窗口）")),
                              QSystemTrayIcon.Information, 1500)

    def _assert_zorder(self):
        """常驻桌面模式：把窗口压到其它普通窗口之下（仍在壁纸/图标之上）"""
        if self.display_mode != "desktop" or not self.isVisible():
            return
        try:
            if self.isMinimized():
                self.setWindowState(Qt.WindowNoState)
            hwnd = int(self.winId())
            HWND_BOTTOM, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 1, 0x1, 0x2, 0x10
            ctypes.windll.user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                                              SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        except Exception:
            pass

    def _fs_fullscreen_now(self) -> bool:
        try:
            return bool(_fullscreen.foreground_fullscreen(
                os.getpid(), int(self.winId())))
        except Exception:
            return False

    def _poll_fullscreen_hide(self):
        """低频巡检：进了全屏就藏，退了就回来；用户手动覆盖优先。"""
        if not self.hide_fullscreen:
            return
        fg = self._fs_fullscreen_now()
        if self._fs_suppress:
            if not fg:
                self._fs_suppress = False
            return
        if fg:
            if self.isVisible():
                self._fs_hidden = True
                self.hide()
        elif self._fs_hidden:
            self._fs_hidden = False
            self.show()


    def _apply_capture_affinity(self) -> bool:
        """把当前窗口的截屏可见性同步给系统；关闭时总是尝试清除。"""
        try:
            hwnd = int(self.winId())
        except Exception:
            return False
        if not getattr(self, "hide_from_capture", False):
            _capture.set_capture_hidden(hwnd, False)
            return True
        return _capture.set_capture_hidden(hwnd, True)



    def _apply_click_through(self):
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowTransparentForInput, self.click_through)
        if was_visible:
            self.show()

    def _reset_position(self):
        self.cfg.pop("x", None)
        self.cfg.pop("y", None)
        self._restore_position_done = False
        self._place_default_if_needed()
        self._save_position()

    def _set_pos_free(self):
        """标记为自由摆放：只记住当前坐标，不再跟着预设走"""
        self.pos_preset = POS_FREE
        self._save_position()

    def _build_pos_menu(self, parent, track: bool = False):
        """「摆放位置」子菜单（借鉴 FluentFlyout 的可定制浮层位置）

        选中项按当前窗口位置反查，所以手动拖过之后会自动落到"自由摆放"上。
        track=True 时把 action 存起来，供托盘菜单弹出前刷新勾选（右键菜单每次重建，不用存）。
        """
        m = parent.addMenu(_tr("摆放位置"))
        cur = self._current_position_key()
        seen = {}
        for key, name in POSITION_PRESETS:
            a = QAction(_tr(name), m)
            a.setCheckable(True)
            a.setChecked(key == cur)
            a.triggered.connect(lambda _checked=False, k=key: self._apply_position_preset(k))
            m.addAction(a)
            seen[key] = a
        m.addSeparator()
        a_free = QAction(_tr("自由摆放（记住当前位置）"), m)
        a_free.setCheckable(True)
        a_free.setChecked(cur == POS_FREE)
        a_free.triggered.connect(self._set_pos_free)
        m.addAction(a_free)
        m.addSeparator()
        a_reset = QAction(_tr("重置为默认位置"), m)
        a_reset.triggered.connect(self._reset_position)
        m.addAction(a_reset)
        if track:
            self._pos_actions = seen
            self._a_pos_free = a_free
        return m

    def _clamp_into_screen(self):
        """把窗口整个夹回所在屏幕的工作区（availableGeometry，去掉任务栏）。

        用户实测：自由摆放的窗口停在屏幕边缘外时，卡片被屏幕裁掉一块；悬停
        为控制条加高的那 48px 又朝屏幕外侧长，胶囊整行落到屏幕外"出不来"。
        任何尺寸变化 / 拖拽 / 显示 / 恢复配置后都调它，保证窗口永远完整可见。
        """
        scr = self.screen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        w, h = self.width(), self.height()
        nx = min(max(self.x(), avail.left()),
                 max(avail.left(), avail.right() - w + 1))
        ny = min(max(self.y(), avail.top()),
                 max(avail.top(), avail.bottom() - h + 1))
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)
