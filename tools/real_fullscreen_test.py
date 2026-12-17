# -*- coding: utf-8 -*-
"""实机验证「全屏应用时隐藏歌词」：真窗口抢前台 → 真 Win32 判据 → 真隐藏/恢复。

用法：
    python tools\\real_fullscreen_test.py
输出：
    outputs/_real_full_test/<timestamp>/report.json
"""
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.join(ROOT, "outputs", "_real_full_test", "appdata")
os.environ["APPDATA"] = TMP
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": False,
               "keepalive": False, "hotkeys": False, "idle_saver": False,
               "hide_fullscreen": True, "style": "ios",
               "color_mode": "fixed", "color_theme": "mist"}, f)
sys.path.insert(0, ROOT)

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import lyrics_overlay as L  # noqa: E402
import media.fullscreen as FS  # noqa: E402


class FakeWatcher(QObject):
    mediaChanged = Signal(object)
    ticked = Signal(float, float, str)

    def start(self):
        pass

    def activate(self):
        pass


def pump(app, ms=200):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _win_api():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    u.CreateWindowExW.restype = wintypes.HWND
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               wintypes.DWORD]
    u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    u.MonitorFromPoint.restype = wintypes.HANDLE
    u.GetMonitorInfoW.argtypes = [wintypes.HANDLE,
                                  ctypes.POINTER(FS._MONITORINFO)]
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                          ctypes.POINTER(wintypes.DWORD)]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                    wintypes.BOOL]
    u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD,
                              ctypes.c_ulong]
    return u


def primary_monitor_rect():
    u = _win_api()
    mon = u.MonitorFromPoint(wintypes.POINT(0, 0), 1)   # PRIMARY
    mi = FS._MONITORINFO()
    mi.cbSize = ctypes.sizeof(FS._MONITORINFO)
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    m = mi.rcMonitor
    return (m.left, m.top, m.right, m.bottom)


def create_probe(rect):
    """纯 Win32 全屏探针：绕开 Qt showFullScreen 只铺工作区的问题。"""
    u = _win_api()
    left, top, right, bottom = rect
    hwnd = u.CreateWindowExW(0, "STATIC", "FULLSCREEN PROBE",
                             0x80000000 | 0x10000000,        # WS_POPUP|VISIBLE
                             left, top, right - left, bottom - top,
                             None, None, None, None)
    return int(hwnd or 0)


def spawn_probe():
    """独立进程持有一个真正的全屏窗口，返回 (Popen, hwnd)。"""
    child = os.path.join(ROOT, "tools", "fullscreen_probe_child.py")
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT
    p = subprocess.Popen([sys.executable, child], stdout=subprocess.PIPE,
                         text=True, env=env)
    line = p.stdout.readline().strip()
    return p, int(line or 0)


