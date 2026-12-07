# -*- coding: utf-8 -*-
"""截屏/录屏时隐藏窗口（Windows 10 2004+ 的 WDA_EXCLUDEFROMCAPTURE）。

只影响屏幕捕获，不改变窗口本身的可见性；不支持时返回 False，由调用方
回滚开关，绝不假装成功。
"""
import ctypes
import sys
from ctypes import wintypes

WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11


def supported() -> bool:
    """当前系统是否具备 WDA_EXCLUDEFROMCAPTURE（Windows 10 2004+）。"""
    if sys.platform != "win32":
        return False
    try:
        return int(sys.getwindowsversion().build) >= 19041
    except Exception:
        return False


def _flush():
    """让 DWM 立刻重合成，开关切换后截图结果不必等下一次自然重绘。"""
    try:
        ctypes.WinDLL("dwmapi").DwmFlush()
    except Exception:
        pass


def _api():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.SetWindowDisplayAffinity.restype = wintypes.BOOL
    u.GetWindowDisplayAffinity.argtypes = [wintypes.HWND,
                                           ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowDisplayAffinity.restype = wintypes.BOOL
    return u


def set_capture_hidden(hwnd, on: bool) -> bool:
    """设置窗口是否从屏幕捕获中排除；返回系统是否真的接受。"""
    if not supported() or not hwnd:
        return False
    try:
        ok = bool(_api().SetWindowDisplayAffinity(
            int(hwnd), WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
        if ok:
            _flush()
        return ok
    except Exception:
        return False


def capture_hidden(hwnd) -> int:
    """返回当前 affinity（0 / 0x11）；失败返回 -1，便于测试区分。"""
    if not supported() or not hwnd:
        return -1
    try:
        flag = wintypes.DWORD(0)
        if not _api().GetWindowDisplayAffinity(int(hwnd), ctypes.byref(flag)):
            return -1
        return int(flag.value)
    except Exception:
        return -1
