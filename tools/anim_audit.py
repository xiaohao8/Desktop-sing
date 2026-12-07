# -*- coding: utf-8 -*-
"""动画审计：同一块区域隔一段时间抓两帧，逐像素比对，确认「动画真的在跑」。

需求原话是「加载动画等等切换动画是否用到位了」。肉眼看截图只能看到静态一帧，
所以这里用两帧差分的客观数字回答：这块控件到底有没有在动、动了多少像素。

用法：python tools\\anim_audit.py [tag]
输出：outputs/_anim_audit/<tag>/report.txt
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_anim_audit", "appdata")
os.environ["APPDATA"] = TMP_APPDATA
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": True,
               "keepalive": False, "hotkeys": False, "idle_saver": False,
               "style": "ios", "color_mode": "fixed", "color_theme": "mist"}, f)

sys.path.insert(0, ROOT)

from PySide6.QtCore import QObject, QPoint, QRect, Signal  # noqa: E402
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


def region(win, widget, wimg):
    dpr = wimg.width() / float(max(1, win.width()))
    pos = widget.mapTo(win, QPoint(0, 0))
    return QRect(int(pos.x() * dpr), int(pos.y() * dpr),
                 max(1, int(widget.width() * dpr)),
                 max(1, int(widget.height() * dpr)))


def diff_ratio(a, b):
    """两帧里「明显变了」的像素占比。"""
    if a.size() != b.size() or a.width() == 0:
        return -1.0
    total = a.width() * a.height()
    changed = 0
    for y in range(a.height()):
        for x in range(a.width()):
            ca, cb = a.pixel(x, y), b.pixel(x, y)
            ra, ga, ba = (ca >> 16) & 255, (ca >> 8) & 255, ca & 255
            rb, gb, bb = (cb >> 16) & 255, (cb >> 8) & 255, cb & 255
            if max(abs(ra - rb), abs(ga - gb), abs(ba - bb)) > 6:
                changed += 1
    return changed / float(total)


def probe(app, win, widget, gap=260):
    """隔 gap 毫秒抓两帧，返回变化像素占比。"""
    win.repaint()
    pump(app, 30)
    img = win.grab().toImage()
    a = img.copy(region(win, widget, img))
    pump(app, gap)
    img2 = win.grab().toImage()
    b = img2.copy(region(win, widget, img2))
    return diff_ratio(a, b)


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_anim_audit", tag)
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
    pump(app, 600)
    player.navigate("now")
    pump(app, 500)
    now = player.now
    if hasattr(now, "set_playing"):
        now.set_playing(True)
    pump(app, 400)

    lines = ["# 动画审计（ink / dark / 1440x860）", "",
             "每行：控件  区域尺寸  两帧变化像素占比  判定", ""]

    def check(name, widget, gap=260, need=0.02):
        if widget is None or not widget.isVisible():
            lines.append("%-18s (不可见，跳过)" % name)
            return
        # 控件可能在子窗口（对话框）里：探针必须抓它自己的顶层窗口。
        win = widget.window()
        r = probe(app, win, widget, gap)
        if r >= need:
            verdict = "动"
        elif r >= 0.002:
            verdict = "微弱"
        else:
            verdict = "静止"
        lines.append("%-18s %4dx%-4d 变化 %5.2f%%  %s"
                     % (name, widget.width(), widget.height(), r * 100, verdict))

    # ---- 正在播放页 ----
    check("侧栏-状态呼吸", getattr(player.sidebar, "status", None))
    check("播放-主键流光", now.b_toggle)
    check("舞台-歌词高亮", now.canvas if hasattr(now, "canvas") else None)
    check("播放条-进度", getattr(now, "bar", None))

    # ---- 侧栏选中块滑动（手动触发后再抓） ----
    sb = player.sidebar
    if hasattr(sb, "_pill_anim"):
        # 滑块是位置动画：直接读中间值，比像素差更可靠
        before = sb._pill_y
        sb.set_active("settings")
        ys = []
        for _ in range(4):
            pump(app, 60)
            ys.append(round(sb._pill_y or -1, 1))
        moved = len({y for y in ys}) >= 2 and abs(ys[-1] - (before or 0)) > 10
        lines.append("%-18s y %s → %s  %s"
                     % ("侧栏-选中块", round(before or -1, 1), ys,
                        "动" if moved else "静止"))
        player.navigate("now")
        pump(app, 400)

    # ---- 页面切换：底色纱淡出 ----
    if hasattr(player, "_veil_anim"):
        player.navigate("report")
        a = player.grab().toImage()
        pump(app, 70)
        b = player.grab().toImage()
        ratio = diff_ratio(a, b)
        lines.append("%-18s 切换过渡 变化 %5.2f%%  %s"
                     % ("页面-切换纱", ratio * 100,
                        "动" if ratio > 0.01 else "静止"))
        pump(app, 300)

    # ---- 设置页：星空滑杆 / 像素开关 / 胶囊下拉 ----
    player.navigate("settings")
    pump(app, 700)
    page = player.settings_page
    from PySide6.QtWidgets import QScrollArea
    from ui.leibox_widgets import StarSlider
    sliders = page.findChildren(StarSlider) if page is not None else []
    if sliders:
        # 设置页内容比窗口高，滑杆默认在滚动视口外：先滚进来再量，
        # 否则裁到的是窗口外的一块空白（两帧永远一样 → 误判「静止」）。
        area = page.findChild(QScrollArea)
        if area is not None:
            area.ensureWidgetVisible(sliders[0], 0, 220)
            pump(app, 300)
        check("设置-星空滑杆", sliders[0], gap=320, need=0.004)
    else:
        lines.append("%-18s (未找到 StarSlider)" % "设置-星空滑杆")

    # ---- 胶囊下拉：chevron 旋转 ----
    from ui.leibox_widgets import BlisterCombo
    combo = BlisterCombo()
    combo.addItems(["跟随系统", "浅色"])
    combo.resize(180, 34)
    combo.show()
    pump(app, 250)
    combo._animate_open(1.0)
    check("下拉-chevron", combo, gap=90, need=0.004)
    combo.close()

    # ---- 首启欢迎窗：玻璃波纹 ----
    from ui.panels.welcome import WelcomeDialog, _RippleBackdrop
    wd = WelcomeDialog(ov)
    wd.show()
    pump(app, 400)
    check("欢迎-玻璃波纹", wd.findChild(_RippleBackdrop), gap=300, need=0.01)
    wd.close()

    # ---- Reduce Motion 下不该还有动画 ----
    player._theme_manager.set_reduce_motion(True)
    player.navigate("settings")
    pump(app, 500)
    if sliders:
        check("RM-星空滑杆(应静止)", sliders[0], gap=300, need=0.01)
    player._theme_manager.set_reduce_motion(False)

    txt = "\n".join(lines)
    with open(os.path.join(outdir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)
    player.close()
    ov._timer.stop()


if __name__ == "__main__":
    main()
