# -*- coding: utf-8 -*-
"""标准 UI 截图矩阵。

生成主播放器（now / report / settings）、沉浸歌词与迷你歌词条的深浅双态截图。
所有截图在 offscreen 下由真实控件渲染，不带任何模拟绘制。

用法：
    .buildenv312\\Scripts\\python.exe tools\\ui_matrix.py
    .buildenv312\\Scripts\\python.exe tools\\ui_matrix.py --out outputs\\ui_matrix\\v1
    .buildenv312\\Scripts\\python.exe tools\\ui_matrix.py --baseline outputs\\_polish2 --diff
"""
import argparse
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import _cfg_sandbox  # noqa: E402

_cfg_sandbox.begin(hotkeys=False, keepalive=False, idle_saver=False,
                   open_player_on_start=False, theme_id="ink",
                   appearance="dark")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import lyrics_overlay as L  # noqa: E402
from app.context import AppContext  # noqa: E402
from app.runtime import ApplicationRuntime  # noqa: E402

SONG = {
    "title": "护花使者",
    "artist": "李克勤",
    "album": "Ever Last",
    "source": "QQMusic.exe",
    "duration": 198.0,
}
LINES = [
    [0.0, "这晚在街中偶遇心中的她"],
    [6.0, "两脚决定不听叫唤跟她归家"],
    [12.0, "深宵的冷风 不准吹去她"],
    [18.0, "她那幽幽眼神快要对我说话"],
]
REPORT = {
    "total_seconds": 12640,
    "month_seconds": 12640,
    "month_minutes": 210,
    "month_tracks": 28,
    "today_seconds": 3120,
    "peak_hour": "21:00",
    "streak": 5,
    "active_days": 12,
    "daily": [420, 1800, 900, 2600, 1200, 3000, 2720],
    "top_artists": [
        {"name": "李克勤", "seconds": 5200},
        {"name": "陈慧娴", "seconds": 3100},
        {"name": "张学友", "seconds": 2400},
        {"name": "王菲", "seconds": 1200},
    ],
    "top_tracks": [
        {"title": "护花使者", "artist": "李克勤", "seconds": 1980},
        {"title": "千千阕歌", "artist": "陈慧娴", "seconds": 1600},
        {"title": "吻别", "artist": "张学友", "seconds": 1400},
    ],
}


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


def pump(app, n=8):
    for _ in range(n):
        app.processEvents()


def set_overlay_content(ov, current, nxt, title="护花使者"):
    ov.song = dict(SONG)
    ov.lines = [list(row) for row in LINES]
    ov.words = {}
    ov.trans = []
    ov.roma = []
    ov._trans_map = {}
    ov._roma_map = {}
    ov.status = "PLAYING"
    ov.duration = 198.0
    ov.anchor_pos = 7.0
    ov.anchor_ts = time.monotonic()
    ov.cur_idx = 1
    ov._current_text = current
    ov._next_text = nxt
    ov._title_text = lambda t=title: t
    ov._relayout_instant()


def capture_main(player, outdir, theme_id, appearance, app):
    player._theme_manager.set_theme(theme_id)
    player._theme_manager.set_appearance(appearance)
    player.resize(1260, 820)
    pump(app, 10)
    tag = "dark" if appearance == "dark" else "light"
    for page in ("now", "report", "settings"):
        player.navigate(page)
        pump(app, 8)
        path = os.path.join(outdir, "player_%s_%s.png" % (tag, page))
        player.grab().save(path)
        print("saved", path)


def capture_immersive(player, outdir, theme_id, appearance, app):
    player._theme_manager.set_theme(theme_id)
    player._theme_manager.set_appearance(appearance)
    player.resize(1600, 900)
    player.navigate("now")
    player.now.set_immersive(True)
    pump(app, 10)
    tag = "dark" if appearance == "dark" else "light"
    path = os.path.join(outdir, "immersive_%s.png" % tag)
    player.grab().save(path)
    print("saved", path)
    player.now.set_immersive(False)


def capture_mini(ov, outdir, app):
    ov.style_mode = "ios"
    ov.show_cover = True

    set_overlay_content(ov, "这晚在街中偶遇心中的她", "两脚决定不听叫唤跟她归家")
    ov.show()
    pump(app, 8)
    path = os.path.join(outdir, "mini_long.png")
    ov.grab().save(path)
    print("saved", path)

    set_overlay_content(ov, "风继续吹", "不忍远离")
    pump(app, 8)
    path = os.path.join(outdir, "mini_short.png")
    ov.grab().save(path)
    print("saved", path)


def compare(outdir, baseline):
    try:
        from PIL import Image, ImageChops
    except ImportError:
        print("Pillow 未安装，跳过 diff")
        return 0
    import glob

    worst = 0.0
    for src in sorted(glob.glob(os.path.join(baseline, "*.png"))):
        name = os.path.basename(src)
        dst = os.path.join(outdir, name)
        if not os.path.exists(dst):
            print("missing", name)
            continue
        a = Image.open(src).convert("RGBA")
        b = Image.open(dst).convert("RGBA")
        if a.size != b.size:
            print("size differs", name, a.size, b.size)
            worst = 999.0
            continue
        diff = ImageChops.difference(a, b)
        hist = diff.convert("L").histogram()
        total = sum(hist)
        changed = sum(v for i, v in enumerate(hist) if i > 8)
        pct = 100.0 * changed / max(1, total)
        worst = max(worst, pct)
        print("%-32s changed %.2f%%" % (name, pct))
    return worst


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--baseline", default="")
    parser.add_argument("--diff", action="store_true")
    args = parser.parse_args()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = args.out or os.path.join(ROOT, "outputs", "ui_matrix", stamp)
    os.makedirs(outdir, exist_ok=True)

    app = QApplication.instance() or QApplication([])
    L._load_fonts()
    L.set_ui_lang("zh-CN")

    context = AppContext.from_runtime(L, ["Desktop-sing.exe"])
    context.config["open_player_on_start"] = True
    runtime = ApplicationRuntime(context, watcher_factory=FakeWatcher)
    runtime.start()
    player = runtime.shell.open_player()
    ov = runtime.overlay
    ov.listen_store.stats = lambda: dict(REPORT)
    set_overlay_content(ov, "两脚决定不听叫唤跟她归家", "深宵的冷风 不准吹去她")
    player.refresh_all()
    pump(app, 10)

    for appearance in ("dark", "light"):
        capture_main(player, outdir, "ink", appearance, app)
    for appearance in ("dark", "light"):
        capture_immersive(player, outdir, "ink", appearance, app)
    capture_mini(ov, outdir, app)

    player._timer.stop()
    player.close()
    ov._timer.stop()
    try:
        ov.tray.hide()
    except Exception:
        pass
    ov.hide()
    app.processEvents()
    print("matrix saved to", outdir)

    if args.diff and args.baseline:
        print("---- diff vs %s ----" % args.baseline)
        compare(outdir, args.baseline)


if __name__ == "__main__":
    main()
