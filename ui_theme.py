# -*- coding: utf-8 -*-
"""Theme tokens and theme selection state for Desktop-sing."""
from __future__ import annotations

from dataclasses import dataclass, fields
import re
from string import Template
import winreg

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication


APPEARANCES = ("system", "dark", "light")
RELEASED_THEME_IDS = ("ink", "celadon", "amber", "aurora")
EXPERIMENTAL_THEME_IDS = ()


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    appearance: str
    bg: str
    surface: str
    surface_raised: str
    surface_sunken: str
    surface_hover: str
    text: str
    text_secondary: str
    text_muted: str
    text_disabled: str
    border: str
    border_strong: str
    divider: str
    accent_fill: str
    accent_text: str
    accent_hover: str
    accent_pressed: str
    on_accent: str
    accent_soft: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    focus: str
    selection: str
    shadow: str
    scrollbar_handle: str
    grip_dot: str
    control_handle_fill: str
    control_handle_outline: str
    control_handle_focus: str
    font_display: str
    font_text: str
    font_cjk: str
    fs_display: int
    fs_title: int
    fs_heading: int
    fs_body: int
    fs_small: int
    fs_caption: int
    fs_eyebrow: int
    lh_body: int
    s1: int
    s2: int
    s3: int
    s4: int
    s5: int
    s6: int
    r_control: int
    r_row: int
    r_card: int
    r_window: int
    m_fast: int
    m_base: int
    m_slow: int
    easing: str
    glass_fill: str = "rgba(255,255,255,.07)"
    glass_border: str = "rgba(255,255,255,.18)"
    glass_hover: str = "rgba(255,255,255,.13)"
    glass_highlight: str = "rgba(255,255,255,.30)"
    glass_shadow: str = "rgba(0,0,0,.32)"


def _theme(
    theme_id: str,
    name: str,
    appearance: str,
    bg: str,
    surface: str,
    surface_raised: str,
    surface_sunken: str,
    surface_hover: str,
    text: str,
    text_secondary: str,
    text_muted: str,
    text_disabled: str,
    border: str,
    border_strong: str,
    divider: str,
    accent_fill: str,
    accent_text: str,
    accent_hover: str,
    accent_pressed: str,
    on_accent: str,
    accent_soft: str,
    success: str,
    success_soft: str,
    warning: str,
    warning_soft: str,
    danger: str,
    danger_soft: str,
    focus: str,
    selection: str,
    shadow: str,
    scrollbar_handle: str,
    grip_dot: str,
    control_handle_fill: str | None = None,
    control_handle_outline: str | None = None,
    control_handle_focus: str | None = None,
    *,
    r_control: int = 8,
    r_row: int = 10,
    r_card: int = 14,
    r_window: int = 18,
    s1: int = 4,
    s2: int = 8,
    s3: int = 12,
    s4: int = 18,
    s5: int = 24,
    s6: int = 32,
    m_fast: int = 120,
    m_base: int = 180,
    m_slow: int = 240,
) -> Theme:
    return Theme(
        id=theme_id,
        name=name,
        appearance=appearance,
        bg=bg,
        surface=surface,
        surface_raised=surface_raised,
        surface_sunken=surface_sunken,
        surface_hover=surface_hover,
        text=text,
        text_secondary=text_secondary,
        text_muted=text_muted,
        text_disabled=text_disabled,
        border=border,
        border_strong=border_strong,
        divider=divider,
        accent_fill=accent_fill,
        accent_text=accent_text,
        accent_hover=accent_hover,
        accent_pressed=accent_pressed,
        on_accent=on_accent,
        accent_soft=accent_soft,
        success=success,
        success_soft=success_soft,
        warning=warning,
        warning_soft=warning_soft,
        danger=danger,
        danger_soft=danger_soft,
        focus=focus,
        selection=selection,
        shadow=shadow,
        scrollbar_handle=scrollbar_handle,
        grip_dot=grip_dot,
        control_handle_fill=control_handle_fill or on_accent,
        control_handle_outline=control_handle_outline or text,
        control_handle_focus=(
            control_handle_focus
            or ("#FFFFFF" if appearance == "dark" else "#000000")
        ),
        glass_fill=("rgba(255,255,255,.08)" if appearance == "dark"
                    else "rgba(255,255,255,.62)"),
        glass_border=("rgba(255,255,255,.14)" if appearance == "dark"
                      else "rgba(60,60,67,.12)"),
        glass_hover=("rgba(255,255,255,.12)" if appearance == "dark"
                     else "rgba(255,255,255,.82)"),
        glass_highlight=("rgba(255,255,255,.32)" if appearance == "dark"
                         else "rgba(255,255,255,.95)"),
        glass_shadow=("rgba(0,0,0,.30)" if appearance == "dark"
                      else "rgba(20,20,24,.10)"),
        # 标题与正文统一走白名单无衬线字体（Noto Sans SC / 钉钉进步体）：
        # 不再依赖 Songti SC / SimSun 等系统衬线，满足商店字体合规与视觉一致性。
        font_display='"Noto Sans SC", "DingTalk JinBuTi", sans-serif',
        font_text='"Noto Sans SC", "DingTalk JinBuTi", sans-serif',
        font_cjk='"Noto Sans SC", "DingTalk JinBuTi", sans-serif',
        fs_display=34,
        fs_title=22,
        fs_heading=17,
        fs_body=14,
        fs_small=13,
        fs_caption=12,
        fs_eyebrow=12,
        lh_body=21,
        s1=s1,
        s2=s2,
        s3=s3,
        s4=s4,
        s5=s5,
        s6=s6,
        # 圆角体系（设计系统 v3）：小而克制——控件 8、行 10、卡片 14。
        # 过大的圆角（14/12/18）叠上粗描边会显得像玩具，收小后才读得出「精确」。
        # aurora 主题通过关键字参数覆盖为 10/14/20/22。
        r_control=r_control,
        r_row=r_row,
        r_card=r_card,
        r_window=r_window,
        m_fast=m_fast,
        m_base=m_base,
        m_slow=m_slow,
        easing="cubic-bezier(0.2,0,0,1)",
    )


