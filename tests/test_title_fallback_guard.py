# -*- coding: utf-8 -*-
"""SMTC 短暂失联时，窗口标题源不许拿「别的 App 的歌」顶上来（2026-12-13 真机）

现场日志（pid 69100，日志 23:31:38 → 23:31:58）：
  poll error: OSError [WinError -2147023170] 远程过程调用失败
  SMTC 无可用会话，改用窗口标题兜底源：qqmusic（'你的温度' - '蔡健雅'）
  SMTC 会话切换: 'title:qqmusic' -> 'electron.exe'
醉里音乐正在放，SMTC 一次 RPC 失败就让「QQ 音乐暂停后仍挂着 ACTIVE 音频会话」的
窗口标题接管了 18 秒，界面显示的是另一首完全不相干的歌 —— 用户看到的就是
「播放和歌词对不上」。判定抽成纯函数，这里钉住四条边界。
"""
from media.watcher import should_adopt_title_fallback as A

INFO_QQ = {"title": "你的温度", "artist": "蔡健雅", "proc": "qqmusic",
           "status": "PLAYING"}


def test_foreign_title_blocked_right_after_smtc_gap():
    ok, why = A("electron.exe", ("七里香", "周杰伦"), INFO_QQ, 100.0, 101.0)
    assert ok is False and why == "foreign-track"


def test_same_track_title_allowed():
    """标题源报的就是当前这首：SMTC 只是抖了一下，接管无害（也不打断画面）。"""
    ok, why = A("electron.exe", ("你的温度", "蔡健雅"), INFO_QQ, 100.0, 101.0)
    assert ok is True and why == "same-track"


def test_title_allowed_after_grace():
    """真断供：宽限期过后仍要允许兜底，否则没有 SMTC 的播放器就永远没歌词。"""
    ok, why = A("electron.exe", ("七里香", "周杰伦"), INFO_QQ, 100.0, 116.0)
    assert ok is True and why == "grace-over"


def test_title_allowed_when_smtc_never_seen():
    """这台机器根本没有 SMTC 会话（网易云商店版 A/B 未命中）→ 必须允许兜底。"""
    assert A("", None, INFO_QQ, 0.0, 500.0) == (True, "no-smtc-ever")


def test_already_on_title_keeps_updating():
    """已经在用标题源供数：标题换歌必须继续接管，否则界面停在上一条。"""
    assert A("title:qqmusic", ("你的温度", "蔡健雅"), INFO_QQ, 0.0, 101.0) == (
        True, "already-title")


def test_title_scan_prefers_audible_process(monkeypatch):
    """多个播放器窗口同时挂着时，标题源必须选真的在出声的那个。

    实测 2026-12-13：QQ 音乐暂停但窗口标题还在，《你的温度》被按 EnumWindows
    顺序选中；同机醉里音乐/网易云在放时界面就锁到了别的歌上。
    """
    from media import title_source as TS

    class _Audio:
        def __init__(self, active):
            self.active = active

        def is_active(self, aumid):
            return self.active.get(aumid.lower(), False)

    monkeypatch.setattr(TS, "_top_level_titles", lambda: [
        (1, "qqmusic", "你的温度 - 蔡健雅"),
        (2, "cloudmusic", "七里香 - 周杰伦"),
    ])
    src = TS.TitleProgressSource(_Audio({"qqmusic.exe": False, "cloudmusic.exe": True}))
    assert src._scan() == ("cloudmusic", "七里香", "周杰伦")
    # 都不在出声：沿用当前进程，避免每一拍在几个窗口之间乱跳
    quiet = TS.TitleProgressSource(_Audio({}))
    quiet._proc = "qqmusic"
    assert quiet._scan()[0] == "qqmusic"


def test_current_key_mismatch_but_same_track_incomplete():
    """当前还没解析出曲目（key 为空）时按「不能确认是同一首」处理，宁可保持。"""
    ok, _ = A("electron.exe", None, INFO_QQ, 100.0, 101.0)
    assert ok is False
