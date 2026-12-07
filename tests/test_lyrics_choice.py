# -*- coding: utf-8 -*-
"""「这首歌用哪个歌词源」的记忆与轮换。

用户按「换一个歌词源」选定后必须记住，否则每次播这首都在赌匹配；
但同名不同版本不能串（键里带时长），候选级 pin 还要带上首尾行指纹。
"""
import json
import os

import media.lyrics_choice as C

SONG = {"title": "晴天", "artist": "周杰伦"}


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return os.path.join(str(tmp_path), "Desktop-sing", "lyrics_choice.json")


def test_put_get_roundtrip(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    assert C.put(SONG, 269, "kugou") is True
    assert C.get(SONG, 269) == "kugou"


def test_unknown_source_rejected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    assert C.put(SONG, 269, "spotify") is False
    assert C.get(SONG, 269) == ""


def test_next_after_rotation_and_wrap(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    assert C.next_after(SONG, 269) == "qq"          # 自动 → 第一个
    C.put(SONG, 269, "qq")
    assert C.next_after(SONG, 269) == "netease"
    C.put(SONG, 269, "lrclib")
    assert C.next_after(SONG, 269) == ""            # 轮完回到自动


def test_versions_do_not_share_pin(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    C.put(SONG, 269, "qq")
    assert C.get(SONG, 271) == "", "同名不同时长不应继承另一个版本的源"


def test_candidate_pin_roundtrip(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    cand = {"src": "netease", "fp": [42, 1.5, 260.0]}
    assert C.put_cand(SONG, 269, cand) is True
    assert C.get(SONG, 269) == "netease"
    got = C.get_cand(SONG, 269)
    assert got == {"src": "netease", "fp": [42, 1.5, 260.0]}
    C.put_cand(SONG, 269, None)                     # 恢复自动匹配
    assert C.get_cand(SONG, 269) is None


def test_corrupt_file_recovers(tmp_path, monkeypatch):
    path = _setup(tmp_path, monkeypatch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("[broken")
    assert C.get(SONG, 269) == ""
    assert C.put(SONG, 269, "qq") is True
    with open(path, encoding="utf-8") as f:
        assert json.load(f)