THEMES: dict[str, dict[str, Theme]] = {
    "ink": {
        "dark": _theme(
            "ink", "墨", "dark",
            "#0C0C0E", "#16161A", "#1E1E24", "#08080A", "#26262D",
            "#EDEDEF", "#A9A9B4", "#8E8E9A", "#5E5E68",
            "rgba(255,255,255,.09)", "rgba(255,255,255,.16)", "rgba(255,255,255,.07)",
            "#D8A657", "#E8B96C", "#E4B368", "#C08F44", "#17120A",
            "rgba(216,166,87,.16)", "#6FBF8B", "rgba(111,191,139,.16)",
            "#E3B15C", "rgba(227,177,92,.16)", "#E5645C", "rgba(229,100,92,.16)",
            "#D8A657", "rgba(216,166,87,.22)", "rgba(0,0,0,.48)",
            "rgba(255,255,255,.20)", "rgba(255,255,255,.16)",
            "#EDEDEF", "#0B0B0C",
        ),
        "light": _theme(
            "ink", "墨", "light",
            "#EFEFF3", "#FCFCFE", "#FFFFFF", "#E3E3E9", "#F5F5F8",
            "#1B1A18", "#4F4B44", "#625D55", "#837E74",
            "rgba(60,60,67,.12)", "rgba(60,60,67,.20)", "rgba(60,60,67,.09)",
            "#C2421F", "#A93618", "#A9341A", "#8F2B16", "#FFF8EF",
            "rgba(194,66,31,.12)", "#176349", "rgba(23,99,73,.14)",
            "#8A5200", "rgba(138,82,0,.14)", "#B3261E", "rgba(179,38,30,.12)",
            "#C2421F", "rgba(194,66,31,.18)", "rgba(27,26,24,.10)",
            "rgba(27,26,24,.16)", "rgba(27,26,24,.16)",
        ),
    },
    "celadon": {
        "dark": _theme(
            "celadon", "米白", "dark",
            "#0C0C0E", "#16161A", "#1E1E24", "#08080A", "#26262D",
            "#EDEDEF", "#A9A9B4", "#8E8E9A", "#5E5E68",
            "rgba(255,255,255,.09)", "rgba(255,255,255,.16)", "rgba(255,255,255,.07)",
            "#D8A657", "#E8B96C", "#E4B368", "#C08F44", "#17120A",
            "rgba(216,166,87,.16)", "#6FBF8B", "rgba(111,191,139,.16)",
            "#E3B15C", "rgba(227,177,92,.16)", "#E5645C", "rgba(229,100,92,.16)",
            "#D8A657", "rgba(216,166,87,.22)", "rgba(0,0,0,.48)",
            "rgba(255,255,255,.20)", "rgba(255,255,255,.16)",
        ),
        "light": _theme(
            "celadon", "米白", "light",
            "#F1ECE1", "#F8F3E9", "#FFFDF8", "#E4DCCD", "#F3EDE1",
            "#14130F", "#4C483F", "#665F53", "#9C9486",
            "rgba(20,19,15,.13)", "rgba(20,19,15,.22)", "rgba(20,19,15,.10)",
            "#8C3F1D", "#6F2F13", "#A34C28", "#6F2F13", "#FFF8EF",
            "rgba(140,63,29,.12)", "#176349", "rgba(23,99,73,.14)",
            "#7A4A00", "rgba(122,74,0,.14)", "#B3261E", "rgba(179,38,30,.12)",
            "#8C3F1D", "rgba(140,63,29,.18)", "rgba(20,19,15,.10)",
            "rgba(20,19,15,.18)", "rgba(20,19,15,.18)",
        ),
    },
    "amber": {
        "dark": _theme(
            "amber", "琥珀", "dark",
            "#0F0D0A", "#181512", "#201C16", "#080605", "#2A241B",
            "#F2EDE4", "#ADA69A", "#96907F", "#736C60",
            "rgba(255,255,255,.09)", "rgba(255,255,255,.16)", "rgba(255,255,255,.07)",
            "#D9912F", "#E8A33D", "#E8A33D", "#C77F22", "#1E1304",
            "rgba(217,145,47,.18)", "#7BC79E", "rgba(123,199,158,.16)",
            "#E8B35C", "rgba(232,179,92,.16)", "#F08076", "rgba(240,128,118,.16)",
            "#E8A33D", "rgba(232,163,61,.24)", "rgba(0,0,0,.42)",
            "rgba(255,255,255,.22)", "rgba(255,255,255,.18)",
        ),
        "light": _theme(
            "amber", "琥珀", "light",
            "#EFEBE2", "#FDFCF9", "#FFFFFF", "#E3DED3", "#F6F2EA",
            "#1D1A15", "#4F4A41", "#5E584E", "#79736A",
            "rgba(29,26,21,.13)", "rgba(29,26,21,.20)", "rgba(29,26,21,.10)",
            "#9A5B00", "#7D4900", "#7D4900", "#653A00", "#FFF8EC",
            "rgba(154,91,0,.13)", "#176349", "rgba(23,99,73,.14)",
            "#7A5200", "rgba(122,82,0,.14)", "#A8342C", "rgba(168,52,44,.12)",
            "#9A5B00", "rgba(154,91,0,.19)", "rgba(29,26,21,.10)",
            "rgba(29,26,21,.16)", "rgba(29,26,21,.16)",
        ),
    },
    # 2026-12-10 移动端参考视觉：深黑基底 + 亮绿强调（aurora/青芒）。
    # 圆角按参考截图放大（卡片 20 / 行 14 / 控件 10 / 窗口 22）。
    "aurora": {
        "dark": _theme(
            "aurora", "青芒", "dark",
            "#121212", "#1A1A1A", "#202020", "#0E0E0E", "#262626",
            "#F5F5F7", "#A0A0A8", "#8E8E97", "#5E5E66",
            "rgba(255,255,255,.08)", "rgba(255,255,255,.16)", "rgba(255,255,255,.07)",
            "#00FFC2", "#00FFC2", "#33FFD0", "#00D9A6", "#062018",
            "rgba(0,255,194,.14)", "#6FBF8B", "rgba(111,191,139,.16)",
            "#E3B15C", "rgba(227,177,92,.16)", "#E5645C", "rgba(229,100,92,.16)",
            "#00FFC2", "rgba(0,255,194,.22)", "rgba(0,0,0,.48)",
            "rgba(255,255,255,.20)", "rgba(255,255,255,.16)",
            r_control=10, r_row=14, r_card=20, r_window=22,
            s1=4, s2=8, s3=12, s4=16, s5=24, s6=32,
            m_fast=120, m_base=180, m_slow=240,
        ),
        "light": _theme(
            "aurora", "青芒", "light",
            "#F2F4F3", "#FFFFFF", "#FFFFFF", "#ECEEED", "#EAECEB",
            "#101114", "#33363D", "#646A74", "#9A9AA2",
            "rgba(12,14,18,.10)", "rgba(12,14,18,.18)", "rgba(12,14,18,.08)",
            "#00C79A", "#007A5C", "#00B78D", "#00A57F", "#062018",
            "rgba(0,199,154,.12)", "#176349", "rgba(23,99,73,.14)",
            "#8A5200", "rgba(138,82,0,.14)", "#B3261E", "rgba(179,38,30,.12)",
            "#007A5C", "rgba(0,199,154,.18)", "rgba(27,26,24,.10)",
            "rgba(27,26,24,.16)", "rgba(27,26,24,.16)",
            control_handle_outline="#F5F5F7",
            r_control=10, r_row=14, r_card=20, r_window=22,
            s1=4, s2=8, s3=12, s4=16, s5=24, s6=32,
            m_fast=120, m_base=180, m_slow=240,
        ),
    },
}


