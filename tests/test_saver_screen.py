# -*- coding: utf-8 -*-
"""屏保选屏：多显示器下必须跟随歌词条，其次鼠标，最后主屏。

旧实现写死 primaryScreen：副屏看歌词的用户按屏保，黑的是主屏、副屏不动。
"""
from ui import saver


def _fake_qt(monkeypatch, mouse_screen, primary):
    class _Screen:
        def __init__(self, name):
            self.name = name

        def geometry(self):
            return self.name

    mouse, prim = _Screen("mouse"), _Screen(primary)
    calls = {"screenAt": 0}

    class _App:
        @staticmethod
        def screenAt(_pos):
            calls["screenAt"] += 1
            return mouse

        @staticmethod
        def primaryScreen():
            return prim

    monkeypatch.setattr(saver, "QApplication", _App)
    monkeypatch.setattr(saver, "QCursor", type("C", (), {"pos": staticmethod(lambda: 0)}))
    return mouse, prim, calls


def test_saver_follows_visible_overlay(monkeypatch):
    mouse, prim, _calls = _fake_qt(monkeypatch, "mouse", "primary")

    class _Overlay:
        def isVisible(self):
            return True

        def screen(self):
            return "secondary"

    assert saver.pick_screen(_Overlay()) == "secondary"


def test_saver_falls_back_to_mouse_screen_when_overlay_hidden(monkeypatch):
    _mouse, _prim, calls = _fake_qt(monkeypatch, "mouse", "primary")

    class _Overlay:
        def isVisible(self):
            return False

        def screen(self):
            raise AssertionError("隐藏窗口不该被采信")

    assert saver.pick_screen(_Overlay()) is _mouse
    assert calls["screenAt"] == 1


def test_saver_falls_back_to_primary_when_no_mouse_screen(monkeypatch):
    mouse, prim, _calls = _fake_qt(monkeypatch, "mouse", "primary")
    monkeypatch.setattr(saver.QApplication, "screenAt", staticmethod(lambda _p: None))
    assert saver.pick_screen(None) == prim


def test_saver_returns_none_when_no_screen(monkeypatch):
    monkeypatch.setattr(saver, "QApplication",
                        type("A", (), {"screenAt": staticmethod(lambda _p: None),
                                       "primaryScreen": staticmethod(lambda: None)}))
    assert saver.pick_screen(None) is None

