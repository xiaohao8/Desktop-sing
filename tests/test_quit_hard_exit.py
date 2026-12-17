# -*- coding: utf-8 -*-
"""退出路径的 4s 硬兜底：测试进程必须能关掉它。

2026-12-14 22:5x：smoke 反复在某个 check 之后「静默消失」（退出码 0、无
traceback、日志停半句）。根因是接管测试主动调 `_quit()`，`_quit` 里排的
`QTimer.singleShot(4000, os._exit(0))` 在之后某次 processEvents 里触发，
把整个测试进程直接干掉。这里锁住两点：

* 默认（真机）仍然排兜底，保证「让位」不会卡十几秒；
* `DS_NO_HARD_EXIT=1`（测试环境）一律不排。
"""
import os
import types

import lyrics_overlay as L


def _dummy():
    calls = []
    d = types.SimpleNamespace(
        keepalive=False,
        listen_tracker=types.SimpleNamespace(flush=lambda **k: None),
        _save_position=lambda: None,
        hotkeys=types.SimpleNamespace(unregister=lambda: None),
        tray=types.SimpleNamespace(hide=lambda: None),
    )
    return d, calls


def _run(monkeypatch, env_value):
    if env_value is None:
        monkeypatch.delenv("DS_NO_HARD_EXIT", raising=False)
    else:
        monkeypatch.setenv("DS_NO_HARD_EXIT", env_value)
    armed = []
    monkeypatch.setattr(L.QTimer, "singleShot",
                        lambda ms, fn=None, *a: armed.append(ms))
    monkeypatch.setattr(L.QApplication, "quit", lambda *a: None)
    monkeypatch.setattr(L, "supervisor_alive", lambda: False)
    d, _ = _dummy()
    L.LyricOverlay._quit(d)
    return armed


def test_hard_exit_armed_by_default(monkeypatch):
    assert _run(monkeypatch, None) == [4000]


def test_hard_exit_disabled_for_tests(monkeypatch):
    for val in ("1", "true", "yes"):
        assert _run(monkeypatch, val) == [], val


def test_smoke_script_sets_the_flag():
    """smoke 自己必须置位，否则接管测试会把测试进程带走。"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "smoke_test.py"), encoding="utf-8") as f:
        src = f.read()
    assert 'os.environ["DS_NO_HARD_EXIT"] = "1"' in src


def test_hard_exit_declares_handle_prototypes():
    """`_hard_exit` 必须按 wintypes 原型调 TerminateProcess。

    不声明 restype 时 ctypes 把 GetCurrentProcess() 的伪句柄 -1 截成
    0x00000000FFFFFFFF → TerminateProcess 永远失败，静默落到 os._exit
    （ExitProcess）：自检偶发 0xC0000005、以及 2026-12-16 14:48 自检进程
    卡在 DllMain 里十分钟退不出来的那一次，都是因为这条「最稳」的路径没生效。
    """
    import inspect
    src = inspect.getsource(L._hard_exit)
    assert "GetCurrentProcess.restype" in src and "HANDLE" in src
    assert "TerminateProcess.argtypes" in src
    assert "TerminateProcess.restype" in src


def test_hard_exit_really_terminates_with_requested_code():
    """行为验证：子进程调 `_hard_exit(7)` 必须以退出码 7 结束（走的是内核终止）。"""
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-c", "import lyrics_overlay as L; L._hard_exit(7)"],
        capture_output=True, timeout=60)
    assert proc.returncode == 7, proc.returncode
