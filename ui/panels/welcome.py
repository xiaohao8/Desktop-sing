# -*- coding: utf-8 -*-
"""首次运行欢迎对话框。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton, QHBoxLayout

from lyrics import DEFAULT_ACCENT1, DEFAULT_ACCENT2
from ui.chrome import make_app_icon


class WelcomeDialog(QDialog):
    """首次运行（无配置文件）时弹出的欢迎窗。

    为什么需要它：普通启动会打开播放器主窗口，但登录自启或迷你模式只显示
    桌面歌词条。商店审核 10.1.2.10 曾把静态待机卡误判为「启动后无限加载」；
    首启给一个明确的交互说明，既是新手引导，也是「应用已就绪」的信号。
    中英双语：商店审核员多为英文读者。
    """

    def __init__(self, overlay):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self._ov = overlay
        self.setWindowTitle("桌面歌词 · Desktop-sing")
        self.setWindowIcon(make_app_icon())
        if self.windowFlags() & Qt.Widget:
            self.setMinimumWidth(0)
        else:
            self.setMinimumWidth(520)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 22, 24, 20)
        v.setSpacing(12)

        title = QLabel("桌面歌词已就绪 · Ready")
        title.setObjectName("wdtitle")
        v.addWidget(title)

        body = QLabel(
            "普通启动会打开播放器主窗口：左侧是最近播放与功能导航，右侧是歌词舞台。\n"
            "桌面歌词条保留为迷你模式，可从标题栏或系统托盘切换。\n"
            "A normal launch opens the player window with recent tracks and navigation\n"
            "on the left and the lyric stage on the right. The desktop lyric bar remains\n"
            "available as mini mode from the title bar or system tray.\n\n"
            "用任意接入系统媒体控制（SMTC）的播放器放一首歌，歌词会自动出现；\n"
            "歌词需要联网获取。例如：系统自带「媒体播放器」、QQ音乐、网易云音乐。\n"
            "Play a song in any player that supports Windows system media controls\n"
            "(SMTC) — lyrics appear automatically (internet required for fetching).\n\n"
            "右键托盘图标打开设置；全局快捷键默认关闭，可在设置里开启。\n"
            "Right-click the tray icon for Settings. Global hotkeys are off by default.")
        body.setObjectName("wdbody")
        body.setWordWrap(True)
        v.addWidget(body)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addStretch(1)
        ghost = QPushButton("开始使用 · Got it")
        ghost.setObjectName("wdghost")
        ghost.setCursor(Qt.PointingHandCursor)
        ghost.clicked.connect(self.reject)
        btns.addWidget(ghost)
        go = QPushButton("打开设置 · Settings")
        go.setObjectName("wdgo")
        go.setCursor(Qt.PointingHandCursor)
        go.clicked.connect(self.accept)
        btns.addWidget(go)
        v.addLayout(btns)

        theme_getter = getattr(overlay, "_current_theme", None)
        theme = None
        if callable(theme_getter):
            try:
                theme = theme_getter()
            except Exception:
                theme = None
        if theme is not None:
            try:
                from ui_theme import build_qss
                self.setStyleSheet(build_qss(theme, "overlay"))
                return
            except Exception:
                pass
        self.setStyleSheet(
            "QDialog{background:#14171f;}"
            "QLabel#wdtitle{color:#f2f6fb;font-size:17px;font-weight:600;}"
            "QLabel#wdbody{color:#b8c4d4;font-size:12.5px;line-height:1.5;}"
            "QPushButton#wdgo{background:%s;color:#0d1017;"
            "border:1px solid rgba(255,255,255,42);"
            "border-radius:12px;padding:8px 18px;font-weight:600;}"
            "QPushButton#wdgo:hover{background:%s;}"
            "QPushButton#wdghost{background:rgba(255,255,255,8);color:#9fb0c3;"
            "border:1px solid rgba(255,255,255,20);border-top-color:rgba(255,255,255,40);"
            "border-radius:12px;padding:8px 16px;}"
            "QPushButton#wdghost:hover{color:#e6ecf5;border-color:rgba(255,255,255,34);}"
            % (DEFAULT_ACCENT1, DEFAULT_ACCENT2))
