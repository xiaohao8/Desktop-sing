# -*- coding: utf-8 -*-
"""换歌抖动抑制（CHURN_HOLD）的单测。

背景：2026-12-15 00:07 醉里音乐在 SMTC 里每 2 秒换一首歌、位置永远是 0~3s，
界面跟着每秒换标题、歌词反复重锚。规则见 media/watcher.py::_churn_gate。
"""
from media.watcher import CHURN_HOLD, _churn_gate


def _step(cur, cur_ts, key, now, pk, ps, hits):
    adopt, npk, nps, nhits = _churn_gate(cur, cur_ts, pk, ps, key, now, hits)
    return adopt, npk, nps, nhits


def test_first_song_adopted_immediately():
    adopt, _, _, _ = _churn_gate(None, 0.0, None, 0.0, ("晴天", "周杰伦"), 100.0)
    assert adopt is True


def test_normal_switch_is_not_delayed():
    # 上一首已经放了 30 秒，正常换歌必须立刻切
    adopt, _, _, _ = _churn_gate(("晴天", "周杰伦"), 70.0, None, 0.0,
                                 ("夜曲", "周杰伦"), 100.0)
    assert adopt is True


def test_rapid_change_is_held_back():
    # 落地 0.5s 又换：先压住
    adopt, pk, ps, hits = _churn_gate(("晴天", "周杰伦"), 99.5, None, 0.0,
                                      ("夜曲", "周杰伦"), 100.0)
    assert adopt is False
    assert pk == ("夜曲", "周杰伦") and ps == 100.0 and hits == 1


def test_held_song_is_adopted_once_stable():
    _, pk, ps, hits = _churn_gate(("晴天", "周杰伦"), 99.5, None, 0.0,
                                  ("夜曲", "周杰伦"), 100.0)
    adopt, _, _, _ = _churn_gate(("晴天", "周杰伦"), 99.5, pk, ps,
                                 ("夜曲", "周杰伦"), 100.0 + CHURN_HOLD + 0.1, hits)
    assert adopt is True


def test_continuous_flipping_never_lands():
    # 每秒一首：即便上一首「落地够久」，连换超过两首就不许落地
    cur, cur_ts = ("晴天", "周杰伦"), 99.5
    pk, ps, hits = None, 0.0, 0
    t = 100.0
    landed = []
    for name in ("夜曲", "发如雪", "东风破", "菊花台", "七里香", "晴天2", "搁浅"):
        t += 1.0
        adopt, pk, ps, hits = _step(cur, cur_ts, (name, "周杰伦"), t, pk, ps, hits)
        landed.append(adopt)
    assert not any(landed), landed
    assert cur == ("晴天", "周杰伦")
