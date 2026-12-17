# -*- coding: utf-8 -*-
"""ProfileService 单元测试：统计聚合与缺失降级。"""
from app.profile_service import ProfileService


class _Store:
    def __init__(self, data):
        self.data = data

    def stats(self):
        return self.data


class _BrokenStore:
    def stats(self):
        raise RuntimeError("boom")


def test_summary_aggregates_stats():
    summary = ProfileService(_Store({
        "total_seconds": 7200.0,
        "month_minutes": 90,
        "today_minutes": 12,
        "streak": 3,
        "active_days": 9,
    }), {"profile_nickname": "小豪"}).summary()
    assert summary.nickname == "小豪"
    assert summary.device_label
    assert summary.total_seconds == 7200.0
    assert summary.month_minutes == 90
    assert summary.today_minutes == 12
    assert summary.streak == 3
    assert summary.active_days == 9


def test_summary_degrades_to_zero_when_stats_missing():
    summary = ProfileService(_Store(None), {}).summary()
    assert summary.total_seconds == 0.0
    assert summary.month_minutes == 0
    assert summary.today_minutes == 0
    assert summary.streak == 0
    assert summary.active_days == 0
    assert summary.nickname
    assert summary.device_label


def test_summary_degrades_when_store_raises():
    summary = ProfileService(_BrokenStore(), {}).summary()
    assert summary.total_seconds == 0.0
    assert summary.month_minutes == 0


def test_nickname_defaults_to_device_name():
    summary = ProfileService(None, {}).summary()
    assert summary.nickname == summary.device_label
