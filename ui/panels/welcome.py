# -*- coding: utf-8 -*-
"""首次运行欢迎对话框。"""
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from lyrics import DEFAULT_ACCENT1, DEFAULT_ACCENT2
from ui import leibox
from ui.chrome import make_app_icon


class _RippleBackdrop(QWidget):
    """欢迎窗底：LeiBox ``glass-ripple-onboarding`` 的同心玻璃波纹。

    波纹只是「背景」，中心偏到右上角，避免压住正文。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme = None
        self._t = 0.0
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def start(self):
        # 「减少动态效果」下不跑：波纹只是氛围，不值得绕开无障碍设置。
        if leibox.reduce_motion():
            self.update()
            return
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        self._timer.stop()

    def _tick(self):
        self._t += 0.033
        self.update()

    def paintEvent(self, _e):
        theme = self._theme
        if theme is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        area = QRectF(w * 0.52, -h * 0.55, w * 0.96, h * 1.18)
        leibox.paint_glass_ripples(p, area, self._t, theme.accent_fill, alpha=0.95)
        p.end()


_WELCOME_QSS = """
QLabel#wdtitle { font-size: 20px; font-weight: 700; color: %(text)s;
                 font-family: "%(font)s"; }
/* 序号徽标：主色实底 + 反白数字。
   原来是 accent_soft 底 + accent 字，同色系互相压，深色下数字几乎看不见。 */
QLabel#wdnum { background: %(accent)s; color: %(on_accent)s; font-size: 13px;
               font-weight: 700; border-radius: 12px; min-width: 24px; max-width: 24px;
               min-height: 24px; max-height: 24px; padding: 0;
               font-family: "%(font)s"; }
QLabel#wdstep { color: %(text)s; font-size: 14px; font-weight: 600;
                font-family: "%(font)s"; }
QLabel#wdstepdesc { color: %(text2)s; font-size: 13px; font-family: "%(font)s"; }
QLabel#wdstepEn { color: %(muted)s; font-size: 12px; font-family: "%(font)s"; }
QPushButton#wdgo { background: %(accent)s; color: %(on_accent)s; border: 1px solid %(accent)s;
                   border-radius: 8px; padding: 0 18px; min-height: 34px; font-weight: 700;
                   font-family: "%(font)s"; font-size: 13px; }
QPushButton#wdgo:hover { background: %(accent)s; }
QPushButton#wdghost { background: %(surface)s; color: %(text)s;
                       border: 1px solid %(muted)s; border-radius: 8px; padding: 0 16px;
                       min-height: 34px; font-weight: 600; font-family: "%(font)s";
                       font-size: 13px; }
QPushButton#wdghost:hover { background: %(accent_soft)s; }
"""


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
        # 内容放进波纹底，对话框本身只负责窗口外观。
        self._bg = _RippleBackdrop(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._bg)
        v = QVBoxLayout(self._bg)
        v.setContentsMargins(28, 26, 28, 22)
        v.setSpacing(16)

        title = QLabel("桌面歌词已就绪 · Ready")
        title.setObjectName("wdtitle")
        v.addWidget(title)

        # 三步引导：每步「序号 + 中文一句 + 英文一句」，比一整段中英混排更容易扫读。
        steps = (
            ("打开播放器 · Open the player",
             "普通启动会打开播放器主窗口：左侧导航，右侧歌词舞台。桌面歌词条可随时从标题栏或托盘切回迷你模式。",
             "A normal launch opens the player window: navigation on the left, lyric "
             "stage on the right. The desktop lyric bar stays available as mini mode."),
            ("播放任意歌曲 · Play any song",
             "用接入 Windows 系统媒体控制的播放器放歌（系统「媒体播放器」、QQ 音乐、网易云音乐等），歌词会自动出现；获取歌词需要联网。",
             "Play a song in any player that supports Windows system media controls "
             "(SMTC). Lyrics appear automatically; internet is required to fetch them."),
            ("按需调整 · Make it yours",
             "右键托盘图标打开设置；全局快捷键默认关闭，可在设置里开启。",
             "Right-click the tray icon for Settings. Global hotkeys are off by default "
             "and can be enabled there."),
        )
        for i, (zh, zh2, en) in enumerate(steps, 1):
            row = QHBoxLayout()
            row.setSpacing(14)
            num = QLabel(str(i))
            num.setObjectName("wdnum")
            num.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
            row.addWidget(num, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(3)
            head = QLabel(zh)
            head.setObjectName("wdstep")
            head.setWordWrap(True)
            col.addWidget(head)
            desc = QLabel(zh2)
            desc.setObjectName("wdstepdesc")
            desc.setWordWrap(True)
            col.addWidget(desc)
            en_lab = QLabel(en)
            en_lab.setObjectName("wdstepEn")
            en_lab.setWordWrap(True)
            col.addWidget(en_lab)
            row.addLayout(col, 1)
            v.addLayout(row)

        v.addStretch(1)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        go = QPushButton("打开设置 · Settings")
        go.setObjectName("wdghost")
        go.setCursor(Qt.PointingHandCursor)
        go.clicked.connect(self.accept)
        btns.addWidget(go)
        ghost = QPushButton("开始使用 · Got it")
        ghost.setObjectName("wdgo")
        ghost.setCursor(Qt.PointingHandCursor)
        ghost.clicked.connect(self.reject)
        btns.addWidget(ghost)
        v.addLayout(btns)
        self.setFixedWidth(640)
        self.adjustSize()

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
                self._bg.set_theme(theme)
                self.setStyleSheet(build_qss(theme, "overlay") + _WELCOME_QSS % {
                    "accent": theme.accent_fill, "accent_soft": theme.accent_soft,
                    "text": theme.text, "text2": theme.text_secondary,
                    "muted": theme.text_muted, "on_accent": theme.on_accent,
                    "surface": theme.surface_raised, "font": theme.font_text})
                return
            except Exception:
                pass
        self.setStyleSheet(
            "QDialog{background:#14171f;}" + _WELCOME_QSS % {
                "accent": DEFAULT_ACCENT1, "accent_soft": "#2a2f3a", "text": "#f2f6fb",
                "text2": "#c6cfdc", "muted": "#8d99aa", "on_accent": "#0d1017",
                "surface": "#1b202a", "font": "Microsoft YaHei UI"} +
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

    # 波纹只有在窗真的显示时才走定时器，避免后台常驻唤醒。
    def showEvent(self, e):
        super().showEvent(e)
        bg = getattr(self, "_bg", None)
        if bg is not None:
            bg.start()

    def hideEvent(self, e):
        bg = getattr(self, "_bg", None)
        if bg is not None:
            bg.stop()
        super().hideEvent(e)
