# -*- coding: utf-8 -*-
"""pytest 全局前置：测试不得写进用户日志/不得依赖显示器。

2026-12-13 实测：跑 `python -m pytest` 时 `test_netease_log.py` 故意制造
`LogReadError("stat", OSError("boom"))`，事件源把它写进
`%APPDATA%\\Desktop-sing\\desktop-lyrics.log`，用户日志里出现一串
「elog 读取失败 … stat: OSError: boom」。真实例正开着时这些行和真故障混在
一起，排查时几乎没法分辨。`app.env.log_path()` 早就支持 `DS_LOG_FILE`，
这里在收集测试前统一指到临时文件即可。
"""
import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "DS_LOG_FILE",
    os.path.join(tempfile.gettempdir(), "desktop-lyrics-pytest.log"),
)
