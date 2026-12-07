# -*- coding: utf-8 -*-
"""全屏应用检测（给「全屏时自动隐藏歌词」用）。

判据刻意严：窗口矩形必须盖住**整个显示器**（含任务栏区域），且不是桌面/
任务栏/动态壁纸这类壳窗口。这样最大化窗口（只盖工作区）不会误判，
Alt+Tab 到普通窗口也不会让歌词闪没。
"""
import ctypes
import os
from ctypes import wintypes

TOLERANCE = 2          # 像素：允许边框/DPI 取整误差

_DESKTOP_CLASSES = frozenset((
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "dv2controlhost", "windows.ui.core.corewindow",
))


def is_desktop_class(name) -> bool:
    """桌面 / 任务栏 / 动态壁纸宿主窗口 —— 它们全屏也不算「应用全屏」。"""
    return (name or "").strip().lower() in _DESKTOP_CLASSES


def covers_monitor(win_rect, monitor_rect, tol: int = TOLERANCE) -> bool:
    """win_rect / monitor_rect 都是 (left, top, right, bottom)。"""
    try:
        wl, wt, wr, wb = [int(v) for v in win_rect]
        ml, mt, mr, mb = [int(v) for v in monitor_rect]
    except (TypeError, ValueError):
        return False
    return (wl <= ml + tol and wt <= mt + tol
            and wr >= mr - tol and wb >= mb - tol)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def _api():
    """独立 WinDLL 实例 + 显式原型。

    不能用 ctypes.windll.user32：qq_seek / real_ui_test 也给同名函数设过
    argtypes，共享函数对象会让参数类型互相打架。
    """
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.argtypes = []
    u.GetForegroundWindow.restype = wintypes.HWND
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.IsIconic.argtypes = [wintypes.HWND]
    u.IsIconic.restype = wintypes.BOOL
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                           ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.restype = ctypes.c_int
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE,
                                  ctypes.POINTER(_MONITORINFO)]
    u.GetMonitorInfoW.restype = wintypes.BOOL
    return u


def _foreground_hwnd():
    """当前前台窗口句柄。单独成函数，便于真机测试在无法抢前台时注入探针。"""
    try:
        return _api().GetForegroundWindow()
    except Exception:
        return 0


def foreground_fullscreen(exclude_pid: int = 0, monitor_hwnd: int = 0) -> int:
    """前台窗口若真全屏，返回其 HWND；否则 0。任何异常都当「不是全屏」。

    monitor_hwnd 非 0 时只认「和这个窗口在同一块屏」的全屏应用：歌词放在副屏
    时，主屏全屏游戏不该把副屏歌词也藏掉。
    """
    try:
        u = _api()
        hwnd = _foreground_hwnd()
        if not hwnd or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
            return 0
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if exclude_pid and int(pid.value) == int(exclude_pid):
            return 0
        buf = ctypes.create_unicode_buffer(256)
        if not u.GetClassNameW(hwnd, buf, 256):
            return 0
        if is_desktop_class(buf.value):
            return 0
        wr = wintypes.RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(wr)):
            return 0
        mon = u.MonitorFromWindow(hwnd, 2)      # MONITOR_DEFAULTTONEAREST
        if not mon:
            return 0
        if monitor_hwnd:
            ref = u.MonitorFromWindow(wintypes.HWND(int(monitor_hwnd)), 2)
            if not ref or int(ref) != int(mon):
                return 0
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return 0
        m = mi.rcMonitor
        if covers_monitor((wr.left, wr.top, wr.right, wr.bottom),
                          (m.left, m.top, m.right, m.bottom)):
            return int(hwnd)
    except Exception:
        return 0
    return 0
