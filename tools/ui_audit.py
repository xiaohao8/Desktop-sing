# -*- coding: utf-8 -*-
"""控件图标审计：把一组控件单独 grab 出来，量「墨迹」包围盒相对控件中心的位置。

用来抓两类只在像素层面才看得见的问题：
  * 图标偏心（左右/上下偏 1~3px，肉眼看是「有点歪」但说不清哪歪）；
  * 图标溢出（包围盒贴边甚至越界，通常是图标尺寸没跟着控件缩放）。

用法：python tools\\ui_audit.py [tag]
输出：outputs/_ui_audit/<tag>/report.txt 与每个控件的放大图（*_x4.png）
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_ui_audit", "appdata")
os.environ["APPDATA"] = TMP_APPDATA
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": True,
               "keepalive": False, "hotkeys": False, "idle_saver": False,
               "style": "ios", "color_mode": "fixed", "color_theme": "mist"}, f)

sys.path.insert(0, ROOT)

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import lyrics_overlay as L  # noqa: E402
import lyrics_view as V  # noqa: E402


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


def ink_bbox(img, dark_bg=True, thr=150):
    """返回「墨迹」包围盒。深色底取亮像素，浅色底取暗像素。"""
    w, h = img.width(), img.height()
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            c = img.pixelColor(x, y)
            if c.alpha() < 24:
                continue
            lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            hit = lum > thr if dark_bg else lum < thr
            if hit:
                x0 = min(x0, x)
                y0 = min(y0, y)
                x1 = max(x1, x)
                y1 = max(y1, y)
    if x1 < 0:
        return None
    return x0, y0, x1, y1


def audit(name, widget, win, wimg, outdir, dark_bg=True, lines=None, thr=150,
          inset=0, region=None, only_y=False):
    """从整窗像素里裁出控件区域再量：控件自己是透明底，单独 grab 会被填白底。

    ``inset`` 把四周裁掉几个像素（排除描边/流光）；``region`` 直接指定要量的
    子区域 (x, y, w, h)（图标+文字按钮只量图标那一块）。
    """
    from PySide6.QtCore import QPoint, QRect
    dpr = wimg.width() / float(max(1, win.width()))
    pos = widget.mapTo(win, QPoint(0, 0))
    if region is not None:
        rx, ry, rw, rh = region
    else:
        rx, ry = inset, inset
        rw, rh = widget.width() - 2 * inset, widget.height() - 2 * inset
    rect = QRect(int(round((pos.x() + rx) * dpr)), int(round((pos.y() + ry) * dpr)),
                 int(round(rw * dpr)), int(round(rh * dpr)))
    img = wimg.copy(rect)
    box = ink_bbox(img, dark_bg, thr)
    w, h = widget.width(), widget.height()
    if box is None:
        lines.append("%-16s %3dx%-3d  (无墨迹)" % (name, w, h))
        return
    # 换算回「相对控件左上角」的逻辑像素
    x0, y0, x1, y1 = [v / dpr for v in box]
    x0 += rx
    y0 += ry
    x1 += rx
    y1 += ry
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    cx, cy = (x0 + x1 + 1) / 2.0, (y0 + y1 + 1) / 2.0
    dx, dy = cx - w / 2.0, cy - h / 2.0
    margins = (x0, y0, w - 1 - x1, h - 1 - y1)
    flag = ""
    if abs(dy) > 0.9 or (abs(dx) > 0.9 and not only_y):
        flag += " 偏心"
    if min(margins) <= 0.5:
        flag += " 贴边"
    lines.append("%-16s %3dx%-3d  墨 %4.1fx%-5.1f 偏移(%+.1f,%+.1f) 边距 L%.0f T%.0f R%.0f B%.0f%s"
                 % (name, w, h, bw, bh, dx, dy, margins[0], margins[1],
                    margins[2], margins[3], flag))
    img.scaled(img.width() * 4, img.height() * 4).save(
        os.path.join(outdir, "%s_x4.png" % name))


def img_fmt():
    from PySide6.QtGui import QImage
    return QImage.Format_ARGB32


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_ui_audit", tag)
    os.makedirs(outdir, exist_ok=True)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    L._load_fonts()
    L.set_ui_lang("zh-CN")
    ov = L.LyricOverlay(FakeWatcher())
    ov.cfg["color_mode"] = "fixed"
    ov.cfg["color_theme"] = "mist"
    ov._resolve_accent()
    ov.song = {"title": "护花使者", "artist": "李克勤", "album": "Ever Last",
               "source": "QQMusic.exe", "cover": None, "duration": 198.0}
    ov.lines = [[i * 6.0, "第 %d 行歌词" % i] for i in range(8)]
    ov.status = "PLAYING"
    player = V.MainPlayerWindow(ov)
    player.show()
    player.resize(1440, 860)
    pump(app, 500)
    player.navigate("now")
    pump(app, 400)
    now = player.now
    now.set_playing(True) if hasattr(now, "set_playing") else None
    pump(app, 300)

    lines = ["# 控件图标审计（深色 ink）", ""]
    for theme_id, appearance, dark in (("ink", "dark", True),):
        player._theme_manager.set_theme(theme_id)
        player._theme_manager.set_appearance(appearance)
        pump(app, 500)
        wimg = player.grab().toImage()
        targets = [
            ("播放-上一首", now.b_prev, dict(inset=4, thr=190)),
            ("播放-主键", now.b_toggle, dict(region=(12, 12, 22, 22), thr=215)),
            ("播放-下一首", now.b_next, dict(inset=4, thr=190)),
            ("舞台-沉浸歌词", now.immersive_btn, dict(region=(9, 5, 26, 24), thr=190,
                                                   only_y=True)),
        ]
        for name, w, kw in targets:
            if w is not None and w.isVisible():
                audit(name, w, player, wimg, outdir, dark, lines, **kw)
        # 侧栏与标题栏
        nav = getattr(player, "nav", None) or getattr(player, "sidebar", None)
        if nav is not None:
            for attr in ("btn_now", "btn_report", "btn_settings", "buttons"):
                child = getattr(nav, attr, None)
                if isinstance(child, dict):
                    for key, b in child.items():
                        audit("侧栏-%s" % key, b, player, wimg, outdir, dark,
                              lines, region=(8, 0, 34, b.height()), thr=150,
                              only_y=True)
                elif hasattr(child, "isVisible") and child.isVisible():
                    audit("侧栏-%s" % attr, child, player, wimg, outdir, dark,
                          lines, region=(8, 0, 34, child.height()), thr=150)
        bar = getattr(player, "titlebar", None)
        if bar is not None:
            for attr in ("b_min", "b_max", "b_close"):
                b = getattr(bar, attr, None)
                if b is not None and b.isVisible():
                    audit("标题栏-%s" % attr, b, player, wimg, outdir, dark,
                          lines, inset=3, thr=190)
            for key, b in getattr(bar, "quick_buttons", {}).items():
                if b.isVisible():
                    audit("标题栏-%s" % key, b, player, wimg, outdir, dark,
                          lines, inset=2, thr=175)

    txt = "\n".join(lines)
    with open(os.path.join(outdir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)
    player.close()
    ov._timer.stop()


if __name__ == "__main__":
    main()
