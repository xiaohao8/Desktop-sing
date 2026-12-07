# -*- coding: utf-8 -*-
"""在线歌词候选整理（后端）：预览清洗、自动选中标记、空歌名不打网络。

手动搜索的前台入口已按产品要求移除（搜索只在后端做，自动匹配出结果），
这里只锁后端 `search_lyrics_candidates` 的行为，防止后续接回任何前端时
候选表口径被改坏。
"""
import pytest

from lyrics import fetch as F


def _by_src():
    return {
        "qq": {"lines": [[20.0, "故事的小黄花"], [30.0, "从出生那年就飘着"]],
               "words": {}, "trans": [], "singer": "周杰伦",
               "name": "晴天", "cand_duration": 240.0},
        "netease": {"lines": [[21.0, "刮风这天"], [31.0, "我试过握着你手"]],
                    "words": {0: [[21.0, 2.0, "刮风这天"]]},
                    "trans": [[21.0, "The windy day"]], "singer": "周杰伦",
                    "name": "晴天", "cand_duration": 241.0},
    }


def test_title_line_with_english_alias_removed():
    assert F.is_info_line("晴天 - 周杰伦 (Jay Chou)", "周杰伦") is True
    assert F.is_info_line("聚散-离合", "周杰伦") is False


def test_preview_rows_are_cleaned_not_raw_title_line(monkeypatch):
    by = {"kugou": {"lines": [[0.0, "晴天 - 周杰伦 (Jay Chou)"],
                              [29.264, "故事的小黄花"]],
                    "words": {}, "trans": [], "singer": "周杰伦"}}
    monkeypatch.setattr(F, "_gather_sources",
                        lambda *a, **k: ([], {}, [], None, "kugou", by, True, False, []))
    r = F.search_lyrics_candidates("晴天", "周杰伦", duration=240)
    kugou = next(c for c in r["cands"] if c["src"] == "kugou")
    assert kugou["preview"][0] == "故事的小黄花"
    assert kugou["preview_rows"][0] == [29.264, "故事的小黄花"]
    assert "晴天 - 周杰伦" not in "".join(kugou["preview"])


def test_search_candidates_preview_and_auto(monkeypatch):
    by = _by_src()

    def fake_gather(*_a, **_k):
        return ([], {}, [], None, "qq", by, True, False, [])

    monkeypatch.setattr(F, "_gather_sources", fake_gather)
    r = F.search_lyrics_candidates("晴天", "周杰伦", duration=240)
    assert r["title"] == "晴天" and len(r["cands"]) == 2
    qq = next(c for c in r["cands"] if c["src"] == "qq")
    assert qq["auto"] is True and qq["preview"][0] == "故事的小黄花"
    assert any(c["src"] == "netease" and c["words"] for c in r["cands"])


def test_search_empty_title_skips_network(monkeypatch):
    called = []
    monkeypatch.setattr(F, "_gather_sources",
                        lambda *a, **k: called.append(1))
    r = F.search_lyrics_candidates("", "周杰伦")
    assert called == [] and r["cands"] == []


def test_local_source_is_gone():
    """本地歌词文件夹已移除：抓取链路不得再带本地源。"""
    import lyrics as pkg

    assert not hasattr(pkg, "local")
    with pytest.raises(ImportError):
        __import__("lyrics.local")
