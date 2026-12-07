# -*- coding: utf-8 -*-
"""窗口标题兜底认曲：只认「曲名 - 歌手」，应用名/视频页一律拒绝。

这是 SMTC 不可用时的最后一条退路（网易云商店版常见），认错比认不出更糟：
错歌名会拉来一份完全无关的歌词，所以格式要求偏严。
"""
from media.title_source import parse_media_title as P


def test_normal_title():
    assert P("出现又离开 (Live) - 梁博") == ("出现又离开 (Live)", "梁博")


def test_artist_first_order():
    assert P("梁博 - 出现又离开", "artist_first") == ("出现又离开", "梁博")


def test_hyphen_without_spaces_is_not_a_separator():
    assert P("Loves Me Not-Taylor Swift") is None


def test_app_window_titles_are_rejected():
    assert P("网易云音乐") is None
    assert P("桌面歌词 - 设置") is None
    assert P("QQ音乐 - 迷你播放器") is None


def test_empty_side_is_rejected():
    assert P(" - 梁博") is None
    assert P("晴天 - ") is None
    assert P("") is None


def test_extra_spaces_are_trimmed():
    assert P("  晴天  -  周杰伦  ") == ("晴天", "周杰伦")
