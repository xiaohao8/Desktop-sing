# -*- coding: utf-8 -*-
"""绘制耗时统计（DS_PAINT_STATS=1 时启用）。

为什么要它：主窗口在「正在播放」页会把心跳提到 16ms，整窗每秒重绘 60 次。
只看总 CPU 分不出是哪个控件在画：歌词舞台、玻璃播放条、均衡器都可能吃掉
一整个核。这里给项目里所有 Python 定义的 paintEvent 计时，每 60 秒按
「累计耗时」排出前几名，直接告诉我们要优化谁。

只做诊断，默认关闭（启动时读环境变量），对正常帧率的影响可以忽略：
每次 paint 只多两次 perf_counter 调用。
"""
from __future__ import annotations

import importlib
import time

_MODULES = (
    "lyrics_view", "ui.glass_bar", "ui.player_shell", "ui.leibox_widgets",
    "ui.leibox", "ui.playlist_page", "ui.widgets", "ui_glass",
    "ui.cover_wall", "ui.stage", "ui.overlay_paint", "ui.saver", "ui.chrome",
    "ui.profile_page", "ui.winframe",
)

_stats: dict[str, list] = {}
_keep = []


def _wrap(cls) -> None:
    orig = cls.__dict__.get("paintEvent")
    if orig is None or getattr(orig, "_ds_timed", False):
        return
    key = "%s.%s" % (cls.__module__.split(".")[-1], cls.__name__)

    def timed(self, ev):
        t = time.perf_counter()
        try:
            orig(self, ev)
        finally:
            d = (time.perf_counter() - t) * 1000.0
            row = _stats.get(key)
            if row is None:
                row = _stats[key] = [0, 0.0, 0.0]
            row[0] += 1
            row[1] += d
            if d > row[2]:
                row[2] = d

    timed._ds_timed = True
    cls.paintEvent = timed


def _flush(logger) -> None:
    if not _stats:
        return
    rows = sorted(_stats.items(), key=lambda kv: kv[1][1], reverse=True)[:6]
    parts = []
    for name, (frames, total, peak) in rows:
        parts.append("%s %.1fs/%d帧(均%.1f 峰%.1fms)" % (
            name, total / 1000.0, frames, total / max(1, frames), peak))
    try:
        logger("绘制统计: " + " | ".join(parts))
    finally:
        _stats.clear()


def install(logger) -> None:
    from PySide6.QtCore import QTimer

    for mod_name in _MODULES:
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        for obj in list(vars(mod).values()):
            if (isinstance(obj, type) and obj.__module__ == mod.__name__
                    and "paintEvent" in obj.__dict__):
                _wrap(obj)
    timer = QTimer()
    timer.setInterval(60000)
    timer.timeout.connect(lambda: _flush(logger))
    timer.start()
    _keep.append(timer)
    logger("绘制统计已启用（60 秒一报）")