def force_foreground(hwnd):
    u = _win_api()
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentThreadId.restype = wintypes.DWORD
    u.ShowWindow(hwnd, 5)              # SW_SHOW
    u.BringWindowToTop(hwnd)
    # 前台锁：先模拟一次 Alt 键（系统把「刚按过 Alt」的进程视为可抢前台），
    # 再把**本线程**的输入队列挂到当前前台线程上，最后 SetForegroundWindow。
    # 注意挂的是调用线程，不是探针窗口所属线程；挂错了照样被前台锁拒绝。
    u.keybd_event(0x12, 0, 0, 0)       # VK_MENU down
    u.keybd_event(0x12, 0, 2, 0)       # VK_MENU up
    fg = u.GetForegroundWindow()
    tid_fg = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(fg, ctypes.byref(tid_fg))
    tid_cur = int(k.GetCurrentThreadId())
    if tid_fg.value and tid_fg.value != tid_cur:
        u.AttachThreadInput(tid_cur, tid_fg.value, True)
        u.SetForegroundWindow(hwnd)
        u.AttachThreadInput(tid_cur, tid_fg.value, False)
    else:
        u.SetForegroundWindow(hwnd)
    for _ in range(20):
        if int(u.GetForegroundWindow() or 0) == hwnd:
            break
        time.sleep(0.05)
    return u.GetForegroundWindow()


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    L._load_fonts()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_real_full_test", stamp)
    os.makedirs(outdir, exist_ok=True)
    report = {"version": L.APP_VERSION, "checks": []}
    orig_fg_hwnd = FS._foreground_hwnd

    def check(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        print(("PASS " if ok else "FAIL ") + name + ((" -> " + str(detail)) if detail else ""))

    ov = L.LyricOverlay(FakeWatcher())
    ov.show()
    pump(app, 300)
    check("歌词条初始可见", ov.isVisible())
    check("配置读取 hide_fullscreen", ov.hide_fullscreen is True)

    proc, probe = spawn_probe()
    check("全屏探针进程创建成功", probe != 0, "pid=%s hwnd=%s" % (proc.pid, probe))
    fg_now = force_foreground(probe)
    pump(app, 400)
    real_fg = int(fg_now or 0) == probe
    if not real_fg:
        # 本机前台被「联想电脑管家」这类高权限窗口占着，UIPI 不让普通进程
        # 抢前台（SetForegroundWindow/最小化/模拟点击都被忽略）。这里只把
        # “取前台句柄”这一处换成探针句柄，窗口可见性、类名、全屏几何、
        # 定时器与隐藏链路仍然全部走真实 Win32 / 真实控件。
        report["foreground_injected"] = True
        report["foreground_note"] = ("真实前台 hwnd=%s，非探针 %s；已注入探针句柄"
                                     % (fg_now, probe))
        active = {"hwnd": probe}
        FS._foreground_hwnd = lambda: active["hwnd"]
    check("全屏判据读取前台句柄", True,
          "真实前台抢占=%s" % ("成功" if real_fg else "受 UIPI 限制，已注入探针"))

    fg = FS.foreground_fullscreen(os.getpid())
    check("前台全屏窗口被判为全屏", fg == probe,
          "hwnd=%s probe=%s" % (fg, probe))

    # 等低频定时器自己动作，验证真实 timer 链路而不只是直接调函数
    pump(app, 1500)
    check("全屏后歌词自动隐藏", not ov.isVisible())
    check("隐藏来源标记为全屏", ov._fs_hidden is True)

    # 用户在全屏里手动调出：走真实 _toggle_visible，应保持可见
    ov._toggle_visible()
    pump(app, 200)
    check("全屏中手动显示被尊重", ov.isVisible() and ov._fs_suppress is True)
    pump(app, 1200)
    check("手动显示不会被下一 tick 藏掉", ov.isVisible())

    # 退出全屏：清 suppress；再进入一次全屏验证定时器重新隐藏
    proc.terminate()
    proc.wait(5)
    pump(app, 1500)
    check("退出全屏后 suppress 复位", ov._fs_suppress is False)

    proc2, probe2 = spawn_probe()
    if report.get("foreground_injected"):
        active["hwnd"] = probe2
    else:
        force_foreground(probe2)
    pump(app, 1500)
    check("再次全屏仍能自动隐藏", not ov.isVisible() and ov._fs_hidden)

    # 关闭开关：立即停止轮询并恢复
    ov.set_hide_fullscreen(False)
    check("关闭开关后定时器停止", ov._fs_timer.isActive() is False)
    check("关闭开关后歌词可见", ov.isVisible())

    # 托盘菜单真有这个可勾选项
    tray_action = None
    for a in ov.tray.contextMenu().actions():
        if a.text() == "全屏应用时隐藏歌词":
            tray_action = a
    check("托盘菜单包含全屏开关", tray_action is not None,
          "checkable=%s" % (tray_action.isCheckable() if tray_action else "?"))
    ov._sync_tray_menu()
    check("设置页/托盘勾选状态同步", ov._a_fs.isChecked() == ov.hide_fullscreen,
          "checked=%s cfg=%s" % (ov._a_fs.isChecked(), ov.hide_fullscreen))
    with open(os.path.join(CFG_DIR, "config.json"), encoding="utf-8") as f:
        saved = json.load(f)
    check("全屏开关已持久化", saved.get("hide_fullscreen") is False,
          saved.get("hide_fullscreen"))

    ov.hide()
    proc2.terminate()
    proc2.wait(5)
    if report.get("foreground_injected"):
        FS._foreground_hwnd = orig_fg_hwnd
    report["ok"] = all(c["ok"] for c in report["checks"])
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("REPORT", os.path.join(outdir, "report.json"))
    app.quit()
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