# ---- primitive 色表（历史常量的唯一来源，组件不再各自写死） ----
PRIMITIVES = {
    "ui_card_top": "#1d222c",
    "ui_card_body": "#1d222c",
    "ui_card_bot": "#1d222c",
    "ui_ctrl_top": "#2b313e",
    "ui_ctrl_bot": "#2b313e",
    "ui_edge_hi": "rgba(255,255,255,46)",
    "ui_edge_lo": "rgba(0,0,0,96)",
    "ui_edge_mid": "rgba(255,255,255,24)",
    "ui_groove": "#070910",
    "view_ink": "#1c2026",
    "view_ink_soft": "#6e716f",
    "view_paper": "#faf8f3",
    "view_paper_deep": "#f2ede4",
    "view_vermilion": "#C2410C",
    "view_stage": "#080a0f",
    "view_stage_soft": "#151820",
    "view_text_fallback": "#888888",
    "view_icon_muted": "#b9c0cd",
    "view_text_dark": "#4F4B44",
    "view_accent_warm": "#ff7a4d",
    "view_stage_bg": "#14171e",
    "view_placeholder_top": "#2c3038",
    "view_placeholder_bottom": "#171a20",
    "view_white": "#ffffff",
    "view_accent_text_fallback": "#A93618",
    "view_dot_ring": "#fffaf3",
    "view_spark_line": "#8A8A8F",
    "view_spark_ink": "#625D55",
    "view_stage_text": "#F3F0E9",
    "view_stage_muted": "#A6A6AB",
    "view_stage_secondary": "#B0ADA5",
    "default_accent1": "#7dd3fc",
    "default_accent2": "#c4b5fd",
    "spotify_green": "#1DB954",
    "swatch_check_ring": "#f2f6fc",
    "menu_bg": "#15181f",
    "menu_text": "#dfe4ee",
    "menu_on_accent": "#10131a",
    "menu_disabled": "#6f7787",
    "draw_icon_muted": "#9aa3b5",
    "draw_icon_white": "#ffffff",
    "msgbox_hint": "#98a0b2",
}

# ---- UI 圆角令牌（v3 设计系统）：卡片/控件/预览共用一套小圆角 ----
UI_R_CARD = 14                 # 卡片圆角
UI_R_CTRL = 8                  # 按钮 / 下拉圆角
UI_R_ICONBTN = 8               # 图标按钮（头部控制键）圆角
UI_R_PREVIEW = 12              # 屏保缩略图圆角
# 兼容旧调用点的颜色令牌：v3 起「光从上方来」的渐变/受光带不再使用，
# 这些值只作为回退色保留（卡片主体 = 抬起面，凹槽 = 下沉面）。
UI_CARD_TOP = PRIMITIVES["ui_card_top"]
UI_CARD_BODY = PRIMITIVES["ui_card_body"]
UI_CARD_BOT = PRIMITIVES["ui_card_bot"]
UI_CTRL_TOP = PRIMITIVES["ui_ctrl_top"]
UI_CTRL_BOT = PRIMITIVES["ui_ctrl_bot"]
UI_EDGE_HI = PRIMITIVES["ui_edge_hi"]
UI_EDGE_LO = PRIMITIVES["ui_edge_lo"]
UI_EDGE_MID = PRIMITIVES["ui_edge_mid"]
UI_GROOVE = PRIMITIVES["ui_groove"]

# 舞台/视图遗留固定色（历史上直接写在各视图里，现收口到主题模块）
VIEW_INK = PRIMITIVES["view_ink"]
VIEW_INK_SOFT = PRIMITIVES["view_ink_soft"]
VIEW_PAPER = PRIMITIVES["view_paper"]
VIEW_PAPER_DEEP = PRIMITIVES["view_paper_deep"]
VIEW_VERMILION = PRIMITIVES["view_vermilion"]
VIEW_STAGE = PRIMITIVES["view_stage"]
VIEW_STAGE_SOFT = PRIMITIVES["view_stage_soft"]
VIEW_TEXT_FALLBACK = PRIMITIVES["view_text_fallback"]
VIEW_ICON_MUTED = PRIMITIVES["view_icon_muted"]
VIEW_TEXT_DARK = PRIMITIVES["view_text_dark"]
VIEW_ACCENT_WARM = PRIMITIVES["view_accent_warm"]
VIEW_STAGE_BG = PRIMITIVES["view_stage_bg"]
VIEW_PLACEHOLDER_TOP = PRIMITIVES["view_placeholder_top"]
VIEW_PLACEHOLDER_BOTTOM = PRIMITIVES["view_placeholder_bottom"]
VIEW_WHITE = PRIMITIVES["view_white"]
VIEW_ACCENT_TEXT_FALLBACK = PRIMITIVES["view_accent_text_fallback"]
VIEW_DOT_RING = PRIMITIVES["view_dot_ring"]
VIEW_SPARK_LINE = PRIMITIVES["view_spark_line"]
VIEW_SPARK_INK = PRIMITIVES["view_spark_ink"]
VIEW_STAGE_TEXT = PRIMITIVES["view_stage_text"]
VIEW_STAGE_MUTED = PRIMITIVES["view_stage_muted"]
VIEW_STAGE_SECONDARY = PRIMITIVES["view_stage_secondary"]
DEFAULT_ACCENT1 = PRIMITIVES["default_accent1"]
DEFAULT_ACCENT2 = PRIMITIVES["default_accent2"]
SPOTIFY_GREEN = PRIMITIVES["spotify_green"]
SWATCH_CHECK_RING = PRIMITIVES["swatch_check_ring"]
MENU_BG = PRIMITIVES["menu_bg"]
MENU_TEXT = PRIMITIVES["menu_text"]
MENU_ON_ACCENT = PRIMITIVES["menu_on_accent"]
MENU_DISABLED = PRIMITIVES["menu_disabled"]
DRAW_ICON_MUTED = PRIMITIVES["draw_icon_muted"]
DRAW_ICON_WHITE = PRIMITIVES["draw_icon_white"]
MSGBOX_HINT = PRIMITIVES["msgbox_hint"]

