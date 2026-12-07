# -*- coding: utf-8 -*-
"""UI 视觉快照：快速渲染各页面到 PNG，供视觉重构迭代对照（不断言、不截屏）。

用法：
    python tools\\ui_snapshot.py [tag]
输出：
    outputs/_ui_snapshot/<tag>/<页面>.png
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_APPDATA = os.path.join(ROOT, "outputs", "_ui_snapshot", "appdata")
os.environ["APPDATA"] = TMP_APPDATA
os.environ.pop("QT_QPA_PLATFORM", None)
CFG_DIR = os.path.join(TMP_APPDATA, "Desktop-sing")
os.makedirs(CFG_DIR, exist_ok=True)
with open(os.path.join(CFG_DIR, "config.json"), "w", encoding="utf-8") as f:
    json.dump({
        "welcomed": True, "ui_lang": "zh-CN", "open_player_on_start": True,
        "keepalive": False, "hotkeys": False, "idle_saver": False,
        "style": "ios", "color_mode": "fixed", "color_theme": "mist",
    }, f)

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
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


STATS = {
    "total_minutes": 428, "total_seconds": 25680,
    "month_minutes": 428, "month_tracks": 37, "today_seconds": 4920,
    "peak_hour": "22:40", "month_plays": 163, "month_artists": 21,
    "daily": [{"label": str(i + 1), "seconds": (i * 37) % 90 + 8} for i in range(28)],
    "top_artists": [{"name": n, "seconds": sec} for n, sec in (
        ("李克勤", 8120), ("陈奕迅", 5390), ("周传雄", 3210),
        ("五月天", 2140), ("邓紫棋", 1860), ("林俊杰", 1210))],
    "top_tracks": [{"title": t, "artist": a, "seconds": sec, "plays": pl}
                   for t, a, sec, pl in (
                       ("护花使者", "李克勤", 3120, 38), ("红日", "李克勤", 2480, 27),
                       ("黄昏", "周传雄", 1820, 19), ("倔强", "五月天", 1360, 14),
                       ("富士山下", "陈奕迅", 1180, 12), ("修炼爱情", "林俊杰", 860, 9))],
}

def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_ui_snapshot", tag)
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
    ov.lines = [[i * 6.0, t] for i, t in enumerate((
        "这晚在街中偶遇心中的她", "两脚决定不听叫唤跟她归家",
        "深宵的冷风 不准吹去她", "她那幽幽眼神快要对我说话",
        "神态快接近我 心中想拥有她", "但我必须冷静 迷惘里渐渐收线",))]
    ov.status = "PLAYING"
    player = V.MainPlayerWindow(ov)
    player.show()
    player.resize(1440, 860)
    pump(app, 400)
    for theme_id, appearance in (("ink", "dark"), ("celadon", "light")):
        player._theme_manager.set_theme(theme_id)
        player._theme_manager.set_appearance(appearance)
        pump(app, 200)
        name = "%s_%s" % (theme_id, appearance)
        for page in ("now", "settings"):
            player.navigate(page)
            pump(app, 350)
            player.grab().save(os.path.join(outdir, "%s_%s.png" % (name, page)))
        # 报告页：先出空状态，再灌一份假数据出有数据态
        player.navigate("report")
        pump(app, 350)
        player.grab().save(os.path.join(outdir, "%s_report_empty.png" % name))
        # navigate("report") 会用真实统计刷新页面，假数据必须在导航之后再灌
        player.navigate("report")
        player.report.set_stats(STATS)
        pump(app, 350)
        player.grab().save(os.path.join(outdir, "%s_report.png" % name))
        # 歌单 / 历史页：三条曲目（一条已就绪 / 一条缺失 / 一条跟随 QQ）
        player.navigate("history")
        player.playlist.set_tracks([
            {"title": "护花使者", "artist": "李克勤", "duration": 198.0},
            {"title": "黄昏", "artist": "周传雄", "duration": 301.0},
            {"title": "孤勇者", "artist": "陈奕迅", "duration": 253.0,
             "source": "qqqueue"},
        ])
        player.playlist.refresh()
        pump(app, 350)
        pump(app, 350)
        player.grab().save(os.path.join(outdir, "%s_playlist.png" % name))
        player.resize(1000, 680)
        player.navigate("now")
        pump(app, 300)
        player.grab().save(os.path.join(outdir, "%s_now_small.png" % name))
        player.resize(1440, 860)
    # 首启欢迎对话框 + 消息框（检查 overlay QSS）
    from PySide6.QtWidgets import QMessageBox
    from ui.panels.welcome import WelcomeDialog
    for theme_id, appearance in (("ink", "dark"), ("celadon", "light")):
        player._theme_manager.set_theme(theme_id)
        player._theme_manager.set_appearance(appearance)
        wd = WelcomeDialog(ov)
        wd.show()
        pump(app, 300)
        wd.grab().save(os.path.join(outdir, "%s_%s_welcome.png" % (theme_id, appearance)))
        wd.close()
        # 走应用真实的构造路径（chrome.build_message_box），否则截到的是系统原生框
        from ui.chrome import build_message_box
        mb = build_message_box(player, "已切换歌词版本",
                               "之后这首歌都会使用你选中的这份歌词。")
        mb.show()
        pump(app, 300)
        mb.grab().save(os.path.join(outdir, "%s_%s_message.png" % (theme_id, appearance)))
        mb.close()
    player.close()
    ov._timer.stop()
    try:
        ov.tray.hide()
    except Exception:
        pass
    ov.hide()
    app.processEvents()
    print("SNAPSHOT", outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
