# -*- coding: utf-8 -*-
"""交互态审计：对每个可交互控件模拟 normal / hover / press / focus 四态，
逐像素比对，找出「看起来能点、但点/悬停毫无反馈」的地方。

肉眼在静态截图上看不出「hover 没做」——只有把两态摆在一起量差异才行。

用法：python tools\\interaction_audit.py [tag]
输出：outputs/_interaction_audit/<tag>/report.txt 与每个控件的四态拼图（*_states.png）
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_interaction_audit", "appdata")
os.environ["APPDATA"] = TMP_APPDATA
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": True,
               "keepalive": False, "hotkeys": False, "idle_saver": False,
               "style": "ios", "color_mode": "fixed", "color_theme": "mist"}, f)

sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, Signal  # noqa: E402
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


def grab_widget(win, widget):
    """从整窗像素裁控件区域：自绘控件单独 grab 会被填白底。"""
    img = win.grab().toImage()
    dpr = img.width() / float(max(1, win.width()))
    pos = widget.mapTo(win, QPoint(0, 0))
    rect = QRect(int(pos.x() * dpr), int(pos.y() * dpr),
                 max(1, int(widget.width() * dpr)),
                 max(1, int(widget.height() * dpr)))
    return img.copy(rect)


def diff_ratio(a, b):
    if a.size() != b.size() or a.width() == 0:
        return -1.0
    total = a.width() * a.height()
    changed = 0
    for y in range(a.height()):
        for x in range(a.width()):
            ca, cb = a.pixel(x, y), b.pixel(x, y)
            if max(abs(((ca >> 16) & 255) - ((cb >> 16) & 255)),
                   abs(((ca >> 8) & 255) - ((cb >> 8) & 255)),
                   abs((ca & 255) - (cb & 255))) > 4:
                changed += 1
    return changed / float(total)


def set_hover(app, widget, on):
    """让 QSS 与自绘控件都认到悬停：先置 WA_UnderMouse，再补一次 enter/leave。"""
    widget.setAttribute(Qt.WA_UnderMouse, bool(on))
    QApplication.sendEvent(widget, QEvent(QEvent.Enter if on else QEvent.Leave))
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
    pump(app, 40)


def set_press(app, widget, on):
    """按下态。

    三个坑：
    1. 裸 ``QEvent(QEvent.MouseButtonPress)`` 不是 QMouseEvent，QWidget::event()
       强转它直接访问违例（第一版就是这么崩的 0xC0000005）；
    2. QTest.mouseRelease 会真的触发 clicked／切换，点一次「关闭」窗口就没了；
    3. 所以释放点故意放到控件矩形外——开关、行按钮都会先判断
       ``rect().contains()``，落在外面就不会改状态。
    """
    from PySide6.QtGui import QMouseEvent
    # 一律发真鼠标事件：QAbstractButton.setDown() 只改 Qt 自己的 down 标志，
    # 自绘按钮（GlassButton 读 _press 动画）根本收不到，会误报「按下无反馈」。
    inside = QPointF(widget.rect().center())
    where = inside if on else QPointF(-24.0, -24.0)
    ev = QMouseEvent(QEvent.MouseButtonPress if on
                     else QEvent.MouseButtonRelease,
                     where, where, Qt.LeftButton,
                     Qt.LeftButton if on else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)
    widget.update()
    pump(app, 40)


def states_for(app, win, widget, *, allow_press=True):
    """返回 [(state, image)]。"""
    out = []
    set_hover(app, widget, False)
    widget.setFocus(Qt.OtherFocusReason) if widget.focusPolicy() else None
    widget.clearFocus()
    pump(app, 60)
    out.append(("normal", grab_widget(win, widget)))

    set_hover(app, widget, True)
    pump(app, 80)
    out.append(("hover", grab_widget(win, widget)))

    if allow_press and widget.isEnabled():
        set_press(app, widget, True)
        pump(app, 80)
        out.append(("press", grab_widget(win, widget)))
        set_press(app, widget, False)
        pump(app, 60)

    if widget.focusPolicy() != Qt.NoFocus and widget.isEnabled():
        set_hover(app, widget, False)
        # 必须用 Tab 理由：全应用约定「只有键盘进入才画焦点环」，
        # 鼠标理由的焦点本来就不该有描边（那是残影）。
        widget.setFocus(Qt.TabFocusReason)
        pump(app, 80)
        out.append(("focus", grab_widget(win, widget)))
        widget.clearFocus()
        pump(app, 40)

    if widget.isEnabled():
        # 禁用态：加载中按钮变灰到底看不看得见，只有和常态摆一起才有结论。
        widget.setEnabled(False)
        pump(app, 70)
        out.append(("disabled", grab_widget(win, widget)))
        widget.setEnabled(True)
        pump(app, 50)
    return out


def save_states(outdir, name, states):
    from PySide6.QtGui import QImage, QPainter
    pad = 6
    w = max(im.width() for _, im in states)
    h = sum(im.height() + pad for _, im in states) + pad
    sheet = QImage(w + pad * 2, h, QImage.Format_ARGB32)
    sheet.fill(0xFF202024)
    p = QPainter(sheet)
    y = pad
    for _, im in states:
        p.drawImage(pad, y, im)
        y += im.height() + pad
    p.end()
    sheet.scaled(sheet.width() * 3, sheet.height() * 3).save(
        os.path.join(outdir, "%s_states.png" % name))


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_interaction_audit", tag)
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
    player._theme_manager.set_theme("ink")
    player._theme_manager.set_appearance("dark")
    player.show()
    player.resize(1440, 860)
    pump(app, 600)
    # 焦点环只在窗口是真活动窗时才画（hasFocus() 依赖 active window），
    # 不激活的话所有 focus 态都会误报「缺」。
    player.activateWindow()
    app.setActiveWindow(player)
    pump(app, 200)
    player.navigate("now")
    pump(app, 500)
    now = player.now
    if hasattr(now, "set_playing"):
        now.set_playing(True)
    pump(app, 300)

    lines = ["# 交互态审计（ink / dark）", "",
             "每行：控件  尺寸  hover/press/focus/disabled 相对 normal 的变化占比", "",
             "注：歌单行这类纯 QSS 控件，离屏合成不出 :hover（Qt 只认真实鼠标"
             "进入），hover 0.00% 不代表缺陷——按 QSS 规则核对。", ""]
    seen = {}

    def check(name, widget, *, allow_press=True, need=0.002):
        print("..", name, getattr(player, "_page", "?"),
              getattr(player.sidebar, "_active_key", "?"), flush=True)
        if widget is None or not widget.isVisible():
            lines.append("%-20s (不可见，跳过)" % name)
            return
        st = states_for(app, player, widget, allow_press=allow_press)
        save_states(outdir, name.replace("/", "-"), st)
        base = dict(st)["normal"]
        parts = []
        for label, im in st[1:]:
            r = diff_ratio(base, im)
            parts.append("%s %5.2f%%%s" % (label, r * 100,
                                           "" if r >= need else " 缺"))
        dim = "%dx%d" % (widget.width(), widget.height())
        lines.append("%-16s %-9s %s" % (name, dim, "  ".join(parts)))
        seen[name] = parts

    check("标题栏-关闭", player.titlebar.b_close, allow_press=False)
    check("标题栏-屏保", player.titlebar.quick_buttons["saver"])
    check("侧栏-未选中项", player.sidebar.buttons["report"])
    check("侧栏-选中项", player.sidebar.buttons["now"])
    check("播放-上一首", now.b_prev)
    check("播放-主键", now.b_toggle)
    check("舞台-沉浸按钮", now.immersive_btn)

    # 设置页：开关 / 滑杆 / 下拉 / 分段 / 行内按钮
    player.navigate("settings")
    pump(app, 700)
    page = player.settings_page
    from ui.leibox_widgets import BlisterCombo, StarSlider
    from ui.widgets import Switch

    sw = page.findChildren(Switch)
    if sw:
        check("设置-像素开关", sw[0])
    sl = page.findChildren(StarSlider)
    if sl:
        from PySide6.QtWidgets import QScrollArea
        area = page.findChild(QScrollArea)
        if area is not None:
            area.ensureWidgetVisible(sl[0], 0, 200)
            pump(app, 250)
        check("设置-星空滑杆", sl[0])
    cb = page.findChildren(BlisterCombo)
    if cb:
        check("设置-胶囊下拉", cb[0], allow_press=False)

    # 歌单页：行按钮与导入按钮
    player.navigate("history")
    pump(app, 500)
    page2 = player.playlist
    page2.set_tracks([
        {"title": "护花使者", "artist": "李克勤", "duration": 198.0},
        {"title": "黄昏", "artist": "周传雄", "duration": 301.0},
    ])
    pump(app, 500)
    rows = [w for w in page2.findChildren(V.PlaylistRowButton)]
    if rows:
        check("歌单-曲目行", rows[0])
    check("歌单-导入按钮", page2.import_btn)
    check("歌单-读取QQ", page2.queue_btn, allow_press=False)

    txt = "\n".join(lines)
    with open(os.path.join(outdir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)
    player.close()
    ov._timer.stop()


if __name__ == "__main__":
    main()
