# -*- coding: utf-8 -*-
"""同时间戳双语 LRC：原文进 lines，译文进 trans，重复句去重。"""
from lyrics import fetch as F


def test_same_timestamp_english_translation_becomes_trans():
    text = (
        "[ti:晴天]\n[ar:周杰伦]\n"
        "[00:20.00]故事的小黄花\n"
        "[00:20.00]The little yellow flower\n"
        "[00:25.00]从出生那年就飘着\n"
        "[00:25.00]Has been floating since the year I was born\n"
    )
    lines, _words, trans = F.parse_lyrics_auto(text)
    assert [t for _t, t in lines] == ["故事的小黄花", "从出生那年就飘着"]
    assert [t for _t, t in trans] == [
        "The little yellow flower",
        "Has been floating since the year I was born",
    ]
    assert [t for t, _x in lines] == [20.0, 25.0]
    assert [t for t, _x in trans] == [20.0, 25.0]


def test_english_original_chinese_translation():
    text = "[00:10.00]Hello world\n[00:10.00]你好世界\n"
    lines, _words, trans = F.parse_lyrics_auto(text)
    assert lines == [[10.0, "Hello world"]]
    assert trans == [[10.0, "你好世界"]]


def test_same_script_duplicate_and_duet_kept():
    text = (
        "[00:30.00]童年的荡秋千\n"
        "[00:30.00]童年的荡秋千\n"       # 完全重复 -> 去重
        "[00:31.00]男：一起唱\n"
        "[00:31.00]女：一起唱\n"          # 同文字系统不同句 -> 保留两行
    )
    lines, _words, trans = F.parse_lyrics_auto(text)
    assert len(lines) == 3
    assert lines[0] == [30.0, "童年的荡秋千"]
    assert [_x for _t, _x in lines[1:]] == ["男：一起唱", "女：一起唱"]
    assert trans == []


def test_offset_applies_to_bilingual_trans():
    text = "[offset:+1000]\n[00:20.00]原词\n[00:20.00]translation\n"
    lines, _words, trans = F.parse_lyrics_auto(text)
    assert lines == [[19.0, "原词"]]
    assert trans == [[19.0, "translation"]]


def test_parse_lrc_old_signature_unchanged():
    text = "[00:20.00]原词\n[00:20.00]translation\n"
    lines, words = F.parse_lrc(text)
    assert lines == [[20.0, "原词"]]
    assert words == {}
