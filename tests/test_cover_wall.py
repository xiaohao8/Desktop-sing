# -*- coding: utf-8 -*-
"""CoverWall 纯函数与视图对象映射测试。"""
from ui.cover_wall import CoverWall, TrackItem


def test_columns_for_boundaries():
    assert CoverWall.columns_for(0) == 2
    assert CoverWall.columns_for(143) == 2
    assert CoverWall.columns_for(288) == 2
    assert CoverWall.columns_for(431) == 2
    assert CoverWall.columns_for(432) == 3
    assert CoverWall.columns_for(576) == 4
    assert CoverWall.columns_for(1000) == 6


def test_track_item_from_mapping():
    item = TrackItem.from_mapping({
        "k": "song-key",
        "title": "陪我长大",
        "artist": "段奥娟",
        "seconds": 204.0,
    })
    assert item.key == "song-key"
    assert item.title == "陪我长大"
    assert item.artist == "段奥娟"
    assert item.duration == 204.0


def test_track_item_from_empty_mapping():
    item = TrackItem.from_mapping({})
    assert item.key == ""
    assert item.title == ""
    assert item.artist == ""
