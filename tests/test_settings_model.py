# -*- coding: utf-8 -*-
"""设置行模型单元测试（纯数据层，不依赖 Qt）。"""
from ui.settings_model import SettingsGroup, SettingsRow, default_groups


def test_settings_row_defaults():
    row = SettingsRow(key="appearance", control="segmented", label="外观")
    assert row.hint == ""
    assert row.constraint is None
    assert row.getter is None and row.setter is None
    assert row.options == ()
    assert row.minimum == 0 and row.maximum == 100 and row.step == 1


def test_settings_group_holds_rows_in_order():
    rows = [
        SettingsRow(key="theme", control="swatch", label="主题"),
        SettingsRow(key="motion", control="switch", label="动效"),
    ]
    group = SettingsGroup(key="appearance", title="外观", rows=rows)
    assert [row.key for row in group.rows] == ["theme", "motion"]


def test_settings_row_callbacks_roundtrip():
    store = {"value": False}
    row = SettingsRow(
        key="switch",
        control="switch",
        label="开关",
        getter=lambda: store["value"],
        setter=lambda value: store.update(value=bool(value)),
        constraint=lambda: True,
    )
    assert row.constraint() is True
    assert row.getter() is False
    row.setter(True)
    assert row.getter() is True

def test_settings_row_constraint_can_hide_unsupported_feature():
    """不支持的设置项由 constraint=False 整行隐藏，不留假开关。"""
    row = SettingsRow(
        key="unsupported",
        control="switch",
        label="系统不支持",
        constraint=lambda: False,
    )
    assert row.constraint() is False

def test_default_groups_cover_five_business_areas():
    groups = default_groups()
    assert [group.key for group in groups] == [
        "appearance", "playback", "lyrics", "data", "about"]
    assert [group.title for group in groups] == [
        "外观", "播放", "歌词", "数据与缓存", "关于"]
