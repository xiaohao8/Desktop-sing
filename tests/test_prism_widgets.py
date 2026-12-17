# -*- coding: utf-8 -*-
"""PRISM 原生组件测试：空态、Toast 队列与动效常开。"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ui_theme as T
from ui import leibox
import ui.leibox_widgets as W


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_empty_state_constructs_and_sets_theme():
    _app()
    empty = W.EmptyState(title="还没有数据", description="去导入一个歌单", action_text="导入")
    empty.set_theme(T.THEMES["ink"]["dark"])
    assert empty._title_label.text() == "还没有数据"
    assert empty._desc_label.text() == "去导入一个歌单"
    empty.set_text("空", "")
    assert empty._desc_label.isVisible() is False


def test_toast_stack_queues_messages():
    _app()
    from PySide6.QtWidgets import QWidget
    host = QWidget()
    host.resize(480, 320)
    stack = W.ToastStack(host)
    stack.push("第一条")
    stack.push("第二条")
    assert stack._active is not None
    assert len(stack._queue) == 1
    assert stack._active._text == "第一条"


def test_leibox_motion_is_always_on():
    leibox.set_reduce_motion(True)
    assert leibox.reduce_motion() is False
    leibox.set_reduce_motion(False)
    assert leibox.reduce_motion() is False


def test_star_slider_motion_duration_uses_token():
    """StarSlider 动效时长应约 220ms（PRISM 参考参数）。"""
    _app()
    slider = W.StarSlider()
    duration = slider._anim.duration() if hasattr(slider, "_anim") else None
    assert duration in (200, 220, 240), duration
