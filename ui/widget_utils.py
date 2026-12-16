# -*- coding: utf-8 -*-
"""跨页共用的小工具：时间格式化与「淡入」出现动画。

原先这两段都写在 lyrics_view.py 里，歌单页搬进 ui/playlist_page.py 后
两边都要用，于是提到这里，避免互相 import 成环。
"""
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect

from ui import leibox


def format_clock(seconds: float) -> str:
    """把秒数写成 m:ss。"""
    sec = max(0, int(float(seconds or 0.0)))
    return "%d:%02d" % (sec // 60, sec % 60)


def soft_appear(widget, ms: int = 170, delay: int = 0):
    """让刚出现的控件淡入。

    加载态切到列表、骨架出现、取消键冒出来——这些原本都是硬 show()，
    屏幕上就是「啪」一下换掉，读起来像界面卡了一帧。淡入把变化交代清楚。
    Reduce Motion 下直接落到位；对象已销毁时静默跳过。
    """
    if widget is None:
        return
    if leibox.reduce_motion() or ms <= 0:
        return

    def _start():
        try:
            if not widget.isVisible():
                return
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", widget)
            anim.setDuration(ms)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)

            def _done():
                # 动画结束必须摘掉 effect：留着会让整个控件走离屏合成，
                # 阴影、滚动都变慢。
                try:
                    widget.setGraphicsEffect(None)
                except RuntimeError:
                    pass

            anim.finished.connect(_done)
            anim.finished.connect(anim.deleteLater)
            anim.start()
        except RuntimeError:
            pass

    if delay > 0:
        QTimer.singleShot(delay, _start)
    else:
        _start()
