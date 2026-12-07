# -*- coding: utf-8 -*-
"""歌词条逐帧成本基线：无歌 / 暂停 / 播放 三档。

为什么单独做：`_on_frame` 是 30fps 常驻定时器，它的成本直接决定空闲 CPU。
以前的改动全是"看起来更快"，没有数字。这里给出可复现口径：

    python tools\\bench_frame.py --frames 3000

配置被重定向到 outputs/_bench/appdata，不碰用户 APPDATA；offscreen 渲染，
测的是"画一遍"的 CPU 成本（不含显卡合成），用于版本间相对对比，不是绝对值。
"""
import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_bench", "appdata")
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.environ["APPDATA"] = TMP_APPDATA
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({
        "welcomed": True, "ui_lang": "zh-CN", "hotkeys": False,
        "keepalive": False, "idle_saver": False, "open_player_on_start": False,
        "style": "ios", "color_mode": "fixed", "color_theme": "mist",
        "show_cover": True, "display_mode": "single",
    }, f)

sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

import lyrics_overlay as L  # noqa: E402


class _FakeWatcher(L.QObject):
    mediaChanged = L.Signal(object)
    ticked = L.Signal(float, float, str)

    def activate(self):
        pass


def _mk_overlay():
    ov = L.LyricOverlay(_FakeWatcher())
    ov.tray.showMessage = lambda *a, **k: None
    ov.resize(1100, 250)
    return ov


def _stats(samples):
    samples.sort()
    n = len(samples)
    p50 = statistics.median(samples)
    p95 = samples[min(n - 1, int(n * 0.95))]
    return p50 * 1000, p95 * 1000, sum(samples) / n * 1000


def bench_state(ov, label, frames):
    ov._on_frame()                       # 预热：首帧会建缓存
    t = []
    for _ in range(frames):
        a = time.perf_counter()
        ov._on_frame()
        t.append(time.perf_counter() - a)
    ov.grab()                             # 预热绘制路径
    p = []
    for _ in range(200):
        a = time.perf_counter()
        ov.grab()
        p.append(time.perf_counter() - a)
    f50, f95, favg = _stats(t)
    p50, p95, pavg = _stats(p)
    print("%-8s  _on_frame %.3f/%.3f/%.3f ms (p50/p95/avg)   grab %.2f/%.2f/%.2f ms"
          % (label, f50, f95, favg, p50, p95, pavg))
    return f50, p50


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=2000)
    args = ap.parse_args()

    app = QApplication([])
    ov = _mk_overlay()
    ov.show()

    bench_state(ov, "无歌", args.frames)

    ov._apply_media({"title": "基准曲目", "artist": "测试", "cover": None})
    ov._on_fetched((ov._req_id,
                    [[0.0, "第一句歌词用来量绘制成本"], [6.0, "第二句同样长度"]],
                    {"source": "local"}, None, [], True))
    ov.status = "PAUSED"
    ov.duration = 120.0
    ov.cur_idx = 0
    ov.anchor_pos = 6.0
    ov.anchor_ts = time.monotonic()
    bench_state(ov, "暂停", args.frames)

    ov.status = "PLAYING"
    bench_state(ov, "播放", args.frames)

    ov.tray.hide()
    ov.hide()
    ov.deleteLater()
    app.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(main())