# 悬浮条固定配色主题（封面取色之外的固定色板）
OVERLAY_COLOR_THEMES = (
    ("mist",     "晨雾蓝", "#7dd3fc", "#c4b5fd"),
    ("aurora",   "极光",   "#5eead4", "#7dd3fc"),
    ("lime",     "青柠",   "#bef264", "#4ade80"),
    ("emerald",  "翡翠",   "#34d399", "#a3e635"),
    ("mint",     "薄荷",   "#6ee7b7", "#93c5fd"),
    ("sea",      "海盐",   "#93c5fd", "#e0f2fe"),
    ("lavender", "薰衣草", "#c4b5fd", "#f0abfc"),
    ("violet",   "星夜紫", "#a78bfa", "#818cf8"),
    ("rose",     "玫瑰粉", "#fb7185", "#e879f9"),
    ("sakura",   "樱花",   "#fda4af", "#f0abfc"),
    ("sunset",   "落日橙", "#fdba74", "#f472b6"),
    ("peach",    "蜜桃",   "#fca5a5", "#fdba74"),
    ("amber",    "琥珀金", "#fcd34d", "#fb923c"),
    ("graphite", "石墨银", "#cbd5e1", "#94a3b8"),
)
OVERLAY_COLOR_THEME_MAP = {t[0]: t for t in OVERLAY_COLOR_THEMES}


def system_animations_enabled() -> bool:
    """Whether Windows animations are enabled (Reduce Motion is off)."""
    for module_name in ("winsdk", "winrt"):
        try:
            module = __import__(
                f"{module_name}.windows.ui.viewmanagement",
                fromlist=["UISettings"],
            )
            return bool(module.UISettings().animations_enabled)
        except Exception:
            continue
    return True


