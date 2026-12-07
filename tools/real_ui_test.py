# -*- coding: utf-8 -*-
"""实机 UI 全流程测试：真实 Windows 窗口（非 offscreen），逐页截图并断言。

用法：
    .buildenv312\\Scripts\\python.exe tools\\real_ui_test.py
输出：
    outputs/_real_test/<timestamp>/  （截图 + report.json）
"""
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

from PIL import ImageGrab

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_real_test", "appdata")
os.environ["APPDATA"] = TMP_APPDATA
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({
        "welcomed": True,
        "ui_lang": "zh-CN",
        "open_player_on_start": True,
        "keepalive": False,
        "hotkeys": False,
        "idle_saver": False,
        "style": "ios",
        "color_mode": "fixed",
        "color_theme": "mist",
    }, f)

sys.path.insert(0, ROOT)

from PySide6.QtCore import QObject, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QColor, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import lyrics_overlay as L  # noqa: E402
import lyrics_view as V  # noqa: E402


class FakeWatcher(QObject):
    mediaChanged = Signal(object)
    ticked = Signal(float, float, str)

    def __init__(self):
        super().__init__()
        self.started = False
        self.activated = False

    def start(self):
        self.started = True

    def activate(self):
        self.activated = True


def pump(app, ms=200):
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _user32():
    """独立 WinDLL 实例 + 显式原型。

    不能直接用 ctypes.windll.user32：同一进程里 qq_seek/watcher 也给
    GetWindowRect 设过 argtypes（它们自己的 RECT 类型），共享函数对象后
    这里再传 wintypes.RECT 就会报 "expected LP__RECT"。
    """
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    u.GetWindowDC.argtypes = [wintypes.HWND]
    u.GetWindowDC.restype = wintypes.HDC
    u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.DWORD]
    u.PrintWindow.restype = wintypes.BOOL
    u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    u.ReleaseDC.restype = ctypes.c_int
    return u


def _gdi32():
    """GDI 也显式原型：64 位句柄按默认 c_int 传会被截断。"""
    g = ctypes.WinDLL("gdi32", use_last_error=True)
    g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    g.CreateCompatibleDC.restype = wintypes.HDC
    g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    g.CreateCompatibleBitmap.restype = wintypes.HANDLE
    g.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    g.SelectObject.restype = wintypes.HANDLE
    g.DeleteObject.argtypes = [wintypes.HANDLE]
    g.DeleteObject.restype = wintypes.BOOL
    g.DeleteDC.argtypes = [wintypes.HDC]
    g.DeleteDC.restype = wintypes.BOOL
    g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HANDLE, wintypes.UINT,
                            wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
    g.GetDIBits.restype = ctypes.c_int
    return g


def _print_window_image(hwnd):
    from PIL import Image
    u, g = _user32(), _gdi32()
    rect = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    hdc = u.GetWindowDC(hwnd)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mem, bmp)
    ok = u.PrintWindow(hwnd, mem, 2)
    header = _BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    header.biWidth = w
    header.biHeight = -h
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mem, bmp, 0, h, ctypes.cast(buf, ctypes.c_void_p),
                ctypes.byref(header), 0)
    g.SelectObject(mem, old)
    g.DeleteObject(bmp)
    g.DeleteDC(mem)
    u.ReleaseDC(hwnd, hdc)
    if not ok:
        return None
    return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)


