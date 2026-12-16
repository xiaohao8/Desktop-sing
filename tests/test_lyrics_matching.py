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


def test_singer_tokens_split_multi_artist():
    """多歌手字段必须拆开：旧实现先替换空格再 norm_text，空格被删净后只剩一个词元。"""
    assert F._singer_tokens("周杰伦 / 杨瑞代") == {"周杰伦", "杨瑞代"}
    assert F._singer_matches("周杰伦", "周杰伦 / 杨瑞代") is True
    assert F._singer_matches("周杰伦", "费玉清 feat. 周杰伦") is True
    assert F._singer_tokens("Taylor Swift") == {"taylorswift"}
    assert F._singer_matches("Taylor Swift", "Taylor Lautner") is False


def test_singer_alias_matches_english_name():
    """海外源把歌手写成英文名时，中文名也必须认得出同一人。

    实机日志反复出现 `no candidate singer matches '周杰伦'`：LRCLIB 侧是
    Jay Chou，纯词元匹配判不出来，只能退化成纯歌名匹配，容易选到同名
    Live/翻唱版，时间轴跟着错。别名表就是为这条链路补的。
    """
    assert F._singer_matches("周杰伦", "Jay Chou") is True
    assert F._singer_matches("陈奕迅", "Eason Chan") is True
    assert F._singer_matches("邓紫棋", "G.E.M.") is True
    assert F._singer_matches("周深", "Charlie Zhou") is True
    # 不能因为表里有 jay 就把不相干的 Jay 系歌手放进来
    assert F._singer_matches("周杰伦", "Jay Sean") is False
    assert F._singer_matches("周杰伦", "Jay Park") is False


def test_audit_tolerates_legit_25s_instrumental_gap():
    """226.7s 的歌在 100.0→125.8 有 25.8s 间奏空档，不能误判成坏词。"""
    times = list(range(0, 96, 6)) + [100.0, 125.8] + list(range(128, 227, 6))
    lines = [[t, "l%d" % i] for i, t in enumerate(times)]
    assert _audit(226.7, lines)[0] is False


def test_audit_tolerates_33s_instrumental_gap_near_tail():
    """实测《七里香》298.7s：129→162s 有 33s 纯伴奏空档，末行 264s。

    旧门槛 max(28s, 10%)=29.9s 会判坏，每首歌白打一轮接口、回来还是同一份。
    2026-12-14 放宽到 max(38s, 12%)=38s 后必须放过。
    """
    times = list(range(0, 130, 6)) + [129.0, 162.0] + list(range(165, 265, 6))
    lines = [[t, "l%d" % i] for i, t in enumerate(times)]
    assert _audit(298.7, lines)[0] is False
    # 仍要抓住更明显的「只覆盖前段」：同样时长下 45s 空档必须判坏
    bad_times = list(range(0, 130, 6)) + [129.0, 174.0] + list(range(177, 265, 6))
    assert _audit(298.7, [[t, "x"] for t in bad_times])[0] is True


def test_original_artist_hint_counts_as_singer_match():
    """翻唱条目把「原唱：周杰伦」写在歌名里 → 不该被当成错配淘汰。

    2026-12-14 22:36 实测：搜「七里香 周杰伦」，网易云/QQ 前几名全是
    `七里香(原唱：周杰伦)` / `搁浅(原唱：周杰伦)` 这类翻唱条目，singer 字段
    写的是翻唱者（孙颖、沈幼楚…），于是整批被判「歌手全不匹配」，退回纯歌名
    猜测，同名不同版的时间轴跟着错 —— 用户看到的就是「歌词和播放对不上」。
    """
    assert F._original_artist_hint("七里香(原唱：周杰伦)") == "周杰伦"
    assert F._original_artist_hint("搁浅（原唱: 周杰伦）") == "周杰伦"
    assert F._original_artist_hint("七里香") == ""

    cands = [
        {"name": "七里香(原唱：周杰伦)", "singer": "孙颖 (SunYing)",
         "duration": 298.0},
        {"name": "七里香(DJ版)", "singer": "DJ阿智", "duration": 300.0},
    ]
    picked = F._match_candidates(cands, "七里香", "周杰伦", duration=298.7)
    assert [c["singer"] for c in picked] == ["孙颖 (SunYing)"], picked


def test_lyric_language_mismatch_is_penalized():
    """中文歌名 + 整篇英文词 → 重罚（真机「周杰伦的歌配 19 行英文」）。

    2026-12-14 23:00 实测：客户端里播中文歌，标题兜底把某个英文条目顶上来，
    整首歌词是 `but i'm feeling that i will…`，用户看到的就是完全对不上。
    """
    cn = [[0.0, "手中的铅笔在纸上来来回回"], [5.0, "我用几行字形容你是我的谁"]]
    en = [[0.0, "but i'm feeling that i will"] for _ in range(19)]
    assert F._looks_other_language("七里香", cn) is False
    assert F._looks_other_language("七里香", en) is True
    # 英文标题配英文词：正常，不能误伤
    assert F._looks_other_language("Love Story", en) is False
    base = F.score_lyrics(en, None, None, 240.0, "周杰伦", "周杰伦", "七里香")
    good = F.score_lyrics(cn, None, None, 240.0, "周杰伦", "周杰伦", "七里香")
    assert good - base >= 45, (good, base)
