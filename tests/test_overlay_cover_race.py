# -*- coding: utf-8 -*-
"""封面补发通道的代次校验：旧请求晚到不得糊到当前歌上。

`_apply_media` 切歌/停止时递增 `_req_id`；封面 worker 在下载前检查过一次代次，
但「检查 → 下载 → emit」之间用户仍可能切歌，所以接收端必须再校验。
"""
from lyrics_overlay import LyricOverlay as L


class _Stub:
    """只提供 `_on_cover_ready` 会碰到的属性，避免拉起整个 QWidget。"""

    song = {"title": "晴天", "artist": "周杰伦"}
    cover_pix = None
    _req_id = 7

    def __init__(self):
        self.applied = []
        self.relayouts = 0

    def _apply_cover_bytes(self, data):
        self.applied.append(data)
        self.cover_pix = object()
        return True

    def _relayout(self):
        self.relayouts += 1


def _call(stub, payload):
    L._on_cover_ready(stub, payload)


def test_stale_cover_request_is_dropped():
    s = _Stub()
    _call(s, (6, b"old"))                 # 上一首的封面晚到
    assert s.applied == [] and s.relayouts == 0
    assert _Stub.cover_pix is None


def test_cover_dropped_when_media_cleared():
    s = _Stub()
    s.song = None                          # 用户已停止播放
    _call(s, (7, b"late"))
    assert s.applied == [] and s.relayouts == 0


def test_cover_dropped_when_player_already_sent_one():
    s = _Stub()
    s.cover_pix = object()                 # SMTC 已经给了封面
    _call(s, (7, b"extra"))
    assert s.applied == [] and s.relayouts == 0


def test_current_cover_request_is_applied():
    s = _Stub()
    _call(s, (7, b"png"))
    assert s.applied == [b"png"]
    assert s.relayouts == 1

# ---- worker 侧下载前判据：四种跳过条件都要成立才不发请求 ----
def test_worker_skips_stale_generation():
    s = _Stub()
    assert L._cover_needed(s, 6, "http://x/c.jpg", True) is False


def test_worker_skips_without_url_or_singer_check():
    s = _Stub()
    assert L._cover_needed(s, 7, "", True) is False
    assert L._cover_needed(s, 7, "http://x/c.jpg", False) is False


def test_worker_skips_when_player_already_supplied_cover():
    s = _Stub()
    s.cover_pix = object()
    assert L._cover_needed(s, 7, "http://x/c.jpg", True) is False


def test_worker_downloads_for_current_request():
    s = _Stub()
    assert L._cover_needed(s, 7, "http://x/c.jpg", True) is True
