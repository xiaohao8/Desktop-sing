# -*- coding: utf-8 -*-
"""独立进程的全屏探针：父进程用它验证「前台窗口属于别的 PID 时」的检测链路。"""
import ctypes
import sys
import time
from ctypes import wintypes

sys.path.insert(0, r"C:\Users\35436\Documents\GitHub\Desktop-sing-settings-ui")
import media.fullscreen as FS  # noqa: E402


def main():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    u.CreateWindowExW.restype = wintypes.HWND
    u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    u.MonitorFromPoint.restype = wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE,
                                  ctypes.POINTER(FS._MONITORINFO)]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

    mon = u.MonitorFromPoint(wintypes.POINT(0, 0), 1)
    mi = FS._MONITORINFO()
    mi.cbSize = ctypes.sizeof(FS._MONITORINFO)
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    m = mi.rcMonitor
    hwnd = u.CreateWindowExW(0, "STATIC", "FULLSCREEN PROBE",
                             0x80000000 | 0x10000000,
                             m.left, m.top, m.right - m.left, m.bottom - m.top,
                             None, None, None, None)
    u.ShowWindow(hwnd, 5)
    u.UpdateWindow.argtypes = [wintypes.HWND]
    u.UpdateWindow(hwnd)
    print(int(hwnd), flush=True)
    # 泵消息：不泵的顶层窗口在部分机器上会被系统当成挂起，句柄也随之失效
    u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                               wintypes.UINT, wintypes.UINT, wintypes.UINT]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    end = time.monotonic() + 30
    msg = wintypes.MSG()
    while time.monotonic() < end:
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.01)


if __name__ == "__main__":
    main()
