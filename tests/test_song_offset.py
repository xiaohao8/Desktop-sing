# -*- coding: utf-8 -*-
"""单曲歌词偏移记忆：键的构成、写入/清除、异常数据的兜底。

这块直接影响「下次听同一首，偏移还记不记得」：
  · 同名不同版本靠时长/songId 区分，不能串；
  · 小于 0.05s 等于没调，要清掉而不是存一堆 0.01；
  · 超过 30s 的「偏移」是匹配错了，绝不能套用；
  · 文件半截/损坏时按空表处理，下一次写入还能救回来。
"""
import json
import os

import media.song_offset as O

SONG = {"title": "晴天", "artist": "周杰伦"}


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return os.path.join(str(tmp_path), "Desktop-sing", "song_offsets.json")


def test_key_distinguishes_versions_by_duration():
    assert O.key_for(SONG, 269.4) != O.key_for(SONG, 271.0)
    assert O.key_for(SONG, 269.4).startswith("晴天|周杰伦|269")


def test_key_prefers_platform_song_id():
    with_id = dict(SONG, song_id=12345)
    assert O.key_for(with_id, 269) == "晴天|周杰伦|269|#song_id:12345"
    assert O.key_for({"title": ""}, 269) == ""


def test_put_then_get_roundtrip(tmp_path, monkeypatch):
    path = _setup(tmp_path, monkeypatch)
    assert O.put(SONG, 269, 0.45) is True
    assert os.path.isfile(path)
    assert O.get(SONG, 269) == 0.45


def test_tiny_value_clears_instead_of_storing(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    O.put(SONG, 269, 0.4)
    O.put(SONG, 269, 0.01)
    assert O.get(SONG, 269) == 0.0


def test_no_write_when_clearing_missing_entry(tmp_path, monkeypatch):
    path = _setup(tmp_path, monkeypatch)
    assert O.put(SONG, 269, 0.0) is True
    assert not os.path.isfile(path)


def test_absurd_offset_is_rejected(tmp_path, monkeypatch):
    path = _setup(tmp_path, monkeypatch)
    O.put(SONG, 269, 45.0)          # 超过 30s 视为「匹配错了」，只清除不写入
    assert O.get(SONG, 269) == 0.0
    assert not os.path.isfile(path)


def test_corrupt_file_recovers_on_next_write(tmp_path, monkeypatch):
    path = _setup(tmp_path, monkeypatch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert O.get(SONG, 269) == 0.0
    assert O.put(SONG, 269, 0.3) is True
    with open(path, encoding="utf-8") as f:
        assert json.load(f)
    assert O.get(SONG, 269) == 0.3
