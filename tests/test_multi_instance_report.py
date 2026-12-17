# -*- coding: utf-8 -*-
"""同一播放器多 SMTC 会话计数（multi_instance_count）的回传路径。

2026-12-16 发版复核：`_pick_session` 是 @staticmethod，里面的 `_note_multi`
却写了 `self.multi_instance_count = …` → NameError 被最后的 except 吞掉，
`multi_instance_count` 从来没被写过：
· 正在播放页永远不提示「同一播放器多个实例在出声」；
· 位置回退保护（多实例同时出声时的回退不当真 seek）也跟着失效。

现在 `_pick_session(..., report=回调)` 把 (count, sid, same, playing) 交给
`MediaWatcher._record_multi_instance` 落账。这里锁住：
1. 同一 AUMID 两条都在播 → 报 2；
2. 一条在播、一条暂停 → 报 0（不制造叠音焦虑）；
3. 不同 AUMID 各一条 → 报 0；
4. 对象粘性（preferred）的分支早退也必须报关；
5. `_record_multi_instance` 真正写进 `multi_instance_count`；
6. `_pick_session` 源码里不许再出现 `self.`（staticmethod 没有 self）。
"""
import datetime as _dt
import inspect
import time as _time

from media.watcher import MediaWatcher


class _Props:
    def __init__(self, pos):
        self.last_updated_time = _dt.datetime.now(_dt.timezone.utc)
        self.position = _dt.timedelta(seconds=float(pos))


class _Info:
    def __init__(self, status):
        self.playback_status = status


class _Sess:
    def __init__(self, src, status, pos):
        self._src = src
        self._status = status
        self._pos = pos

    @property
    def source_app_user_model_id(self):
        return self._src

    def get_playback_info(self):
        return _Info(self._status)

    def get_timeline_properties(self):
        return _Props(self._pos)


class _Mgr:
    def __init__(self, sessions):
        self._s = sessions

    def get_sessions(self):
        return list(self._s)


def _pick(sessions, **kw):
    got = []
    chosen = MediaWatcher._pick_session(
        _Mgr(sessions), "", None, report=lambda *a: got.append(a), **kw)
    return chosen, got


def test_two_playing_same_aumid_reports_two():
    a = _Sess("electron.exe", "PLAYING", 10.0)
    b = _Sess("electron.exe", "PLAYING", 3.0)
    chosen, got = _pick([a, b])
    assert chosen is not None
    assert got and got[-1][0] == 2, got
    assert got[-1][1] == "electron.exe"


def test_one_playing_one_paused_reports_zero():
    a = _Sess("electron.exe", "PLAYING", 10.0)
    b = _Sess("electron.exe", "PAUSED", 3.0)
    _, got = _pick([a, b])
    assert got and got[-1][0] == 0, got


def test_different_aumids_report_zero():
    a = _Sess("qqmusic.exe", "PLAYING", 10.0)
    b = _Sess("cloudmusic.exe", "PLAYING", 3.0)
    _, got = _pick([a, b])
    assert got and got[-1][0] == 0, got


def test_sticky_preferred_path_also_reports():
    """上一拍挂着的会话还在播 → 走对象粘性 early return，也必须报关。"""
    a = _Sess("electron.exe", "PLAYING", 10.0)
    b = _Sess("electron.exe", "PLAYING", 3.0)
    chosen, got = _pick([a, b], preferred=a)
    assert chosen is a
    assert got and got[-1][0] == 2, got


def test_no_report_callback_is_safe():
    """smoke_test 里大量两参调用 `MediaWatcher._pick_session(mgr, "")` 不能炸。"""
    a = _Sess("electron.exe", "PLAYING", 10.0)
    b = _Sess("electron.exe", "PLAYING", 3.0)
    assert MediaWatcher._pick_session(_Mgr([a, b]), "") is not None


def test_record_multi_instance_writes_field():
    w = MediaWatcher.__new__(MediaWatcher)
    w.multi_instance_count = 0
    w._record_multi_instance(2, "electron.exe", 2, 2)
    assert w.multi_instance_count == 2
    w._record_multi_instance(0, "electron.exe", 2, 1)
    assert w.multi_instance_count == 0


def test_pick_session_source_has_no_bare_self():
    """@staticmethod 里出现 self 标识符就是 F821；ruff 之外再加一道运行时护栏。

    用 AST 查 Name(id='self')，注释/文档字符串里提到 `self.` 不算。
    """
    import ast
    import textwrap
    src = textwrap.dedent(inspect.getsource(MediaWatcher._pick_session))
    # 去掉 @staticmethod 装饰器那行（装饰器在类体作用域里，不影响函数体）
    src = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("@"))
    tree = ast.parse(src)
    bad = [n.lineno for n in ast.walk(tree)
           if isinstance(n, ast.Name) and n.id == "self"]
    assert not bad, "staticmethod _pick_session 里又出现了 self（行 %s）" % bad
