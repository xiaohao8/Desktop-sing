# -*- coding: utf-8 -*-
"""真机验证：截屏隐藏不是只看 affinity，而是真的从屏幕截图里消失。

用一个纯红色测试窗，分别在开/关 WDA_EXCLUDEFROMCAPTURE 时抓取同一块
屏幕区域：开启后红色像素应基本消失，关闭后应恢复。锁屏/息屏时屏幕捕获
本身是黑的，直接 SKIP，不伪造通过。
"""
import ctypes
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, ROOT)

from PIL import ImageGrab, ImageStat  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from media import capture  # noqa: E402

BOX = (140, 140, 400, 300)


def _red_count(path=None):
    im = ImageGrab.grab(bbox=BOX).convert("RGB")
    px = list(im.get_flattened_data() if hasattr(im, "get_flattened_data")
              else im.getdata())
    red = sum(1 for r, g, b in px if r > 200 and g < 60 and b < 60)
    mean = tuple(round(v, 1) for v in ImageStat.Stat(im).mean)
    if path:
        im.save(path)
    return red, len(px), mean


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    k32 = ctypes.WinDLL("kernel32")
    # 测试期间别让显示器睡下去，否则抓到黑屏会误判。
    k32.SetThreadExecutionState(ctypes.c_uint(0x80000000 | 0x00000002 | 0x00000001))

    w = QWidget()
    w.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
    w.setGeometry(120, 120, 320, 200)
    w.setAutoFillBackground(True)
    pal = w.palette()
    pal.setColor(QPalette.Window, QColor(255, 0, 0))
    w.setPalette(pal)
    w.show()
    w.raise_()
    w.activateWindow()
    app.processEvents()
    time.sleep(1.2)

    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        print(("PASS " if ok else "FAIL ") + name + ((" -> " + str(detail)) if detail else ""))

    try:
        hwnd = int(w.winId())
        before, total, mean = _red_count()
        if before < total * 0.1:
            check("屏幕当前可捕获（未锁屏/息屏）", False, "mean=%s" % (mean,))
            checks.append({"name": "真实截图验证", "ok": False,
                           "detail": "SKIP: 屏幕捕获是黑屏，无法比对"})
            return 2

        outdir = os.path.join(ROOT, "outputs", "_real_capture_shot",
                              time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(outdir, exist_ok=True)
        ImageGrab.grab(bbox=BOX).convert("RGB").save(
            os.path.join(outdir, "capture_before.png"))

        check("开启前红窗在截图里可见", before > total * 0.6,
              "%d/%d 红像素 mean=%s" % (before, total, mean))
        ok = capture.set_capture_hidden(hwnd, True)
        time.sleep(1.0)
        on_red, _total, on_mean = _red_count(os.path.join(outdir, "capture_on.png"))
        check("系统接受 0x11", ok and capture.capture_hidden(hwnd) == 0x11,
              "aff=%s" % capture.capture_hidden(hwnd))
        check("开启后红窗真的从截图消失", on_red < total * 0.02,
              "%d/%d 红像素 mean=%s" % (on_red, total, on_mean))

        ok = capture.set_capture_hidden(hwnd, False)
        time.sleep(1.0)
        off_red, _total, off_mean = _red_count(os.path.join(outdir, "capture_off.png"))
        check("关闭后 affinity 回到 0", ok and capture.capture_hidden(hwnd) == 0,
              "aff=%s" % capture.capture_hidden(hwnd))
        check("关闭后红窗恢复出现在截图里", off_red > total * 0.6,
              "%d/%d 红像素 mean=%s" % (off_red, total, off_mean))

        report = {"ok": all(c["ok"] for c in checks), "checks": checks,
                  "screenshots": {
                      "before": os.path.join(outdir, "capture_before.png"),
                      "on": os.path.join(outdir, "capture_on.png"),
                      "off": os.path.join(outdir, "capture_off.png")}}
        with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("REPORT", os.path.join(outdir, "report.json"))
        return 0 if report["ok"] else 1
    finally:
        try:
            capture.set_capture_hidden(int(w.winId()), False)
        except Exception:
            pass
        w.close()
        k32.SetThreadExecutionState(ctypes.c_uint(0x80000000))


if __name__ == "__main__":
    sys.exit(main())
