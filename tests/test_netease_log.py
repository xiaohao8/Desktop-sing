# -*- coding: utf-8 -*-
"""网易云 elog 源的失联自愈：换进程要能接手，漏事件要能重放回来。

2026-12-02 报障「切换网易云播放后，不能自动识别处理」：网易云重启后 pid 换了，
旧实现把新进程的事件一律过滤掉，界面就永远停在上一首、还是「已暂停」。
"""
import json
import os
import sys
import time

import pytest

from media import netease_log as NL


def _encode(text):
    """把明文按 elog 的替换表反过来写回文件（decode 是双射，可求逆）。"""
    inverse = bytearray(256)
    for b in range(256):
        inverse[NL.decode(b)] = b
    return text.encode("utf-8").translate(bytes(inverse))


def _track(song_id, name, artist, ms):
    return {"id": str(song_id), "track": {
        "id": str(song_id), "name": name, "duration": ms,
        "artists": [{"name": artist}],
        "album": {"name": name, "picUrl": "http://p3.music.126.net/a.jpg"}}}


def _line(pid, clock, event, args):
    return ('[%d:56572:1202/190838:1:INFO:app.cpp(1225)] '
            '[2026-12-02 %s] \u3010playing\u3011,"%s",%s'
            % (pid, clock, event, args))


def _append(path, lines):
    with open(path, "ab") as f:
        f.write(_encode("\n".join(lines) + "\n"))


@pytest.fixture()
def elog(tmp_path):
    path = str(tmp_path / "cloudmusic.elog")
    open(path, "wb").close()
    return path


def test_new_pid_can_take_over_on_play_event():
    src = NL.NeteaseLogSource(path=os.devnull)
    src._pid = "40040"
    src._on_line(_line(7292, "19:08:38",
                       "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
                       "\u5f00\u59cb\u64ad\u653e", '{"songId":"255667"}'),
                 time.monotonic())
    assert src.song_id == 255667, src.song_id
    assert src.playing is True
    assert src._pid == "7292", src._pid


def test_other_pid_noise_still_ignored():
    src = NL.NeteaseLogSource(path=os.devnull)
    src._pid = "40040"
    src._on_line(_line(7292, "19:10:56", "createSourcePlayInfo",
                       '{"playInfo":{"songId":"209397"}}'), time.monotonic())
    assert src.song_id is None and src.title == ""


def test_rescue_replays_missed_song(elog):
    _append(elog, [
        _line(40040, "19:06:37", "playOneTrackInPlayingList",
              json.dumps(_track(344418, "我知道", "By2", 240000),
                         ensure_ascii=False)),
        _line(40040, "19:06:37",
              "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
              "\u5f00\u59cb\u64ad\u653e", '{"songId":"344418"}'),
    ])
    src = NL.NeteaseLogSource(path=elog)
    info = src.poll()
    assert info and info["title"] == "我知道", info

    # 后续换歌的事件被漏掉了（例如 pid 变了或事件不认识）
    _append(elog, [
        _line(40040, "19:08:38", "playOneTrackInPlayingList",
              json.dumps(_track(255667, "胆小鬼", "梁咏琪", 258160),
                         ensure_ascii=False)),
        _line(40040, "19:08:38",
              "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
              "\u5f00\u59cb\u64ad\u653e", '{"songId":"255667"}'),
    ])
    src._offset = os.path.getsize(elog)      # 假装这批字节没读到
    assert src.poll()["title"] == "我知道"    # 仍是旧的

    src._pid = "7292"                        # 旧 pid 锁定也要能被 rescue 清掉
    src.rescue()
    got = src.poll()
    assert got and got["title"] == "胆小鬼", got
    assert got["song_id"] == 255667
    assert got["status"] == "PLAYING"


def test_rescue_keeps_silence_when_file_has_no_play_event(elog):
    _append(elog, [_line(40040, "19:10:56", "createSourcePlayInfo",
                         '{"playInfo":{"songId":"209397"}}')])
    src = NL.NeteaseLogSource(path=elog)
    src.rescue()
    assert src.poll() is None, "没有起播事件时不能凭空报「在放」"


# ---------------------------------------------------------------------------
# P0：读取失败必须「可区分、可见、可恢复」
# 背景：旧实现把 OSError 吞成「没有新内容」，poll() 继续返回 engaged 旧快照，
# 界面永远停在「上一首 · 已暂停」，日志里一个字都没有（2026-12-01 实测）。
# ---------------------------------------------------------------------------

