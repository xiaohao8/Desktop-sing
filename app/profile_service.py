# -*- coding: utf-8 -*-
"""个人听歌档案聚合服务。

只读取本机 ``ListeningStore`` 的聚合统计，不包含任何账号 / 会员属性；
统计缺失或读取失败时全部降级为 0，保证「我的」页面永远可渲染。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import default_profile_nickname, get_profile_nickname


@dataclass(frozen=True)
class ProfileSummary:
    """「我的」页面所需的展示数据（一次聚合结果，不持久化）。"""

    nickname: str
    device_label: str
    total_seconds: float = 0.0
    month_minutes: int = 0
    today_minutes: int = 0
    streak: int = 0
    active_days: int = 0


class ProfileService:
    """聚合 ``ListeningStore.stats()`` 为个人档案摘要。"""

    def __init__(self, store=None, config=None) -> None:
        self._store = store
        self._config = config if config is not None else {}

    def summary(self) -> ProfileSummary:
        stats: dict = {}
        try:
            if self._store is not None:
                stats = self._store.stats() or {}
        except Exception:
            stats = {}

        def _number(key: str, cast):
            try:
                return cast(stats.get(key) or 0)
            except (TypeError, ValueError):
                return cast(0)

        return ProfileSummary(
            nickname=get_profile_nickname(self._config),
            device_label=default_profile_nickname(),
            total_seconds=_number("total_seconds", float),
            month_minutes=_number("month_minutes", int),
            today_minutes=_number("today_minutes", int),
            streak=_number("streak", int),
            active_days=_number("active_days", int),
        )
