# -*- coding: utf-8 -*-
"""播放位置时间轴：SMTC 快照 → 此刻位置的折算规则。

这里锁住几条用户能直接看见的行为：
  · 播放中位置按真实时间推进；
  · 暂停后位置不再涨；
  · 播放器把 position 短暂报成 0（占位采样）不许把歌词甩回第一句；
  · 用户真的拖回开头（带新时间戳）必须立刻生效；
  · 相邻两行之间的小幅回跳按取整抖动处理，不许跳字。
"""
import math

import pytest

from media import timeline as TL

T = 1_700_000_000.0


def test_clamp_keeps_position_in_song():
    assert TL._clamp(-3, 100) == 0.0
    assert TL._clamp(130, 100) == 100.0
    assert TL._clamp(130, 0) == 130.0        # 时长未知只保证非负


def test_believable_rejects_missing_future_and_ancient():
    assert TL.believable(None, T, 300) is False
    assert TL.believable(0, T, 300) is False
    assert TL.believable(T + 5, T, 300) is False          # 超前太多
    assert TL.believable(T + 0.5, T, 300) is True         # 允许轻微时钟偏差
    assert TL.believable(T - 361, T, 300) is False        # 比歌长还老
    assert TL.believable(T - 120, T, 300) is True


def test_fit_rate_needs_enough_spread_and_samples():
    assert TL.fit_rate([(0, 0)] * 5) is None
    pts = [(i, i) for i in range(6)]                      # 跨度为 5s < 10s
    assert TL.fit_rate(pts) is None
    pts = [(i * 2.0, i * 2.0) for i in range(8)]           # 1.0x
    assert TL.fit_rate(pts) == pytest.approx(1.0)
    pts = [(i * 2.0, i * 3.0) for i in range(8)]           # 1.5x
    assert TL.fit_rate(pts) == pytest.approx(1.5)


def test_rate_trusted_prefers_reported_until_clearly_off():
    assert TL.rate_trusted(1.0, None) == 1.0
    assert TL.rate_trusted(1.0, 40.0) == 1.0               # 离谱值直接忽略
    assert TL.rate_trusted(1.0, 1.002) == 1.0              # 0.2% 偏差不折腾
    assert TL.rate_trusted(1.0, 1.2) == 1.2
    assert TL.rate_trusted(0, 1.2) == 1.2                  # 上报非法就用学习值


def test_position_advances_while_playing():
    tr = TL.TimelineTracker()
    assert tr.observe("A", 10.0, None, 300.0, True, T) == pytest.approx(10.0)
    assert tr.observe("A", 10.0, None, 300.0, True, T + 5) == pytest.approx(15.0)


def test_position_freezes_when_paused():
    tr = TL.TimelineTracker()
    tr.observe("A", 10.0, None, 300.0, True, T)
    assert tr.observe("A", 15.0, None, 300.0, False, T + 5) == pytest.approx(15.0)
    assert tr.observe("A", 15.0, None, 300.0, False, T + 65) == pytest.approx(15.0)


def test_placeholder_zero_does_not_rewind():
    tr = TL.TimelineTracker()
    tr.observe("A", 100.0, T, 300.0, True, T)
    # 状态切换时播放器把 position 报成 0，但时间戳没变 → 占位采样
    pos = tr.observe("A", 0.0, T, 300.0, True, T + 1)
    assert pos > 95.0


def test_real_seek_to_start_is_honoured():
    tr = TL.TimelineTracker()
    tr.observe("A", 100.0, T, 300.0, True, T)
    # 用户拖回开头：播放器带了新时间戳
    pos = tr.observe("A", 0.0, T + 2, 300.0, True, T + 2)
    assert pos == pytest.approx(0.0)


def test_small_back_jitter_is_suppressed():
    tr = TL.TimelineTracker()
    tr.observe("A", 100.0, T, 300.0, True, T)
    pos = tr.observe("A", 99.4, T + 1, 300.0, True, T + 1)
    assert pos == pytest.approx(100.0)


def test_new_session_restarts_cleanly():
    tr = TL.TimelineTracker()
    tr.observe("A", 200.0, T, 300.0, True, T)
    pos = tr.observe("B", 3.0, None, 180.0, True, T + 1)
    assert pos == pytest.approx(3.0)
    assert tr._learned is None


def test_seeked_anchors_immediately_then_keeps_advancing():
    tr = TL.TimelineTracker()
    tr.observe("A", 100.0, T, 300.0, True, T)
    tr.seeked("A", 250.0, T + 2, 300.0)
    # 播放器还没推新样本：沿用锚点按真实时间前进
    assert tr.observe("A", 100.0, T, 300.0, True, T + 4) >= 250.0
