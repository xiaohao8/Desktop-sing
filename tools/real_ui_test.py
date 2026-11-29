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


def _print_window_image(hwnd):
    from PIL import Image
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    hdc = ctypes.windll.user32.GetWindowDC(hwnd)
    mem = ctypes.windll.gdi32.CreateCompatibleDC(hdc)
    bmp = ctypes.windll.gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = ctypes.windll.gdi32.SelectObject(mem, bmp)
    ok = ctypes.windll.user32.PrintWindow(hwnd, mem, 2)
    header = _BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    header.biWidth = w
    header.biHeight = -h
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    ctypes.windll.gdi32.GetDIBits(mem, bmp, 0, h, buf,
                                  ctypes.byref(header), 0)
    ctypes.windll.gdi32.SelectObject(mem, old)
    ctypes.windll.gdi32.DeleteObject(bmp)
    ctypes.windll.gdi32.DeleteDC(mem)
    ctypes.windll.user32.ReleaseDC(hwnd, hdc)
    if not ok:
        return None
    return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)


def grab(win, outdir, name):
    win.raise_()
    win.activateWindow()
    QApplication.processEvents()
    time.sleep(0.25)
    QApplication.processEvents()
    hwnd = int(win.winId())
    img = None
    method = "screen"
    if win.testAttribute(Qt.WA_TranslucentBackground):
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