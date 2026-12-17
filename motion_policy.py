# -*- coding: utf-8 -*-
"""动效策略：动效永远开启（项目硬约束）。

历史版本曾提供「减少动态效果」开关，现已移除：
- ``MotionPolicy.enabled`` 恒为 True；
- 动效时长恒返回主题令牌值，不因系统偏好或旧配置 ``reduce_motion`` 归零；
- ``ThemeManager.reduce_motion()`` / ``set_reduce_motion()`` 仅为向后兼容保留。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from ui_theme import Theme


class MotionPolicy:
    """统一动效开关与时长/缓动读取入口（常开）。"""

    enabled: bool = True

    @staticmethod
    def duration(theme: "Theme", key: str = "m_base") -> int:
        """返回主题令牌中的动效时长（毫秒），绝不归零。"""
        value = getattr(theme, key, None)
        if value is None:
            raise AttributeError("unknown motion token: %s" % key)
        return int(value)

    @staticmethod
    def easing(theme: "Theme", kind: str = "out") -> str:
        """返回缓动曲线：out 用主题令牌，spring 用 PRISM 弹性曲线。"""
        if kind == "spring":
            return "cubic-bezier(0.34, 1.56, 0.64, 1)"
        if kind == "out":
            return str(theme.easing)
        raise ValueError("unknown easing kind: %s" % kind)
