# -*- coding: utf-8 -*-
"""aurora（青芒）亮绿主题门禁：令牌存在、对比度、圆角与字体白名单。"""
import ui_theme as T


def test_aurora_variants_exist():
    assert "aurora" in T.RELEASED_THEME_IDS
    for appearance in ("dark", "light"):
        theme = T.THEMES["aurora"][appearance]
        assert theme.id == "aurora"
        assert theme.appearance == appearance
        assert theme.bg and theme.surface and theme.text
        assert theme.accent_fill


def test_aurora_text_contrast_meets_wcag():
    for appearance in ("dark", "light"):
        theme = T.THEMES["aurora"][appearance]
        for role in ("text", "text_secondary", "text_muted"):
            for bg in ("bg", "surface", "surface_raised", "surface_hover"):
                ratio = T.contrast_ratio(getattr(theme, role),
                                         getattr(theme, bg))
                assert ratio >= 4.5, (appearance, role, bg, round(ratio, 2))


def test_aurora_on_accent_is_dark():
    for appearance in ("dark", "light"):
        theme = T.THEMES["aurora"][appearance]
        assert T.contrast_ratio(theme.on_accent, theme.accent_fill) >= 4.5
        assert T.luminance(theme.on_accent) < 0.2


def test_aurora_radius_and_motion_tokens():
    for appearance in ("dark", "light"):
        theme = T.THEMES["aurora"][appearance]
        assert theme.r_card == 20
        assert theme.r_row == 14
        assert theme.r_control == 10
        assert theme.r_window == 22
        assert theme.m_fast == 120
        assert theme.m_base == 180
        assert theme.m_slow == 240


def test_aurora_uses_whitelisted_fonts_only():
    for appearance in ("dark", "light"):
        theme = T.THEMES["aurora"][appearance]
        for family in (theme.font_display, theme.font_text, theme.font_cjk):
            lowered = family.lower()
            assert "noto sans sc" in lowered or "dingtalk" in lowered
            assert "simsun" not in lowered
            assert "songti" not in lowered
            assert "microsoft yahei" not in lowered