def _broken_read():
    raise NL.LogReadError("stat", OSError("boom"))


def test_missing_file_is_not_a_read_error(tmp_path):
    src = NL.NeteaseLogSource(path=str(tmp_path / "nope.elog"))
    assert src.poll() is None
    assert src.health["state"] == "missing"
    assert src.health["fail_streak"] == 0, "文件不存在是正常无会话，不是读失败"


def test_read_error_is_distinguishable_and_throttled(tmp_path, monkeypatch):
    src = NL.NeteaseLogSource(path=str(tmp_path / "x.elog"))
    logs = []
    monkeypatch.setattr(NL, "_log", lambda m: logs.append(m))
    monkeypatch.setattr(src, "_read_new", _broken_read)

    assert src.poll() is None
    assert src.health["state"] == "error"
    assert src.health["fail_streak"] == 1
    assert len(logs) == 1, "首次失败应留下一条诊断日志"
    assert "连续第 1 次" in logs[0]
    assert "stage=stat" in logs[0] and "OSError" in logs[0]

    src.poll()
    assert src.health["fail_streak"] == 2
    assert len(logs) == 1, "同一时间段内不得反复刷日志"


def test_success_resets_fail_streak(tmp_path, monkeypatch):
    src = NL.NeteaseLogSource(path=str(tmp_path / "x.elog"))
    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic()
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 99)
    monkeypatch.setattr(src, "_read_new", _broken_read)
    src.poll()
    src.poll()
    assert src.health["fail_streak"] == 2

    monkeypatch.setattr(src, "_read_new", lambda: "idle")
    info = src.poll()
    assert info and info["title"] == "我知道"
    assert src.health["fail_streak"] == 0, "成功读取必须清零连续失败"
    assert src.health["last_error"] == ""


def test_transient_error_still_serves_fresh_snapshot(tmp_path, monkeypatch):
    src = NL.NeteaseLogSource(path=str(tmp_path / "x.elog"))
    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic()
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 99)
    monkeypatch.setattr(src, "_read_new", _broken_read)
    info = src.poll()
    assert info and info["title"] == "我知道", "偶发一次读失败不该把界面清空"
    assert src.health["state"] == "error"


def test_stale_snapshot_stops_serving(tmp_path, monkeypatch):
    src = NL.NeteaseLogSource(path=str(tmp_path / "x.elog"))
    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic() - (NL.SNAPSHOT_TTL + 5)
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 99)
    monkeypatch.setattr(src, "_read_new", _broken_read)
    assert src.poll() is None, "超过 TTL 的旧快照不能再当实时状态供数"
    assert src.health["state"] == "stale"


def test_rebuild_after_threshold_and_backoff(tmp_path, monkeypatch):
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 2)
    src = NL.NeteaseLogSource(path=str(tmp_path / "x.elog"))
    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic()
    logs = []
    monkeypatch.setattr(NL, "_log", lambda m: logs.append(m))
    monkeypatch.setattr(src, "_read_new", _broken_read)

    src.poll()                      # 第 1 次失败
    src.poll()                      # 第 2 次失败 → 触发重建
    assert any("重建事件源" in m for m in logs), "达到阈值应尝试重建"
    assert src.health["state"] == "unavailable"
    assert src.health["rebuild_fail"] == 1
    assert src.health["rebuild_gap"] >= NL.REBUILD_COOLDOWN
    assert src.poll() is None, "重建失败后不得继续返回旧快照"

    before = sum("重建事件源" in m for m in logs)
    for _ in range(3):
        src.poll()
    assert sum("重建事件源" in m for m in logs) == before, "冷却期内不得反复重建"


def test_file_disappears_clears_session(tmp_path):
    path = tmp_path / "cloudmusic.elog"
    path.write_bytes(b"")
    src = NL.NeteaseLogSource(path=str(path))
    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic()
    assert src.poll() and src.health["state"] == "ok"

    path.unlink()
    assert src.poll() is None
    assert src.health["state"] == "missing"
    assert src.title == "", "日志消失（客户端退出）后不能继续挂着上一首"