def grab(win, outdir, name, prefer_print=False):
    win.raise_()
    win.activateWindow()
    QApplication.processEvents()
    time.sleep(0.25)
    QApplication.processEvents()
    hwnd = int(win.winId())
    img = None
    method = "screen"
    if prefer_print or win.testAttribute(Qt.WA_TranslucentBackground):
        img = _print_window_image(hwnd)
        method = "printwindow"
    if img is None:
        rect = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        bbox = (rect.left, rect.top, rect.right, rect.bottom)
        img = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
    path = os.path.join(outdir, name)
    img.save(path)
    colors = set()
    step_x = max(1, img.width // 24)
    step_y = max(1, img.height // 24)
    for y in range(0, img.height, step_y):
        for x in range(0, img.width, step_x):
            colors.add(img.getpixel((x, y)))
    return {
        "name": name,
        "path": path,
        "size": [img.width, img.height],
        "distinct_colors": len(colors),
        "non_blank": len(colors) >= 3,
    }


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    L._load_fonts()
    L.set_ui_lang("zh-CN")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_real_test", stamp)
    os.makedirs(outdir, exist_ok=True)
    report = {"version": L.APP_VERSION, "screens": [], "checks": []}

    def check(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok),
                                 "detail": str(detail)})
        print(("PASS " if ok else "FAIL ") + name + ((" -> " + str(detail)) if detail else ""))

    ov = L.LyricOverlay(FakeWatcher())
    ov.cfg["color_mode"] = "fixed"
    ov.cfg["color_theme"] = "mist"
    ov._resolve_accent()
    ov.show()
    pump(app)
    check("桌面歌词条真实窗口可见", ov.isVisible(), ov.size())

    # 截屏/录屏隐藏：真实 SetWindowDisplayAffinity，开→0x11，关→0
    import media.capture as _capture
    hwnd = int(ov.winId())
    check("截屏隐藏初始为关", _capture.capture_hidden(hwnd) == 0,
          _capture.capture_hidden(hwnd))
    check("打开截屏隐藏后系统 affinity=0x11",
          ov.set_hide_from_capture(True)
          and _capture.capture_hidden(hwnd) == _capture.WDA_EXCLUDEFROMCAPTURE,
          _capture.capture_hidden(hwnd))
    check("关闭截屏隐藏后恢复 affinity=0",
          ov.set_hide_from_capture(False)
          and _capture.capture_hidden(hwnd) == 0,
          _capture.capture_hidden(hwnd))

    ov.song = {"title": "护花使者", "artist": "李克勤", "album": "Ever Last",
               "source": "QQMusic.exe", "cover": None, "duration": 198.0}
    ov.lines = [[0.0, "这晚在街中偶遇心中的她"], [6.0, "两脚决定不听叫唤跟她归家"],
                [12.0, "深宵的冷风 不准吹去她"], [18.0, "她那幽幽眼神快要对我说话"]]
    ov.trans = []
    ov._trans_map = {}
    ov.words = {}
    ov.status = "PLAYING"
    ov.duration = 198.0
    ov.cur_idx = 1
    ov._current_text = ov.lines[1][1]
    ov._next_text = ov.lines[2][1]
    ov.anchor_pos = 7.0
    ov.anchor_ts = time.monotonic()
    ov._relayout_instant()
    pump(app)
    report["screens"].append(grab(ov, outdir, "overlay_ios.png"))
    check("桌面歌词条渲染非空白",
          report["screens"][-1]["non_blank"],
          report["screens"][-1]["distinct_colors"])

    player = V.MainPlayerWindow(ov)
    player.show()
    player.resize(1280, 820)
    pump(app, 500)
    check("主播放器窗口可见", player.isVisible(), player.size())
    panel = player.settings_page.panel
    check("设置页含全屏自动隐藏开关",
          getattr(panel, "fs_check", None) is not None
          and panel.fs_check.isChecked() == ov.hide_fullscreen)
    check("设置页含截屏/录屏隐藏开关",
          getattr(panel, "cap_check", None) is not None
          and panel.cap_check.isChecked() == ov.hide_from_capture)
    panel.fs_check.setChecked(True, emit=True)
    pump(app, 200)
    check("设置页开关能真正打开全屏巡检",
          ov.hide_fullscreen and ov._fs_timer.isActive())
    panel.fs_check.setChecked(False, emit=True)
    pump(app, 200)
    check("设置页开关能关闭全屏巡检",
          not ov.hide_fullscreen and not ov._fs_timer.isActive())

    for theme_id, appearance in (("ink", "dark"), ("celadon", "light")):
        player._theme_manager.set_theme(theme_id)
        player._theme_manager.set_appearance(appearance)
        player.resize(1280, 820)
        pump(app, 350)
        tag = "%s_%s" % (theme_id, appearance)
        for page in ("now", "report", "settings"):
            player.navigate(page)
            pump(app, 350)
            info = grab(player, outdir, "player_%s_%s.png" % (tag, page))
            report["screens"].append(info)
            check("主窗口 %s/%s 渲染非空白" % (tag, page), info["non_blank"],
                  info["distinct_colors"])

    player._theme_manager.set_theme("amber")
    player._theme_manager.set_appearance("dark")
    player.navigate("now")
    pump(app, 350)
    info = grab(player, outdir, "player_amber_dark_now.png")
    report["screens"].append(info)
    check("amber 主题可实机渲染", info["non_blank"], info["distinct_colors"])

    player.resize(1600, 900)
    player.now.set_immersive(True)
    pump(app, 400)
    info = grab(player, outdir, "player_immersive_light.png")
    report["screens"].append(info)
    check("沉浸模式可实机渲染", info["non_blank"], info["distinct_colors"])
    player.now.set_immersive(False)

    player.hide()
    ov.show()
    ov.resize(760, 208)
    ov._relayout_instant()
    pump(app, 300)
    info = grab(ov, outdir, "overlay_final.png")
    report["screens"].append(info)
    check("迷你歌词条可实机渲染", info["non_blank"], info["distinct_colors"])

    # 氛围屏保：真全屏窗口 + 真实截屏，确认不是一块死黑
    ov.open_saver()
    pump(app, 900)
    saver = ov.saver
    check("氛围屏保窗口已创建", saver is not None and saver.isVisible(),
          saver.size() if saver else None)
    if saver is not None:
        img = ImageGrab.grab(all_screens=False).convert("RGB")
        path = os.path.join(outdir, "saver_particle.png")
        img.save(path)
        colors = set()
        step = max(1, min(img.width, img.height) // 40)
        for y in range(0, img.height, step):
            for x in range(0, img.width, step):
                colors.add(img.getpixel((x, y)))
        report["screens"].append({"name": "saver_particle.png", "path": path,
                                  "size": [img.width, img.height],
                                  "distinct_colors": len(colors),
                                  "non_blank": len(colors) >= 4})
        check("氛围屏保渲染非纯黑", len(colors) >= 4, len(colors))
        ov.close_saver()
        pump(app, 300)
        check("氛围屏保可正常退出", ov.saver is None)

    # 窗口行为开关：真实改窗口 flag，而不是只改 Python 字段
    ov.set_display_mode("topmost")
    pump(app, 200)
    check("置顶模式写入 WindowStaysOnTopHint",
          bool(ov.windowFlags() & Qt.WindowStaysOnTopHint))
    ov.set_display_mode("desktop")
    pump(app, 200)
    check("常驻桌面模式去掉置顶 flag",
          not (ov.windowFlags() & Qt.WindowStaysOnTopHint))
    ov.set_click_through(True)
    pump(app, 200)
    check("点击穿透写入 WindowTransparentForInput",
          bool(ov.windowFlags() & Qt.WindowTransparentForInput))
    ov.set_click_through(False)
    pump(app, 200)
    check("关闭穿透后 flag 移除",
          not (ov.windowFlags() & Qt.WindowTransparentForInput))
    ov.set_locked(True)
    check("锁定位置状态生效", ov.locked is True)
    ov.set_locked(False)
    ov.set_show_trans(False)
    check("关闭翻译后状态生效", ov.show_trans is False)
    check("设置页不再有本地歌词文件夹与手动搜索入口",
          not hasattr(panel, "b_local_dir")
          and not hasattr(panel, "b_lyrics_search"))

    report["ok"] = all(item["ok"] for item in report["checks"])
    report["screenshots"] = [s["path"] for s in report["screens"]]
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("REPORT", os.path.join(outdir, "report.json"))

    player._timer.stop()
    player.close()
    ov._timer.stop()
    try:
        ov.hotkeys.unregister()
    except Exception:
        pass
    try:
        ov.tray.hide()
    except Exception:
        pass
    ov.hide()
    app.processEvents()
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())