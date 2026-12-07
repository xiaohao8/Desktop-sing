# -*- coding: utf-8 -*-
"""SMTC 状态桥接：正向（还在放却报暂停）与反向（已暂停却报在放）。

这两条规则决定了「用户按下暂停后歌词还走不走」「播放器僵死时歌词冻不冻」，
错误方向都能被用户一眼看见，因此三条判据必须同时成立、宁可漏判。
"""
from media.watcher import (_aumid_process, _calib_is_stale_snapshot,
                           _effective_tick_status, _parse_mmss,
                           _smtc_zombie_bridge, _status_name,
                           _stuck_playing_bridge)


class _PS:
    def __init__(self, name):
        self.name = name


def test_zombie_bridge_requires_all_three_conditions():
    assert _smtc_zombie_bridge("PAUSED", True, True, False, 2) is True
    assert _smtc_zombie_bridge("PAUSED", True, False, True, 2) is True
    assert _smtc_zombie_bridge("PLAYING", True, True, True, 5) is False
    assert _smtc_zombie_bridge("PAUSED", False, True, True, 5) is False
    assert _smtc_zombie_bridge("PAUSED", True, True, True, 1) is False  # 未防抖
    assert _smtc_zombie_bridge("PAUSED", True, False, False, 5) is False


def test_effective_status_prefers_bridge():
    assert _effective_tick_status("PAUSED", True) == "PLAYING"
    assert _effective_tick_status("STOPPED", True) == "PLAYING"
    assert _effective_tick_status("PLAYING", True) == "PLAYING"
    assert _effective_tick_status("PAUSED", False) == "PAUSED"


def test_stuck_playing_bridge_needs_frozen_time_and_silence():
    assert _stuck_playing_bridge("PLAYING", 3.0, True, 2) is True
    assert _stuck_playing_bridge("PLAYING", 2.4, True, 2) is False   # 未到 2.5s
    assert _stuck_playing_bridge("PLAYING", 9.0, False, 5) is False  # 还有声音
    assert _stuck_playing_bridge("PLAYING", 9.0, True, 1) is False   # 未防抖
    assert _stuck_playing_bridge("PAUSED", 9.0, True, 5) is False


def test_status_name_prefers_enum_name_over_numeric_str():
    assert _status_name(_PS("PLAYING")) == "PLAYING"
    assert _status_name("PlaybackStatus.PAUSED") == "PAUSED"
    assert _status_name("4") == "4"


def test_aumid_process_handles_desktop_and_packaged_ids():
    assert _aumid_process(r"C:\Program Files\QQMusic\QQMusic.exe") == "qqmusic"
    assert _aumid_process("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "spotify"
    assert _aumid_process("") == ""


def test_calib_stale_snapshot_only_when_value_unchanged():
    assert _calib_is_stale_snapshot(100.0, None) is False
    assert _calib_is_stale_snapshot(100.0, 100.0) is True
    assert _calib_is_stale_snapshot(100.3, 100.0) is False


def test_parse_mmss_is_strict():
    assert _parse_mmss("03:59") == 239.0
    assert _parse_mmss(" 03:59 ") == 239.0
    assert _parse_mmss("3:59") == 239.0
    assert _parse_mmss("03:60") is None
    assert _parse_mmss("abc") is None