def test_file_replaced_with_larger_log_resets_parser(elog):
    """客户端重启会重建 elog：新文件更大时不能沿用旧 offset（P1）。"""
    _append(elog, [
        _line(40040, "19:06:37", "playOneTrackInPlayingList",
              json.dumps(_track(344418, "我知道", "By2", 240000),
                         ensure_ascii=False)),
        _line(40040, "19:06:37",
              "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
              "\u5f00\u59cb\u64ad\u653e", '{"songId":"344418"}'),
    ])
    src = NL.NeteaseLogSource(path=elog)
    assert src.poll()["title"] == "我知道"
    old_offset = src._offset
    assert old_offset > 0

    # 直接替换（中间没有 missing 的一拍）：新文件更大 + 新 pid + 新歌
    os.unlink(elog)
    _append(elog, ["filler " + "x" * 4096] * ((old_offset // 4096) + 2))
    _append(elog, [
        _line(7292, "21:10:00", "playOneTrackInPlayingList",
              json.dumps(_track(186016, "晴天", "周杰伦", 269000),
                         ensure_ascii=False)),
        _line(7292, "21:10:00",
              "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
              "\u5f00\u59cb\u64ad\u653e", '{"songId":"186016"}'),
    ])
    info = src.poll()
    assert info and info["title"] == "晴天", info
    assert src._pid == "7292", src._pid


def test_missing_resets_parser_cursor(elog):
    _append(elog, [
        _line(40040, "19:06:37", "playOneTrackInPlayingList",
              json.dumps(_track(344418, "我知道", "By2", 240000),
                         ensure_ascii=False)),
        _line(40040, "19:06:37",
              "native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
              "\u5f00\u59cb\u64ad\u653e", '{"songId":"344418"}'),
    ])
    src = NL.NeteaseLogSource(path=elog)
    assert src.poll()
    os.unlink(elog)
    assert src.poll() is None
    assert src.health["state"] == "missing"
    assert src._offset == 0 and src._carry == "" and src._pid == ""
    assert src._file_id is None


def test_rebuild_success_without_media_reports_idle(elog, monkeypatch):
    """重建成功只代表读取通路恢复；没有曲目必须是 idle，不能报 ok。"""
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 2)
    src = NL.NeteaseLogSource(path=elog)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise NL.LogReadError("stat", OSError("boom"))
        return "idle"

    monkeypatch.setattr(src, "_read_new", flaky)
    src.poll()                    # 失败 1
    assert src.poll() is None     # 失败 2 → 重建；探测返回 idle
    assert src.health["engaged"] is False
    assert src.health["state"] == "idle", src.health
    assert src.health["fail_streak"] == 0


def test_watcher_recovery_log_requires_engaged(monkeypatch):
    from media.watcher import MediaWatcher

    src = NL.NeteaseLogSource(path=os.devnull)
    src.state = "ok"
    src._last_ok_t = time.monotonic()
    logs = []
    monkeypatch.setattr("media.watcher.log", lambda m: logs.append(m))

    class Stub:
        _netease_log = src
        _elog_state = "error"

    MediaWatcher._note_elog_health(Stub())
    assert not any("日志」恢复供数" in m for m in logs), logs
    assert any("没有可识别曲目" in m for m in logs), logs

    src.title, src.ready = "我知道", True
    src.state = "ok"
    Stub._elog_state = "error"
    logs.clear()
    MediaWatcher._note_elog_health(Stub())
    assert any("日志」恢复供数" in m for m in logs), logs


def test_read_new_does_not_stat_path_before_open(elog, monkeypatch):
    """P2：大小/身份必须来自已打开句柄，不能先 stat 路径再 open（TOCTOU）。"""
    _append(elog, [
        _line(40040, "19:06:37", "playOneTrackInPlayingList",
              json.dumps(_track(344418, "我知道", "By2", 240000),
                         ensure_ascii=False)),
    ])
    src = NL.NeteaseLogSource(path=elog)

    def no_path_stat(*a, **k):
        raise AssertionError("_read_new 不应先对路径单独 stat")

    monkeypatch.setattr(NL.os, "stat", no_path_stat)
    info = src.poll()
    assert info and info["title"] == "我知道"


def test_truncated_log_replays_from_start(elog):
    """文件被截断（比旧 offset 小）时必须从头回放，不能停在旧游标。"""
    _append(elog, [
        _line(40040, "19:06:37", "playOneTrackInPlayingList",
              json.dumps(_track(344418, "我知道", "By2", 240000),
                         ensure_ascii=False)),
    ] + ["pad-" + "y" * 120 for _ in range(80)])
    src = NL.NeteaseLogSource(path=elog)
    assert src.poll()["title"] == "我知道"
    old = src._offset
    assert old > 1000

    payload = "\n".join([
        _line(40040, "20:00:00", "playOneTrackInPlayingList",
              json.dumps(_track(186016, "晴天", "周杰伦", 269000),
                         ensure_ascii=False)),
    ]) + "\n"
    with open(elog, "wb") as f:
        f.write(_encode(payload))
    assert os.path.getsize(elog) < old

    info = src.poll()
    assert info and info["title"] == "晴天"


def test_idle_read_keeps_rebuild_backoff(elog, monkeypatch):
    """P2：idle（读通但没有会话）不能清重建退避；真恢复会话才清。"""
    src = NL.NeteaseLogSource(path=elog)
    src._rebuild_fail = 2
    src._rebuild_gap = 300.0
    monkeypatch.setattr(src, "_read_new", lambda: "idle")

    assert src.poll() is None
    assert src.health["state"] == "idle"
    assert src.health["rebuild_fail"] == 2
    assert src.health["rebuild_gap"] == 300.0

    src.title, src.ready = "我知道", True
    assert src.poll() and src.health["rebuild_fail"] == 0
    assert src.health["rebuild_gap"] == 0.0


def test_fallback_log_when_app_env_unavailable(tmp_path, monkeypatch):
    """P2：app.env 导入失败时，诊断日志要有独立兜底出口，不能静默丢弃。"""
    target = tmp_path / "fb.log"
    monkeypatch.setattr(NL, "_FALLBACK_PATH", str(target))
    monkeypatch.setitem(sys.modules, "app.env", None)
    NL._log("elog 兜底日志测试")
    assert "elog 兜底日志测试" in target.read_text(encoding="utf-8")


def test_health_separates_read_session_and_serving(elog, monkeypatch):
    """P2-5：读通路 / 会话 / 供数是三件事，health 要能分别读出。"""
    src = NL.NeteaseLogSource(path=elog)
    assert src.poll() is None                  # 空文件：读通、无会话
    h = src.health
    assert h["read_state"] == "ok" and h["session_state"] == "none"
    assert h["serving"] is False

    src.title, src.ready = "我知道", True
    src._last_ok_t = time.monotonic()
    monkeypatch.setattr(NL, "READ_FAIL_REBUILD", 99)
    monkeypatch.setattr(src, "_read_new", _broken_read)
    assert src.poll()["title"] == "我知道"      # TTL 内的旧快照仍供数
    h = src.health
    assert h["read_state"] == "error"
    assert h["session_state"] == "active"
    assert h["serving"] is True

    src._last_ok_t = time.monotonic() - (NL.SNAPSHOT_TTL + 1)
    assert src.poll() is None                   # 过期：有会话但不再供数
    h = src.health
    assert h["read_state"] == "error"
    assert h["session_state"] == "active"
    assert h["serving"] is False


def test_watcher_no_recovery_log_when_not_serving(monkeypatch):
    """有会话但读通路已判死（unavailable）时，不能记「恢复供数」。"""
    from media.watcher import MediaWatcher

    src = NL.NeteaseLogSource(path=os.devnull)
    src.title, src.ready = "我知道", True
    src.state = "unavailable"
    src._unavailable = True
    src._fail_streak = 3
    logs = []
    monkeypatch.setattr("media.watcher.log", lambda m: logs.append(m))

    class Stub:
        _netease_log = src
        _elog_state = "stale"

    MediaWatcher._note_elog_health(Stub())
    assert not any("日志」恢复供数" in m for m in logs), logs
    assert any("不可用" in m for m in logs), logs

def test_rescue_does_not_reset_backoff_counters():
    """rescue 只拨回读取游标，退避等级归读通路管理（刻意不清零）。"""
    src = NL.NeteaseLogSource(path=os.devnull)
    src._rebuild_fail = 5
    src._rebuild_gap = 300.0
    src.rescue()
    assert src._rebuild_fail == 5
    assert src._rebuild_gap == 300.0
