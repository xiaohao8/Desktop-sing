# -*- coding: utf-8 -*-
"""主题可读性门禁：所有启用主题 × 深浅 × 文本角色满足 WCAG 4.5:1。

禁用态文本（text_disabled）按 WCAG 豁免，不纳入门禁。
"""
import ui_theme as T


TEXT_ROLES = ("text", "text_secondary", "text_muted")
BACKGROUNDS = ("bg", "surface", "surface_raised")
MIN_CONTRAST = 4.5


def test_text_roles_meet_wcag():
    failures = []
    for theme_id in T.RELEASED_THEME_IDS:
        for appearance, theme in T.THEMES[theme_id].items():
            for role in TEXT_ROLES:
                for bg in BACKGROUNDS:
                    ratio = T.contrast_ratio(getattr(theme, role),
                                             getattr(theme, bg))
                    if ratio < MIN_CONTRAST:
                        failures.append((theme_id, appearance, role, bg,
                                         round(ratio, 2)))
    assert not failures, "主题文本对比度不足 4.5:1: %r" % (failures,)


def test_accent_button_text_meets_wcag():
    failures = []
    for theme_id in T.RELEASED_THEME_IDS:
        for appearance, theme in T.THEMES[theme_id].items():
            ratio = T.contrast_ratio(theme.on_accent, theme.accent_fill)
            if ratio < MIN_CONTRAST:
                failures.append((theme_id, appearance, round(ratio, 2)))
    assert not failures, "主按钮文字对比度不足 4.5:1: %r" % (failures,)