class ThemeManager(QObject):
    changed = Signal(object)

    def __init__(
        self,
        theme_id: str = "ink",
        appearance: str = "system",
        parent: QObject | None = None,
        reduce_motion: bool | None = None,
        allow_experimental: bool = False,
    ) -> None:
        super().__init__(parent)
        self._allow_experimental = allow_experimental
        self._validate_theme_id(theme_id)
        if appearance not in APPEARANCES:
            raise ValueError(f"unknown appearance: {appearance}")
        self._theme_id = theme_id
        self._appearance = appearance
        # 动效永远开启：reduce_motion 参数仅为旧调用点兼容，保存后不再参与判定。
        self._reduce_motion = False
        self._current = self._resolve()
        self._last_good = self._current
        self._connect_system_appearance()

    def _validate_theme_id(self, theme_id: str) -> None:
        if theme_id not in THEMES:
            raise ValueError(f"unknown theme id: {theme_id}")
        if theme_id in EXPERIMENTAL_THEME_IDS and not self._allow_experimental:
            raise ValueError(f"experimental theme is not user selectable: {theme_id}")

    def _connect_system_appearance(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return
        try:
            hints = app.styleHints()
            hints.colorSchemeChanged.connect(self._on_system_appearance_changed)
        except (AttributeError, RuntimeError, TypeError):
            pass

    def _on_system_appearance_changed(self, *_args) -> None:
        if self._appearance == "system":
            self._sync()

    def current(self) -> Theme:
        return self._current

    def theme_id(self) -> str:
        return self._theme_id

    def appearance(self) -> str:
        return self._appearance

    def set_theme(self, theme_id: str) -> None:
        self._validate_theme_id(theme_id)
        if theme_id == self._theme_id:
            return
        self._theme_id = theme_id
        self._sync()

    def set_appearance(self, appearance: str) -> None:
        if appearance not in APPEARANCES:
            raise ValueError(f"unknown appearance: {appearance}")
        if appearance == self._appearance:
            return
        self._appearance = appearance
        self._sync()

    def refresh_system(self) -> Theme:
        self._sync()
        return self._current

    def reduce_motion(self) -> bool:
        """动效永远开启：保留签名仅为兼容旧调用点，恒返回 False。"""
        return False

    def set_reduce_motion(self, enabled: bool | None) -> None:
        """兼容旧接口：忽略历史 reduce_motion 配置，不再触发重绘。"""
        return

    def duration(self, key: str = "m_base") -> int:
        """恒返回主题令牌值；不因系统偏好或旧配置归零。"""
        return int(getattr(self._current, key))

    def system_appearance(self) -> str:
        try:
            scheme = QGuiApplication.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
            if scheme == Qt.ColorScheme.Light:
                return "light"
        except (AttributeError, RuntimeError):
            pass

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _value_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
            if value == 0:
                return "dark"
            if value == 1:
                return "light"
        except OSError:
            pass
        return "dark"

    def _resolve(self) -> Theme:
        appearance = (
            self.system_appearance()
            if self._appearance == "system"
            else self._appearance
        )
        return THEMES[self._theme_id][appearance]

    def _sync(self) -> None:
        try:
            theme = self._resolve()
        except Exception:
            # 令牌缺失/解析失败：回退最近一次有效主题，不留下半渲染状态。
            theme = self._last_good
        if theme != self._current:
            self._current = theme
            self._last_good = theme
            self.changed.emit(theme)


def qss_tokens(theme: Theme) -> dict[str, str]:
    return {field.name: str(getattr(theme, field.name)) for field in fields(theme)}


# ---------------------------------------------------------------------------
# QSS builders
#
# Templates use ``string.Template`` ``$token`` placeholders: QSS is full of
# ``{}`` braces which would fight ``str.format``. Every colour that styles
# application chrome (window shell, bars, menus, dialogs) is emitted here and
# only here, so the widget code stays free of colour literals.

_MAIN_QSS = Template(r"""
/* ============================================================================
 * 设计系统 v3 —— 主窗口样式表
 *
 * 原则：
 *   1. 少画线：卡片只保留 1px 中性描边，不用渐变、受光带、粗色条；
 *   2. 强调色只出现在「主操作 / 选中 / 进度」三处，其余靠明度分层；
 *   3. 圆角统一小一档（卡片 14 / 控件 8），排版靠留白而不是框线。
 * ========================================================================== */
* { font-family: $font_text; }
QFrame#shell { background: $bg; border: 1px solid $border; border-radius: 18px; }
QFrame#shell[maxed="true"] { border: none; border-radius: 0; }
QWidget#body { background: transparent; }
QWidget#titlebar { background: transparent; }
QLabel#pagecrumb { color: $text_disabled; font-size: 13px; font-weight: 500; }
QLabel#appicon { background: transparent; border: none; }
QLabel#appname { color: $text; font-size: 15px; font-weight: 700; }
QLabel#apptag { color: $text_disabled; font-size: 12px; letter-spacing: 1.6px;
                font-weight: 600; }
QPushButton#quick { color: $text_secondary; padding: 5px 11px;
                    font-size: 12px; font-weight: 600; }
QPushButton#winbtn, QPushButton#winclose { background: transparent; border: none; }
QWidget#sidebar { background: transparent; border: none; }
QLabel#sidestatus { color: $text_muted; font-size: 12px; padding: 2px 10px; }
QLabel#sidestatus[live="1"] { color: $success; }
QPushButton#nav { text-align: left; padding: 0 12px;
                  border: 1px solid transparent; border-radius: $r_rowpx;
                  color: $text_secondary; font-size: 13px; font-weight: 600; }
QPushButton#nav:hover { background: $surface_hover; color: $text; }
QPushButton#nav:pressed { background: $surface_hover; color: $text; }
QPushButton#nav:checked { background: $surface_sunken; color: $text;
                          border-color: transparent; font-weight: 700; }
QLabel#sidehead { color: $text_muted; font-size: $fs_captionpx; font-weight: 700;
                  letter-spacing: 1px; }
QLabel#sidecount { color: $text_disabled; font-size: $fs_smallpx; }
QLabel#sideempty { color: $text_disabled; font-size: 12px; padding: 8px 10px; }
QPushButton#recent { background: transparent; color: $text_secondary; border: none;
                     border-radius: $r_rowpx;
                     padding: 7px 10px; text-align: left;
                     font-size: 12px; }
QPushButton#recent:hover { background: $surface_hover; color: $text; }
QLabel#sidetip { color: $text_muted; font-size: $fs_smallpx;
                 border-top: 1px solid $divider; padding-top: 10px; }
QStackedWidget#stack { background: transparent; }
QWidget#nowHost { background: transparent; }
QWidget#stage { background: transparent; }
QLabel#stageeyebrow { color: $text_muted; font-size: 12px;
                      letter-spacing: 2px; font-weight: 700; }
QLabel#stagetrack { color: $text; font-size: 30px; font-weight: 600;
                    font-family: $font_display; }
QLabel#stageartist { color: $text_secondary; font-size: 14px; }
QLabel#stagestats { color: $text_muted; font-size: 12px; letter-spacing: 0.3px; }
QLabel#stagelyrichead { color: $text; font-size: 16px; font-weight: 700;
                        letter-spacing: 0.5px; }
QLabel#stagelyricsync { color: $text_muted; font-size: 12px;
                        letter-spacing: 1px; font-weight: 600; }
QPushButton#stageghost { color: $text_secondary; padding: 6px 12px;
                         font-size: 12px; font-weight: 600; }
QWidget#reportPage, QWidget#historyPage { background: $bg; }
QWidget#profilePage, QWidget#profileScroll, QWidget#profileBody { background: $bg; }
QLabel#sidegroup { color: $text_muted; font-size: 12px; font-weight: 600; }
QLabel#settingsGroup { color: $text_muted; font-size: $fs_eyebrowpx;
    font-weight: 700; letter-spacing: 1.2px; padding: 6px 4px 0 4px; }
QLabel#profileTitle { color: $text; font-size: 20px; font-weight: 700; }
QLabel#profileSub { color: $text_secondary; font-size: 14px; font-weight: 600; }
QLabel#profileDevice { color: $text_muted; font-size: 12px; }
QLabel#profileSection { color: $text; font-size: 16px; font-weight: 600; }
QLineEdit#profileNickname { background: $surface; color: $text;
    border: 1px solid $border_strong; border-radius: $r_controlpx;
    padding: 0 12px; min-height: 32px; font-size: 13px; }
QLineEdit#profileNickname:focus { border-color: $focus; }
QLabel#coverTileArt { background: $surface_raised; color: $text_muted;
    border-radius: $r_cardpx; font-size: 34px; font-weight: 700; }
QLabel#coverTileTitle { color: $text; font-size: 13px; font-weight: 600;
    background: transparent; }
QLabel#coverTileArtist { color: $text_muted; font-size: 12px;
    background: transparent; }
QLabel#coverWallEmpty { color: $text_muted; font-size: 12px;
    padding: 18px 0; background: transparent; }
QWidget#reportScroll { background: $bg; border: none; }
QWidget#reportBody { background: transparent; }
QWidget#settingsPage { background: $bg; }
QLabel#reportTitle { color: $text; font-size: 28px; font-weight: 600;
                     font-family: $font_display; }
QLabel#reportSub { color: $text_muted; font-size: 13px; }
QPushButton#dangerGhost { background: transparent; color: $danger;
                          border: 1px solid $danger; border-radius: $r_controlpx;
                          padding: 6px 12px; font-size: 12px; font-weight: 600; }
QPushButton#dangerGhost:hover { background: $danger_soft; }
QFrame#reportHero { background: transparent; border: none;
                    border-bottom: 1px solid $divider; }
QLabel#heroCaption { color: $text_muted; font-size: 12px; font-weight: 600; }
QLabel#heroChip { color: $accent_text; background: $accent_soft;
                  border-radius: 7px; padding: 3px 9px; font-size: $fs_smallpx; }
QLabel#heroValue { color: $text; font-size: 52px; font-weight: 600;
                   font-family: $font_display; }
QLabel#heroUnit { color: $text_muted; font-size: 12px; }
QFrame#statTile, QFrame#reportCard, QFrame#reportEmptyCard {
    background: transparent; border: none;
    border-top: 1px solid $divider; border-radius: 0; }
QLabel#statValue { color: $text; font-size: 28px; font-weight: 600;
                   font-family: $font_display; }
QLabel#statCaption { color: $text_secondary; font-size: 13px; }
QLabel#cardHead { color: $text_muted; font-size: $fs_captionpx; font-weight: 700;
                  letter-spacing: 1px; }
QLabel#artistBig { color: $text; font-size: 22px; font-weight: 700; }
QLabel#artistMeta { color: $accent_text; font-size: 12px; font-weight: 600;
                    font-feature-settings: "tnum" 1; }
QLabel#muted { color: $text_muted; font-size: 12px; }
QLabel#rankList, QLabel#trackRank { color: $text_secondary; font-size: 12px; }
QLabel#reportEmptyTitle { color: $text; font-size: 20px; font-weight: 700; }
QLabel#reportEmptyHint { color: $text_muted; font-size: 13px; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: $scrollbar_handle; border-radius: 4px;
                              min-height: 32px; }
QScrollBar::handle:vertical:hover { background: $border_strong; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QLabel#historyPageTitle { color: $text; font-size: 28px; font-weight: 600;
                          font-family: $font_display; }
QLabel#historyPageSub { color: $text_muted; font-size: 13px; font-weight: 400; }
QWidget#historyRow { background: transparent; border: none;
                     border-bottom: 1px solid $divider; border-radius: $r_rowpx; }
QWidget#historyRow:hover { background: $surface_hover; }
QWidget#historyRow[current="1"] { background: $accent_soft; }
QWidget#historyRow[external="1"] { background: transparent; }
QWidget#historyRow[external="1"] QLabel { color: $text_disabled; }
QLabel#historyCover { background: $surface_hover; color: $text_secondary;
                      border-radius: 8px; font-size: 18px; font-weight: 600; }
QLabel#historyTitle { color: $text; font-size: 14px; font-weight: 500; }
QLabel#historyArtist { color: $text_muted; font-size: 12px; font-weight: 400; }
QLabel#historyMeta { color: $text_muted; font-size: 12px; font-weight: 400;
                     font-feature-settings: "tnum" 1; }
QWidget#playlistPage { background: $bg; }
QLabel#playlistPageTitle { color: $text; font-size: 28px; font-weight: 600;
                           font-family: $font_display; }
QLabel#playlistSubtitle { color: $text_muted; font-size: 13px; font-weight: 400; }
QFrame#playlistPanel { background: transparent; border: none;
                       border-bottom: 1px solid $divider; }
QFrame#playlistEmpty { background: transparent; border: none;
                       border-top: 1px solid $divider; }
QLineEdit#playlistInput { background: $surface; color: $text;
                          border: 1px solid $border_strong; border-radius: $r_controlpx;
                          padding: 0 12px; min-height: 34px;
                          font-size: 13px; font-weight: 400; }
QLineEdit#playlistInput:hover { border-color: $text_muted; }
QLineEdit#playlistInput:focus { border: 1px solid $focus; }
QLineEdit#playlistInput[error="1"] { border: 1px solid $danger; }
QPushButton#primary { background: $accent_fill; color: $on_accent;
                      border: none; border-radius: 10px;
                      padding: 0 16px; min-height: 32px; font-size: 13px; font-weight: 600; }
QPushButton#primary:hover { background: $accent_hover; }
QPushButton#primary:pressed { background: $accent_pressed; }
QPushButton#primary:focus { border: 1px solid $focus; }
QPushButton#primary:disabled { background: $surface_sunken; color: $text_disabled; }
QLabel#playlistCompliance { color: $text_muted; font-size: 12px; font-weight: 400; }
QLabel#playlistError { color: $danger; font-size: 12px; font-weight: 400; }
QLabel#playlistSuccess { color: $success; font-size: 12px; font-weight: 500; }
QLabel#playlistSection { color: $text; font-size: 15px; font-weight: 600; }
QLabel#playlistCount { color: $text_muted; font-size: 12px; font-weight: 500; }
QPushButton#playlistRow { background: transparent; border: none;
                          border-bottom: 1px solid $divider;
                          border-radius: $r_rowpx; text-align: left; }
QPushButton#playlistRow:hover { background: $surface_hover; }
QPushButton#playlistRow:pressed { background: $accent_soft; }
QPushButton#playlistRow:checked { background: $accent_soft; }
QPushButton#playlistRow:focus { border: 1px solid $focus; }
QLabel#playlistCover { background: $surface_hover; color: $text_secondary;
                       border-radius: 8px; font-size: 18px; font-weight: 600; }
QLabel#playlistTitle { color: $text; font-size: 14px; font-weight: 500; }
QLabel#playlistArtist { color: $text_secondary; font-size: 12px; font-weight: 400; }
QLabel#playlistMeta { color: $text_muted; font-size: 12px; font-weight: 400;
                      font-feature-settings: "tnum" 1; }
QLabel#playlistStatus { color: $text_muted; font-size: 12px; font-weight: 500; }
QLabel#playlistStatus[matched="1"] { color: $success; }
QFrame#playlistSkeleton { background: $surface; border-bottom: 1px solid $divider; }
QLabel#playlistSkeletonCover { background: $surface_raised; border-radius: 8px; }
QLabel#playlistSkeletonLine { background: $surface_raised; border-radius: 6px; }
QLabel#playlistEmptyIcon { color: $text_disabled; font-size: 48px; font-weight: 400; }
QLabel#playlistEmptyTitle { color: $text; font-size: 20px; font-weight: 600; }
QLabel#playlistEmptyDesc { color: $text_muted; font-size: 13px; font-weight: 400; }
QLabel#historyEmptyIcon { color: $text_disabled; font-size: 48px; font-weight: 400; }
QLabel#historyEmptyTitle { color: $text; font-size: 20px; font-weight: 600; }
QLabel#historyEmptyDesc { color: $text_muted; font-size: 13px; font-weight: 400; }
QFrame#historySkeleton { background: $surface; border-bottom: 1px solid $divider; }
QLabel#historySkeletonCover { background: $surface_raised; border-radius: 8px; }
QLabel#historySkeletonLine { background: $surface_raised; border-radius: 6px; }
QPushButton#historyAction { background: $accent_fill; color: $on_accent;
                            border: none; border-radius: 10px;
                            padding: 0 16px; min-height: 32px; font-weight: 600; }
QPushButton#historyAction:hover { background: $accent_hover; }
QPushButton#historyAction:pressed { background: $accent_pressed; }
QPushButton#historyAction:disabled { background: $surface_sunken;
                                    color: $text_disabled; }
QPushButton#historyAction:focus { border: 1px solid $focus; }
QPushButton#ghost { background: transparent; color: $text;
                    border: 1px solid $border_strong; border-radius: 10px;
                    padding: 0 14px; min-height: 32px;
                    font-size: 13px; font-weight: 600; }
QPushButton#ghost:hover { background: $surface_hover; }
/* 只有 hover 没有 pressed 的按钮，按下去像按在死物上：
   统一给「按下」比 hover 再深一档，深色主题落到 surface_sunken。 */
QPushButton#ghost:pressed { background: $surface_sunken; }
QPushButton#ghost:disabled { background: transparent;
                             color: $text_disabled;
                             border-color: $divider; }
QPushButton#quick:pressed, QPushButton#stageghost:pressed {
    background: $surface_sunken; }
QPushButton#dangerGhost:pressed { background: $danger_soft; }
QPushButton#historyRow:pressed { background: $surface_sunken; }
QPushButton#nav:focus { border-color: $focus; }
QPushButton#nav:checked:focus { border-color: $focus; }
QPushButton#recent:focus { background: $surface_hover; color: $text;
                           border: 1px solid $focus; }
QPushButton#quick:focus, QPushButton#stageghost:focus,
QPushButton#dangerGhost:focus, QPushButton#ghost:focus {
    border: 1px solid $focus; }
QPushButton#historyRow:focus { border-color: $focus; }
/* 播放条：舞台底部的控制坞。用比壳底深一档的表面 + 细分隔线收住，
   进度刻度带贴在上沿，和左右留白同一条基线。 */
QFrame#playbar { background: $glass_fill; border: 1px solid $glass_border;
                 border-radius: $r_cardpx; }
QFrame#appearanceCard { background: transparent; border: none; }
QLabel#appearanceTitle { color: $text; font-size: 13px; font-weight: 600; }
QLabel#rowlabel { color: $text; font-size: 13px; font-weight: 400; }
QFrame#sectionBar { background: $accent_fill; border-radius: 1.5px; }
QLabel#appearanceHint { color: $text_muted; font-size: 12px; }
QWidget#divider { background: $divider; max-height: 1px; }
QFrame#segTrack { background: $surface_sunken; border: none; border-radius: 8px; }
QPushButton#appearanceSeg { background: transparent; color: $text_muted;
                            border: none; border-radius: 7px;
                            padding: 0 12px; font-size: 12px; font-weight: 600; }
QPushButton#appearanceSeg:hover { color: $text; }
QPushButton#appearanceSeg:checked { color: $text; }
QPushButton#appearanceSeg:focus { border: 1px solid $focus; }
QPushButton#themeSwatch { background: transparent; border: 1px solid transparent;
                          border-radius: $r_controlpx; padding: 0 12px; }
QLabel#themeSwatchName { color: $text_secondary; font-size: 12px; font-weight: 600; }
QWidget#themeSwatchCheck { background: transparent; border: none; }
QPushButton#themeSwatch:hover { background: $surface_hover; }
QPushButton#themeSwatch:checked { border: 1px solid $accent_fill;
                                  background: $accent_soft; }
QPushButton#themeSwatch:checked QLabel#themeSwatchName { color: $text; }
QPushButton#themeSwatch:focus { border: 1px solid $focus; }
QLabel#bartitle { color: $text; font-size: 13px; font-weight: 600; }
QLabel#barartist { color: $text_secondary; font-size: 12px; }
QLabel#bartime { color: $text_secondary; font-size: 12px;
                 font-feature-settings: "tnum" 1; }
/* 通用滑块：4px 中性轨道 + 主色已填充段 + 白钮；键盘焦点落在手柄上时描一圈 focus 色 */
QSlider::groove:horizontal { height: 4px; border-radius: 2px;
                             background: $border_strong; border: none; }
QSlider::sub-page:horizontal { background: $accent_fill; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0;
                             border-radius: 7px; background: $surface_raised;
                             border: 1px solid $border_strong; }
QSlider::handle:horizontal:hover { border-color: $accent_fill; }
QSlider#progress::handle:horizontal:focus, QSlider::handle:horizontal:focus {
    border: 2px solid $focus; }
QSlider::add-page:horizontal, QSlider::sub-page:horizontal { border: none; }
""")


_OVERLAY_QSS = Template(r"""
/* 浮层样式表（菜单 / 消息框 / 对话框 / 设置面板基底）：v3 设计系统。 */
* { font-family: $font_text; }
QDialog, QMessageBox, QMenu { background: $surface_raised; color: $text; }
QLabel { color: $text; font-size: $fs_bodypx; background: transparent; }
QLabel#wdtitle { color: $text; font-size: 22px; font-weight: 600;
                 font-family: $font_display; }
QLabel#wdbody { color: $text_secondary; font-size: 13px; }
QPushButton { background: $surface_raised; color: $text;
              border: 1px solid $border_strong; border-radius: $r_controlpx;
              padding: 0 16px; min-height: 32px; min-width: 0;
              font-size: 13px; font-weight: 600; }
QPushButton:hover { background: $surface_hover; }
QPushButton:pressed { background: $surface_sunken; }
QPushButton:disabled { background: $surface_sunken; color: $text_disabled;
                        border-color: $border; }
QComboBox { background: $surface_raised; color: $text;
            border: 1px solid $border_strong; border-radius: $r_controlpx;
            padding: 0 12px; min-height: 32px; min-width: 132px;
            font-size: 13px; font-weight: 500; }
QComboBox:hover { background: $surface_hover; }
QComboBox:focus { border-color: $focus; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox QAbstractItemView { background: $surface_raised; color: $text;
                              border: 1px solid $border_strong;
                              border-radius: $r_controlpx;
                              padding: 4px; outline: none;
                              selection-background-color: $surface_hover;
                              selection-color: $text; }
QComboBox QAbstractItemView::item { min-height: 30px; padding: 0 10px;
                                    border-radius: 6px; }
QPushButton:default { background: $accent_fill; color: $on_accent;
                      border: 1px solid $accent_fill; font-weight: 700; }
QPushButton:default:hover { background: $accent_hover; }
/* 通用滑块：4px 中性轨道 + 主色已填充段 + 白钮；键盘焦点落在手柄上时描一圈 focus 色 */
QSlider::groove:horizontal { height: 4px; border-radius: 2px;
                             background: $border_strong; border: none; }
QSlider::sub-page:horizontal { background: $accent_fill; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0;
                             border-radius: 7px; background: $surface_raised;
                             border: 1px solid $border_strong; }
QSlider::handle:horizontal:hover { border-color: $accent_fill; }
QSlider#progress::handle:horizontal:focus, QSlider::handle:horizontal:focus {
    border: 2px solid $focus; }
QSlider::add-page:horizontal, QSlider::sub-page:horizontal { border: none; }
QPushButton:default:pressed { background: $accent_pressed; }
QPushButton#wdgo { background: $accent_fill; color: $on_accent;
                   border: 1px solid $accent_fill;
                   border-radius: $r_controlpx; padding: 0 18px; font-weight: 700; }
QPushButton#wdgo:hover { background: $accent_hover; }
QPushButton#wdghost { background: transparent; color: $text_secondary;
                      border: 1px solid $border_strong;
                      border-radius: $r_controlpx; padding: 0 16px; }
QPushButton#wdghost:hover { color: $text; background: $surface_hover; }
QPushButton#ghost { background: transparent; color: $text;
                    border: 1px solid $border_strong;
                    border-radius: $r_controlpx; padding: 0 14px;
                    min-height: 32px; font-size: 13px; font-weight: 600; }
QPushButton#ghost:hover { background: $surface_hover; border-color: $text_disabled; }
QPushButton#ghost:disabled { background: transparent; color: $text_disabled;
                             border-color: $border; }
QPushButton#dl, QPushButton#dluse { background: transparent; color: $accent_text;
                                    border: 1px solid $accent_fill;
                                    border-radius: $r_controlpx;
                                    padding: 0 14px; min-height: 30px;
                                    min-width: 92px; font-size: 13px;
                                    font-weight: 600; }
QPushButton#dl:hover, QPushButton#dluse:hover { background: $accent_soft; }
QPushButton#dlon { background: $surface_sunken; color: $text_disabled;
                   border: 1px solid $border; border-radius: $r_controlpx;
                   padding: 0 14px; min-height: 30px; min-width: 92px;
                   font-size: 13px; font-weight: 600; }
QPushButton#saver { background: $accent_fill; color: $on_accent;
                    border: 1px solid $accent_fill;
                    border-radius: $r_controlpx; padding: 0 18px;
                    min-height: 34px; font-size: 13px; font-weight: 700; }
QPushButton#saver:hover { background: $accent_hover; }
QPushButton:focus { border: 1px solid $focus; }
QPushButton:hover:focus { border-color: $focus; }
QPushButton:default:focus { border: 1px solid $focus; }
QPushButton#wdgo:focus { border: 1px solid $focus; }
QPushButton#wdghost:focus { border: 1px solid $focus; }
QPushButton:disabled:focus { border-color: $border; }
QMessageBox { background: $surface_raised; }
QMessageBox QLabel { color: $text; font-size: $fs_bodypx; }
QMessageBox QLabel#qt_msgbox_informativelabel { color: $text_muted;
                                                font-size: $fs_captionpx; }
/* 消息框按钮与设置页同语言：描边键 + 主色默认键，10px 圆角，不再用渐变玻璃 */
QMessageBox QPushButton { background: transparent; color: $text;
                          border: 1px solid $border_strong;
                          border-radius: 10px; padding: 0 18px;
                          min-height: 30px; min-width: 76px;
                          font-size: 13px; font-weight: 600; }
QMessageBox QPushButton:hover { background: $surface_hover; }
QMessageBox QPushButton:default { background: $accent_fill; color: $on_accent;
                                  border-color: $accent_fill; font-weight: 700; }
QMessageBox QPushButton:default:hover { background: $accent_hover; }
QMenu { background: $surface_raised; color: $text;
        font-size: $fs_bodypx;
        border: 1px solid $border_strong; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 28px 7px 24px; border-radius: 7px; }
QMenu::item:selected { background: $surface_hover; color: $text; }
QMenu::item:disabled { color: $text_disabled; }
QMenu::separator { height: 1px; background: $divider; margin: 6px 10px; }
QMenu::indicator { width: 14px; height: 14px; margin-left: 7px; }
QMenu::indicator:checked { background: $accent_fill; border-radius: 4px; }
QMenu::right-arrow { width: 12px; }
QToolTip { background: $surface_raised; color: $text;
           border: 1px solid $border_strong; padding: 5px 8px; }
QWidget#overlaySurface { background: $surface_raised; color: $text; }
QWidget#overlaySunken { background: $surface_sunken; color: $text; }
""")


_PLACEHOLDER_RE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*")
_QSS_CACHE: dict = {}


# ---- contrast helpers ---------------------------------------------------
# 浅色外观最容易出问题的是「把深色写死的透明度/颜色原样继承」：白底上的
# 46/255 墨色只有 1.5:1，等于隐形。这些函数把「可读」变成可计算、可断言
# 的量，界面与冒烟测试共用同一套判据。

_NEAR_BLACK = (24, 24, 24)


def rgb_of(color) -> tuple[int, int, int]:
    """RGB tuple for ``#RRGGBB`` / QColor. Alpha-bearing tokens are rejected."""
    if isinstance(color, QColor):
        return color.red(), color.green(), color.blue()
    text = str(color).strip()
    if len(text) == 7 and text.startswith("#"):
        return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)
    raise ValueError("expected #RRGGBB or QColor, got %r" % (color,))


