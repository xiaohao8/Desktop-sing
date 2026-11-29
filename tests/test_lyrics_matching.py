# -*- coding: utf-8 -*-
"""歌词候选版本匹配：英文歌不能把 Live/Karaoke 版当录音室版。"""
import lyrics.fetch as F


def _candidate(name, singer="Taylor Swift"):
    return {"name": name, "singer": singer, "duration": 213.0}


def test_plain_studio_preferred_over_live_and_karaoke():
    cands = [
        _candidate("Welcome To New York (Karaoke Version)"),
        _candidate("Welcome To New York (Live)"),
        _candidate("Welcome To New York"),
    ]
    picked = F._match_candidates(cands, "Welcome To New York", "Taylor Swift",
                                 duration=213.0)
    assert [c["name"] for c in picked] == ["Welcome To New York"]


def test_karaoke_candidate_is_penalized():
    assert F.version_tags("Welcome To New York (Karaoke Version)") == {"karaoke"}
    assert F.version_tags("Welcome To New York (2014 David Letterman现场)") == {"live"}
    karaoke = F.version_fit(set(), 213.0, "Welcome To New York (Karaoke Version)", 213.0)
    plain = F.version_fit(set(), 213.0, "Welcome To New York", 213.0)
    assert karaoke < plain


def test_plain_title_has_no_version_tag():
    assert F.version_tags("Welcome To New York") == set()


def test_kugou_live_version_loses_to_plain_studio_version():
    cands = [
        _candidate("Welcome To New York (2014 David Letterman现场)", "Taylor Swift"),
        _candidate("Welcome To New York", "Taylor Swift"),
    ]
    picked = F._match_candidates(cands, "Welcome To New York", "Taylor Swift",
                                 duration=212.6)
    assert picked[0]["name"] == "Welcome To New York"