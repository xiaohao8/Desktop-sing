# -*- coding: utf-8 -*-
"""动效常开策略测试：任何系统/旧配置都不能把动效时长归零。"""
import ui_theme as T
from motion_policy import MotionPolicy


def test_motion_policy_is_always_enabled():
    assert MotionPolicy.enabled is True
    for theme_id in T.RELEASED_THEME_IDS:
        for _appearance, theme in T.THEMES[theme_id].items():
            assert MotionPolicy.duration(theme, "m_fast") == theme.m_fast
            assert MotionPolicy.duration(theme, "m_base") == theme.m_base
            assert MotionPolicy.duration(theme, "m_slow") == theme.m_slow
            assert MotionPolicy.duration(theme, "m_base") > 0


def test_theme_manager_reduce_motion_is_noop():
    manager = T.ThemeManager("ink", "dark", reduce_motion=True)
    assert manager.reduce_motion() is False
    assert manager.duration("m_base") > 0
    manager.set_reduce_motion(True)
    assert manager.reduce_motion() is False
    assert manager.duration("m_slow") > 0


def test_motion_policy_easing():
    theme = T.THEMES["ink"]["dark"]
    assert MotionPolicy.easing(theme, "out") == theme.easing
    assert "cubic-bezier" in MotionPolicy.easing(theme, "spring")
