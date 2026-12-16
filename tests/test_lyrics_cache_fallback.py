# -*- coding: utf-8 -*-
"""缓存时间轴不符时：网络全挂也要有词兜底（2026-12-13 真机）

现场：醉里音乐放《富士山下》，缓存里那份歌词末行与曲目时长差得多 →
每次启动都「丢弃重取」；此时 lrclib 直连/换 IP 全部 SSL 握手超时、国内源
预算耗尽，结果整首歌停在占位文案。用户要的是「别整首歌没词」，所以这份
被判坏的缓存必须留着当最后一道兜底。
"""
import json

from lyrics import fetch as F


def test_broken_cache_used_when_all_sources_empty(tmp_path, monkeypatch):
    cp = tmp_path / "cache.json"
    cp.write_text(json.dumps({
        "v": 4,
        "lines": [[10.0, "第一句"], [20.0, "第二句"]],   # 只覆盖到 20s
        "words": {}, "trans": [], "roma": [], "sk": True, "cands": [],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(F, "_cache_path", lambda key: str(cp))
    by = {"qq": {"lines": [], "words": {}, "trans": [], "singer": ""}}
    monkeypatch.setattr(
        F, "_gather_sources",
        lambda *a, **k: ([], {}, [], None, "", by, True, False, []))

    lines, _words, _cover, _trans, singer_ok, _down, _roma, _cands = \
        F.fetch_lyrics("富士山下", "陈奕迅", duration=296.3)
    assert lines, "网络全挂时必须用那份「时长不符」的缓存兜底"
    assert lines[0][1] == "第一句"
    assert singer_ok is True


def test_broken_cache_not_used_when_network_has_lyrics(tmp_path, monkeypatch):
    cp = tmp_path / "cache.json"
    cp.write_text(json.dumps({
        "v": 4,
        "lines": [[10.0, "旧版本第一句"], [20.0, "旧版本第二句"]],
        "words": {}, "trans": [], "roma": [], "sk": True, "cands": [],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(F, "_cache_path", lambda key: str(cp))
    good = [[0.0, "新版本第一句"], [30.0, "新版本第二句"], [280.0, "新版本末句"]]
    by = {"qq": {"lines": good, "words": {}, "trans": [], "singer": "陈奕迅",
                 "name": "富士山下", "cand_duration": 296.0}}
    monkeypatch.setattr(
        F, "_gather_sources",
        lambda *a, **k: (good, {}, [], None, "qq", by, True, False, []))

    lines, *_ = F.fetch_lyrics("富士山下", "陈奕迅", duration=296.3)
    assert lines == good, "拿到了完整歌词就不该再用旧缓存"
