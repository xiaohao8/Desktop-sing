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
# ---- 变速版（2026-12-02 实测：你要的全拿走 / 胡彦斌） -------------------------
# 酷狗返回的是「水手怕水1.2x版」的逐字：93 行、末行 234.9s，和播放器报的 252s
# 只差 17s，落进「正常长尾奏」容差，旧逻辑判它「对得上」，整首歌词越唱越早。
_SPEED_HEADER = [
    [0.0, "你要的全拿走 (水手怕水1.2x版) - 胡彦斌"],
    [6.509, "开头都是你在问"],
    [12.429, "结果总是我在等"],
]


def test_speed_tag_is_recognized():
    from lyrics import match as M
    assert M.speed_tags(_SPEED_HEADER[0][1]) == {"1.2x"}


def test_speed_variant_conflicts_with_plain_title():
    from lyrics import match as M
    play = "你要的全拿走"
    assert M.speed_conflict(_SPEED_HEADER[0][1], play) is True
    # 播放的本来就是 1.2x 版 → 不冲突
    assert M.speed_conflict(_SPEED_HEADER[0][1], "你要的全拿走 (水手怕水1.2x版)") is False
    # 普通标题 / Live 标题都不该被误伤
    assert M.speed_conflict("你要的全拿走 - 胡彦斌", play) is False
    assert M.speed_conflict("最后一页 (Live) - 王赫野", "最后一页 (Live)") is False


def test_speed_variant_scores_far_below_normal_lyric():
    slow = F.score_lyrics(_SPEED_HEADER, None, None, 252.0,
                          "胡彦斌", "胡彦斌", "你要的全拿走")
    assert slow < 0, slow
    plain = [[0.0, "你要的全拿走 - 胡彦斌"], [7.7, "开头都是你在问"]]
    assert F.score_lyrics(plain, None, None, 281.9, "胡彦斌", "胡彦斌",
                          "你要的全拿走") > slow


def test_header_title_only_reads_first_line():
    assert F.header_title(_SPEED_HEADER).startswith("你要的全拿走")
    # 第一行就是正文（时间不在 0~2s）时不算标题
    assert F.header_title([[9.3, "开头都是你在问"]]) == ""


# ---------------- 歌词与时长贴合度（复审判据） ----------------
from lyrics_overlay import LyricOverlay as _L


def _audit(dur, lines):
    return _L._audit_lyric_fit(None, dur, lines=lines)


def test_audit_ignores_empty_or_unknown_duration():
    assert _audit(0, [[0, "a", 5]]) == (False, "")
    assert _audit(200, []) == (False, "")


def test_audit_accepts_well_fitted_lyrics():
    lines = [[t, "l%d" % i] for i, t in enumerate(range(0, 220, 5))]
    assert _audit(226, lines)[0] is False


def test_audit_flags_tail_missing_half_song():
    lines = [[t, "l%d" % i] for i, t in enumerate(range(0, 214, 8))]
    bad, why = _audit(375, lines)
    assert bad is True and "末行" in why


def test_audit_flags_long_middle_gap():
    lines = [[0, "a"], [61, "b"], [70, "c"], [95, "d"]]
    assert _audit(100, lines)[0] is True


def test_audit_tolerates_legit_25s_instrumental_gap():
    """226.7s 的歌在 100.0→125.8 有 25.8s 间奏空档，不能误判成坏词。"""
    times = list(range(0, 96, 6)) + [100.0, 125.8] + list(range(128, 227, 6))
    lines = [[t, "l%d" % i] for i, t in enumerate(times)]
    assert _audit(226.7, lines)[0] is False
