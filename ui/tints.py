# -*- coding: utf-8 -*-
"""非主题皮肤色。

主题色（surface / text / accent …）一律从 ``ui_theme`` 令牌取；
这里只存「样式本身固定的颜色」——封面投影、舞台暗角、玻璃高光这类
不属于语义令牌的东西。集中一处的原因有两个：

1. 散落的 ``QColor(255, 255, 255, 92)`` 没人知道它是什么语义，改一处就漏一处；
2. 守卫测试要求「除本文件与 ui_theme / ui_glass 外不出现颜色字面量」，
   把这些值收进来，才可能把基线压到 0。
"""

from PySide6.QtGui import QColor


def white(alpha=255):
    """纯白叠加色：玻璃高光、描边、字幕投影都用它。"""
    return QColor(255, 255, 255, int(alpha))


def black(alpha=255):
    """纯黑叠加色：投影、暗角、遮罩。"""
    return QColor(0, 0, 0, int(alpha))


def ink(r, g, b, alpha=255):
    """任意固定色，仅限皮肤常量使用。"""
    return QColor(int(r), int(g), int(b), int(alpha))


def with_alpha(color, alpha):
    """同一个颜色换透明度：避免每个发光层都手写 .red()/.green()/.blue()。"""
    c = QColor(color)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def gray(value, alpha=255):
    """v/v/v 灰阶，带透明度。"""
    return QColor(int(value), int(value), int(value), int(alpha))


# --- 舞台 / 封面（深色皮肤：卡座、暗角、黑胶）-----------------------------
STAGE_ICON = QColor("#f2ece3")
STAGE_ICON_ON_ACCENT = QColor("#ffffff")
STAGE_SCRIM = ink(7, 9, 12)
STAGE_SCRIM_WARM = ink(6, 7, 10)
STAGE_BASE = QColor("#15161a")
STAGE_BASE_TOP = QColor("#1b1c21")
STAGE_BASE_MID = QColor("#131418")
STAGE_BASE_BOTTOM = QColor("#0b0c0f")
STAGE_TEXT = ink(242, 238, 230)
STAGE_TEXT2 = ink(208, 202, 194)
STAGE_TEXT3 = ink(212, 206, 196)
STAGE_TEXT_WARM = QColor("#f8f2e7")
STAGE_GLOW = ink(255, 241, 228)
STAGE_BODY_TOP = ink(255, 250, 242)
STAGE_BODY_MID = ink(255, 244, 232)
STAGE_BODY_BOTTOM = ink(24, 18, 13)
COVER_PLACEHOLDER_TOP = QColor("#2a2c34")
COVER_PLACEHOLDER_BOTTOM = QColor("#15161b")
GRID_LINE = ink(28, 32, 38)
VINYL_RIM = ink(56, 44, 35)
VINYL_MID = ink(20, 17, 14)
VINYL_CORE = ink(4, 4, 4)
VINYL_SHEEN = ink(255, 246, 235)
VINYL_LABEL_TOP = ink(86, 66, 51)
VINYL_LABEL_BOTTOM = ink(52, 39, 30)

# --- 迷你悬浮窗（玻璃风格底与描边）--------------------------------------
GLASS_PANEL_TOP = ink(31, 34, 43)
GLASS_PANEL_MID = ink(15, 16, 21)
GLASS_PANEL_BOTTOM = ink(9, 10, 14)
GLASS_PANEL_ALT_TOP = ink(34, 34, 40)
GLASS_PANEL_ALT_BOTTOM = ink(16, 16, 20)
GLASS_PANEL_DEEP = ink(14, 14, 17)
GLASS_PANEL_DEEP2 = ink(10, 10, 12)
GLASS_PANEL_FLAT_TOP = ink(30, 30, 30)
GLASS_PANEL_FLAT_BOTTOM = ink(12, 12, 12)
GLASS_HOLE = ink(12, 14, 18)
GLASS_INK = ink(235, 235, 245)
GLASS_ACCENT_SOFT = ink(201, 67, 34, 41)
GLASS_EDGE_LIGHT = ink(60, 60, 67)

# --- 主题未就绪时的控件兜底值（与旧版数值一致，不要随意改）---------------
FALLBACK_TRACK = ink(56, 61, 74)
FALLBACK_KNOB = ink(250, 252, 255)
FALLBACK_TRACK_DARK = ink(38, 42, 50)
FALLBACK_KNOB_DARK = ink(99, 99, 102)
FALLBACK_INK_SEL = ink(229, 229, 234)
FALLBACK_INK_HOVER = ink(210, 210, 215)
FALLBACK_INK_IDLE = ink(150, 150, 155)

# --- 媒体图标 / 标题栏 ---------------------------------------------------
CHROME_STROKE = ink(20, 24, 32)
CHROME_INK = ink(214, 220, 232)
CHROME_INK_SEL = ink(198, 205, 219)
CHROME_INK_SEL_DARK = ink(16, 19, 26)

# --- 氛围屏保 -----------------------------------------------------------
SAVER_CLOCK = ink(236, 240, 246)
SAVER_DATE = ink(150, 158, 172)
SAVER_NEXT = ink(158, 166, 180)
