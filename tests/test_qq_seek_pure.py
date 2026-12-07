# -*- coding: utf-8 -*-
"""QQ 进度条点击的纯参数逻辑（不碰 Win32）。

这里每一条都是「防误触」的闸门：进度条判定太松会点到播放键/音量键，
回验太松会把没跳成功的点击当成成功。
"""
from media.qq_seek import BAR_CONTROL_TYPE, click_point, is_progress_bar, parse_time, verdict


def test_progress_bar_accepts_flat_long_bar():
    assert is_progress_bar(BAR_CONTROL_TYPE, 600, 4, win_width=1200,
                           y=700, win_top=100, win_height=800)


def test_progress_bar_rejects_tall_or_short_controls():
    assert not is_progress_bar(BAR_CONTROL_TYPE, 600, 0)      # 高度 0
    assert not is_progress_bar(BAR_CONTROL_TYPE, 600, 7)      # 太高，像按钮
    assert not is_progress_bar(50000, 600, 4)                 # 不是 ToolBar
    assert not is_progress_bar(BAR_CONTROL_TYPE, 299, 4)      # 太短


def test_progress_bar_checks_width_ratio_and_vertical_position():
    assert not is_progress_bar(BAR_CONTROL_TYPE, 400, 4, win_width=1200)
    assert not is_progress_bar(BAR_CONTROL_TYPE, 600, 4, win_width=1200,
                               y=300, win_top=100, win_height=800)   # 不在底部 40%


def test_click_point_midline_and_clamped_ratio():
    assert click_point((100, 200, 600, 4), 0.0) == (100, 202)
    assert click_point((100, 200, 600, 4), 1.0) == (700, 202)
    assert click_point((100, 200, 600, 4), -0.5) == (100, 202)
    assert click_point((100, 200, 600, 4), 1.5) == (700, 202)


def test_click_point_handles_one_pixel_height():
    # 1px 高的条：中线换算成 top+0.5，round 取偶落到 top，仍在矩形内
    assert click_point((10, 10, 100, 1), 0.5) == (60, 10)


def test_parse_time():
    assert parse_time("03:07") == 187
    assert parse_time(" 12:00 ") == 720
    assert parse_time("1:5") is None
    assert parse_time("abc") is None
    assert parse_time("") is None


def test_verdict_tolerance_and_missing_values():
    assert verdict(187.0, 187.0) is True
    assert verdict(190.0, 187.0) is True          # 差 3.0s 仍在容差内
    assert verdict(190.1, 187.0) is False
    assert verdict(None, 187) is False
    assert verdict(187, None) is False
