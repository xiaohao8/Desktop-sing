# -*- coding: utf-8 -*-
"""全屏自动隐藏：纯判据 + 巡检状态机（不打桩 Win32 调用）。"""
import media.fullscreen as fs
from lyrics_overlay import LyricOverlay


def test_covers_monitor_exact_and_tolerance():
    assert fs.covers_monitor((0, 0, 1920, 1080), (0, 0, 1920, 1080))
    assert fs.covers_monitor((-2, -2, 1922, 1082), (0, 0, 1920, 1080))
    assert fs.covers_monitor((0, 0, 1919, 1079), (0, 0, 1920, 1080))


def test_covers_monitor_rejects_maximized_and_shifted():
    # 普通最大化只盖工作区（底部让出任务栏），不能算全屏
    assert not fs.covers_monitor((0, 0, 1920, 1040), (0, 0, 1920, 1080))
    assert not fs.covers_monitor((0, 50, 1920, 1080), (0, 0, 1920, 1080))
    assert not fs.covers_monitor((60, 0, 1980, 1080), (0, 0, 1920, 1080))
    assert not fs.covers_monitor(None, (0, 0, 1920, 1080))
    assert not fs.covers_monitor((0, 0), (0, 0, 1920, 1080))


def test_desktop_classes_are_excluded():
    for name in ("Progman", "WorkerW", "Shell_TrayWnd",
                 "Shell_SecondaryTrayWnd", "DV2ControlHost"):
        assert fs.is_desktop_class(name)
    for name in ("Chrome_WidgetWin_1", "Valve001", "", None):
        assert not fs.is_desktop_class(name)


class _Stub:
    """只承载 _poll_fullscreen_hide 用到的状态。"""

    def __init__(self, fg=False, visible=True):
        self.hide_fullscreen = True
        self._fs_hidden = False
        self._fs_suppress = False
        self._fg = fg
        self.visible = visible

    def _fs_fullscreen_now(self):
        return self._fg

    def isVisible(self):
        return self.visible

    def hide(self):
        self.visible = False

    def show(self):
        self.visible = True


def _poll(stub):
    LyricOverlay._poll_fullscreen_hide(stub)


def test_fullscreen_hides_then_restores():
    s = _Stub(fg=True)
    _poll(s)
    assert s.visible is False and s._fs_hidden is True
    s._fg = False
    _poll(s)
    assert s.visible is True and s._fs_hidden is False


def test_manual_show_inside_fullscreen_is_respected():
    s = _Stub(fg=True)
    _poll(s)
    s.visible = True          # 用户在全屏里手动调出
    s._fs_hidden = False
    s._fs_suppress = True
    _poll(s)
    assert s.visible is True
    s._fg = False
    _poll(s)
    assert s._fs_suppress is False and s.visible is True


def test_manually_hidden_lyrics_stay_hidden_after_exit():
    s = _Stub(fg=False, visible=False)
    _poll(s)
    s._fg = True
    _poll(s)
    assert s.visible is False and s._fs_hidden is False
    s._fg = False
    _poll(s)
    assert s.visible is False


def test_feature_off_does_nothing():
    s = _Stub(fg=True, visible=False)
    s.hide_fullscreen = False
    _poll(s)
    assert s.visible is False and s._fs_hidden is False