def luminance(color) -> float:
    """WCAG 2.x relative luminance (0 = black, 1 = white)."""
    def channel(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb_of(color)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(fg, bg) -> float:
    """WCAG contrast ratio, 1.0 (identical) … 21.0 (black on white)."""
    a, b = luminance(fg), luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def blend(fg, bg, alpha: float) -> QColor:
    """Composite ``fg`` over ``bg`` at ``alpha`` (0…1), returning an opaque colour."""
    fr, fg_, fb = rgb_of(fg)
    br, bg_, bb = rgb_of(bg)
    a = max(0.0, min(1.0, float(alpha)))
    return QColor(int(round(fr * a + br * (1 - a))),
                  int(round(fg_ * a + bg_ * (1 - a))),
                  int(round(fb * a + bb * (1 - a))))


def readable_on(fg, bg, target: float = 4.5) -> QColor:
    """Darken ``fg`` towards near-black until it reaches ``target`` on ``bg``.

    Used for cover-derived accents on the light stage: a pastel cover colour
    can sit at 2.6:1 on a pale wash, which makes the karaoke line unreadable.
    Dark themes skip this because a bright accent on black is already legible.
    """
    r, g, b = rgb_of(fg)
    for step in range(0, 71):
        t = step / 100.0
        candidate = QColor(int(round(r * (1 - t) + _NEAR_BLACK[0] * t)),
                           int(round(g * (1 - t) + _NEAR_BLACK[1] * t)),
                           int(round(b * (1 - t) + _NEAR_BLACK[2] * t)))
        if contrast_ratio(candidate, bg) >= target:
            return candidate
    return QColor(*_NEAR_BLACK)


def build_qss(theme: Theme, scope: str = "main") -> str:
    """Render the application-chrome stylesheet for ``theme``.

    ``scope="main"`` covers the player window (shell/titlebar/sidebar/now/
    report/history/playlist/settings). ``scope="overlay"`` covers floating
    chrome (menus, message boxes, the welcome dialog, tray surfaces) which are
    top-level widgets and therefore do not inherit a parent stylesheet.

    The result is guaranteed to contain no unresolved ``$token`` placeholder.
    """
    cache_key = (theme, scope)
    cached = _QSS_CACHE.get(cache_key)
    if cached is not None:
        return cached
    if scope == "main":
        template = _MAIN_QSS
    elif scope == "overlay":
        template = _OVERLAY_QSS
    else:
        raise ValueError(f"unknown qss scope: {scope}")
    tokens = qss_tokens(theme)
    tokens["fs_bodypx"] = "%spx" % tokens["fs_body"]
    tokens["fs_captionpx"] = "%spx" % tokens["fs_caption"]
    tokens["fs_smallpx"] = "%spx" % tokens["fs_small"]
    tokens["fs_eyebrowpx"] = "%spx" % tokens["fs_eyebrow"]
    tokens["r_controlpx"] = "%spx" % tokens["r_control"]
    tokens["r_rowpx"] = "%spx" % tokens["r_row"]
    tokens["r_cardpx"] = "%spx" % tokens["r_card"]
    rendered = template.substitute(tokens)
    leftover = _PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ValueError("unresolved qss placeholders: %s" % sorted(set(leftover)))
    _QSS_CACHE[cache_key] = rendered
    return rendered
