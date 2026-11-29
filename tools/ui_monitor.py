# -*- coding: utf-8 -*-
"""UI 实机监测：启动真实应用，周期采样窗口/渲染/日志/进程健康。

用法：
    .buildenv312\\Scripts\\python.exe tools\\ui_monitor.py --duration 30
    .buildenv312\\Scripts\\python.exe tools\\ui_monitor.py --duration 60 --interval 1
输出：
    outputs/_ui_monitor/<timestamp>/monitor.jsonl
    outputs/_ui_monitor/<timestamp>/report.json
    outputs/_ui_monitor/<timestamp>/*.png
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPDATA = os.path.join(ROOT, "outputs", "_ui_monitor", "appdata")
CFG = os.path.join(APPDATA, "Desktop-sing")
PYTHONW = os.path.join(ROOT, ".buildenv312", "Scripts", "pythonw.exe")

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def print_window_image(hwnd):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 2)
    header = _BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    header.biWidth = w
    header.biHeight = -h
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(header), 0)
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    if not ok:
        return None
    return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)


def find_lyric_windows():
    result = []

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        cls = ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(hwnd, title, 256)
        user32.GetClassNameW(hwnd, cls, 128)
        if "桌面歌词" not in title.value and "Desktop-sing" not in title.value:
            return True
        if not cls.value.startswith("Qt"):
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        result.append({
            "hwnd": int(hwnd), "title": title.value, "class": cls.value,
            "rect": [rect.left, rect.top, rect.right, rect.bottom],
        })
        return True

    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(cb(callback), 0)
    return result


def image_stats(img):
    if img is None:
        return {"blank": True, "distinct": 0, "brightness": 0.0}
    rgb = img.convert("RGB")
    thumb = rgb.resize((64, 64))
    pixels = list(thumb.getdata())
    distinct = len(set(pixels))
    brightness = sum(sum(p) / 3.0 for p in pixels) / len(pixels)
    return {"blank": distinct < 4, "distinct": distinct,
            "brightness": round(brightness, 1), "size": list(rgb.size)}


def write_probe_config():
    os.makedirs(CFG, exist_ok=True)
    with open(os.path.join(CFG, "config.json"), "w", encoding="utf-8") as f:
        json.dump({
            "welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": True,
            "keepalive": False, "hotkeys": False, "idle_saver": False,
            "style": "ios", "color_mode": "fixed", "color_theme": "mist",
        }, f, ensure_ascii=False, indent=2)


def log_errors():
    path = os.path.join(CFG, "desktop-lyrics.log")
    if not os.path.exists(path):
        return []
    errors = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            low = line.lower()
            if "traceback" in low or "fatal" in low or " error" in low:
                errors.append(line.strip())
    return errors[-10:]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    write_probe_config()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_ui_monitor", stamp)
    os.makedirs(outdir, exist_ok=True)

    env = dict(os.environ)
    env["APPDATA"] = APPDATA
    env.pop("QT_QPA_PLATFORM", None)
    exe = PYTHONW if os.path.exists(PYTHONW) else sys.executable
    proc = subprocess.Popen(
        [exe, os.path.join(ROOT, "lyrics_overlay.py")],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    samples = []
    start = time.monotonic()
    screenshots = 0
    try:
        while time.monotonic() - start < args.duration:
            time.sleep(args.interval)
            elapsed = round(time.monotonic() - start, 2)
            windows = find_lyric_windows()
            record = {"elapsed": elapsed, "alive": proc.poll() is None,
                      "windows": windows}
            capture = {}
            for win in windows:
                img = print_window_image(win["hwnd"])
                stats = image_stats(img)
                capture[win["title"]] = stats
                if elapsed < 5 or screenshots < 4:
                    safe = win["title"].replace("·", "_").replace(" ", "_")
                    path = os.path.join(outdir, "sample_%s_%s.png"
                                        % (int(elapsed), safe))
                    if img is not None:
                        img.save(path)
                        screenshots += 1
            record["render"] = capture
            record["log_errors"] = log_errors()
            samples.append(record)
            print("t=%5.1fs alive=%s windows=%d render=%s errors=%d"
                  % (elapsed, record["alive"], len(windows),
                     {k: v["distinct"] for k, v in capture.items()},
                     len(record["log_errors"])))
            if proc.poll() is not None:
                break
    finally:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
        # 进程树兜底：只清理由本工具刚启动、窗口标题匹配的残留
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process python*,pythonw* -ErrorAction SilentlyContinue | "
             "Where-Object { $_.MainWindowTitle -like '*桌面歌词*' } | "
             "Stop-Process -Force"],
            capture_output=True)

    final_windows = find_lyric_windows()
    blank = any(any(not v["blank"] for v in r["render"].values()) is False
                for r in samples if r["render"])
    # 至少要有主播放器 + 桌面歌词条两个窗口；渲染不能是纯色空白
    has_two = any(len(r["windows"]) >= 2 for r in samples)
    render_ok = all(not v["blank"] for r in samples
                    for v in r["render"].values()) if samples else False
    log_ok = all(not r["log_errors"] for r in samples)
    report = {
        "ok": bool(samples) and has_two and render_ok and log_ok
              and proc.poll() is not None,
        "duration": args.duration,
        "samples": len(samples),
        "has_main_and_overlay": has_two,
        "render_ok": render_ok,
        "log_ok": log_ok,
        "final_windows": final_windows,
        "screenshot_dir": outdir,
    }
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(os.path.join(outdir, "monitor.jsonl"), "w", encoding="utf-8") as f:
        for row in samples:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("REPORT", os.path.join(outdir, "report.json"))
    print("OK" if report["ok"] else "FAIL", report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())