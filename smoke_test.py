# -*- coding: utf-8 -*-
"""离屏回归烟测（无需真实播放器 / 无需显示器）
覆盖：逐字时间轴、翻译映射、长句自适应字号、5 种样式渲染、
布局尺寸、开关/锁定、悬浮控制条命中、暂停淡出、时间格式、设置面板、
主循环帧驱动、空态渲染。
用法（需已安装 PySide6，且是带 PySide6 的那个 Python）：
    python smoke_test.py
测试期间会临时改写 %APPDATA%\\Desktop-sing\\config.json，
脚本结束会**自动还原**原配置，不会影响你的实际设置。
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
import zlib
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 测试进程不许被 _quit() 的 4s 硬兜底 os._exit(0) 干掉：接管测试会主动调
# _quit()，硬兜底排进事件循环后会让整个 smoke 几秒后静默退出（退出码 0、
# 无 traceback、日志停在某个 check 之后），看起来像「卡死」。
os.environ["DS_NO_HARD_EXIT"] = "1"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
# 冒烟测试的日志单独一份：和生产实例共用会把用户日志灌成几万行自检噪声
os.environ.setdefault("DS_LOG_FILE",
                      os.path.join(tempfile.gettempdir(),
                                   "desktop-lyrics-smoke.log"))
import _cfg_sandbox
# 干净配置起步：不开全局热键、不拉起保活守护进程、不进空闲屏保。
# 备份按脚本名区分 + atexit/信号兜底还原，见 _cfg_sandbox 模块说明。
_cfg_sandbox.begin(hotkeys=False, keepalive=False, idle_saver=False)
fails = []
def check(name, fn):
    try:
        fn()
        print("  ok  -", name)
    except Exception:
        fails.append(name)
        print("  FAIL-", name)
        traceback.print_exc()
import lyrics_overlay as L                                   # noqa: E402
import ui.overlay_lyrics as _oly                             # noqa: E402
import ui.overlay_session as _osess                          # noqa: E402
from ui import lyric_geometry as _geo                        # noqa: E402
import fonts as F                                           # noqa: E402
import lyrics.fetch as LF                                   # noqa: E402
import app.cache as APP_CACHE                               # noqa: E402
import app.config as APP_CONFIG                             # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget, QLabel    # noqa: E402
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF, QVariantAnimation, QPropertyAnimation  # noqa: E402
from PySide6.QtGui import QPixmap, QColor                     # noqa: E402
# ---- 给 _pick_session 用的假 SMTC 会话（无需真实播放器）----
import time as _time
import datetime as _dt
class _FakeProps:
    def __init__(self, lut, pos=None):
        self.last_updated_time = lut
        # 位置用 timedelta（真机 winrt 给的就是 timedelta；_to_seconds 对裸数字
        # 会按 100ns 单位换算，传 float 会得到 0.0000002 这种垃圾值）
        self.position = _dt.timedelta(seconds=float(pos or 0.0))
class _FakeSess:
    def __init__(self, src, status, pos, stale):
        self.src = src
        self.age = stale
        self._lut = _dt.datetime.fromtimestamp(_time.time() - stale, tz=_dt.timezone.utc)
        self._status = status
        self._pos = pos
    @property
    def source_app_user_model_id(self):
        return self.src
    def get_playback_info(self):
        class _I:
            pass
        _I.playback_status = self._status
        return _I()
    def get_timeline_properties(self):
        return _FakeProps(self._lut, self._pos)
    def try_get_media_properties_async(self):
        pass
class _FakeMgr:
    def __init__(self, sessions):
        self._s = sessions
    def get_sessions(self):
        return list(self._s)
app = QApplication(sys.argv)

# 界面语言钉成 zh-CN：本文件断言的是中文文案，而 __init__ 会跟随系统语言
# （本机 en_US）切英文，导致 position presets / ui polish / popup skin 等
# 4 项与实现无关地失败。只改语言全局量，不碰配置。
_OV_INIT = L.LyricOverlay.__init__


def _ov_init_zh(self, *a, **k):
    _OV_INIT(self, *a, **k)
    L.set_ui_lang("zh-CN")


L.LyricOverlay.__init__ = _ov_init_zh
ov = L.LyricOverlay(L.MediaWatcher())

def _settings_panel(target):
    """Settings now opens inside the player; tests only need the live panel."""
    target._open_panel()
    panel = getattr(target, "panel", None)
    if panel is None:
        player = getattr(target, "main_player", None)
        panel = getattr(getattr(player, "settings_page", None), "panel", None)
    return panel
def _render():
    pm = QPixmap(max(2, ov.width()), max(2, ov.height()))
    pm.fill(Qt.transparent)
    ov.render(pm)
# ---- 伪造一首歌（含逐字、翻译、超长句）----
def fake_song():
    ov.song = {"title": "测试歌曲", "artist": "测试歌手", "album": "",
               "source": "qq", "cover": None}
    ov.lines = [[0.0, "第一句歌词"], [2.0, "第二句歌词"], [5.0, "短句"],
                [8.0, "这是一句极其冗长用于验证长句自适应处理能力是否可靠的歌词内容" * 3],
                [14.0, "末句"]]
    ov.words = {1: [[2.0, 1.0, "第二"], [3.0, 1.0, "句歌词"]]}
    ov.trans = [[0.0, "First line"], [2.0, "Second line"], [5.0, "Short line"],
                [8.0, "Very long translated line for layout stress test"],
                [14.0, "Last line"]]
    ov._trans_map = ov._build_trans_map()
    ov.duration = 200.0
    ov.status = "PLAYING"
    ov.cur_idx = 1
    ov._current_text = ov.lines[1][1]
    ov._next_text = ov.lines[2][1]
    ov._line_t = 1.0
    ov.anchor_pos = 2.4
    ov.anchor_ts = time.monotonic()
print("[1] 逐字时间轴 / 翻译映射")
fake_song()
check("char spans", lambda: ov._char_spans(1, ov.lines[1][1]))
check("trans map 非空", lambda: (_ for _ in ()).throw(AssertionError("empty"))
      if not ov._trans_map else None)
check("trans 命中行1", lambda: (_ for _ in ()).throw(AssertionError(ov._trans_for(1)))
      if ov._trans_for(1) != "Second line" else None)
print("[2] 长句自适应字号")
def _fit():
    f, _fm = ov._fit_font(ov._font_cur, 32, ov.lines[3][1], 300)
    assert f.pixelSize() <= 19, f.pixelSize()
check("fit_font 会缩小", _fit)
print("[3] 5 种样式渲染（翻译 / 时间 / 光晕全开）")
def render_all():
    for style in L.STYLE_NAMES:
        ov.set_style_mode(style)
        ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
        ov._relayout()
        _render()
        assert ov.width() > 40 and ov.height() > 20, (style, ov.width(), ov.height())
check("render all styles", render_all)
print("[4] 布局尺寸：开翻译后应变高")
def size_delta():
    ov.set_style_mode("glass")
    ov.show_trans = False
    ov._relayout()
    h0 = ov.height()
    ov.show_trans = True
    ov._relayout()
    assert ov.height() >= h0, (h0, ov.height())
    for s in ("ios", "spotify", "vinyl"):
        ov.set_style_mode(s)
        ov._relayout()
check("trans 增高", size_delta)
print("[5] 新开关 / 锁定 / 热键")
def toggles():
    ov.set_glow(False); ov.set_glow(True)
    ov.set_show_trans(False); ov.set_show_trans(True)
    ov.set_show_time(False); ov.set_show_time(True)
    ov.set_pause_fade(True)
    ov.set_locked(True)
    assert ov.locked is True
    ov.set_locked(False)
check("toggles", toggles)
def lock_blocks_drag():
    class E:
        def button(self): return Qt.LeftButton
        def position(self): return ov._ctrl_rect().bottomRight() + QPointF(50, 50)
        def globalPosition(self):
            return QPointF(ov.frameGeometry().topLeft() + QPoint(5, 5))
    ov.set_locked(True)
    ov._drag_offset = None
    ov.mousePressEvent(E())
    assert ov._drag_offset is None, "锁定后仍能拖动"
    ov.set_locked(False)
    ov.mousePressEvent(E())
    assert ov._drag_offset is not None, "解锁后无法拖动"
    ov._drag_offset = None
check("锁定阻止拖动", lock_blocks_drag)
print("[6] 悬浮控制条 6 格命中")
def ctrl_hit():
    ov._ctrl_t = 1.0
    r = ov._ctrl_rect()
    assert ov.CTRL_N == 6
    for i in range(ov.CTRL_N):
        assert ov._ctrl_button_at(ov._cell_rect(i, r).center()) == i
    assert ov._ctrl_button_at(r.topLeft() - QPointF(30, 30)) == -1
check("ctrl 6 格", ctrl_hit)
print("[7] 暂停自动淡出")
def pause_fade():
    ov.pause_fade = True
    ov.status = "PAUSED"
    ov._apply_pause_opacity(anim=False)
    assert ov.windowOpacity() < ov.opacity - 0.05, ov.windowOpacity()
    ov.status = "PLAYING"
    ov._apply_pause_opacity(anim=False)
    assert abs(ov.windowOpacity() - ov.opacity) < 0.02
check("暂停淡出", pause_fade)
print("[8] 时间格式")
check("fmt_time", lambda: (_ for _ in ()).throw(AssertionError(ov._fmt_time(200)))
      if ov._fmt_time(200) != "3:20" else None)
print("[9] 设置面板构建 / 换肤 / 刷新")
def panel():
    ov._open_panel()
    p = _settings_panel(ov)
    assert p is not None
    p.update_accent(QColor("#ff8800"))
    p.refresh()
    for attr in ("hk_check", "trans_check", "glow_check", "lock_check",
                 "pfade_check", "time_check", "ct_check", "cover_check",
                 "keep_check", "saver_check", "saver_idle_check", "auto_check",
                 "dm_seg", "idle_combo", "font_combo", "anim_combo", "style_combo",
                 "color_seg", "swatches"):
        assert hasattr(p, attr), attr
    assert p.hk_check.isChecked() == ov.hotkeys_on
    # 新旧开关都是同一套接口：isChecked / setChecked / 可 blockSignals
    assert p.keep_check.isChecked() == ov.keepalive
    # 动画样式覆盖 9 种（面板下拉项数 == ANIM_STYLES）
    assert p.anim_combo.count() == len(L.ANIM_STYLES), p.anim_combo.count()
    # 显示模式用分段选择器，值应等于 overlay 当前模式
    assert p.dm_seg.value() == ov.display_mode, p.dm_seg.value()
    # 配色来源分段器与 overlay 同步，色板也拿到同一份主题 id（v2.0）
    assert p.color_seg.value() == ov.color_mode, p.color_seg.value()
    assert p.swatches._cur == ov.color_theme, p.swatches._cur
check("settings panel", panel)

print("[9b] 设置面板原生可见性兜底（SW_HIDE 启动时 Win32 补显示）")
def panel_native_visibility_fallback():
    import types

    class _FakePanel:
        def __init__(self):
            self.win_id_calls = 0

        def isVisible(self):
            return True

        def winId(self):
            self.win_id_calls += 1
            return 12345

    class _FakeUser32:
        def __init__(self, native_visible, iconic=False):
            self.native_visible = native_visible
            self.iconic = iconic
            self.show_calls = []
            self.pos_calls = []

        def IsWindowVisible(self, _hwnd):
            return self.native_visible

        def IsIconic(self, _hwnd):
            return self.iconic

        def ShowWindow(self, hwnd, cmd):
            self.show_calls.append((hwnd, cmd))
            self.native_visible = True
            self.iconic = False
            return 1

        def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
            self.pos_calls.append((hwnd, insert_after, x, y, cx, cy, flags))
            return 1

    old_windll = L.ctypes.windll
    old_panel = ov.panel
    try:
        # 原生窗口已可见：不应重复 ShowWindow
        p = _FakePanel()
        u = _FakeUser32(True)
        L.ctypes.windll = types.SimpleNamespace(user32=u)
        ov.panel = p
        ov._ensure_panel_visible(p)
        assert u.show_calls == [] and u.pos_calls == []

        # 原生窗口隐藏：必须 ShowWindow(SW_SHOW) + SetWindowPos(SWP_SHOWWINDOW)
        u = _FakeUser32(False)
        L.ctypes.windll = types.SimpleNamespace(user32=u)
        ov._ensure_panel_visible(p)
        assert u.show_calls == [(12345, 5)], u.show_calls
        assert u.pos_calls and u.pos_calls[0][0] == 12345
        assert u.pos_calls[0][6] & 0x40, u.pos_calls

        # 原生窗口最小化：必须 SW_RESTORE，且不要再叠一次 SW_SHOW
        u = _FakeUser32(True, iconic=True)
        L.ctypes.windll = types.SimpleNamespace(user32=u)
        ov._ensure_panel_visible(p)
        assert u.show_calls == [(12345, 9)], u.show_calls
        assert u.pos_calls == []

        # 面板已被替换 / 已销毁：定时器晚到时必须安静返回
        calls_before = p.win_id_calls
        ov.panel = None
        ov._ensure_panel_visible(p)
        assert p.win_id_calls == calls_before, p.win_id_calls
    finally:
        L.ctypes.windll = old_windll
        ov.panel = old_panel
check("panel native visibility fallback", panel_native_visibility_fallback)
print("[10] 驱动主循环 _on_frame（黑胶 / 光晕 / 切行动画）")
def drive_frames():
    ov.song = {"title": "测试歌曲", "artist": "测试歌手", "source": "qq", "cover": None}
    ov.lines = [[0.0, "甲"], [1.0, "乙"], [2.0, "丙"], [3.0, "丁"]]
    ov.trans = [[1.0, "B-trans"]]
    ov._trans_map = ov._build_trans_map()
    ov.words = {}
    ov.duration = 100.0
    ov.status = "PLAYING"
    ov.anim_style = "slide"
    ov.glow = True
    for style in L.STYLE_NAMES:
        ov.set_style_mode(style)
        for k in range(6):
            ov.anchor_pos = k * 0.5
            ov.anchor_ts = time.monotonic()
            ov._on_frame()
        _render()
check("drive frames", drive_frames)
print("[11] 9 种逐字动画逐帧渲染（含扇形 / 波浪 / 打字机 / 弹跳）")
def all_anims():
    ov.anim_style = "slide"
    for key in L.ANIM_STYLES:
        ov.set_anim_style(key)
        assert ov.anim_style == key, key
        for style in ("glass", "native"):
            ov.set_style_mode(style)
            for frac in (0.0, 0.35, 1.0):        # 入场动画的起/中/末三帧
                ov._line_t = frac
                ov._on_line_anim(frac)
                ov.anchor_pos = 2.0 + frac
                ov.anchor_ts = time.monotonic()
                ov._on_frame()
                _render()
check("all anim styles", all_anims)
print("[12] 空态（无歌）渲染")
def empty_state():
    ov.song = None
    ov.lines, ov.trans, ov._trans_map, ov.cur_idx = [], [], {}, -1
    ov._relayout()
    for style in L.STYLE_NAMES:
        ov.set_style_mode(style)
        _render()
check("empty render", empty_state)
print("[13] 字体库：状态 / 族名匹配 / 下载入口")
def fontlib():
    st = L.font_library_state()
    assert set(st) == {e["id"] for e in L.FONT_LIBRARY}, st
    assert all(isinstance(v, bool) for v in st.values())
    assert L._pick_family(["Noto Sans SC"]) == "Noto Sans SC"
    assert L._pick_family([]) == ""
    assert L._font_family_match("Noto Sans SC", "noto")
    assert L._font_family_match("DingTalk JinBuTi", "dingtalk")
    assert not L._font_family_match("MiSans Semibold", "noto")
    assert not L._font_family_match("Microsoft YaHei UI", "dingtalk")
    assert "misans" not in {e["id"] for e in L.FONT_LIBRARY}
    # 每个条目都要有可用的下载地址与文件名（离线也不报错，只是不下载）
    # files 现在是 [(文件名, [url, 镜像1, 镜像2...])]，兼容单 str 旧式
    for e in L.FONT_LIBRARY:
        assert e["files"], e["id"]
        for _n, urls in e["files"]:
            if isinstance(urls, str):
                urls = [urls]
            assert all(u.startswith("http") for u in urls), (e["id"], urls)
    assert L.FONT_MATCH and len(L.FONT_MATCH) == len(L.FONT_LIBRARY)
check("font library", fontlib)

print("[13b] 字体回退链：韩文/日文缺字不再画成方块")
def font_fallback():
    from PySide6.QtGui import QFontDatabase, QTextLayout

    # 首选族必须仍是用户选择，回退族只排在后面
    f = L._font_with_fallback("DingTalk JinBuTi", 30)
    assert f.families()[0] == "DingTalk JinBuTi", f.families()
    assert f.families() == ["DingTalk JinBuTi"] + [
        x for x in L.FONT_FALLBACKS if x != "DingTalk JinBuTi"], f.families()
    assert f.pixelSize() == 30
    # 空选择走默认字体，但同样带完整回退链
    f0 = L._font_with_fallback("", 22)
    assert f0.families() == list(L.FONT_FALLBACKS), f0.families()

    # 字体签名必须包含回退链，否则换链后字形缓存还会复用旧的方块轮廓
    f2 = L._font_with_fallback("DingTalk JinBuTi", 30)
    f2.setFamilies(["DingTalk JinBuTi"])
    assert L._font_sig(f) != L._font_sig(f2), "回退链变化没有让字形缓存失效"

    # 真做一次文本整形：韩文必须落到含谚文字形的回退字体上
    L._load_fonts()
    if "Malgun Gothic" not in set(QFontDatabase.families()):
        return                          # 系统没装韩文字体时只验证上面的链结构
    text = "더는 망설이지 마 제발 偶尔还是会想起你"
    layout = QTextLayout(text, f)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(2000)
    layout.endLayout()
    runs = [(r.rawFont().familyName(), len(r.glyphIndexes()))
            for r in line.glyphRuns()]
    assert any(name == "Malgun Gothic" for name, _n in runs), runs
    assert any(name == "DingTalk JinBuTi" for name, _n in runs), runs
    assert sum(n for _name, n in runs) == len(text), runs
check("font fallback", font_fallback)

print("[14] 氛围屏保：黑底渲染 / 漂移不越界 / 输入即退")
def saver():
    ov.song = {"title": "测试歌曲", "artist": "测试歌手", "source": "qq", "cover": None}
    ov._current_text, ov._next_text = "夜色温柔", "风也温柔"
    saver_ = L.AmbientSaver(ov)
    saver_.resize(640, 400)
    pm = QPixmap(640, 400)
    pm.fill(Qt.transparent)
    saver_.render(pm)
    img = pm.toImage()
    assert img.pixelColor(2, 2).red() < 40, img.pixelColor(2, 2).red()   # 四角接近纯黑
    # 时钟漂移：不同时刻的绘制不应完全相同，也不该跑出屏幕
    t0 = saver_._t0
    for dt in (0.0, 7.0, 23.0, 61.0):
        saver_._t0 = t0 - dt
        p2 = QPixmap(640, 400)
        p2.fill(Qt.transparent)
        saver_.render(p2)
        assert p2.toImage().pixelColor(320, 200).alpha() >= 0
    got = []
    saver_.finished.connect(lambda: got.append(1))
    saver_.mousePressEvent(type("E", (), {"button": lambda self: Qt.LeftButton})())
    assert got == [1], got
check("ambient saver", saver)
print("[14b] 空闲阈值自动进屏保 → 关闭回环")
def idle_roundtrip():
    saved_idle, saved_locked = _osess.idle_seconds, _osess.session_locked
    try:
        ov.idle_saver = False
        ov._check_idle()
        assert ov.saver is None, "未开启自动进入时不该起屏保"
        ov.idle_saver = True
        ov.idle_min = 10
        _osess.idle_seconds = lambda: 5.0            # 未到阈值
        ov._check_idle()
        assert ov.saver is None, "未到阈值就起了屏保"
        _osess.idle_seconds = lambda: 601.0          # 超过阈值
        _osess.session_locked = lambda: True         # 锁屏中：不该起
        ov._check_idle()
        assert ov.saver is None, "锁屏时仍启动了屏保"
        _osess.session_locked = lambda: False
        ov._check_idle()
        assert ov.saver is not None, "到阈值且未锁屏时应自动进入屏保"
        ov.close_saver()
        assert ov.saver is None, "关闭后 saver 引用未清空"
    finally:
        _osess.idle_seconds, _osess.session_locked = saved_idle, saved_locked
        ov.idle_saver = False
        if ov.saver is not None:
            ov.close_saver()
check("idle -> saver", idle_roundtrip)
print("[15] 系统能力：空闲 / 锁屏 / 保活命令 / 菜单皮肤")
def sysstuff():
    assert isinstance(L.idle_seconds(), float) and L.idle_seconds() >= 0
    assert isinstance(L.session_locked(), bool)
    cmd = L._app_command()
    assert isinstance(cmd, list) and len(cmd) >= 1
    sup = L._app_command(supervise=True, watch_pid=12345)
    assert L.SUPERVISE_FLAG in sup, sup
    assert L.WATCH_PID_FLAG in sup and "12345" in sup, sup
    assert isinstance(L.supervisor_alive(), bool)
    assert L.SUPERVISED_ENV and L.SUPERVISOR_PID.endswith("supervisor.pid")
    # 未显式开启保活时不应存在守护进程 pid 文件残留判断错误
    assert L.STOP_SENTINEL.endswith("keepalive.off")
    qss = L.menu_qss(QColor("#22cc88"))
    assert "#22cc88" in qss and "QMenu" in qss
check("system helpers", sysstuff)
print("[16] 开关 / 分段选择器组件")
def widgets():
    hits = []
    sw = L.Switch(False)
    sw.toggled.connect(hits.append)
    sw.setChecked(True, emit=True, animate=False)
    assert sw.isChecked() and hits == [True], (sw.isChecked(), hits)
    on_px = sw.grab().toImage().pixelColor(2, 12)      # 左端：开态应是主色轨道
    sw.setChecked(False, emit=False, animate=False)
    assert not sw.isChecked() and hits == [True]
    off_px = sw.grab().toImage().pixelColor(2, 12)
    # 用 grab() 而非 render()：render(pixmap) 在本环境下画不出任何东西（全透明），
    # 那种"渲染断言"是空转的，抓不到回归。
    assert on_px != off_px, "开关开/关两态没画出区别（%s vs %s）" % (on_px.getRgb(), off_px.getRgb())
    seg_hits = []
    sg = L.Segmented([("a", "甲"), ("b", "乙"), ("c", "丙")], "a")
    sg.changed.connect(seg_hits.append)
    sg.setValue("c", emit=True, animate=False)
    assert sg.value() == "c" and seg_hits == ["c"], (sg.value(), seg_hits)
    sg.resize(240, 32)
    assert sg.grab().toImage().pixelColor(220, 16).alpha() == 255, "分段选择器没画出内容"
check("switch / segmented", widgets)
print("[16b] 鼠标点击不留主色焦点环（开关残影回归）")
def focus_ring_ghost():
    """鼠标点过的开关不应残留一圈主色描边——那看着像「上次开启的残影」。

    只有键盘（Tab / Backtab）进入的焦点才画环，与 ui_glass.GlassButton 同口径。
    """
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QFocusEvent

    def accentish(rgb, tol=70):
        d = sum((a - b) ** 2 for a, b in
                zip(rgb, (194, 66, 31)))   # 默认主色 #C2421F
        return d ** 0.5 <= tol

    def focus_event(w, gained):
        ev = QFocusEvent(QEvent.Type.FocusIn if gained else QEvent.Type.FocusOut,
                         Qt.TabFocusReason)
        QApplication.sendEvent(w, ev)

    sw = L.Switch(False)
    sw.set_accent(QColor("#C2421F"))
    sw.show()
    QApplication.processEvents()
    sw.mouseReleaseEvent(type("E", (), {
        "button": lambda s: Qt.LeftButton,
        "position": lambda s: QPointF(10, 10),
    })())
    for _ in range(20):
        QApplication.processEvents()
    px = sw.grab().toImage().pixelColor(0, sw.height() // 2)
    assert not accentish((px.red(), px.green(), px.blue())), \
        "鼠标点击后开关仍残留主色描边（%s）" % (px.getRgb(),)
    assert sw._key_focus is False, "鼠标点击不应被记成键盘焦点"

    # 画不画焦点环取决于两个条件：hasFocus()（控件真有焦点）和 _key_focus
    # （焦点是键盘进来的）。冒烟套件里别的窗口持有焦点，hasFocus() 未必为真，
    # 所以用一个小子类把 hasFocus() 钉成真，直接验「画不画」这个判定。
    class _FocusedSwitch(L.Switch):
        def hasFocus(self):
            return True

    fsw = _FocusedSwitch(False)
    fsw.set_accent(QColor("#C2421F"))
    fsw.show()
    QApplication.processEvents()
    px = fsw.grab().toImage().pixelColor(0, fsw.height() // 2)
    assert not accentish((px.red(), px.green(), px.blue())), \
        "非键盘焦点时不该画焦点环（%s）" % (px.getRgb(),)

    focus_event(fsw, False)
    focus_event(fsw, True)
    QApplication.processEvents()
    assert fsw._key_focus is True, "Tab 进入没有记成键盘焦点"
    px = fsw.grab().toImage().pixelColor(0, fsw.height() // 2)
    assert accentish((px.red(), px.green(), px.blue())), \
        "键盘焦点环丢了（%s）" % (px.getRgb(),)
    fsw.close()
    sw.close()
check("focus ring ghost", focus_ring_ghost)
print("[16c] 网易云不注册 SMTC 时的窗口标题兜底源")
def title_fallback_source():
    """网易云商店版被服务端灰度关掉 SMTC（实测播放中 GetSessions() 恒为 0），
    此时必须还能认曲并给出进度。见 media/title_source.py。"""
    import asyncio
    import time as _t
    from media import title_source as TS

    # ---- 标题解析：网易云实测形态「曲名 - 歌手」 ----
    assert TS.parse_media_title("出现又离开 (Live) - 梁博") == \
        ("出现又离开 (Live)", "梁博")
    assert TS.parse_media_title("再见太难 - 利得希") == ("再见太难", "利得希")
    assert TS.parse_media_title("网易云音乐") is None, "应用名不该被当成曲目"
    assert TS.parse_media_title("桌面歌词") is None
    assert TS.parse_media_title("SomeSong-Taylor") is None, "两侧无空白的连字符不该切"
    assert TS.parse_media_title("网易云音乐 - 更新") is None

    # ---- 进度模型 ----
    class FakeAudio:
        def __init__(self):
            self.active = True

        def is_active(self, aumid):
            return self.active

    audio = FakeAudio()
    src = TS.TitleProgressSource(audio)
    track = [("cloudmusic", "甲歌", "甲歌手")]
    src._scan = lambda: track[0]
    old_iv = TS.SCAN_INTERVAL
    TS.SCAN_INTERVAL = 0.0            # 每拍都重扫，测试不必等 1 秒
    try:
        r = src.poll()
        assert r and r["title"] == "甲歌" and r["status"] == "PLAYING", r
        assert r["duration"] == 0.0, "兜底源拿不到时长，必须报 0（未知）"
        assert src.engaged is True
        _t.sleep(0.3)
        p2 = src.poll()["pos"]
        assert p2 >= 0.2, "播放中进度必须推进（得到 %.2f）" % p2

        # 暂停：进度冻结（标题不会变，只能靠 WASAPI 活跃态判断）
        audio.active = False
        a = src.poll()["pos"]
        assert src.poll()["status"] == "PAUSED"
        _t.sleep(0.3)
        b = src.poll()["pos"]
        assert abs(b - a) < 0.05, "暂停期间进度还在走：%.2f → %.2f" % (a, b)

        # 恢复：从冻结值继续，不回到 0、也不跳
        audio.active = True
        src.poll()                    # 这一拍只是把状态切回播放，位置仍等于冻结值
        _t.sleep(0.25)
        c = src.poll()["pos"]
        assert c > b, "恢复后没有继续推进：%.2f → %.2f" % (b, c)
        assert c - b < 1.0, "恢复时位置跳变过大：%.2f → %.2f" % (b, c)

        # 切歌：归零并换曲
        track[0] = ("cloudmusic", "乙歌", "乙歌手")
        d = src.poll()
        assert d["title"] == "乙歌" and d["pos"] < 0.2, d

        # 曲目消失（窗口关了/标题不再合格）：不再供数
        src._scan = lambda: None
        src._last_seen = _t.monotonic() - (TS.GONE_AFTER + 1)
        assert src.poll() is None

        # reset：SMTC 恢复供数时兜底状态全部作废
        src2 = TS.TitleProgressSource(FakeAudio())
        src2._scan = lambda: ("cloudmusic", "丙歌", "丙歌手")
        assert src2.poll() is not None and src2.engaged
        src2.reset()
        assert src2.engaged is False
    finally:
        TS.SCAN_INTERVAL = old_iv

    # ---- 接线：兜底源供上数时不得再发 CLOSED ----
    w = L.MediaWatcher()
    seen = []
    w.mediaChanged.connect(lambda i: seen.append(("media", i)))
    w.ticked.connect(lambda p, du, st: seen.append(("tick", p, du, st)))

    class _Stub:
        engaged = True

        def poll(self):
            return {"title": "测试曲", "artist": "测试者", "proc": "cloudmusic",
                    "pos": 12.5, "duration": 0.0, "status": "PLAYING"}

        def reset(self):
            pass

    class _Empty:
        engaged = False

        def poll(self):
            return None

        def reset(self):
            pass

    w._fallback = _Stub()
    w._netease_log = _Empty()      # 真日志在开发机上是有内容的，测试里必须隔离
    assert asyncio.run(w._external_poll()) == "served", "降级源有数据时应返回 served"
    assert w._session_id == "title:cloudmusic", w._session_id
    assert ("tick", 12.5, 0.0, "PLAYING") in seen, seen
    medias = [x for x in seen if x[0] == "media"]
    assert medias[-1][1] is not None and medias[-1][1]["title"] == "测试曲", seen
    # source 里带进程名：下游 prefer_netease 一类的判断依赖它
    assert "cloudmusic" in (medias[-1][1].get("source") or "")

    # SMTC 刚失联时，别的 App 的标题不许顶掉正在听的那首（2026-12-13 真机：
    # 醉里音乐在放，RPC 失败后标题源把 QQ 音乐的《你的温度》顶了 18 秒）
    w2 = L.MediaWatcher()
    w2._netease_log = _Empty()
    w2._fallback = _Stub()          # 报的是「测试曲 - 测试者」
    w2._last_source = "electron.exe"
    w2._key = ("七里香", "周杰伦")
    w2._last_smtc_ts = _t.time() - 2.0
    assert asyncio.run(w2._external_poll()) == "held", "刚失联就换源应被拦下"
    assert w2._session_id == "", w2._session_id
    # 宽限期过后仍要兜底，否则没有 SMTC 的机器永远没歌词
    w2._last_smtc_ts = _t.time() - 60.0
    assert asyncio.run(w2._external_poll()) == "served"
    assert w2._session_id == "title:cloudmusic", w2._session_id

    # 暂停中的另一个播放器窗口不许抢画面（2026-12-14 00:10 启动时实测：
    # 醉里音乐在放、QQ 音乐暂停挂着《你的温度》，标题源一上来就顶了它）
    class _PausedTitle:
        engaged = True

        def poll(self):
            return {"title": "你的温度", "artist": "蔡健雅", "proc": "qqmusic",
                    "pos": 0.0, "duration": 0.0, "status": "PAUSED"}

        def reset(self):
            pass

    w5 = L.MediaWatcher()
    w5._netease_log = _Empty()
    w5._fallback = _PausedTitle()
    assert asyncio.run(w5._external_poll()) == "held", "暂停的标题源不得接管"
    assert w5._session_id == "", w5._session_id

    # 网易云日志源优先于窗口标题源（精度更高）
    w3 = L.MediaWatcher()
    seen3 = []
    w3.mediaChanged.connect(lambda i: seen3.append(("media", i)))
    w3.ticked.connect(lambda p, du, st: seen3.append(("tick", p, du, st)))
    w3._netease_log = _Stub()
    w3._fallback = _Empty()
    assert asyncio.run(w3._external_poll()) == "served"
    assert w3._session_id == "neteaselog:cloudmusic", w3._session_id
    assert ("tick", 12.5, 0.0, "PLAYING") in seen3, seen3

    w2 = L.MediaWatcher()
    w2._netease_log = _Empty()
    w2._fallback = _Empty()
    assert asyncio.run(w2._external_poll()) == "none", "没有降级数据时必须交回 CLOSED 路径"

    # 降级源拿不到 SMTC 缩略图，但网易云日志带 album.picUrl：要抓成字节补上，
    # 否则封面只能等歌词源按歌名匹配，同名不同版会张冠李戴。
    class _Cover:
        engaged = True

        def poll(self):
            return {"title": "封面曲-唯一", "artist": "封面者", "proc": "cloudmusic",
                    "pos": 3.0, "duration": 100.0, "status": "PLAYING",
                    "cover_url": "http://p4.music.126.net/x.jpg",
                    "song_id": 255667}

        def reset(self):
            pass

    w4 = L.MediaWatcher()
    seen4 = []
    w4.mediaChanged.connect(lambda i: seen4.append(i))
    w4._netease_log = _Cover()
    w4._fallback = _Empty()

    async def _fake_cover(url):
        return b"\x89PNG\r\n\x1a\nFAKE"

    w4._fetch_cover_url = _fake_cover
    assert asyncio.run(w4._external_poll()) == "served"
    medias4 = [m for m in seen4 if isinstance(m, dict)]
    assert medias4, seen4
    assert medias4[0].get("cover") is None, "先发不带封面的一拍，歌词不要等下载"
    assert medias4[-1].get("cover") == b"\x89PNG\r\n\x1a\nFAKE", \
        "抓到封面后要再发一拍把字节带上：%r" % (medias4[-1].get("cover"),)
    assert medias4[-1].get("title") == "封面曲-唯一"
    assert abs(medias4[-1].get("duration") - 100.0) < 0.01
    # songId 要透传给取词层：有它就直取，避免按歌名猜版本
    assert medias4[-1].get("netease_id") == 255667, medias4[-1].get("netease_id")
check("title fallback source", title_fallback_source)
print("[16d] 网易云 elog 播放事件解析（无 SMTC / 无插件）")
def netease_log_source():
    """商店版被灰度关掉 SMTC、又注入不进 WindowsApps 时，这是唯一精确来源。

    思路移植自 xiaotang-daozai 的 netease_playback.rs，事件名按本机实测加固。
    """
    import json as _json
    import os as _os
    import time as _t
    from media import netease_log as NL

    # 换表必须是双射，否则解出来就是乱码（数据实测可解，这里锁住这个性质）
    outs = {NL.decode(b) for b in range(256)}
    assert len(outs) == 256, "decode 不是双射（%d 个不同输出）" % len(outs)
    assert NL.decode_bytes(b"abc") == bytes(NL.decode(b) for b in b"abc")

    # 两种曲目 JSON 形态都要认：playingList 包一层 track，checkPlayPrivilege 是扁平的
    wrapped = {"id": "255667", "track": {
        "id": "255667", "name": "胆小鬼", "duration": 258160,
        "artists": [{"name": "梁咏琪"}],
        "album": {"name": "胆小鬼", "picUrl": "http://p3.music.126.net/a.jpg"}}}
    t = NL.parse_track(wrapped)
    assert t and t[0] == "胆小鬼" and t[1] == "梁咏琪", t
    assert abs(t[3] - 258.16) < 0.01, "duration 是毫秒，要换算成秒：%r" % (t[3],)
    assert t[5] == 255667
    flat = {"id": "167655", "name": "幻听", "duration": 273266,
            "artists": [{"name": "许嵩"}], "album": {"name": "梦游计"}}
    t2 = NL.parse_track(flat)
    assert t2 and t2[0] == "幻听" and t2[1] == "许嵩", t2

    src = NL.NeteaseLogSource(path=_os.devnull)     # 不读真日志
    now = 1000.0

    def feed(event, args, pid=51728, at=1):
        line = ('[%d:50520:1130/220229:%d:INFO:app.cpp(1225)] '
                '[2026-11-30 22:02:29] \u3010playing\u3011,"%s",%s'
                % (pid, at, event, args))
        src._on_line(line, now)

    feed("playOneTrackInPlayingList", _json.dumps(wrapped, ensure_ascii=False))
    assert src.title == "胆小鬼" and src.song_id == 255667, (src.title, src.song_id)
    assert src.duration > 0 and src.cover.startswith("http")
    assert src.ready is False, "播放列表事件还不能断言「正在放」"
    # 但必须已经能供数：起播事件要晚约 1 秒才到，等它才算就绪会让切歌那秒掉线，
    # 上游退回窗口标题源再切回来 —— 界面闪一下、歌词白抓一次。
    assert src.engaged is True, "播放列表事件后应立即可供数"

    # 只有前置校验（不是播放列表里那首）时不能当成正在放
    priv = NL.NeteaseLogSource(path=_os.devnull)
    priv._on_line('[51728:50520:1130/220229:1:INFO:app.cpp(1225)] '
                  '\u3010playing\u3011,"checkPlayPrivilege",%s'
                  % _json.dumps(flat, ensure_ascii=False), now)
    assert priv.title == "幻听" and priv.engaged is False, \
        "前置校验不该被当成正在播放"

    feed("native播放资源load完成，开始播放", '{"songId":"255667"}')
    assert src.ready and src.playing and src.position(now) < 0.01

    now += 10.0
    assert abs(src.position(now) - 10.0) < 0.01, src.position(now)

    feed("setPlayingPosition", "120.5")
    assert abs(src.position(now) - 120.5) < 0.01, src.position(now)

    now += 5.0
    feed("native播放state", '2,"255667_PK9MZR"')
    assert src.playing is False
    held = src.position(now)
    assert abs(held - 125.5) < 0.05, held
    now += 30.0
    assert abs(src.position(now) - held) < 0.01, "暂停期间进度不该往前走"

    feed("native播放state", '1,"255667_PK9MZR"')
    now += 2.0
    assert abs(src.position(now) - (held + 2.0)) < 0.05, src.position(now)

    feed("setPlayingPosition", "99999")
    assert src.position(now) <= src.duration + 0.01, "位置必须夹取到时长内"

    feed("onPlayEnd handle reason",
         '{"reason":"end","code":0,"playedTime":258160}')
    assert src.playing is False
    assert abs(src.position(now) - 258.16) < 0.02, src.position(now)

    # 多开时别的 pid 的事件不能混进当前状态
    other = NL.NeteaseLogSource(path=_os.devnull)
    other._pid = "51728"
    other._on_line('[28252:43768:1130/220230:1:INFO:x.cpp(1)] '
                   '\u3010playing\u3011,"playOneTrackInPlayingList",{}', now)
    assert other.title == "" and other.song_id is None, (other.title, other.song_id)

    # 封面 URL 收敛成缩略图：网易云 picUrl 是原图（实测一张 5.0MB），
    # 界面只用几百像素，下原图纯浪费内存与解码时间。
    assert NL.tidy_cover("http://p4.music.126.net/a/b.jpg") == \
        "https://p4.music.126.net/a/b.jpg?param=500y500"
    assert NL.tidy_cover("https://cdn.example.com/x.jpg") == \
        "https://cdn.example.com/x.jpg", "非网易 CDN 不能乱拼参数（可能 404）"
    assert NL.tidy_cover("") == ""
    assert NL.tidy_cover("ftp://p4.music.126.net/a.jpg") == ""

    # 日志不存在时 poll 要安静地返回 None（上游据此继续降级）
    assert NL.NeteaseLogSource(path=_os.path.join(_os.devnull, "nope")).poll() is None

    # ---- 回放历史必须用日志自带时间戳，否则暂停位置会被算成 0 ----
    # 首次挂上时会把过去的「起播 / 暂停」一次性喂进来；若一律按「现在」处理，
    # 起播（位置 0）和几分钟后的暂停会落在同一时刻 → 位置 0，歌词卡第一句。
    hist = NL.NeteaseLogSource(path=_os.devnull)

    def hist_line(ev, args, clock):
        return ('[51728:50520:1130/220229:1:INFO:app.cpp(1225)] '
                '[2026-11-30 %s] \u3010playing\u3011,"%s",%s' % (clock, ev, args))

    def epoch_of(clock):
        return _t.mktime(_t.strptime("2026-11-30 " + clock, "%Y-%m-%d %H:%M:%S"))

    now_mono = 1000.0
    now_epoch = epoch_of("22:03:58")
    hist._on_line(hist_line("native\u64ad\u653e\u8d44\u6e90load\u5b8c\u6210\uff0c"
                            "\u5f00\u59cb\u64ad\u653e", '{"songId":"255667"}',
                            "22:00:00"), now_mono, now_epoch)
    hist._on_line(hist_line("native\u64ad\u653estate", '2,"255667_AB"',
                            "22:03:58"), now_mono, now_epoch)
    assert hist.playing is False
    assert abs(hist.position(now_mono) - 238.0) < 0.6, \
        "回放 238 秒的历史应还原出 238s 的暂停位置（得到 %.1f）" % hist.position(now_mono)
check("netease log source", netease_log_source)
print("[16e] 播放位置时间轴估计（快照 + 时间戳 → 此刻位置）")
def timeline_model():
    """移植 fly-island media_control/timeline.rs 的语义。

    旧的 _live_pos 只补一个固定年龄窗口：长曲目/推送稀疏会冻死，戳陈旧但
    位置是最新时会重复计数，脏 end_time 会把位置夹回去。
    """
    from media import timeline as TL

    NOW = 1_700_000_000.0

    # ① 播放中的快照要「从播放器取样那一刻」往后走，而不是从本应用读到的时刻
    t = TL.TimelineTracker()
    assert abs(t.observe("S", 10.0, NOW - 30, 200.0, True, NOW) - 40.0) < 0.01
    assert abs(t.observe("S", 10.0, NOW - 30, 200.0, True, NOW + 1.5) - 41.5) < 0.01

    # ② 倍率与结尾夹取
    t = TL.TimelineTracker()
    assert abs(t.observe("S", 10.0, NOW - 10, 200.0, True, NOW, rate=2.0) - 30.0) < 0.01
    t = TL.TimelineTracker()
    assert abs(t.observe("S", 190.0, NOW - 60, 200.0, True, NOW) - 200.0) < 0.01

    # ③ 播放器自己 seek：直接贴到新样本
    t = TL.TimelineTracker()
    t.observe("S", 10.0, NOW - 30, 200.0, True, NOW)
    assert abs(t.observe("S", 150.0, NOW + 0.9, 200.0, True, NOW + 1.0) - 150.1) < 0.05
    assert abs(t.observe("S", 0.0, NOW + 2.0, 200.0, True, NOW + 2.0) - 0.0) < 0.01

    # ④ 播放器不推新样本时的暂停/恢复：不能跳过暂停那段时间
    t = TL.TimelineTracker()
    assert abs(t.observe("S", 0.0, NOW, 200.0, True, NOW + 60) - 60.0) < 0.01
    assert abs(t.observe("S", 0.0, NOW, 200.0, False, NOW + 61) - 61.0) < 0.01
    assert abs(t.observe("S", 0.0, NOW, 200.0, False, NOW + 3600) - 61.0) < 0.01
    assert abs(t.observe("S", 0.0, NOW, 200.0, True, NOW + 3600) - 61.0) < 0.01
    assert abs(t.observe("S", 0.0, NOW, 200.0, True, NOW + 3605) - 66.0) < 0.01

    # ⑤ 播放器上报的暂停位置说了算
    t = TL.TimelineTracker()
    t.observe("S", 10.0, NOW, 200.0, True, NOW + 5)
    assert abs(t.observe("S", 15.2, NOW + 5.2, 200.0, False, NOW + 6) - 15.2) < 0.05
    assert abs(t.observe("S", 15.2, NOW + 5.2, 200.0, False, NOW + 60) - 15.2) < 0.01

    # ⑥ 不可信的时间戳一律按「就是此刻」算：缺省 / 0 / 未来 / 比曲目还老
    for updated in (None, 0.0, NOW + 60, NOW - 600):
        t = TL.TimelineTracker()
        got = t.observe("S", 10.0, updated, 200.0, True, NOW)
        assert abs(got - 10.0) < 0.01, "updated=%r 得到 %.2f" % (updated, got)

    # ⑦ 位置变了但时间戳没变：位置就是此刻的，不能倒扣年龄
    t = TL.TimelineTracker()
    t.observe("S", 10.0, NOW - 1, 200.0, True, NOW)
    assert abs(t.observe("S", 12.0, NOW - 1, 200.0, True, NOW + 2) - 12.0) < 0.01

    # ⑧ 本应用自己 seek：先锚住目标，等播放器推新样本
    t = TL.TimelineTracker()
    t.observe("S", 0.0, NOW, 200.0, True, NOW + 10)
    t.seeked("S", 90.0, NOW + 10, 200.0)
    assert abs(t.observe("S", 0.0, NOW, 200.0, True, NOW + 11) - 91.0) < 0.5

    # 换会话就重新锚定
    t2 = TL.TimelineTracker()
    t2.observe("A", 0.0, NOW, 100.0, True, NOW + 10)
    assert abs(t2.observe("B", 0.0, NOW + 10, 100.0, True, NOW + 11) - 1.0) < 0.01

    # ⑨ 时长脏（报小了）不得把位置夹回去（QQ 音乐实测 30 分钟曲子只报 34.5s）
    t = TL.TimelineTracker()
    assert t.observe("S", 127.7, None, 0.0, True, NOW) > 127.0

    # ⑩ 接线：本应用自己 seek 后，下一拍必须从目标值继续，不能先弹回旧位置
    w = L.MediaWatcher()
    w._timeline.observe("S", 0.0, None, 200.0, True, 1000.0)
    w.note_seek(-5.0)                       # 负数夹到 0
    assert w._pending_seek == 0.0
    w._apply_pending_seek("S", 1000.0, 200.0)
    assert w._pending_seek is None, "待处理 seek 必须被消费掉，否则会反复重锚"
    w.note_seek(90.0)
    w._apply_pending_seek("S", 1000.0, 200.0)
    got = w._timeline.observe("S", 0.0, None, 200.0, True, 1001.0)
    assert abs(got - 91.0) < 0.5, "seek 后应从目标值继续（得到 %.1f）" % got

    # ⑪ 占位采样防护：状态切换时有些播放器会把 position 短暂报成 0
    t = TL.TimelineTracker()
    t.observe("S", 100.0, None, 200.0, True, NOW)
    got = t.observe("S", 0.0, None, 200.0, True, NOW + 1)
    assert got > 99.0, "突然归零应当作占位采样丢掉，不能把歌词甩回第一句（%.1f）" % got
    got2 = t.observe("S", 0.0, None, 200.0, True, NOW + 2)
    assert abs(got2) < 0.5, "连续两拍归零应接受为真的从头开始（%.1f）" % got2
    # 本来就在开头附近（<5s）时归零是正常的，不该被挡
    t2 = TL.TimelineTracker()
    t2.observe("S", 2.0, None, 200.0, True, NOW)
    assert abs(t2.observe("S", 0.0, None, 200.0, True, NOW + 1)) < 0.5
check("timeline model", timeline_model)
print("[16f] QQ 音乐自动校准判定（沿用手动校准的门槛，一条不放宽）")
def qq_autocal_gate():
    """QQ 音乐 SMTC 会双向撒谎，只能用播放器自己界面上的时间自愈。

    误校比不校更糟（歌词整体跳走一截），所以这里逐条验证门槛。
    """
    D = L.LyricOverlay.qq_autocal_decision
    song = {"title": "幻听", "artist": "许嵩"}
    NOW = 5000.0

    apply, _target, reason = D({"ok": False, "reason": "ambiguous"},
                               song, 273.0, 10.0, NOW)
    assert apply is False and reason == "ambiguous"

    # 采样期间切了歌：绝不能套到新歌上
    apply, _t, reason = D({"ok": True, "pos": 100.0, "duration": 273.0,
                           "at": NOW, "expected": ("别的歌", "别人")},
                          song, 273.0, 10.0, NOW)
    assert apply is False and reason == "song-changed"

    # 总时长对不上：可能读到了另一个窗口/另一首
    apply, _t, reason = D({"ok": True, "pos": 100.0, "duration": 200.0,
                           "at": NOW, "expected": ("幻听", "许嵩")},
                          song, 300.0, 10.0, NOW)
    assert apply is False and reason == "duration-mismatch"

    # 偏差在阈值内：不动，避免每 30 秒微调一次造成抖动
    apply, target, reason = D({"ok": True, "pos": 11.0, "duration": 273.0,
                               "at": NOW, "expected": ("幻听", "许嵩")},
                              song, 273.0, 10.0, NOW)
    assert apply is False and reason == "aligned", (apply, target, reason)

    # 真偏了：套用，并补上探针采样到主线程之间的延迟
    apply, target, reason = D({"ok": True, "pos": 14.0, "duration": 273.0,
                               "at": NOW - 1.5, "expected": ("幻听", "许嵩")},
                              song, 273.0, 10.0, NOW)
    assert apply is True and reason == "drift", (apply, target, reason)
    assert abs(target - 15.5) < 0.01, target
check("qq autocal gate", qq_autocal_gate)
print("[16g] 播放器切换：SMTC 挂着陈旧会话时以「真正在播的」为准")
def stale_session_override():
    """QQ 音乐暂停后 SMTC 会话不会消失、时间线还在刷新，_pick_session 要等它
    陈旧 90 秒才丢。这期间若网易云在播（它不注册 SMTC），界面会一直停在
    QQ 音乐 —— 实测用户看到「放的是网易云，界面还是 QQ 音乐」，最长错 90 秒。
    判定必须看「是否真的在出声」，而不是「SMTC 里有没有会话」。
    """
    class _St:
        def __init__(self, name):
            self.name = name

    class _FakePI:
        def __init__(self, name):
            self.playback_status = _St(name)

    class _FakeSession:
        def __init__(self, name, aumid="QQMusic.exe"):
            self.source_app_user_model_id = aumid
            self._n = name

        def get_playback_info(self):
            return _FakePI(self._n)

    class _FakeAudio:
        def __init__(self, active):
            self.active = active

        def is_active(self, aumid):
            return self.active

    w = L.MediaWatcher.__new__(L.MediaWatcher)

    w._audio = _FakeAudio(False)
    assert w._session_audible(_FakeSession("PAUSED")) is False, \
        "暂停且不出声的会话必须被判为「不可信」，好让位给在播的降级源"

    w._audio = _FakeAudio(True)
    assert w._session_audible(_FakeSession("PAUSED")) is True, \
        "SMTC 报暂停但进程仍在出声（僵死）→ 其实在放，不能让位"

    w._audio = _FakeAudio(False)
    assert w._session_audible(_FakeSession("PLAYING")) is True
check("stale session override", stale_session_override)
print("[16i] 死会话要让位并「粘住」（防两个播放器横跳）")
def stale_session_sticky():
    """判定为「没播也没出声」之后必须一直压住，只在它真的重新出声时放手。

    不粘的话每拍都要重新等保持期，期间 SMTC 抢回显示 —— 实测表现为两个播放器
    来回横跳，30 秒触发 4 次歌词重取。
    """
    from media.watcher import _decide_stale_session as D
    SID = "QQMusic.exe"

    # 真的在放 → 不覆盖，状态清空
    assert D(True, True, 5.0, 6.0, SID, SID) == (False, 0.0, "")
    # 降级源也没在播 → 不覆盖
    assert D(False, False, 5.0, 6.0, "", SID) == (False, 0.0, "")
    # 第一次成立：只记起点
    ov, since, dead = D(False, True, 0.0, 100.0, "", SID)
    assert ov is False and since == 100.0 and dead == ""
    # 保持期内：不覆盖
    ov, since2, _ = D(False, True, 100.0, 101.0, "", SID)
    assert ov is False and since2 == 100.0
    # 超过保持期：覆盖并粘住
    ov, _, dead3 = D(False, True, 100.0, 102.0, "", SID)
    assert ov is True and dead3 == SID
    # 粘住后即使起点刚被重置也要立刻覆盖（防横跳的关键）
    ov, _, dead4 = D(False, True, 102.0, 102.1, SID, SID)
    assert ov is True and dead4 == SID
    # 它真的重新出声了 → 解除
    assert D(True, True, 102.0, 103.0, SID, SID) == (False, 0.0, "")
check("stale session sticky", stale_session_sticky)
print("[16j] 选源评分决策表（五个历史 bug 各一条）")
def source_ranking():
    """排序键把历史上踩过的每个坑都钉住。断言的是一组会话的**排序结果**，
    而不是单条元组 —— 真正会出问题的是「谁压过谁」。"""
    from media.watcher import score_session as S

    def winner(items):
        return sorted(items, key=lambda kv: kv[1], reverse=True)[0][0]

    # 1. 自称暂停但真在响（QQ 实测）必须压过真正暂停的会话
    assert winner([("zombie", S("PAUSED", True, 5.0, True, False)),
                   ("paused", S("PAUSED", False, 5.0, True, False))]) == "zombie"
    # 2. 幽灵会话（PLAYING + 位置 0 + 无声 + 陈旧）不能压过真在放的
    assert winner([("ghost", S("PLAYING", False, 5.0, True, False, True)),
                   ("real", S("PLAYING", False, 5.0, True, False))]) == "real"
    # 3. 陈旧会话即使 sticky 也排最后
    assert winner([("stale", S("PLAYING", False, 120.0, True, True)),
                   ("fresh", S("PAUSED", False, 10.0, True, False))]) == "fresh"
    # 4. 脏时间戳（age<0）不能因为「负数」被当成最新
    assert winner([("dirty", S("PLAYING", False, -3.0, True, False)),
                   ("good", S("PLAYING", False, 3.0, True, False))]) == "good"
    # 5. 同为暂停时保持上一拍的来源，避免两个播放器之间来回跳
    assert winner([("old", S("PAUSED", False, 12.0, True, True)),
                   ("other", S("PAUSED", False, 10.0, True, False))]) == "old"
    # 6.  musica 类应用优先（浏览器标签页不该抢音乐播放器的位置）
    assert winner([("browser", S("PLAYING", False, 3.0, False, False)),
                   ("music", S("PLAYING", False, 4.0, True, False))]) == "music"
    # 7. 忽略列表：即使正在放，也排到最后（用户在配置里点名不要它）
    assert winner([("ignored", S("PLAYING", True, 1.0, True, False, False, 0, True)),
                   ("paused", S("PAUSED", False, 30.0, True, False))]) == "paused"
    # 8. 优先级：两个都在放时，用户点名的那个赢，哪怕它时间线更旧
    assert winner([("pref", S("PLAYING", False, 9.0, True, False, False, 2)),
                   ("other", S("PLAYING", False, 1.0, True, False, False, 0))]) == "pref"
    # 9. 优先级不能压过「在播」：暂停的首选播放器不该顶掉正在放的其它播放器
    assert winner([("pref", S("PAUSED", False, 1.0, True, False, False, 2)),
                   ("playing", S("PLAYING", False, 9.0, True, False, False, 0))]) == "playing"
    # 10. AUMID 子串匹配与大小写
    from media.watcher import set_source_prefs as SP, source_rank as SR
    SP(["QQMusic", "cloudmusic"], ["msedge"])
    try:
        assert SR("QQMusic.exe")[1] is False and SR("cloudmusic.exe")[1] is False
        assert SR("QQMusic.exe")[0] > SR("cloudmusic.exe")[0], "靠前的优先级应更高"
        assert SR("msedge.exe") == (0, True)
        assert SR("foobar2000.exe") == (0, False)
    finally:
        SP()                       # 复位，别污染其它用例
check("source ranking", source_ranking)
print("[16k] 仲裁随机压力测试（600 拍，不横跳）")
def source_soak():
    """用固定种子造 10 分钟的会话变化，验证仲裁不会来回跳。

    单点断言挡不住「每个分支都对、组合起来却抖」这类问题 —— 这正是之前
    30 秒 4 次重取的成因。这里要求：一个在播来源连续在播期间，除头 3 秒
    的稳定期外不得换源。"""
    import random
    from media.watcher import score_session as S, _decide_stale_session as D

    rng = random.Random(20261201)
    # 场景贴近实测：网易云一直在放；QQ 会话挂着（自称暂停），可听性偶尔变化；
    # Edge 幽灵会话陈旧。
    qq_audible = True
    qq_age = 30.0
    edge_age = 200.0
    chosen, since, dead = "netease", 0.0, ""
    switches = 0
    for tick in range(600):
        # 可听性是**持续**的，不是每拍掷骰子：每拍 1% 概率翻转一次
        if rng.random() < 0.01:
            qq_audible = not qq_audible
        qq_age = min(89.0, qq_age + 1.0)          # 会话一直没更新，慢慢变陈旧
        if rng.random() < 0.02:
            edge_age = 1.0                        # 幽灵偶尔真的推一下
        edge_age += 1.0
        qq_score = S("PAUSED", qq_audible, qq_age, True, False)
        edge_score = S("PLAYING", False, edge_age, False, False,
                       stuck_playing=(edge_age >= 2.5))
        best = sorted([("qq", qq_score), ("edge", edge_score)],
                      key=lambda kv: kv[1], reverse=True)[0][0]
        best_audible = qq_audible if best == "qq" else False
        ov, since, dead = D(best_audible, True, since, float(tick),
                            dead, best)
        new = best if (best_audible or not ov) and not (
            best == "edge") else "netease"
        if new != chosen:
            switches += 1
            chosen = new
        assert chosen != "edge", "第 %d 拍选中了陈旧/幽灵会话" % tick
        # 不变量：QQ 真的在出声时，绝不能被让位
        if qq_audible and best == "qq":
            assert chosen == "qq", "第 %d 拍 QQ 在响却被让位" % tick
    # 600 拍（10 分钟）内换源次数：可听性大约翻转 6 次，允许一点余量
    assert switches <= 12, "换源 %d 次，太频繁" % switches
check("source soak", source_soak)
print("[16l] 单曲偏移记忆")
def song_offset_store():
    """按「歌名|歌手|整秒时长」存取偏移；越界与过小值按清除处理。"""
    import os
    import tempfile
    import media.song_offset as SO

    d = tempfile.mkdtemp()
    real = SO.store_path
    SO.store_path = lambda: os.path.join(d, "song_offsets.json")
    try:
        song = {"title": "红豆", "artist": "王菲"}
        assert SO.key_for(song, 237.4) == "红豆|王菲|237"
        assert SO.key_for(song, 237.6) == "红豆|王菲|238"
        assert SO.key_for({}, 0) == ""
        assert SO.get(song, 237.4) == 0.0
        assert SO.put(song, 237.4, 0.62) is True
        assert abs(SO.get(song, 237.4) - 0.62) < 1e-6
        # 同名不同版本（时长不同）互不影响
        assert SO.get(song, 260.0) == 0.0
        # 太小视为没调 → 清掉
        assert SO.put(song, 237.4, 0.01) is True
        assert SO.get(song, 237.4) == 0.0
        # 超过 30 秒不是偏移，是匹配错了 → 不记
        assert SO.put(song, 237.4, 45.0) is True
        assert SO.get(song, 237.4) == 0.0
        # 负偏移同样支持
        assert SO.put(song, 237.4, -1.25) is True
        assert abs(SO.get(song, 237.4) + 1.25) < 1e-6
        assert SO.clear(song, 237.4) is True
        assert SO.get(song, 237.4) == 0.0
    finally:
        SO.store_path = real
check("song offset store", song_offset_store)
print("[16m] QQ 进度条点击跳转（几何与判别）")
def qq_click_seek_math():
    """点击坐标、进度条判别、回验。真机点击另测，这里只锁算法。"""
    import media.qq_seek as Q

    # 实测：QQ 主窗底部那条是 ToolBar 50033，939x3
    assert Q.is_progress_bar(50033, 939, 3) is True
    assert Q.is_progress_bar(50033, 939, 12) is False   # 太厚，不是进度条
    assert Q.is_progress_bar(50000, 40, 30) is False    # 播放键
    assert Q.is_progress_bar(50033, 120, 3) is False    # 太短
    # 比例 -> 坐标：纵向必须落在细条中线，不能掉到下面的播放键上
    x, y = Q.click_point((397, 840, 939, 3), 0.5)
    assert (x, y) == (866, 842)
    assert Q.click_point((397, 840, 939, 3), -1)[0] == 397      # 越界夹回
    assert Q.click_point((397, 840, 939, 3), 2)[0] == 1336
    # 界面时间解析
    assert Q.parse_time("05:03") == 303
    assert Q.parse_time("0:07") == 7
    assert Q.parse_time("1:2:3") is None
    assert Q.parse_time("") is None
    # 回验容差
    assert Q.verdict(151, 150) is True
    assert Q.verdict(0, 151) is False
    assert Q.verdict(None, 151) is False
check("qq click seek math", qq_click_seek_math)
print("[16n] 截断歌词缓存必须被丢弃（180度 / 孙燕姿 实测）")
def lyric_cache_truncated():
    """缓存里存着短版本的词时，不能因为「有缓存」就直接用。

    实测：303 秒的歌，缓存里是 194 秒版本的 52 行（末行 172 秒），
    播到后半段歌词完全不动 —— 用户看到的就是「误差非常大」。
    这里同时钉住当年那个 `if` 没写成 `elif` 的坑：丢弃坏缓存之后，
    旧版分支不能再把它原样返回。
    """
    import json
    import os
    import tempfile
    import lyrics.fetch as F

    d = tempfile.mkdtemp()
    cp = os.path.join(d, "c.json")
    bad = {"v": 4, "lines": [[26.9, "所谓的圆度规"], [172.0, "再大的苦"]],
           "words": {}, "trans": [], "roma": []}
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(bad, f, ensure_ascii=False)

    good_lines = [[25.4, "所谓的圆度规"], [150.0, "中段"], [274.9, "再大的苦"]]
    good = (good_lines, {0: [[25.4, 1.0, "所谓的圆度规"]]}, [], None, "kugou",
            {"kugou": {"lines": good_lines}}, True, False, [])
    real_cache, real_gather = F._cache_path, F._gather_sources
    F._cache_path = lambda _k: cp
    F._gather_sources = lambda *a, **k: good
    try:
        r = F.fetch_lyrics("180度", "孙燕姿", duration=303.0)
        assert max(t for t, _ in r[0]) > 250, "坏缓存没被丢弃，仍在用截断版本"
        # 纯函数本身
        assert F.cache_timeline_broken([[172.0, "x"]], 303.0) is True
        assert F.cache_timeline_broken([[274.6, "x"]], 303.0) is False
        assert F.cache_timeline_broken([[172.0, "x"]], 0.0) is False
        # 反方向：末行越过结尾也要判坏（天黑黑 / 孙燕姿 235s，QQ 那份 253.3s）
        assert F.cache_timeline_broken([[25.0, "a"], [253.3, "b"]], 235.0) is True
        assert F.cache_timeline_broken([[25.0, "a"], [233.0, "b"]], 235.0) is False
        assert F.cache_timeline_broken([[25.0, "a"], [240.0, "b"]], 235.0) is False
    finally:
        F._cache_path, F._gather_sources = real_cache, real_gather
check("lyric cache truncated", lyric_cache_truncated)
print("[16o] 手动指定歌词源（换一个歌词源）")
def lyric_source_choice():
    """轮换顺序、持久化，以及 prefer_src 真的会改变选中的候选。"""
    import json
    import os
    import tempfile
    import media.lyrics_choice as C
    import lyrics.fetch as F

    d = tempfile.mkdtemp()
    cp = os.path.join(d, "choice.json")
    song = {"title": "180度", "artist": "孙燕姿"}
    real_path = C.store_path
    C.store_path = lambda: cp
    try:
        assert C.get(song, 303.0) == ""              # 默认自动
        assert C.next_after(song, 303.0) == "qq"
        assert C.put(song, 303.0, "netease") is True
        assert C.get(song, 303.0) == "netease"
        assert C.next_after(song, 303.0) == "kugou"
        assert C.put(song, 303.0, "lrclib") is True
        assert C.next_after(song, 303.0) == ""       # 到尾回到自动
        assert C.put(song, 303.0, "nope") is False   # 非法源拒绝
        assert C.put(song, 303.0, "") is True        # 恢复自动
        assert C.get(song, 303.0) == ""
        assert C.label("") == "自动匹配"
    finally:
        C.store_path = real_path

    # prefer_src 让用户选的源压过自动评分
    a = [[25.0, "a"], [274.0, "b"]]
    b = [[30.0, "x"], [200.0, "y"]]
    real_gather, real_cache = F._gather_sources, F._cache_path
    F._cache_path = lambda _k: os.path.join(d, "none.json")
    F._gather_sources = lambda *args, **kw: (
        a, {}, [], None, "netease",
        {"netease": {"lines": a},
         "kugou": {"lines": b, "words": {0: [[30.0, 2.0, "x"]]}}},
        True, False, [])
    try:
        r = F.fetch_lyrics("180度", "孙燕姿", duration=303.0, prefer_src="kugou")
        assert max(t for t, _ in r[0]) == 200.0, "prefer_src 没有生效"
        r2 = F.fetch_lyrics("180度", "孙燕姿", duration=303.0)
        assert max(t for t, _ in r2[0]) == 274.0, "自动匹配不该被影响"
    finally:
        F._gather_sources, F._cache_path = real_gather, real_cache
check("lyric source choice", lyric_source_choice)
print("[16p] 候选表与候选级 pin（错版本的正解）")
def lyric_candidates():
    """候选表要带够信息让人挑；pin 要能精确取回低分的那一份。"""
    import os
    import tempfile
    import lyrics.fetch as F
    import media.lyrics_choice as C

    a = [[25.0, "所谓的圆度规"], [274.0, "再大的苦"]]
    b = [[30.0, "所谓的圆度规"], [200.0, "再大的苦"]]
    assert F.cand_fingerprint(a) == (2, 25.0, 274.0)
    assert F.cand_fingerprint(a) != F.cand_fingerprint(b)
    assert F.cand_fingerprint([]) == (0, 0.0, 0.0)

    by = {"netease": {"lines": a, "singer": "孙燕姿"},
          "kugou": {"lines": b, "singer": "孙燕姿",
                    "words": {0: [[30.0, 2.0, "所谓的圆度规"]]}}}
    cands = F.build_candidates(by, 0.0, "孙燕姿")
    assert [c["src"] for c in cands] == ["netease", "kugou"]
    assert cands[0]["words"] is False and cands[1]["words"] is True
    assert cands[0]["fp"] == [2, 25.0, 274.0]
    assert cands[1]["score"] > cands[0]["score"], "带逐字的应分更高"

    d = tempfile.mkdtemp()
    real_gather, real_cache = F._gather_sources, F._cache_path
    F._cache_path = lambda _k: os.path.join(d, "none.json")
    F._gather_sources = lambda *args, **kw: (
        b, {0: [[30.0, 2.0, "所谓的圆度规"]]}, [], None, "kugou", by, True, False, [])
    try:
        # 自动匹配会选带逐字的 kugou（b）
        r = F.fetch_lyrics("180度", "孙燕姿")
        assert max(t for t, _ in r[0]) == 200.0
        assert len(r[7]) == 2, "候选表应带出两个源"
        # 用户点定 netease 那份（分数低）→ 精确取回 a
        r2 = F.fetch_lyrics("180度", "孙燕姿",
                            prefer_cand=("netease", [2, 25.0, 274.0]))
        assert max(t for t, _ in r2[0]) == 274.0, "prefer_cand 没生效"
        # 指纹对不上 → 回退自动，不硬塞
        r3 = F.fetch_lyrics("180度", "孙燕姿",
                            prefer_cand=("netease", [9, 1.0, 2.0]))
        assert max(t for t, _ in r3[0]) == 200.0, "失效指纹应回退自动"
        # 候选级 pin 的存取
        song = {"title": "180度", "artist": "孙燕姿"}
        real_path = C.store_path
        C.store_path = lambda: os.path.join(d, "choice.json")
        try:
            assert C.get_cand(song, 303.0) is None
            assert C.put_cand(song, 303.0, cands[0]) is True
            got = C.get_cand(song, 303.0)
            assert got["src"] == "netease" and got["fp"] == [2, 25.0, 274.0]
            assert C.get(song, 303.0) == "netease", "源级读取应兼容候选级 pin"
            assert C.put_cand(song, 303.0, None) is True
            assert C.get_cand(song, 303.0) is None
        finally:
            C.store_path = real_path
    finally:
        F._gather_sources, F._cache_path = real_gather, real_cache
check("lyric candidates", lyric_candidates)
print("[16q] 对不上时长就自动切换（无声，不靠用户点）")
def lyric_auto_switch():
    """能对上实际时长的候选，必须压过「带逐字但对不上」的高分短版本。"""
    import lyrics.fetch as F

    good = {"lines": [[25.0, "a"], [200.0, "b"], [274.6, "c"]],
            "words": {}, "trans": [], "cover": None, "roma": [],
            "singer": "孙燕姿", "name": "180度", "cand_duration": 303.0}
    bad = {"lines": [[27.0, "a"], [172.0, "c"]],
           "words": {0: [[27.0, 2.0, "a"]]}, "trans": [[27.0, "译"]],
           "cover": None, "roma": [], "singer": "孙燕姿",
           "name": "180度", "cand_duration": 194.0}
    table = {"netease": good, "kugou": bad, "qq": None, "lrclib": None}
    real = F._fetch_source
    F._fetch_source = lambda src, *a, **k: table.get(src)
    try:
        # 已知时长 303：netease（对得上、无逐字）应赢过 kugou（对不上、有逐字）
        res = F._gather_sources("180度 孙燕姿", "180度", "孙燕姿", 303.0,
                                False, vtags=[])
        assert res[4] == "netease", "对不上时长的版本不该胜出，实得 %s" % res[4]
        assert res[0] is good["lines"]
        # 时长未知：不拿对应度当依据，退回按质量分 → kugou（带逐字+翻译）胜出
        res0 = F._gather_sources("180度 孙燕姿", "180度", "孙燕姿", 0.0,
                                 False, vtags=[])
        assert res0[4] == "kugou", "时长未知时应按质量分，实得 %s" % res0[4]
        # 纯判据
        assert F.corresponds(good["lines"], 303.0) is True
        assert F.corresponds(bad["lines"], 303.0) is False
        assert F.corresponds(bad["lines"], 0.0) is True
    finally:
        F._fetch_source = real
check("lyric auto switch", lyric_auto_switch)
print("[16r] 时间轴速率学习 + 回跳抑制")
def timeline_rate_and_jitter():
    from media.timeline import TimelineTracker, fit_rate, rate_trusted

    # 纯函数：最小二乘斜率
    pts = [(0.0, 0.0), (5.0, 4.9), (10.0, 9.8), (15.0, 14.7),
           (20.0, 19.6), (25.0, 24.5)]
    assert abs(fit_rate(pts) - 0.98) < 1e-6
    assert fit_rate([(0.0, 0.0), (5.0, 4.9)]) is None          # 样本不足
    assert fit_rate([(0.0, 0.0), (1.0, 0.98), (2.0, 1.96)]) is None  # 跨度太小
    # 采用规则：偏差>0.5% 且在合理区间才用学习值
    assert rate_trusted(1.0, 0.98) == 0.98
    assert rate_trusted(1.0, 0.999) == 1.0
    assert rate_trusted(1.0, 3.0) == 1.0        # 越界弃用
    assert rate_trusted(1.0, None) == 1.0

    # 跟踪器：喂 8 拍 0.98× 的样本，应学到 ~0.98
    tr = TimelineTracker()
    for i in range(8):
        tr.observe("S", 0.98 * i * 5, float(i * 5), 300.0, True, float(i * 5))
    assert tr._learned is not None and abs(tr._learned - 0.98) < 0.02

    # 回跳抑制：小幅后退(<1.5s)且带新戳 → 当抖动，不回退
    tr2 = TimelineTracker()
    tr2.observe("S", 100.0, 1000.0, 300.0, True, 1000.0)
    p = tr2.observe("S", 99.0, 1001.0, 300.0, True, 1001.0)
    assert p >= 99.9, "抖动没被挡住: %r" % p

    # 真 seek 往后拖（>1.5s）不能被挡
    tr3 = TimelineTracker()
    tr3.observe("S", 100.0, 1000.0, 300.0, True, 1000.0)
    p3 = tr3.observe("S", 90.0, 1001.0, 300.0, True, 1001.0)
    assert p3 < 95, "真回退被误挡: %r" % p3
check("timeline rate and jitter", timeline_rate_and_jitter)
print("[16s] 快捷键相对 seek（默认关，纯逻辑 + 前台闸门）")
def hotkey_seek_logic():
    import media.hotkey_seek as H

    # 组合键解析
    assert H.parse_combo("ctrl+right") == ({"ctrl"}, 0x27)
    assert H.parse_combo("left") == (set(), 0x25)
    assert H.parse_combo("ctrl+shift+p") == ({"ctrl", "shift"}, ord("P"))
    assert H.parse_combo("bogus+key") == (None, None)
    assert H.parse_combo("") == (None, None)
    # 逼近计划
    assert H.plan(100.0, 130.0, 5) == ("forward", 6)
    assert H.plan(100.0, 70.0, 5) == ("backward", 6)
    assert H.plan(100.0, 102.0, 5) == ("none", 0)      # 差值小于半步，不动
    assert H.plan(0.0, 1000.0, 5, max_presses=10) == ("forward", 10)  # 上限
    assert H.plan(0.0, 100.0, 0) == ("none", 0)        # 步长非法

    # 前台闸门：不在前台绝不发键
    sent = []
    real = H._send_once
    H._send_once = lambda mods, vk: sent.append((mods, vk))
    try:
        cfg = {"forward": "ctrl+right", "backward": "ctrl+left", "step": 5}
        r = H.hotkey_seek(cfg, 100.0, 130.0, lambda: False)
        assert r["ok"] is False and r["reason"] == "not-foreground"
        assert not sent, "不在前台却发了键"
        # 坏组合键
        r2 = H.hotkey_seek({"forward": "nope", "step": 5}, 0.0, 100.0,
                           lambda: True)
        assert r2["ok"] is False and r2["reason"] == "bad-combo"
        # 已对齐：不发键
        r3 = H.hotkey_seek(cfg, 100.0, 101.0, lambda: True)
        assert r3["ok"] is True and r3["presses"] == 0 and not sent
        # 前台 + 合法：按次数发键
        r4 = H.hotkey_seek(cfg, 100.0, 130.0, lambda: True)
        assert r4["ok"] is True and r4["presses"] == 6
        assert len(sent) == 6 and sent[0][0] == {"ctrl"}
    finally:
        H._send_once = real
check("hotkey seek logic", hotkey_seek_logic)
print("[16t] 满配短版本不得触发提前收工（否则正确版本被挤掉）")
def lyric_no_early_exit_on_bad():
    """netease 秒回「对不上但逐字+翻译齐全」，kugou 慢 0.6s 回「对得上」。
    宽限只有 0.3s：若按旧逻辑用满配触发收工，kugou 永远等不到 → 选错。
    修复后：对不上的满配不触发宽限，会一直等到 kugou。"""
    import time
    import lyrics.fetch as F

    bad = {"lines": [[27.0, "a"], [172.0, "c"]],
           "words": {0: [[27.0, 2.0, "a"]]}, "trans": [[27.0, "译"]],
           "cover": None, "roma": [], "singer": "孙燕姿",
           "name": "180度", "cand_duration": 194.0}
    good = {"lines": [[25.0, "a"], [200.0, "b"], [274.0, "c"]],
            "words": {0: [[25.0, 2.0, "a"]]}, "trans": [],
            "cover": None, "roma": [], "singer": "孙燕姿",
            "name": "180度", "cand_duration": 303.0}

    def fake(src, *a, **k):
        if src == "kugou":
            time.sleep(0.6)
            return good
        if src == "netease":
            return bad
        return None

    real = F._fetch_source
    F._fetch_source = fake
    try:
        res = F._gather_sources("180度 孙燕姿", "180度", "孙燕姿", 303.0,
                                False, vtags=[])
        assert res[4] == "kugou", "对不上的满配把正确版本挤掉了，实得 %s" % res[4]
    finally:
        F._fetch_source = real
check("lyric no early exit on bad", lyric_no_early_exit_on_bad)
print("[16u] 版本判据 / 快捷键计划的边界")
def version_edge_cases():
    import lyrics.fetch as F
    import media.hotkey_seek as H

    # 正常长尾奏不该被判「对不上」：5 分钟歌留 60s 尾奏
    assert F.corresponds([[20.0, "a"], [240.0, "b"]], 300.0) is True
    # 只覆盖前一半才判对不上
    assert F.corresponds([[20.0, "a"], [120.0, "b"]], 300.0) is False
    # 空/异常输入不崩
    assert F.corresponds([], 300.0) is True          # 空行不算「对不上」
    assert F.build_candidates({}, 300.0, "x") == []
    assert F.build_candidates({"netease": None}, 300.0, "x") == []
    assert F.cand_fingerprint([[10.0, "x"]]) == (1, 10.0, 10.0)
    # 快捷键计划：非法输入不炸
    assert H.plan("x", "y", "z") == ("none", 0)
    assert H.parse_combo(None) == (None, None)
    assert H.parse_combo("ctrl") == (None, None)      # 只有修饰键，没主键
check("version edge cases", version_edge_cases)
print("[16v] 只缓存对得上时长的版本（防反复丢弃重取）")
def lyric_no_cache_broken():
    """把短版本写回缓存会导致下次读又丢弃重取、反复联网。坏版本不落盘。"""
    import os
    import tempfile
    import lyrics.fetch as F

    d = tempfile.mkdtemp()
    cp = os.path.join(d, "c.json")
    broken = [[27.0, "a"], [172.0, "c"]]          # 303s 歌的短版本
    good = [[25.0, "a"], [274.0, "c"]]
    real_cache, real_gather = F._cache_path, F._gather_sources
    F._cache_path = lambda _k: cp
    try:
        F._gather_sources = lambda *a, **k: (
            broken, {}, [], None, "netease",
            {"netease": {"lines": broken}}, True, False, [])
        F.fetch_lyrics("X", "Y", duration=303.0)
        assert not os.path.exists(cp), "对不上时长的版本不该写进缓存"
        F._gather_sources = lambda *a, **k: (
            good, {0: [[25.0, 2.0, "a"]]}, [], None, "netease",
            {"netease": {"lines": good, "words": {0: [[25.0, 2.0, "a"]]}}},
            True, False, [])
        F.fetch_lyrics("X", "Y", duration=303.0)
        assert os.path.exists(cp), "对得上时长的版本应缓存"
        # 时长未知：无从判断，照常缓存
        cp2 = os.path.join(d, "c2.json")
        F._cache_path = lambda _k: cp2
        F._gather_sources = lambda *a, **k: (
            broken, {}, [], None, "netease",
            {"netease": {"lines": broken}}, True, False, [])
        F.fetch_lyrics("X", "Y", duration=0.0)
        assert os.path.exists(cp2), "时长未知时不应拒绝缓存"
    finally:
        F._cache_path, F._gather_sources = real_cache, real_gather
check("lyric no cache broken", lyric_no_cache_broken)
print("[16w] 句间空隙降帧重绘（省 CPU，不误延迟下一句）")
def adaptive_repaint_rate():
    """逐字在推进→保持 30fps；句间空隙只剩光晕慢呼吸→降到 ~12fps，
    但会在下一句开始前醒来。断言选中的定时器间隔。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import time as _t
    import lyrics_overlay as L
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    ov = L.LyricOverlay(L.MediaWatcher())
    ov._hovered = False
    ov.song = {"title": "x", "artist": "y", "duration": 60.0}
    ov.status = "PLAYING"
    ov.style_mode = "native"
    ov.glow = True
    ov.lines = [[0.0, "L0"], [10.0, "L1"], [30.0, "L2"]]
    ov.words = {1: [[10.0, 0.5, "a"], [11.0, 0.5, "b"]]}   # 末字结束于 11.5
    ov.cur_idx = 1
    ov._current_text = "L1"
    ov._next_text = "L2"
    ov._frame_ms = 33   # 显式设定，测「用的是可配帧率」而非默认值
    rates = []
    ov._set_rate = lambda ms: rates.append(ms)

    def frame_at(pos):
        ov.anchor_pos = pos
        ov.anchor_ts = _t.monotonic()
        # 离屏不跑事件循环，动画会永远停在 Running；先停掉，模拟真实稳态
        ov._line_anim.stop()
        ov._size_anim.stop()
        rates.clear()
        ov._on_frame()
        return rates[-1] if rates else None

    assert frame_at(10.7) == 33, "逐字推进时应 30fps"       # pos<11.5 在唱
    assert frame_at(20.0) == 80, "句间空隙应降到 80ms"       # 距下一句 10s
    r = frame_at(29.95)
    assert 16 <= r <= 60, "下一句快到时应提前醒来，实得 %s" % r
check("adaptive repaint rate", adaptive_repaint_rate)
print("[16x] 轮廓缓存像素等值硬验（不一致就不该合入）")
def halo_cache_pixel_equal():
    """同一静态行：缓存 blit 的整窗渲染，必须与绕过缓存、走原 strokePath 逐像素相等。

    几何固定（PAUSED 让 pos 不随时间漂、_line_t=1、无间隙淡化），唯一差别是
    halo 是 blit 还是现描。相等才证明缓存没改变画面。
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QColor, QPixmap
    import lyrics_overlay as L

    app = QApplication.instance() or QApplication([])

    def build():
        ov = L.LyricOverlay(L.MediaWatcher())
        ov._hovered = False
        ov.song = {"title": "t", "artist": "a", "duration": 269.0}
        ov.duration = 269.0
        ov.status = "PAUSED"            # pos 不随时间漂，两次渲染可比
        ov.anim_style = "slide"
        ov.glow = False
        ov.lines = [[i * 6.0, "轮廓缓存像素等值测试句"] for i in range(6)]
        ov.words = {i: [[i * 6.0 + 0.4 * k, 0.4, "字"] for k in range(10)]
                    for i in range(6)}
        ov.cur_idx = 2
        ov._current_text = ov.lines[2][1]
        ov._next_text = ov.lines[3][1]
        ov._line_t = 1.0
        ov.anchor_pos = 15.0
        cov = QPixmap(300, 300); cov.fill(QColor("#2a3"))
        ov.cover_pix = cov
        ov.accent1 = QColor("#e87aa0")
        ov.resize(856, 247)
        ov.show()
        for _ in range(6):
            app.processEvents()
        return ov

    L._HALO_LAYER_CACHE.clear()
    ov = build()
    ov.cfg["halo_cache"] = 1
    img_cached = ov.grab().toImage()          # 走缓存 blit

    # 绕过缓存：_halo_layer_cached 返回 None → 原 strokePath 现描；rise 仍被强制 0
    L._HALO_LAYER_CACHE.clear()
    orig = L.LyricOverlay._halo_layer_cached
    L.LyricOverlay._halo_layer_cached = lambda self, *a, **k: None
    img_direct = ov.grab().toImage()
    L.LyricOverlay._halo_layer_cached = orig

    assert img_cached == img_direct, "轮廓缓存与现描不逐像素相等 → 不该合入"
check("halo cache pixel equal", halo_cache_pixel_equal)
print("[16y] Lyricify 匹配打分引擎（真实歌对表驱动）")
def lyric_match_engine():
    from lyrics import match as M
    P, VH, H, MED, LOW, NONE_ = 7, 6, 5, 4, 2, 0

    # 标题档位
    assert M.name_match("180度", "180度") == P
    assert M.name_match("180度", "180度 (Live)") == VH          # 录音室 vs Live
    assert M.name_match("180度 (Live)", "180度 (Acoustic)") == H  # 都标版本且不同
    assert M.name_match("Love Story", "Love Story (Taylor's Version)") == VH
    assert M.name_match("In Da Club", "In Da Club (Explicit)") == VH
    assert M.name_match("晴天（现场）", "晴天(现场)") == P         # 全角归一
    assert M.name_match("平凡之路", "追光者") == NONE_
    # 歌手档位
    assert M.artist_match("孙燕姿", "孙燕姿") == P
    assert M.artist_match("孙燕姿", "某个翻唱号") == NONE_
    assert M.artist_match("周杰伦, 费玉清", "周杰伦") == VH       # 只差一个
    # 时长档位（毫秒）
    assert M.duration_match(303000, 303000) == P
    assert M.duration_match(303000, 303500) == H
    assert M.duration_match(303000, 194000) == NONE_            # 短版本差 109s
    assert M.duration_match(303000, 0) is None                  # 缺时长不参与

    # compare 排序：目标=录音室，候选 录音室 > Live > 翻唱
    tgt = ("180度", "孙燕姿", 303000)
    studio = M.compare(*tgt, "180度", "孙燕姿", 303000)
    live = M.compare(*tgt, "180度 (Live)", "孙燕姿", 303000)
    cover = M.compare(*tgt, "180度", "某个翻唱号", 265000)
    assert studio > live > cover, (studio, live, cover)
    assert M.verdict(studio) == "same"
    assert M.verdict(cover) in ("weak", "different")
    # 缺失字段重归一：没给时长时不因缺时长扣分
    s_nodur = M.compare("180度", "孙燕姿", 0, "180度", "孙燕姿", 0)
    assert abs(s_nodur - 7.0) < 1e-6, s_nodur
check("lyric match engine", lyric_match_engine)
print("[16z] 网易 eapi 逆向模块（加密格式 / YRC 解析 / 商店门控，均不联网）")
def netease_reverse_module():
    import binascii
    from lyrics.reverse import netease_yrc as N

    # eapi 加密产物格式：params=大写HEX，且长度是 16 字节块
    body = N.eapi_encrypt(b"/api/song/lyric/v1", {"id": 215382, "e_r": True})
    assert body.startswith("params="), body[:12]
    hx = body.split("=", 1)[1]
    assert hx == hx.upper() and len(hx) % 32 == 0, "应为大写HEX且16字节块"
    assert len(binascii.unhexlify(hx)) % 16 == 0

    # YRC 解析：有 cw → 逐字；只有 tx → 行级
    yrc = ('{"t":1000,"c":[{"tx":"如","cw":[{"t":[0,300],"w":"如"},'
           '{"t":[300,600],"w":"果"}]},{"tx":"果"}]}\n'
           '{"t":5000,"c":[{"tx":"只有文本"}]}')
    lines, words = N.parse_yrc(yrc)
    assert [t for t, _ in lines] == [1.0, 5.0], lines
    assert lines[0][1] == "如果" and lines[1][1] == "只有文本"
    assert words.get(0) == [[1.0, 0.3, "如"], [1.3, 0.6, "果"]], words
    assert 1 not in words, "无 cw 不该产出逐字"

    # 商店门控：默认关，非商店显式开启，商店版恒禁用
    assert N.is_enabled({}) is False                    # 默认关
    assert N.is_enabled({"reverse_yrc": 1}) is True     # 显式开
    assert N.is_enabled({"reverse_yrc": 0}) is False    # 显式关
    old = N.STORE_BUILD
    N.STORE_BUILD = True
    try:
        assert N.is_enabled({"reverse_yrc": 1}) is False, "商店版必须禁用"
    finally:
        N.STORE_BUILD = old
check("netease reverse module", netease_reverse_module)
print("[16aa] 统一歌词模型：往返无损 + 结构正确（P3.1，未接线）")
def lyric_model_roundtrip():
    from lyrics import model as M
    lines = [[0.0, "第一句"], [26.956, "第二句"], [60.5, "第三句"]]
    words = {1: [[26.956, 0.5, "第"], [27.456, 0.5, "二句"]]}
    trans = [[26.956, "trans2"]]
    roma = [[26.956, "roma2"]]
    ly = M.from_legacy(lines, words, trans, roma, duration=120.0)
    assert len(ly.lines) == 3
    assert ly.lines[1].words[0].start_ms == 26956
    assert ly.lines[1].words[0].end_ms == 27456          # start + dur
    assert ly.lines[0].end_ms == 26956                   # 行结束=下一行开始
    assert ly.lines[2].end_ms == 120000                  # 末行用曲目时长
    l2, w2, t2, r2 = M.to_legacy(ly)
    assert l2 == lines, l2
    assert w2 == words, w2
    assert t2 == trans, t2
    assert r2 == roma, r2
    # 空/异常输入不炸
    e, ew, et, er = M.to_legacy(M.from_legacy([], {}, [], [], 0.0))
    assert e == [] and ew == {} and et == [] and er == []
    # 末行无时长 → 给 8s 尾，不塌成零长
    only = M.from_legacy([[10.0, "孤行"]], {}, [], [], 0.0)
    assert only.lines[0].end_ms == 18000
check("lyric model roundtrip", lyric_model_roundtrip)
print("[16ab] 常驻歌词窗动效常开（不设减少动画开关）")
def motion_always_on():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import time as _t
    from PySide6.QtWidgets import QApplication
    import lyrics_overlay as L

    app = QApplication.instance() or QApplication([])
    ov = L.LyricOverlay(L.MediaWatcher())
    ov._hovered = False
    ov.song = {"title": "t", "artist": "a", "duration": 60.0}
    ov.duration = 60.0
    ov.status = "PLAYING"
    ov.anim_style = "slide"
    ov.glow = True
    ov.lines = [[0.0, "A"], [10.0, "B"], [20.0, "C"]]
    ov.words = {}
    ov._trans_map = {}
    ov._roma_map = {}

    # 即使旧配置/系统要求减少动画，也保持入场补间（动效常开）
    ov.theme_manager.set_reduce_motion(True)
    assert ov._reduce_motion() is False
    ov.cur_idx = -1
    ov._line_t = 0.0
    ov.anchor_pos = 1.0
    ov.anchor_ts = _t.monotonic()
    ov._on_frame()
    assert ov._line_anim.state() == L.QVariantAnimation.Running, "动效常开时该起入场动画"

    ov.theme_manager.set_reduce_motion(False)
    assert ov._reduce_motion() is False
    ov.cur_idx = -1
    ov._line_t = 0.0
    ov.anchor_pos = 1.0
    ov.anchor_ts = _t.monotonic()
    ov._on_frame()
    assert ov._line_anim.state() == L.QVariantAnimation.Running, "正常时该起入场动画"
check("motion always on", motion_always_on)
print("[16h] 进度跳转要回读确认（SMTC 会谎报成功）")
def seek_verify():
    """实测 QQ 音乐：try_change_playback_position_async 返回 True，位置却按原速
    继续推进。旧实现无条件把锚点挪到目标 → 歌词错位直到下次校准。"""
    F = L.seek_took_effect
    # 真实场景：目标 96.9，回读 87.8（只是正常播放推进），必须判为没跳
    assert F(87.8, 96.9) is False
    # 真的跳到了目标附近
    assert F(97.2, 96.9) is True
    assert F(99.9, 96.9) is True          # 恰好 3.0s 容差
    assert F(100.0, 96.9) is False        # 3.1s 超出
    assert F(None, 96.9) is False
check("seek verify", seek_verify)
print("[17] 播放进度锚点连续性（切主题/跳变不抖、不丢同步）")
def anchor_continuity():
    import time as _t
    ov.status = "PLAYING"
    ov.anchor_pos = 10.0
    ov.anchor_ts = _t.monotonic() - 5.0
    ov._last_tick_pos = None
    # 首次 tick：应建立锚点
    ov._apply_tick(15.0, 200.0, "PLAYING")
    assert abs(ov._current_pos() - 15.0) < 0.6, ov._current_pos()
    # 主站抖 0.3s：应被忽略（不重置），歌词/进度继续用本地外推
    ov._apply_tick(15.3, 200.0, "PLAYING")
    assert abs(ov._current_pos() - 15.0) < 0.6, ov._current_pos()
    # 明显跳变（切歌/快进）：应重新锚定
    ov._apply_tick(40.0, 200.0, "PLAYING")
    assert abs(ov._current_pos() - 40.0) < 0.6, ov._current_pos()
    # 暂停：位置冻结
    ov._apply_tick(50.0, 200.0, "PAUSED")
    assert abs(ov._current_pos() - 50.0) < 0.001, ov._current_pos()
check("anchor continuity", anchor_continuity)
print("[17b] 上报冻结免疫：播放器 pos 不动而音乐在放，外推不得被反复拽回")
def frozen_report():
    import time as _t
    ov.status = "PLAYING"
    ov._last_tick_pos = None
    ov._apply_tick(100.0, 200.0, "PLAYING")      # 建立锚点
    # 把锚点拨回 4s 前：外推已在 104，而播放器上报仍冻结在 100
    ov.anchor_ts = _t.monotonic() - 4.0
    for _ in range(3):
        ov._apply_tick(100.0, 200.0, "PLAYING")
    cur = ov._current_pos()
    assert abs(cur - 104.0) < 1.0, "冻结上报期间被拽回: pos=%s" % cur
    # 上报恢复（跟到当前真实位置附近）：应正常跟随
    ov._apply_tick(104.2, 200.0, "PLAYING")
    assert abs(ov._current_pos() - 104.2) < 1.2, ov._current_pos()
    # 大幅回退（拖回 30s）：仍应跟随
    ov._apply_tick(74.0, 200.0, "PLAYING")
    assert abs(ov._current_pos() - 74.0) < 1.2, ov._current_pos()
check("frozen report immunity", frozen_report)
print("[17b2] 歌词页滚动：方向 / 范围 / 点选定位 / 平滑（2026-11-28）")
def lyric_scroll_model():
    import lyrics_view as V
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    def make(n=20, immersive=False):
        c = V.LyricsCanvas(lambda s: s)
        c.resize(600, 400)
        c.set_content_rect(0, 0, 600, 400)
        c.set_immersive(immersive)
        c.set_lyrics([(i * 3.0, "line %d" % i) for i in range(n)], {})
        c.set_playback(0.0, 0, True)
        return c

    def wheel(c, angle=120, pixels=0):
        c.wheelEvent(QWheelEvent(
            QPointF(100, 100), QPointF(100, 100), QPoint(0, 0), QPoint(0, angle),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

    def wheel_px(c, pixels):
        c.wheelEvent(QWheelEvent(
            QPointF(100, 100), QPointF(100, 100), QPoint(0, pixels), QPoint(0, 0),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

    # 1) 方向：向上滚 → 看过去（行号变小）；向下滚 → 看未来
    c = make()
    c.set_playback(30.0, 10, True)
    c._focus = c._focus_target = 10.0
    wheel(c, angle=120)
    assert c._focus_target < 10.0, "向上滚没有回到过去: %s" % c._focus_target
    c2 = make()
    c2.set_playback(30.0, 10, True)
    c2._focus = c2._focus_target = 10.0
    wheel(c2, angle=-120)
    assert c2._focus_target > 10.0, "向下滚没有看到未来: %s" % c2._focus_target

    # 2) 触控板只给 pixelDelta 时也要能滚（旧代码只看 angleDelta）
    c3 = make()
    before = c3._focus_target
    wheel_px(c3, -40)
    assert c3._focus_target != before, "pixelDelta 被忽略，触控板滚不动"

    # 3) 范围夹取：滚到头尾都不许滚进空白
    c4 = make(n=5)
    for _ in range(30):
        wheel(c4, angle=120)
    lo, hi = c4._focus_limits()
    assert lo - 1e-6 <= c4._focus_target <= hi + 1e-6, \
        "滚过头: %s 不在 [%s, %s]" % (c4._focus_target, lo, hi)
    for _ in range(30):
        wheel(c4, angle=-120)
    assert lo - 1e-6 <= c4._focus_target <= hi + 1e-6, \
        "滚过头: %s 不在 [%s, %s]" % (c4._focus_target, lo, hi)

    # 4) 点选定位必须与绘制几何一致（含手动滚动后、沉浸模式）
    c5 = make(n=20)
    c5.set_playback(30.0, 10, True)
    c5._focus = c5._focus_target = 10.0
    anchor_y = c5._anchor_effective(c5._focus, 400.0)
    assert c5._index_at(anchor_y, 400.0) == 10, c5._index_at(anchor_y, 400.0)
    assert c5._index_at(anchor_y + 3 * c5._line_h, 400.0) == 13
    c5._focus = c5._focus_target = 4.0
    anchor5 = c5._anchor_effective(c5._focus, 400.0)
    assert c5._index_at(anchor5, 400.0) == 4, "手动滚动后点选定位错行"

    c6 = make(n=20, immersive=True)
    c6.set_playback(30.0, 7, True)
    c6._focus = c6._focus_target = 7.0
    anchor6 = c6._anchor_effective(c6._focus, 400.0)
    assert abs(400.0 * c6._anchor_ratio() - 400.0 * 0.42) < 1e-9
    assert c6._index_at(anchor6, 400.0) == 7, c6._index_at(anchor6, 400.0)

    # 5) 平滑：换行是渐进的，单帧位移有上限（不许瞬移）
    c7 = make(n=20)
    c7.set_playback(3.0, 5, True)
    c7._focus = c7._focus_target = 5.0
    c7.set_playback(6.0, 6, True)
    prev = c7._focus
    steps = []
    for _ in range(120):
        c7._anim_tick(dt=0.016)
        steps.append(abs(c7._focus - prev))
        prev = c7._focus
    assert max(steps) < 0.5, "换行是整格硬跳: %s" % max(steps)
    assert abs(c7._focus - 6.0) < 0.05, c7._focus

    # 6) 停手后自动回到当前句
    c8 = make(n=20)
    c8.set_playback(30.0, 10, True)
    c8._focus = c8._focus_target = 10.0
    wheel(c8, angle=120)
    assert c8._follow is False, "滚动后没有脱离跟随"
    c8._last_input_t = time.monotonic() - 10.0
    for _ in range(200):
        c8._anim_tick(dt=0.016)
    assert c8._follow is True, "停手后没有回到跟随"
    assert abs(c8._focus - 10.0) < 0.1, c8._focus

    # 7) 动效常开：set_reduce_motion 为兼容空实现，不改变滚动弹簧模型
    c9 = make(n=20)
    c9.set_reduce_motion(True)
    assert c9._reduce_motion is False
check("lyric scroll model", lyric_scroll_model)
print("[17c] _live_pos 只补 SMTC 快照年龄：新鲜快照外推、陈旧/异常时间戳直传")
def live_pos_snapshot_age():
    import datetime as _dt
    now = 1_700_000_000.0
    fresh = _dt.datetime.fromtimestamp(now - 0.3, tz=_dt.timezone.utc)
    stale = _dt.datetime.fromtimestamp(now - 12.0, tz=_dt.timezone.utc)
    # QQ 音乐每 ~100ms 才刷新 position，而 last_updated_time 在刷新间隙最多
    # 陈旧 ~0.32s；补上这段，歌词才不会在每个刷新周期末尾慢半拍。
    p = L._live_pos(100.0, fresh, "PLAYING", now=now)
    assert abs(p - 100.3) < 1e-6, p
    # 时间戳陈旧 12s 的播放器（旧版重复计数的根因）必须直传，不能整体带快。
    assert L._live_pos(100.0, stale, "PLAYING", now=now) == 100.0
    # 暂停 / 停止时 position 是锁死值，补年龄会凭空前进。
    assert L._live_pos(100.0, fresh, "PAUSED", now=now) == 100.0
    assert L._live_pos(100.0, fresh, "STOPPED", now=now) == 100.0
    # 异常时间戳、FILETIME=0、未来时间都不能外推。
    for lu in (
        object(),
        0,
        (now + 30.0 + 11644473600.0) * 10_000_000.0,
    ):
        assert L._live_pos(100.0, lu, "PLAYING", now=now) == 100.0, lu
    # FILETIME 数值的正常路径也要能解析。
    filetime = (now - 0.2 + 11644473600.0) * 10_000_000.0
    p = L._live_pos(100.0, filetime, "PLAYING", now=now)
    assert abs(p - 100.2) < 1e-6, p
check("live pos snapshot age", live_pos_snapshot_age)
print("[17c2] 采集轮询粒度：播放中必须远快于换行间隔，暂停保持低频")
def poll_cadence():
    assert L.MediaWatcher._poll_interval("PLAYING") <= 0.15
    assert L.MediaWatcher._poll_interval("PAUSED") >= 0.5
    assert L.MediaWatcher._poll_interval("STOPPED") >= 0.5
    assert L.MediaWatcher._poll_interval("CLOSED") >= 0.5
    assert ov._line_anim.duration() <= 220
check("poll cadence", poll_cadence)

print("[17c3] SMTC 僵死桥接：本轮状态必须保留 PLAYING，不能被二次读取覆盖")
def zombie_status_precedence():
    assert L._smtc_zombie_bridge("PAUSED", True, True, True, 2)
    assert L._smtc_zombie_bridge("STOPPED", True, False, True, 2)
    assert not L._smtc_zombie_bridge("PAUSED", True, True, True, 1)
    assert not L._smtc_zombie_bridge("PAUSED", False, True, True, 2)
    assert L._effective_tick_status("PAUSED", True) == "PLAYING"
    assert L._effective_tick_status("STOPPED", True) == "PLAYING"
    assert L._effective_tick_status("PAUSED", False) == "PAUSED"
    assert L._effective_tick_status("PLAYING", False) == "PLAYING"
check("zombie status precedence", zombie_status_precedence)

print("[17c3b] 反向桥接：SMTC 报 PLAYING 但实际已停 ⇒ 判定真暂停（2026-11-28）")
def stuck_playing_bridge():
    # 真暂停：位置停住够久 + 音频确认无声 + 连续两拍成立
    assert L._stuck_playing_bridge("PLAYING", 3.0, True, 2)
    # 位置还在推进 ⇒ 绝不改判（正常播放）
    assert not L._stuck_playing_bridge("PLAYING", 0.0, True, 5)
    # 冻结时间不够 ⇒ 不改判
    assert not L._stuck_playing_bridge("PLAYING", 1.0, True, 5)
    # 设备有声音 ⇒ 不改判（那是 SMTC 僵死，交给正向桥接）
    assert not L._stuck_playing_bridge("PLAYING", 9.0, False, 5)
    # streak 防抖
    assert not L._stuck_playing_bridge("PLAYING", 9.0, True, 1)
    # 已经不是 PLAYING ⇒ 不适用
    assert not L._stuck_playing_bridge("PAUSED", 9.0, True, 5)
check("stuck playing reverse bridge", stuck_playing_bridge)

print("[17c3c] is_process_silent：只在拿到肯定证据时才判静音")
def process_silent_probe():
    import threading as _th
    import time as _t
    p = L._AudioProbe.__new__(L._AudioProbe)
    p._lock = _th.Lock()
    p._table = {}
    p._levels = {}
    p._stamp = 0.0
    p._peak = -1.0
    p._peak_stamp = 0.0
    p._interval = 1.0
    # 空表 = 探针不可用 ⇒ 拿不到证据不等于没声音
    assert p.is_process_silent("QQMusic.exe") is False
    p._table = {"qqmusic.exe": True}
    p._stamp = _t.monotonic()
    p._peak = 0.3
    p._peak_stamp = _t.monotonic()
    assert p.is_process_silent("QQMusic.exe") is False      # 在出声
    # 该进程自己的会话电平为 0 ⇒ 确定静音（即使设备被别的播放器撑着）
    p._levels = {"qqmusic.exe": 0.0}
    assert p.is_process_silent("QQMusic.exe") is True
    p._levels = {"qqmusic.exe": 0.3}
    assert p.is_process_silent("QQMusic.exe") is False
    # is_active 同理：会话 ACTIVE 但自己电平为 0 → 不算在出声（设备电平不算数）
    p._table = {"qqmusic.exe": True}
    p._levels = {"qqmusic.exe": 0.0}
    p._peak = 0.3
    assert p.is_active("QQMusic.exe") is False
    p._levels = {"qqmusic.exe": 0.3}
    assert p.is_active("QQMusic.exe") is True
    p._levels = {}
    p._peak = 0.0
    assert p.is_process_silent("QQMusic.exe") is True       # 设备静音
    p._peak = 0.3
    p._table = {"qqmusic.exe": False}
    assert p.is_process_silent("QQMusic.exe") is True       # 会话非 ACTIVE
check("process silence evidence", process_silent_probe)

print("[17c3d] 反向桥接端到端：暂停后歌词必须真冻结，且不得误伤正常播放")
def stuck_playing_e2e():
    class _FakeAudio:
        def __init__(self, silent):
            self.silent = silent

        def is_active(self, aumid):
            return not self.silent

        def is_process_silent(self, aumid):
            return self.silent

        def active_processes(self):
            return {}

        def device_peak(self):
            return 0.0 if self.silent else 0.3

    def simulate(positions, silent, step=0.12):
        """按 watcher 那一拍的真实顺序跑一遍，返回每拍下发的 status。"""
        w = L.MediaWatcher.__new__(L.MediaWatcher)
        w._audio = _FakeAudio(silent)
        w._stuck_streak = 0
        w._last_raw_pos = None
        w._pos_frozen_since = 0.0
        w._stuck_logged = False
        out = []
        clock = 0.0
        for raw_pos in positions:
            clock += step
            if (w._last_raw_pos is None
                    or abs(raw_pos - w._last_raw_pos) > 0.05):
                w._last_raw_pos = raw_pos
                w._pos_frozen_since = 0.0
                frozen_for = 0.0
            else:
                if not w._pos_frozen_since:
                    w._pos_frozen_since = clock
                frozen_for = clock - w._pos_frozen_since
            if frozen_for >= L.STUCK_PLAYING_SECONDS:
                w._stuck_streak += 1
            else:
                w._stuck_streak = 0
            status = "PLAYING"
            silent_evidence = False
            if (frozen_for >= L.STUCK_PLAYING_SECONDS
                    and w._stuck_streak >= 2):
                silent_evidence = w._audio.is_process_silent("QQMusic.exe")
            if L._stuck_playing_bridge("PLAYING", frozen_for, silent_evidence,
                                       w._stuck_streak):
                status = "PAUSED"
            out.append(status)
        return out

    # 用户按暂停：位置停住 + 音频无声 ⇒ 几秒内改判 PAUSED
    res = simulate([100.0, 100.5, 101.0] + [101.0] * 200, silent=True)
    assert "PAUSED" in res, "暂停后没有改判成 PAUSED"
    elapsed = (res.index("PAUSED") + 1) * 0.12
    assert elapsed <= 4.0, "暂停后 %.1fs 才冻结，太慢" % elapsed

    # 正常播放：位置持续推进 ⇒ 全程 PLAYING，绝不误判
    res = simulate([100.0 + i * 0.12 for i in range(200)], silent=False)
    assert all(s == "PLAYING" for s in res), "正常播放被误判成暂停"

    # SMTC 僵死：位置停住但音频有声 ⇒ 反向桥接不得改判（交给正向桥接）
    res = simulate([100.0] * 200, silent=False)
    assert all(s == "PLAYING" for s in res), "僵死场景被反向桥接误改判"
check("stuck playing end-to-end", stuck_playing_e2e)

print("[17c4] QQ 音乐进度校准：解析 / 选值 / 保护期")
def qq_calib_parsing():
    # mm:ss 严格解析：小时制、空串、乱码一律不认
    assert L._parse_mmss(" 03:59") == 239.0
    assert L._parse_mmss("04:51") == 291.0
    assert L._parse_mmss(" 00:00") == 0.0
    assert L._parse_mmss("1:02:03") is None
    assert L._parse_mmss("") is None
    assert L._parse_mmss("abc") is None
    assert L._parse_mmss(" 03:7") is None
check("qq calib parse", qq_calib_parsing)

def qq_calib_pick():
    # 正常播放：唯一在动的是当前进度，静止的最大值是总时长
    assert L._qq_progress_from_ticks([(239.0, 240.0), (291.0, 291.0)]) == (240.0, 291.0)
    # 暂停：两次都不动，靠 SMTC 已确认的总时长区分
    assert L._qq_progress_from_ticks([(59.0, 59.0), (260.0, 260.0)], 260.3) == (59.0, 260.0)
    # 暂停且没有总时长参照：宁可放弃也不猜
    assert L._qq_progress_from_ticks([(59.0, 59.0), (260.0, 260.0)], 0.0) is None
    # 两个值同时在动（换歌 / 页面动画）：放弃
    assert L._qq_progress_from_ticks([(59.0, 60.0), (60.0, 61.0)]) is None
    # 当前进度大于总时长 = 读错
    assert L._qq_progress_from_ticks([(300.0, 301.0), (260.0, 260.0)]) is None
    # 0:00 不当作进度（还没开始放，校准没有意义）
    assert L._qq_progress_from_ticks([(0.0, 0.0), (260.0, 260.0)], 260.0) == (0.0, 260.0)
check("qq calib pick", qq_calib_pick)

def qq_calib_flip_refine():
    import time as _t
    # 假播放器：每 0.25s 翻一次秒数，模拟 QQ 音乐 1 秒粒度的进度文本
    state = {"v": 59.0, "t0": _t.monotonic()}

    def reader():
        v = 59.0 + (_t.monotonic() - state["t0"]) / 0.25
        return float(int(v))

    pos, anchor = L._qq_refine_flip(59.0, reader, _t.monotonic() + 1.0,
                                    poll=0.02)
    # 翻牌后位置必须 ≥60，且锚点时刻是「刚翻牌」而非一开始
    assert pos >= 60.0, pos
    assert anchor > state["t0"] + 0.15, anchor - state["t0"]
    # 永远读不到翻牌 → 退回中点估计，不能卡死
    pos2, _a2 = L._qq_refine_flip(10.0, lambda: 10.0, _t.monotonic() + 0.15,
                                  poll=0.02)
    assert pos2 == 10.5, pos2
check("qq calib flip refine", qq_calib_flip_refine)

def qq_calib_guard():
    # SMTC 仍报校准时的旧快照 → 一律视为僵死，必须忽略
    assert L._calib_is_stale_snapshot(100.0, 100.0)
    assert L._calib_is_stale_snapshot(100.05, 100.0)
    # 值变了（SMTC 恢复 / seek / 切歌）→ 立刻交回原链路
    assert not L._calib_is_stale_snapshot(100.4, 100.0)
    assert not L._calib_is_stale_snapshot(30.0, 100.0)
    # 从未校准 → 永不拦截
    assert not L._calib_is_stale_snapshot(100.0, None)
check("qq calib guard", qq_calib_guard)

def qq_calib_apply_and_guard():
    import time as _t
    ov.status = "PLAYING"
    ov.duration = 260.0
    ov._last_tick_pos = 100.0
    ov.anchor_pos = 100.0
    ov.anchor_ts = _t.monotonic()
    # 模拟用户校准到 140s
    ov._apply_calibration(140.0)
    assert abs(ov._current_pos() - 140.0) < 0.2, ov._current_pos()
    assert ov._calib_smtc_pos == 100.0
    # 僵死的 SMTC 仍报 100（比校准值靠后 40s、且值没变）：
    # 冻结分支会先命中并 return，锚点必须留在 140 附近
    ov.anchor_ts = _t.monotonic() - 3.0
    ov._apply_tick(100.0, 260.0, "PLAYING")
    assert ov._current_pos() > 135.0, ov._current_pos()
    # SMTC 报出比校准值更靠前的僵死值（180、值也没变）：保护期拦住硬对齐
    ov._last_tick_pos = 100.0
    ov.anchor_ts = _t.monotonic() - 1.0
    ov._apply_tick(100.0, 260.0, "PLAYING")
    assert ov._current_pos() < 150.0, ov._current_pos()
    # 真实 seek（值在变）不受保护期影响
    ov._apply_tick(30.0, 260.0, "PLAYING")
    assert abs(ov._current_pos() - 30.0) < 1.0, ov._current_pos()
    # 值变过一次后旧快照判定必须永久作废（哪怕以后又回到同一个数）
    assert ov._calib_smtc_pos is None
    # 暂停时校准，SMTC 仍停在旧值：锚点必须保留校准值
    ov.status = "PAUSED"
    ov._last_tick_pos = 30.0
    ov._apply_calibration(90.0)
    ov._apply_tick(30.0, 260.0, "PAUSED")
    assert abs(ov._current_pos() - 90.0) < 1.0, ov._current_pos()
    # 旧快照没有时限：10 分钟后 SMTC 仍卡在 30，也不能把校准值拽回去
    ov.anchor_ts = _t.monotonic() - 600.0
    ov._apply_tick(30.0, 260.0, "PAUSED")
    assert abs(ov._current_pos() - 90.0) < 1.0, ov._current_pos()
check("qq calib apply + guard", qq_calib_apply_and_guard)

def qq_calib_rejects_mismatch():
    import time as _t
    ov.song = {"title": "A", "artist": "B", "cover": None}
    ov.status = "PLAYING"
    ov.duration = 260.0
    ov.anchor_pos = 40.0
    ov.anchor_ts = _t.monotonic()
    ov._last_tick_pos = 40.0
    # 探针读到另一首（总时长差很多）：必须拒绝，锚点不动
    ov._on_probe_done({"ok": True, "pos": 12.0, "duration": 190.0,
                       "at": _t.monotonic(), "expected": ("A", "B")})
    assert abs(ov._current_pos() - 40.0) < 0.5, ov._current_pos()
    # 采样期间切歌：同样拒绝
    ov._on_probe_done({"ok": True, "pos": 200.0, "duration": 260.0,
                       "at": _t.monotonic(), "expected": ("X", "Y")})
    assert abs(ov._current_pos() - 40.0) < 0.5, ov._current_pos()
check("qq calib rejects mismatch", qq_calib_rejects_mismatch)

def qq_probe_gate():
    import time as _t
    p = L._QQMusicProbe()
    L._QQMusicProbe.GATE_STALE = 60.0
    L._QQMusicProbe._gate_owner = None
    # 本机正开着 QQ 音乐：给合法时长，避免探针在几毫秒内直接以 no-duration
    # 结束（那样测不到「超时后线程仍在跑」的令牌接管逻辑）。
    _run = p._run
    p._run = lambda *_a, **_k: (_t.sleep(1.2),
                               {"ok": False, "reason": "timeout"})[1]
    # 超时后线程仍在跑：第二次必须立刻返回 busy，不叠第二个 COM 公寓
    first = p.read(timeout=0.02)
    second = p.read(timeout=0.02)
    assert first.get("reason") == "timeout", first
    assert second.get("reason") == "busy", second
    # 线程卡死超过阈值后允许接管，功能不会被永久废掉
    L._QQMusicProbe._gate_ts = _t.monotonic() - 61.0
    third = p.read(timeout=0.02)
    assert third.get("reason") == "timeout", third
    # 收尾
    p._run = _run
    _t.sleep(1.3)
    L._QQMusicProbe._gate_owner = None
    L._QQMusicProbe.GATE_STALE = 20.0
check("qq probe gate", qq_probe_gate)

def qq_bar_ratio():
    """刷歌页没有时间文本：合成左黑右浅的进度条，比例必须准确。"""
    w, h = 240, 20
    buf = bytearray(w * h * 4)

    def put(x, y, rgb):
        i = (y * w + x) * 4
        buf[i], buf[i + 1], buf[i + 2], buf[i + 3] = (
            rgb[2], rgb[1], rgb[0], 255)

    for y in range(h):
        for x in range(w):
            put(x, y, (20, 20, 20) if x < 120 else (240, 240, 240))
    got = L._qq_bar_ratio(bytes(buf), w, h, (0, 0, w, h), 0, 0)
    assert got and abs(got[0] - 0.5) < 0.02, got
    # 低对比度：左右都是深灰，不能当进度条
    for y in range(h):
        for x in range(w):
            put(x, y, (30, 30, 30) if x < 120 else (48, 48, 48))
    assert L._qq_bar_ratio(bytes(buf), w, h, (0, 0, w, h), 0, 0) is None
    # 纯水平渐变：有明暗差但没有锐利填充边界，必须拒绝
    for y in range(h):
        for x in range(w):
            v = int(255 * x / (w - 1))
            put(x, y, (v, v, v))
    assert L._qq_bar_ratio(bytes(buf), w, h, (0, 0, w, h), 0, 0) is None
check("qq bar ratio", qq_bar_ratio)

def qq_bar_candidate():
    """候选矩形：只认窗口下半部的宽矮条，外层容器与搜索框排除。"""
    win = (100, 50, 1000, 800)
    rects = [
        (100, 50, 1000, 800),       # 整页容器
        (200, 120, 700, 40),        # 顶部搜索框
        (150, 800, 900, 40),        # 进度条外层
        (160, 802, 880, 36),        # 进度条内层轨道
        (120, 900, 900, 30),        # 超出窗口底部
    ]
    got = L._qq_bar_candidate(rects, win)
    assert got == (160, 802, 880, 36), got
    assert L._qq_bar_candidate([], win) is None
check("qq bar candidate", qq_bar_candidate)

def qq_bar_position():
    """两次比例换算进度：静止、无时长、越界都不许校准。"""
    assert L._qq_bar_position(0.25, 0.30, 200.0) == 60.0
    assert L._qq_bar_position(0.25, 0.25, 200.0) is None
    assert L._qq_bar_position(0.25, None, 200.0) is None
    assert L._qq_bar_position(0.25, 0.30, 0.0) is None
    assert L._qq_bar_position(1.0, 1.0, 200.0) is None
    assert abs(L._qq_bar_position(0.25, None, 200.0, False) - 50.0) < 0.01
check("qq bar position", qq_bar_position)

def qq_bar_rate():
    """倍速只接受正常范围：0.65s 走 1.3s≈2x，走太快/倒退/零间隔都拒绝。"""
    assert abs(L._qq_rate_from_ratios(0.25, 0.26, 0.65, 65.0) - 1.0) < 0.01
    assert L._qq_rate_from_ratios(0.25, 0.30, 0.1, 65.0) is None
    assert L._qq_rate_from_ratios(0.26, 0.25, 0.65, 65.0) is None
    assert L._qq_rate_from_ratios(0.25, 0.30, 0.0, 65.0) is None
check("qq bar rate", qq_bar_rate)

def qq_calib_menu_entries():
    """托盘菜单与右键菜单都必须有手动校准入口（否则功能等于不存在）。"""
    def texts(menu, depth=0):
        out = []
        for a in menu.actions():
            if a.menu() is not None and depth < 4:
                out.extend(texts(a.menu(), depth + 1))
            elif a.text():
                out.append(a.text())
        return out
    tray = texts(ov.tray.contextMenu())
    assert any("按播放器界面校准进度" in t for t in tray), tray
    ctx = texts(ov._build_context_menu())
    assert any("按播放器界面校准进度" in t for t in ctx), ctx
    # 面板头部也要紧挨「重新获取歌词」给一个入口
    p = _settings_panel(ov)
    assert p is not None and hasattr(p, "b_calib"), "设置面板缺少校准按钮"
    assert p.b_calib.text() == "校准进度", p.b_calib.text()

    # 「紧挨着重新获取歌词」不是文案承诺，必须由布局顺序保证
    def top_actions(menu):
        return [a for a in menu.actions() if a.menu() is None and a.text()]

    def assert_adjacent(menu, label):
        acts = top_actions(menu)
        ref = next(i for i, a in enumerate(acts) if a.text() == "重新获取歌词")
        cal = next(i for i, a in enumerate(acts) if "按播放器界面校准进度" in a.text())
        assert cal == ref + 1, "%s 里校准项没有紧挨重新获取：%s" % (
            label, [a.text() for a in acts])

    assert_adjacent(ov.tray.contextMenu(), "托盘菜单")
    assert_adjacent(ov._build_context_menu(), "右键菜单")
    # 头部控制条：b_calib 与 b_refetch 必须在同一个水平布局里且相邻
    from PySide6.QtWidgets import QHBoxLayout

    def find_hbox(layout):
        for i in range(layout.count()):
            item = layout.itemAt(i)
            sub = item.layout()
            if sub is None:
                continue
            if isinstance(sub, QHBoxLayout):
                a, b = sub.indexOf(p.b_calib), sub.indexOf(p.b_refetch)
                if a >= 0 and b >= 0:
                    return a, b
            found = find_hbox(sub)
            if found:
                return found
        return None

    # v3 布局：校准 / 重新获取属于「歌词同步」卡片的首行，不再要求同处一个水平布局；
    # 这里断言两者仍在同一张卡片里（同一行控件区），避免重构后把按钮丢到别的分区。
    def enclosing_card(w):
        while w is not None:
            if w.objectName() == "card":
                return w
            w = w.parentWidget()
        return None

    card = enclosing_card(p.b_refetch)
    assert card is not None and card is enclosing_card(p.b_calib), \
        "设置面板歌词同步卡片没有同时容纳校准与重新获取"
check("qq calib menu entries", qq_calib_menu_entries)

def qq_calib_action_wiring():
    """菜单项必须真的能被触发。

    回归点：QAction.triggered 会带一个 checked 参数，直接连无参方法会在 PySide
    里抛 TypeError 并被吞掉 —— 表现就是「菜单点下去毫无反应」，但只断言菜单
    文本的测试仍会全部通过。这里直接 emit 信号，验证回调真的跑起来。
    """
    hits = []
    real = ov._calibrate_from_qq
    ov._calibrate_from_qq = lambda: hits.append(1)
    try:
        def collect(menu, depth=0):
            out = []
            for a in menu.actions():
                if a.menu() is not None and depth < 4:
                    out.extend(collect(a.menu(), depth + 1))
                elif "按播放器界面校准进度" in a.text():
                    out.append(a)
            return out
        ov._build_tray()
        tray_actions = collect(ov.tray.contextMenu())
        assert tray_actions, "托盘菜单缺少校准项"
        tray_actions[0].trigger()                  # 与真实点击同一条路径
        ctx_actions = collect(ov._build_context_menu())
        assert ctx_actions, "右键菜单缺少校准项"
        ctx_actions[0].trigger()
        assert len(hits) == 2, hits
    finally:
        ov._calibrate_from_qq = real
        ov._build_tray()
check("qq calib action wiring", qq_calib_action_wiring)

def qq_calib_dialog_content():
    """确认框必须把「QQ 值 / 当前值 / 偏差方向 / 总长」都写清楚。"""
    from PySide6.QtWidgets import QMessageBox
    box = ov._build_calib_dialog(59.5, 260.0, 39.1, 20.4)
    text = box.text() + " " + box.informativeText()
    assert "0:59" in text, text
    assert "0:39" in text, text
    assert "偏慢" in text, text
    assert "4:20" in text, text
    assert box.button(QMessageBox.Ok).text() == "校准"
    assert box.button(QMessageBox.Cancel).text() == "取消"
    box.deleteLater()
    # 方向相反时文案要反过来
    box2 = ov._build_calib_dialog(10.0, 0.0, 30.0, -20.0)
    assert "偏快" in box2.informativeText(), box2.informativeText()
    box2.deleteLater()
check("qq calib dialog content", qq_calib_dialog_content)

print("[17d] 幽灵会话规避：_lut_age 与 _pick_session 新鲜度排序")
def ghost_session_pick():
    import datetime as _dt
    z = _dt.timezone.utc
    # 三个假会话：幽灵(PAUSED+极旧)、真在放(PLAYING+新鲜)、同 stale
    ghost = _FakeSess("QQMusic.exe", "PAUSED", 10.0, stale=999.0)
    real = _FakeSess("QQMusic.exe", "PLAYING", 120.0, stale=0.2)
    stale2 = _FakeSess("cloudmusic.exe", "PLAYING", 5.0, stale=50.0)
    mgr = _FakeMgr([ghost, real, stale2])
    chosen = L.MediaWatcher._pick_session(mgr, "")
    assert chosen.src == "QQMusic.exe" and chosen.age == 0.2, (chosen.src, chosen.age)
    # 只有一个幽灵 PAUSED：没有任何可用会话，应返回 None 进入就绪态
    only = _FakeSess("QQMusic.exe", "PAUSED", 200.0, stale=1234.0)
    mgr2 = _FakeMgr([only])
    c2 = L.MediaWatcher._pick_session(mgr2, "")
    assert c2 is None
    # 2026-11-22 实测：Edge 关闭播放页后留下自称 PLAYING、position=0、
    # 时间轴陈旧 50 分钟的幽灵会话。它绝不能压过刚恢复的 QQ 音乐。
    edge_ghost = _FakeSess("MSEdge", "PLAYING", 0.0, stale=3000.0)
    qq_paused = _FakeSess("QQMusic.exe", "PAUSED", 158.0, stale=10.0)
    mgr3 = _FakeMgr([edge_ghost, qq_paused])
    c3 = L.MediaWatcher._pick_session(mgr3, "")
    assert c3.src == "QQMusic.exe", c3.src
    # 只剩 Edge 幽灵时同样必须返回 None，不能显示 0.0s 的占位卡
    assert L.MediaWatcher._pick_session(_FakeMgr([edge_ghost]), "") is None
    # 当前挂着的会话在换歌瞬间 LUT 仍是旧值（>90s）：不能因此判空清掉它，
    # 否则下一拍接回来就是「复位歌词与基准」的一轮闪。
    cur_stale = _FakeSess("electron.exe", "PLAYING", 0.1, stale=120.0)
    assert L.MediaWatcher._pick_session(
        _FakeMgr([cur_stale]), "electron.exe") is cur_stale
    # 陌生会话同样的陈旧度（不是当前挂着的）→ 仍按幽灵处理
    assert L.MediaWatcher._pick_session(_FakeMgr([cur_stale]), "") is None
check("ghost session pick", ghost_session_pick)
print("[17d2] 同一 AUMID 多会话：会话对象粘性，不许每拍换台")
def same_aumid_preferred_session():
    # 2026-12-14 12:23 真机：两个「醉里音乐」实例，SMTC 两条会话都叫
    # electron.exe（《七里香》123s /《我怀念的》47s）。旧逻辑每拍按新鲜度
    # 重排，位置在 123/47 之间来回跳，歌词反复重锚。
    a = _FakeSess("electron.exe", "PLAYING", 123.0, stale=0.9)
    b = _FakeSess("electron.exe", "PLAYING", 47.0, stale=0.1)   # 更「新鲜」
    mgr = _FakeMgr([a, b])
    # 没有粘性时会被新鲜度带回 b —— 这正是病根
    assert L.MediaWatcher._pick_session(mgr, "electron.exe") is b
    # 上一拍挂的是 a：即便 b 更新鲜，也必须继续跟 a
    assert L.MediaWatcher._pick_session(mgr, "electron.exe", preferred=a) is a
    # 反过来同理
    assert L.MediaWatcher._pick_session(mgr, "electron.exe", preferred=b) is b
    # a 暂停、b 在播 → 让位给在播的 b
    a_paused = _FakeSess("electron.exe", "PAUSED", 123.0, stale=4.0)
    mgr2 = _FakeMgr([a_paused, b])
    assert L.MediaWatcher._pick_session(mgr2, "electron.exe",
                                        preferred=a_paused) is b
    # a 是陈旧幽灵、b 在播 → 也不许粘在幽灵上
    a_ghost = _FakeSess("electron.exe", "PAUSED", 0.0, stale=999.0)
    mgr3 = _FakeMgr([a_ghost, b])
    got = L.MediaWatcher._pick_session(mgr3, "electron.exe", preferred=a_ghost)
    assert got is b, got
check("same-aumid preferred session", same_aumid_preferred_session)
print("[17d3] 位置连续性：另一条会话每秒换歌、位置永远 0~3s，不许顶掉正在前进的那条")
def expect_pos_continuity():
    # 2026-12-14 22:51 实测（探针直读 SMTC）：醉里音乐两个窗口，一条稳定放
    # 《晴天》3.6→5.3→7.2…，另一条每秒换一首（搁浅 3.6→简单爱 1.0→富士山下 0.0
    # →晴天 0.4）。后者时间线永远最新鲜，按打分每拍都赢 → 界面一秒换一首歌、
    # 位置反复回 0，用户看到「播放和歌词对不上」。
    steady = _FakeSess("electron.exe", "PLAYING", 17.3, stale=0.3)
    churn = _FakeSess("electron.exe", "PLAYING", 0.5, stale=0.05)   # 更新鲜
    mgr = _FakeMgr([steady, churn])
    # 没有外推基准时维持原行为（只按新鲜度）
    assert L.MediaWatcher._pick_session(mgr, "electron.exe") is churn
    # 本机外推到 17s 左右：位置接得上的那条（steady）必须赢
    assert L.MediaWatcher._pick_session(
        mgr, "electron.exe", expect_pos=18.0) is steady
    # 播放器退回开头（真的重播 / 换歌）：没有连续候选时仍按打分走，
    # 不能因为「接不上」就卡死在上一条
    assert L.MediaWatcher._pick_session(
        mgr, "electron.exe", expect_pos=250.0) is churn
check("expect pos continuity", expect_pos_continuity)
print("[17e] 播放状态归一化：winrt 新投影 str() 是裸数字，必须认 .name")
def status_name_both_projections():
    class _NewProj:                    # py3.12 winrt-* 3.2.1：str() 给 '4'
        name = "PLAYING"
        def __str__(self):
            return "4"
    class _OldProj:                    # py3.8 winsdk：str() 给全限定名
        def __str__(self):
            return "GlobalSystemMediaTransportControlsSessionPlaybackStatus.PAUSED"
    got_new = L._status_name(_NewProj())
    got_old = L._status_name(_OldProj())
    assert got_new == "PLAYING", got_new
    assert got_old == "PAUSED", got_old
check("status name both projections", status_name_both_projections)
print("[18] 字体库国内镜像回退（主站挂 → 落镜像；全挂 → 抛错）")
def mirror_fallback():
    import io, urllib, urllib.request as _ureq, urllib.error as _uerr
    entry = {"id": "noto", "name": "测试", "mb": 0.1,
             "files": [("t.ttf", ["https://cdn.jsdelivr.net/x/t.ttf",
                                  "https://ghfast.top/https://github.com/x/t.ttf",
                                  "https://ghproxy.net/https://github.com/x/t.ttf"])]}
    dst = os.path.join(F.USER_FONT_DIR, "t.ttf")
    try:
        calls = []
        class _Resp:
            def __init__(self, d):
                self._d = d
                # 模拟 http.client.HTTPResponse.headers（.get() 接口）
                self.headers = {"Content-Length": None}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1):
                if n == -1: return self._d
                r = self._d[:n]; self._d = self._d[n:]; return r
        class _Opener:
            def __call__(self, req, timeout=90):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                calls.append(url)
                if "jsdelivr" in url:
                    raise _uerr.URLError("sim fail")
                return _Resp(b"\x00\x01")
        orig = _ureq.urlopen
        _ureq.urlopen = _Opener()
        try:
            L.download_font(entry)
        finally:
            _ureq.urlopen = orig
        assert any("ghfast.top" in c or "ghproxy" in c for c in calls), calls
        # 全部失败 → 抛 RuntimeError
        def _fail_all(*a, **k):
            raise _uerr.URLError("boom")
        _ureq.urlopen = _fail_all
        raised = False
        try:
            L.download_font(entry)
        except RuntimeError:
            raised = True
        finally:
            _ureq.urlopen = orig
        assert raised, "全部镜像失败时应抛 RuntimeError"
    finally:
        try:
            os.remove(dst)
        except OSError:
            pass
check("font mirror fallback", mirror_fallback)
print("[19] 屏保四风格渲染（粒子 / 极简 / 音浪 / 星轨，均纯黑底不烧屏）")
def saver_styles():
    ov.song = {"title": "测试歌曲", "artist": "测试歌手", "source": "qq", "cover": None}
    ov._current_text, ov._next_text = "夜色温柔", "风也温柔"
    for style in ("particle", "minimal", "bars", "orbits"):
        ov.saver_style = style
        s = L.AmbientSaver(ov)
        s.resize(640, 400)
        pm = QPixmap(640, 400); pm.fill(Qt.transparent)
        s.render(pm)
        assert pm.toImage().pixelColor(2, 2).red() < 40, (style, pm.toImage().pixelColor(2, 2).red())
        s.finish()
check("saver styles", saver_styles)
print("[19b] 屏保版式门禁：文字不被动画遮挡 / 不越安全边距 / AOD 换位行程不为 0")
def saver_layout():
    """这里只是快子集；全量巡检在 _diag_saver_layout.py（4 风格 × 7 分辨率 ×
    整个换位周期 × 两种行数 + 变异自检）。
    为什么必须有这道门禁：曾经真实漏过一次 —— 4 行版式把文字区填满，
    换位行程只剩 0.1px，换位代码在跑却一点位移都没有，防烧屏悄悄失效，
    而当时所有测试都是绿的。
    """
    ov._current_text, ov._next_text = "夜色温柔", "风也温柔"
    A = L.AmbientSaver
    period = A.ANCHOR_HOLD + A.ANCHOR_MOVE
    for style in ("particle", "minimal", "bars", "orbits"):
        ov.saver_style = style
        for (w, h) in ((1920, 1080), (1280, 960), (252, 142)):
            s = A(ov)
            s.resize(w, h)
            for t in (0.0, A.ANCHOR_HOLD + A.ANCHOR_MOVE * 0.5, period * 2):
                plan = s._plan(w, h, t)
                blk, band = plan["block"], plan["band"]
                sx, sy = w * s.SAFE_X, h * s.SAFE_Y
                assert blk.left() >= sx - 0.5 and blk.right() <= w - sx + 0.5, \
                    "%s %dx%d t=%.0f 文字横向越界 %.1f..%.1f" % (
                        style, w, h, t, blk.left(), blk.right())
                assert blk.top() >= sy - 0.5 and blk.bottom() <= h - sy + 0.5, \
                    "%s %dx%d t=%.0f 文字纵向越界 %.1f..%.1f" % (
                        style, w, h, t, blk.top(), blk.bottom())
                if band is not None:
                    ix = min(band.right(), blk.right()) - max(band.left(), blk.left())
                    iy = min(band.bottom(), blk.bottom()) - max(band.top(), blk.top())
                    assert not (ix > 0.5 and iy > 0.5), \
                        "%s %dx%d t=%.0f 文字块与动画带相交 %.0fx%.0fpx" % (
                            style, w, h, t, ix, iy)
                assert plan["travel"] > 0.05 * plan["tz"].height(), \
                    "%s %dx%d t=%.0f 换位行程仅 %.1fpx（AOD 换位等于没跑）" % (
                        style, w, h, t, plan["travel"])
                if (w, h) == (252, 142):
                    keys = [ln["key"] for ln in plan["lines"]]
                    assert "lyric" in keys, \
                        "%s 面板缩略图丢了歌词行：%s" % (style, keys)
            s.deleteLater()
check("saver layout guard", saver_layout)
print("[20] 屏保风格切换即时生效（面板实时预览 / 托盘单选同步）")
def saver_switch():
    ov.set_saver_style("particle")
    checked = [k for k, a in ov._saver_style_actions.items() if a.isChecked()]
    assert checked == ["particle"], checked
    ov._open_panel()
    p = _settings_panel(ov)
    assert hasattr(p, "saver_preview"), "面板缺少 saver_preview"
    ov.set_saver_style("bars"); p.refresh()
    pm = p.saver_preview.pixmap()
    assert pm is not None and not pm.isNull(), "切换后预览图为空"
    ov._saver_style_actions["orbits"].trigger()   # 真实走托盘 triggered 路径
    checked = [k for k, a in ov._saver_style_actions.items() if a.isChecked()]
    assert checked == ["orbits"], checked
    assert ov.saver_style == "orbits"
check("saver switch", saver_switch)
print("[21] 逐字时间轴：未覆盖的字必须在本行结束前唱完（不能只亮前几个字就跳行）")
def char_span_bounds():
    ov.lines = [[0.0, "第一句"],
                [3.0, "这是一句很长很长很长很长用于测试省略与逐字高亮的歌词"],
                [12.0, "短句"], [20.0, "末句"]]
    # 逐字数据只覆盖前 16 个字（3.0~7.0s），后面靠兜底展开
    ov.words = {1: [(3.0, 1.0, "这是一句"), (4.0, 1.0, "很长很长"),
                    (5.0, 1.0, "很长很长"), (6.0, 1.0, "用于测试")]}
    ov.cur_idx = 1
    txt = ov.lines[1][1]
    spans = ov._build_char_spans(1, txt)
    line_t1 = ov.lines[2][0]
    assert len(spans) == len(txt), (len(spans), len(txt))
    over = [i for i, (t0, t1) in enumerate(spans) if t0 > line_t1]
    assert not over, "有字排到本行结束(%.1fs)之后、永远点不亮: %s" % (line_t1, over)
    # 无任何逐字数据时，也应平滑铺满整行
    ov.words = {}
    sp2 = ov._build_char_spans(1, txt)
    over2 = [i for i, (t0, t1) in enumerate(sp2) if t0 > line_t1]
    assert not over2, over2
    assert sp2[0][0] >= 3.0 - 1e-6 and sp2[-1][1] <= line_t1 + 1e-6, (sp2[0], sp2[-1])
    # 极端：逐字数据只覆盖前 4 个字、且结束得很晚（5.5s），行尾 6.0s。
    # 旧逻辑从 5.5s 再摊 spread 秒会把其余字全排到行外 -> 只亮前几个字就跳行。
    ov.lines = [[0.0, "A"], [3.0, "甲乙丙丁戊己庚辛壬癸"], [6.0, "B"]]
    ov.words = {1: [(3.0, 1.0, "甲"), (4.0, 1.0, "乙"), (5.0, 0.5, "丙丁")]}
    ov.cur_idx = 1
    txt3 = ov.lines[1][1]
    sp3 = ov._build_char_spans(1, txt3)
    assert len(sp3) == len(txt3)
    over3 = [i for i, (t0, t1) in enumerate(sp3) if t0 > 6.0]
    assert not over3, "极端用例仍有字排到行外: %s" % over3
    assert all(t1 <= 6.0 + 1e-6 for (t0, t1) in sp3), sp3
check("char span bounds", char_span_bounds)
print("[22] 升级接管：restart.sig 写入后旧实例应退出让位（删哨兵 + 写停机哨兵）")
def takeover():
    sig, sent = L.RESTART_SIG, L.STOP_SENTINEL
    had_sig, had_sent = os.path.exists(sig), os.path.exists(sent)
    if had_sig:
        shutil.copy2(sig, sig + ".tbak")
    if had_sent:
        shutil.copy2(sent, sent + ".tbak")
    try:
        # _quit() 只在「确实有守护进程」时才写停机哨兵（没守护进程就无需停机）。
        # 这里显式开启保活，避免测试受本机是否残留守护进程影响。
        prev_keep = ov.keepalive
        ov.keepalive = True
        with open(sig, "w", encoding="utf-8") as f:
            f.write("ver=9.9.9\npid=0\nts=1")
        for _ in range(16):          # _sig_tick 每 15 帧查一次
            ov._on_frame()
        ov.keepalive = prev_keep
        assert not os.path.exists(sig), "接管哨兵未被消费"
        assert os.path.exists(sent), "退出让位时未写停机哨兵（守护进程会复活旧实例）"
    finally:
        ov.keepalive = prev_keep
        if os.path.exists(sig):
            os.remove(sig)
        if had_sig:
            shutil.copy2(sig + ".tbak", sig)
            os.remove(sig + ".tbak")
        if had_sent:
            shutil.copy2(sent + ".tbak", sent)
            os.remove(sent + ".tbak")
        elif os.path.exists(sent):
            os.remove(sent)
check("takeover signal", takeover)
print("[23] 歌词格式识别 / 时间轴工具 / 酷狗 KRC（借鉴 Lyricify-Lyrics-Helper）")
def lyric_formats():
    plain = ("[ti:测试]\n[offset:0]\n"
             "[0,2000]<0,500,0>你<500,500,0>好<1000,500,0>吗\n"
             "[2000,1500]<0,500,0>我<500,500,0>很<1000,500,0>好")
    # KRC 解密往返：复刻算法（zlib 压缩 -> 逐字节异或 -> 前面补 4 字节头 -> base64）
    buf = bytearray(zlib.compress(("\x00" + plain).encode("utf-8")))
    for i in range(len(buf)):
        buf[i] ^= L._KRC_XOR_KEY[i % len(L._KRC_XOR_KEY)]
    enc = base64.b64encode(b"krc1" + bytes(buf)).decode("ascii")
    assert L.decrypt_krc(enc).strip() == plain.strip(), L.decrypt_krc(enc)
    lines, words, trans = L.parse_krc(L.decrypt_krc(enc))
    assert len(lines) == 2 and len(words) == 2, (len(lines), len(words))
    assert abs(lines[0][0]) < 1e-6 and lines[0][1] == "你好吗", lines[0]
    assert abs(words[1][0][0] - 2.0) < 1e-6, words[1][0]        # 逐字是绝对时间
    assert [c[0] for c in words[1]] == sorted(c[0] for c in words[1]), words[1]
    # 格式自动识别 + 自动分发解析
    assert L.detect_lyric_format(plain) == "krc"
    assert L.detect_lyric_format("[00:12.30]你好") == "lrc"
    assert L.detect_lyric_format("[1234,567](0,500,0)你好") == "yrc"
    assert L.detect_lyric_format("没有时间轴的纯文本") == "unsynced"
    al, aw, _at = L.parse_lyrics_auto(plain)
    assert len(al) == len(lines) and len(aw) == len(words)
    # 信息行（歌手 - 歌名 / 版权声明）要剔掉，真歌词要留住
    assert L.is_info_line("买辣椒也用券 - 起风了 (旧版)")
    assert L.is_info_line("（未经著作人许可，不得翻唱、翻录或使用）")
    assert not L.is_info_line("这一路上走走停停")
    # 时间轴偏移 / 逐字降级 / LRC 导出往返
    ol, ow, _ot = L.offset_lines(lines, words, trans, 0.5)
    assert abs(ol[1][0] - lines[1][0] - 0.5) < 1e-6
    assert abs(ow[0][0][0] - words[0][0][0] - 0.5) < 1e-6
    dl, dw, _dt = L.downgrade_to_lines(lines, trans)
    assert dw == {} and len(dl) == len(lines)
    back, _bw = L.parse_lrc(L.generate_lrc(lines))
    assert len(back) == len(lines) and back[0][1] == lines[0][1], back[:2]
check("lyric formats / krc / tools", lyric_formats)
print("[24] 歌词质量评分 / 清洗 / 繁简转换（借鉴 Lyricify 智能匹配引擎 + Lyrics Optimization）")
def lyric_quality():
    # 评分：普通 < 带逐字 < 满配（逐字+翻译）；空结果 -1；串词（末行远超时长）要更低
    plain = [[float(i * 5), "第%d句" % i] for i in range(30)]
    bare = L.score_lyrics(plain, None, None, 155.0)
    worded = L.score_lyrics(plain, {0: [[0.0, 1.0, "第0句"]]}, None, 155.0)
    full = L.score_lyrics(plain, {0: [[0.0, 1.0, "第0句"]]}, [[0.0, "t"]], 155.0)
    assert 0 < bare < worded < full, (bare, worded, full)
    assert L.score_lyrics([]) == -1
    assert L.score_lyrics([[0.0, "a"], [900.0, "b"]], None, None, 200.0) < bare
    # 末行贴合歌曲全长时应当加满分
    tight = L.score_lyrics([[0.0, "a"], [154.0, "b"]] + plain[2:], None, None, 155.0)
    assert tight > L.score_lyrics([[0.0, "a"], [500.0, "b"]] + plain[2:], None, None, 155.0)
    # 清洗：信息行 / 空行 / 纯符号行丢掉，同时间戳去重，words 行号要跟着重建
    raw = [[0.0, "买辣椒也用券 - 起风了"],
           [1.0, "未经许可不得翻唱或使用"],
           [10.0, "这一路上走走停停"],
           [10.0, "这一路上走走停停"],
           [13.0, ""],
           [16.0, "..."],
           [20.0, "顺着少年漂流的痕迹"]]
    rw = {2: [[10.0, 0.3, "这"], [10.3, 0.3, "一"]],
          3: [[10.0, 0.3, "x"]],
          6: [[20.0, 0.4, "顺"]]}
    rt = [[10.0, "这一路上走走停停"], [10.0, ""], [21.0, "沿着少年漂流的痕迹"]]
    cl, cw, ct = L.clean_lyrics(raw, rw, rt)
    assert cl == [[10.0, "这一路上走走停停"], [20.0, "顺着少年漂流的痕迹"]], cl
    assert list(cw) == [0, 1], cw                    # 旧 3 号行被同时间戳去重丢掉
    assert cw[0][0][2] == "这" and cw[1][0][2] == "顺", cw
    assert ct == [[10.0, "这一路上走走停停"], [21.0, "沿着少年漂流的痕迹"]], ct
    assert L.clean_lyrics([], {}, []) == ([], {}, [])
    # 繁简转换：字表必须两两成对，且不允许"一字两简"的冲突映射
    toks = L.T2S_PARTIAL.split()
    assert toks and all(len(t) == 2 for t in toks), [t for t in toks if len(t) != 2]
    table = L._load_t2s()
    assert len(table) > 500, len(table)
    seen = {}
    for k, v in table.items():
        assert seen.setdefault(k, v) == v, (k, seen[k], v)
    assert L.to_simplified("我們說對不起，時間會證明一切") == "我们说对不起，时间会证明一切"
    assert L.to_simplified("风里的花") == "风里的花"      # 简体原样返回
    assert L.to_simplified("") == ""
    assert L.to_simplified("龘", {}) == "龘"             # 未收录字符不猜，原样保留
    # 制作名单 / 致谢行必须剔掉，正常歌词一个字都不能误伤（冒号是安全阀）
    for s in ("作词：李荣浩", "曲：周杰伦", "编曲 Arrangement：陈伟", "小提琴：须磨和声",
              "母带工程师：Chris", "录音工程：玉乃井光纪", "特别支持：中村光雄",
              "音乐总监：陈伟", "联合出品：腾讯音乐", "混音师：李军", "贝斯"):
        assert L.is_info_line(s), "应判为制作名单却漏了: " + s
    for s in ("鼓起勇气", "曲终人散", "设计好的结局", "录音机里放着老歌", "作曲家的心事",
              "感谢你曾经来过", "特别支持我的人", "指挥着我的心跳", "written in the stars",
              "这一路上走走停停"):
        assert not L.is_info_line(s), "正常歌词被误判: " + s
check("lyric quality / clean / t2s", lyric_quality)
print("[25] 摆放位置预设（借鉴 FluentFlyout 的可定制浮层位置）")
def position_presets():
    from PySide6.QtWidgets import QMenu          # noqa: F401
    g = QApplication.primaryScreen().availableGeometry()
    m = L.POSITION_MARGIN
    ov.resize(600, 200)
    w, h = ov.width(), ov.height()
    # 每个预设都要落在屏幕安全区内、互不重合，且窗口真的挪过去了
    seen = set()
    for key, _name in L.POSITION_PRESETS:
        ov._apply_position_preset(key)
        x, y = ov._preset_point(key)
        assert g.x() <= x and x + w <= g.x() + g.width(), (key, x, g.x(), g.width())
        assert g.y() <= y and y + h <= g.y() + g.height(), (key, y, g.y(), g.height())
        assert (x, y) not in seen, "预设位置重合: " + key
        seen.add((x, y))
        assert (ov.pos().x(), ov.pos().y()) == (x, y), key
        assert ov._current_position_key() == key, (key, ov._current_position_key())
        assert ov.pos_preset == key
    # 贴边预设必须真的贴边（好分辨率/任务栏高度变化也跟着走）
    assert ov._preset_point("top")[1] == g.y() + m
    assert ov._preset_point("bottom")[1] + h == g.y() + g.height() - m
    assert ov._preset_point("top_left")[0] == g.x() + m
    assert ov._preset_point("top_right")[0] + w == g.x() + g.width() - m
    # 手动挪走后应判为"自由摆放"，且不再被预设接管
    ov.move(ov.pos().x() + 37, ov.pos().y() - 19)
    assert ov._current_position_key() == L.POS_FREE, ov._current_position_key()
    ov._set_pos_free()
    assert ov.pos_preset == L.POS_FREE and ov.cfg.get("pos_preset") == L.POS_FREE
    # 重启还原：配了预设就按当前屏幕重算，没配就回到记忆坐标
    ov.cfg["pos_preset"] = "top_right"
    ov._restore_position()
    assert ov._current_position_key() == "top_right"
    ov.cfg.pop("pos_preset", None)
    ov.cfg["x"], ov.cfg["y"] = g.x() + 11, g.y() + 22
    ov._restore_position()
    assert (ov.pos().x(), ov.pos().y()) == (g.x() + 11, g.y() + 22)
    # 菜单要真的建得出来，当前项有勾
    menu = QMenu()
    sub = ov._build_pos_menu(menu, track=True)
    assert sub is not None and sub.title() == "摆放位置", sub
    assert any(a.isCheckable() and a.isChecked() for a in sub.actions()), "无勾选项"
    assert len(ov._pos_actions) == len(L.POSITION_PRESETS)
    ov._sync_tray_menu()
check("position presets", position_presets)
print("[26] 多源并行抓词：快源先到即用、慢源不得拖链路（打桩，不走网络）")
def parallel_fetch():
    real = LF._fetch_source
    def mk(lines_n, words_n, trans_n, singer=""):
        lines = [[i * 3.0, "第%d句" % i] for i in range(lines_n)]
        words = {i: [[i * 3.0, 0.5, "第%d句" % i]] for i in range(words_n)}
        trans = [[i * 3.0, "t%d" % i] for i in range(trans_n)]
        return {"lines": lines, "words": words, "trans": trans, "cover": None,
                "singer": singer}
    def run(plan, artist="a", budget_note=""):
        """plan: {源: (延迟秒, 候选或 None)}
        返回 (耗时, lines, words, trans, used, by_src, singer_ok)"""
        def fake(src, query, tc, ac, duration=0.0, vtags=None):
            delay, cand = plan.get(src, (0.0, None))
            if delay:
                time.sleep(delay)
            return cand
        LF._fetch_source = fake
        try:
            t0 = time.perf_counter()
            # duration=0：这组是**性能/时序**测试，不测时长对应度。传 0 让
            # corresponds 恒为「对得上」，保留「满配即提前收工、不等慢源」的原意。
            # （时长对应度由 [16q]/[16t] 专门覆盖。）
            lines, words, trans, cover, used, by_src, singer_ok, netdown, roma = LF._gather_sources(
                "q", "t", artist, 0.0, False)
            return (time.perf_counter() - t0, lines, words, trans, used, by_src,
                    singer_ok)
        finally:
            LF._fetch_source = real
    try:
        # 1) 慢源（LRCLIB 2.2s）绝不能挡住链路：国内源已给满配 → 必须立刻收工
        dt, lines, words, trans, used, _, _ = run({
            "qq": (0.03, mk(40, 40, 40)),
            "netease": (0.05, mk(38, 0, 0)),
            "kugou": (0.04, mk(39, 39, 39)),
            "lrclib": (2.2, mk(50, 0, 0)),
        })
        assert dt < 0.8, "慢源把链路拖住了: %.2fs" % dt
        assert words and trans, (len(words), len(trans))
        assert used in ("qq", "kugou"), used
        # 2) 满配后的小宽限期要生效：稍慢但逐字更全的同级源应能翻盘
        dt, lines, words, trans, used, _, _ = run({
            "qq": (0.02, mk(30, 30, 30)),         # 先到，逐字覆盖少
            "netease": (0.12, mk(45, 45, 45)),    # 慢 100ms，但明显更全
            "kugou": (0.05, mk(20, 20, 20)),
            "lrclib": (0.0, None),
        })
        assert used == "netease", "没让更优的同级结果翻盘: " + str(used)
        assert len(lines) == 45 and len(words) == 45
        assert dt < 0.8, dt
        # 3) 两个满配源、其中一个很慢：必须在宽限期后就走，不等慢的那个
        dt, _l, _w, _t, _u, _b, _s = run({
            "qq": (0.03, mk(30, 30, 30)),
            "netease": (1.5, mk(60, 60, 60)),
            "kugou": (0.0, None),
            "lrclib": (0.0, None),
        })
        assert dt < 0.8, "等了慢源: %.2fs" % dt
        # 4) 缺逐字时才等 LRCLIB 兜底，且总耗时卡死在预算内
        dt, lines, words, trans, used, _, _ = run({
            "qq": (0.03, mk(30, 0, 0)),
            "netease": (0.05, None),
            "kugou": (0.04, None),
            "lrclib": (0.6, mk(30, 30, 0)),
        })
        assert used == "lrclib" and words, (used, len(words))
        assert dt < 1.5, dt
        # 5) 已有正文时，不带逐字的 LRCLIB 候选应被忽略（别用更差的覆盖好的）
        dt, lines, words, trans, used, _, _ = run({
            "qq": (0.03, mk(30, 0, 0)),
            "netease": (0.05, None),
            "kugou": (0.04, None),
            "lrclib": (0.2, mk(45, 0, 0)),        # 行更多但没逐字
        })
        assert used == "qq", "被无逐字的 LRCLIB 覆盖了: " + str(used)
        assert len(lines) == 30
    finally:
        LF._fetch_source = real
check("parallel fetch", parallel_fetch)
def singer_mismatch_guard():
    """错配否决：歌手对不上的候选不能靠「有逐字」抢赢（v2.0.1 起）"""
    # 1) 歌手相关性判定：大小写 / 括号原唱名 / 合唱名单 / 不同人
    assert L._singer_matches("周杰伦", "周杰伦")
    assert L._singer_matches("Beyond", "BEYOND")
    assert L._singer_matches("买辣椒也用券", "冯沁苑(买辣椒也用券)")
    assert L._singer_matches("陈慧娴", "陈慧娴、千千阙歌")
    assert not L._singer_matches("杨千嬅", "杨坤")
    assert not L._singer_matches("周杰伦", "周深")
    assert not L._singer_matches("杨千嬅", "")
    # 2) 候选否决：全都不是该歌手时退化为「只按歌名」，不返回空
    cands = [{"name": "无所谓", "singer": "杨坤"},
             {"name": "无所谓", "singer": "蔡健雅"},
             {"name": "无所谓 (Live)", "singer": "方大同"}]
    sel = L._match_candidates(cands, "无所谓", "杨千嬅")
    assert sel, "全不匹配时不该返回空（宁可同名歌也不要没歌词）"
    assert all("无所谓" in c["name"] for c in sel), sel
    # 有一个歌手对得上时，只留对得上的那一个
    cands2 = [{"name": "无所谓", "singer": "杨坤"},
              {"name": "无所谓", "singer": "杨千嬅"}]
    sel2 = L._match_candidates(cands2, "无所谓", "杨千嬅")
    assert len(sel2) == 1 and sel2[0]["singer"] == "杨千嬅", sel2
    # 都对得上时，歌名完全一致的排前面
    cands3 = [{"name": "无所谓 (Live)", "singer": "杨千嬅"},
              {"name": "无所谓", "singer": "杨千嬅"}]
    sel3 = L._match_candidates(cands3, "无所谓", "杨千嬅")
    assert sel3[0]["name"] == "无所谓", sel3
    # 3) 打分重罚：错配的「逐字齐全」必须输给歌手正确的「只有行级」
    good = L.score_lyrics([[0, "a"]] * 20, {}, [], 0.0, "杨千嬅", "杨千嬅")
    bad = L.score_lyrics([[0, "a"]] * 20, {i: [] for i in range(20)}, [], 0.0,
                          "杨千嬅", "杨坤")
    assert good > bad, (good, bad)
    # 4) 多源竞速时错配不得胜出（score_lyrics 的 -60 生效）
    real = LF._fetch_source
    def mk(n, w, singer):
        return {"lines": [[i * 3.0, "第%d句" % i] for i in range(n)],
                "words": {i: [[i * 3.0, 0.5, "第%d句" % i]] for i in range(w)},
                "trans": [], "cover": None, "singer": singer}
    def fake(src, query, tc, ac, duration=0.0, vtags=None):
        delay, cand = {"qq": (0.01, mk(40, 40, "杨坤")),      # 错配但逐字齐全
                        "kugou": (0.02, mk(30, 0, "杨千嬅"))
                       }.get(src, (0.0, None))                # 歌手对但只有行级
        if delay:
            time.sleep(delay)
        return cand
    LF._fetch_source = fake
    try:
        _l, _w, _t, _c, used, _b, singer_ok, _nd, _rm = LF._gather_sources(
            "无所谓 杨千嬅", "无所谓", "杨千嬅", 200.0, False)
    finally:
        LF._fetch_source = real
    assert used == "kugou", "错配的逐字版本抢赢了: " + str(used)
    assert singer_ok, "歌手正确的候选应标记 singer_ok=True"
    # 5) 翻唱元数据 vs 真错配：靠歌词内容交叉验证区分，不能一刀切
    def mk2(singer, first, n=30):
        return {"lines": [[i * 3.0, first if i == 0 else "第%d句" % i]
                          for i in range(n)],
                "words": {i: [[i * 3.0, 0.5, "字"]] for i in range(n)},
                "trans": [], "cover": None, "singer": singer}

    def probe(plan, artist, title="无所谓"):
        def fake2(src, query, tc, ac, duration=0.0, vtags=None):
            delay, cand = plan.get(src, (0.0, None))
            if delay:
                time.sleep(delay)
            return cand
        LF._fetch_source = fake2
        try:
            return LF._gather_sources(title + " " + artist, title, artist,
                                     200.0, False)[:7]
        finally:
            LF._fetch_source = real

    # 5a) 两源歌词**不同**且歌手都不符 → 真错配，必须报出来
    _l, _w, _t, _c, used, _b, sk = probe(
        {"qq": (0.01, mk2("杨坤", "谁会爱上谁")),
         "kugou": (0.02, mk2("蔡健雅", "让我将你心儿摘下"))}, "杨千嬅")
    assert not sk, "真错配（两源歌词不同）应判 singer_ok=False"
    assert _l, "真错配时仍应退回同名歌歌词：" + str(used)

    # 5b) 两源歌词**一致**（同一首歌的不同发行，元数据歌手写得不同）→ 不该报
    _l, _w, _t, _c, _u, _b, sk = probe(
        {"qq": (0.01, mk2("王菲", "爱上一个天使的缺点")),
         "kugou": (0.02, mk2("王菲", "爱上一个天使的缺点"))},
        "陈慧娴", "流年")
    assert sk, "两源歌词一致属同一首歌，不该误报错配"

    # 5c) 歌手完全匹配 → 不该报
    _l, _w, _t, _c, _u, _b, sk = probe(
        {"qq": (0.01, mk2("陈慧娴", "爱上一个天使的缺点")),
         "kugou": (0.02, mk2("陈慧娴", "爱上一个天使的缺点"))},
        "陈慧娴", "流年")
    assert sk, "歌手匹配时不该报"

    # 5d) singer 带「翻唱/cover」标记 → 直接放行，不做否决
    assert L._singer_matches("陈慧娴", "王菲 翻唱")
    assert L._singer_matches("陈慧娴", "陈慧娴 (cover)")
check("singer mismatch guard", singer_mismatch_guard)

def version_compare():
    """版本号比较：四段格式（商店/MSIX）不能被截断成三段"""
    # 四段（商店包版本就是四段，如 1.0.0.0 / 2.0.1.0）
    assert L.parse_version("2.0.1.0") == (2, 0, 1, 0)
    assert L.compare_version("2.0.0.0", "2.0.1.0") < 0
    assert L.compare_version("1.0.0.0", "2.0.0.0") < 0
    # ⚠️ 关键回归：差一个末段号必须能分辨（截断实现会判成相等）
    assert L.compare_version("2.0.0.0", "2.0.0.1") < 0, "四段末段被截断了"
    assert L.compare_version("2.0.0.1", "2.0.0.0") > 0
    assert L.compare_version("2.0.1.0", "2.0.1.0") == 0
    # 三段与四段混用
    assert L.compare_version("2.0.0", "2.0.1") < 0
    assert L.compare_version("2.0.1", "2.0.0") > 0
    assert L.compare_version("2.0", "2.0.0") == 0
    assert L.compare_version("2.0.0", "2.0.0.0") == 0
    # 数值比较而非字符串比较：2.0.10 > 2.0.9
    assert L.compare_version("2.0.10", "2.0.9") > 0
    assert L.compare_version("10.0.0", "9.0.0") > 0
    # 前缀 v / 预发布后缀 / 缺段 / 非法输入
    assert L.parse_version("v2.0.1") == (2, 0, 1, 0)
    assert L.parse_version("2.0.1-beta") == (2, 0, 1, 0)
    assert L.parse_version("abc") == (0, 0, 0, 0)
    assert L.parse_version("") == (0, 0, 0, 0)
    assert L.parse_version(None) == (0, 0, 0, 0)
    # 当前版本号必须能被正确解析（发版后自检）
    assert L.parse_version(L.APP_VERSION)[:3] == (
        tuple(int(x) for x in L.APP_VERSION.split(".")[:3]))
check("version compare", version_compare)

def info_line_filter():
    """信息行识别：能滤掉「歌手 - 歌名」标题行，且不误伤正常歌词"""
    # 真标题行 / 名单 / 版权声明 —— 必须滤掉
    for s in ("周杰伦 - 起风了", "陈慧娴 - 流年", "Beyond - 海阔天空",
              "Westlife - You Raise Me Up", "Taylor Swift - Love Story",
              "作词：李荣浩", "编曲 Arrangement：xxx", "未经许可不得转载",
              "本歌词由XX整理", "QQ音乐", "纯音乐请欣赏"):
        assert L.is_info_line(s), "应被滤掉却没滤: " + s
    # ⚠️ 正常歌词必须保留（这些曾被 `^.{0,24}\s-\s.{0,32}$` 整行删掉）
    for s in ("我想 - 你想", "爱 - 恨", "他 - 她", "聚散 - 离合",
              "飘零 - 人生", "我 - 远远的太阳", "我想 - 你想，", "A-B",
              "你-我", "hello-world", "我说了：我不走", "你说你爱我",
              "加油：一起", "Lesson 1: 开始", "我 - 你 - 他",
              "如果 - 你 - 真的 - 在乎我"):
        assert not L.is_info_line(s), "正常歌词被误当成信息行删掉了: " + s
check("info line filter", info_line_filter)


def cache_prune_report():
    """清理缓存：删不掉的文件要如实上报，不能静默说「已清理」"""
    import shutil as _sh, tempfile as _tf
    real = APP_CACHE.CACHE_DIR
    try:
        # 1) 全部可删 → 删干净、不报错
        d = _tf.mkdtemp(prefix="ds_p1_")
        APP_CACHE.CACHE_DIR = d
        for i in range(3):
            with open(os.path.join(d, "c%d.json" % i), "w", encoding="utf-8") as f:
                f.write('{}')
        assert L.prune_cache(force=True) == 0, "正常清理不该报失败"
        assert not os.listdir(d), os.listdir(d)
        _sh.rmtree(d, ignore_errors=True)

        # 2) 只读文件 → Windows 上最常见的「删不掉」，应清属性后删掉
        d = _tf.mkdtemp(prefix="ds_p2_")
        APP_CACHE.CACHE_DIR = d
        p = os.path.join(d, "ro.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write('{}')
        os.chmod(p, 0o444)
        L.prune_cache(force=True)
        assert not os.listdir(d), "只读文件应被清属性后删掉: " + str(os.listdir(d))
        _sh.rmtree(d, ignore_errors=True)

        # 3) 真删不掉（用目录冒充） → 必须如实返回失败数，供 UI 提示
        d = _tf.mkdtemp(prefix="ds_p3_")
        APP_CACHE.CACHE_DIR = d
        os.makedirs(os.path.join(d, "locked.json"))   # 删不掉的目录
        failed = L.prune_cache(force=True)
        assert failed and failed > 0, "删不掉却报成功，用户会以为已清干净"
        _sh.rmtree(d, ignore_errors=True)
    finally:
        APP_CACHE.CACHE_DIR = real
check("cache prune report", cache_prune_report)

# ======================================================================
# 第四轮：停止作废在途请求 + 封面不阻塞歌词
# ======================================================================
from PySide6.QtCore import QObject as _QObject          # noqa: E402

class _FakeWatcher(_QObject):
    """LyricOverlay 构造需要一个带 mediaChanged/ticked/activate 的 watcher。

    ⚠️ Qt 信号必须声明为**类属性**：写在 __init__ 里拿到的是未绑定的
    Signal 对象，没有 connect 方法（诊断脚本在这上面栽过一次）。
    """
    mediaChanged = L.Signal(object)
    ticked = L.Signal(float, float, str)

    def activate(self):
        pass


def _mk_overlay():
    ov = L.LyricOverlay(_FakeWatcher())
    ov.tray.showMessage = lambda *a, **k: None
    return ov


def stale_fetch_guard():
    """停止播放 / 切走后，在途的旧歌词请求必须被丢弃"""
    fails = []

    def ck(cond, why):
        if not cond:
            fails.append(why)

    # --- 1) 停止后旧歌词不得回填
    ov = _mk_overlay()
    ov._apply_media({"title": "晴天", "artist": "周杰伦", "cover": None})
    mid = ov._req_id
    ov._apply_media(None)                    # 停止播放
    ck(ov._req_id != mid, "停止播放没有作废在途请求（_req_id 未变）")
    ov._on_fetched((mid, [[1.0, "故事的小黄花"]], {}, None, [], True))
    ck(len(ov.lines) == 0, "停止后旧歌词被回填: %r" % (ov.lines,))
    ck(ov.song is None, "停止后 song 应仍为 None")

    # --- 2) 停止后错配结果不得通知用户
    ov2 = _mk_overlay()
    got = []
    ov2._notify = lambda title, message, *a, **k: got.append((title, message))
    ov2._apply_media({"title": "无所谓", "artist": "杨千嬅", "cover": None})
    mid2 = ov2._req_id
    ov2._apply_media(None)
    ov2._on_fetched((mid2, [[1.0, "随便啦"]], {}, None, [], False))   # 错配
    ck(not got, "停止后仍通知用户: %r" % (got[:1],))

    # --- 3) 停止后播新歌，旧歌词不得覆盖新歌
    ov3 = _mk_overlay()
    ov3._apply_media({"title": "晴天", "artist": "周杰伦", "cover": None})
    mid3 = ov3._req_id
    ov3._apply_media(None)
    ov3._apply_media({"title": "海阔天空", "artist": "Beyond", "cover": None})
    ov3._on_fetched((ov3._req_id, [[1.0, "今天我 寒夜里看雪飘过"]], {}, None, [], True))
    ov3._on_fetched((mid3, [[9.9, "旧歌残留"]], {}, None, [], True))
    texts = [t for _tt, t in ov3.lines]
    ck("旧歌残留" not in texts, "旧歌词覆盖了新歌: %r" % (texts,))

    # --- 4) 气泡文案在 song 为 None 时不得退化（回归二次 bug）
    #      2.0.11 起错配提示改成「静默通知」（log + 托盘 tooltip，不弹系统
    #      气泡，避免提示音），所以这里断言 _notify 被调用一次且文案完整。
    ov4 = _mk_overlay()
    got4 = []
    ov4._notify = lambda title, message, *a, **k: got4.append((title, message))
    ov4._apply_media({"title": "无所谓", "artist": "杨千嬅", "cover": None})
    rid = ov4._req_id
    ov4._on_fetched((rid, [[1.0, "随便啦"]], {}, None, [], False))
    ck(len(got4) == 1, "在途错配应通知一次: %r" % (got4[:1],))
    if got4:
        msg = got4[0][1]
        ck("杨千嬅" in msg, "气泡缺歌手名: %r" % msg)
        ck("无所谓" in msg, "气泡缺歌名: %r" % msg)
        ck("当前歌手" not in msg and "《》" not in msg,
           "气泡文案退化成占位符: %r" % msg)

    for w in fails:
        check("stale fetch guard", lambda w=w: (_ for _ in ()).throw(AssertionError(w)))
    return True


check("stale fetch guard", stale_fetch_guard)


def mismatch_ui_flow():
    """错配标注 UI 链路（v2.0.1 任务#3）：标志位 / 严格重取绕缓存 / 提示条显隐

    singer_mismatch_guard 锁的是取词层；这里锁「从抓取结果到用户可操作」的
    后半段：_on_fetched 置标志 → 气泡（stale_fetch_guard 已覆盖）→
    fetch_lyrics(strict_artist=True) 绕缓存并丢弃错配 → _refresh_lyrics 传播 →
    设置面板 mismatch_bar 随 refresh() 显隐。
    """
    import json as _json
    import os as _os

    # ---- 1) _on_fetched 置 singer_mismatch 标志 ----
    ov = _mk_overlay()
    ov._apply_media({"title": "无所谓", "artist": "杨千嬅", "cover": None})
    rid = ov._req_id
    ov._on_fetched((rid, [[1.0, "同名歌的词"]], {}, None, [], False))
    assert ov.singer_mismatch is True, "错配结果应置 singer_mismatch=True"
    assert ov.lines, "错配时仍应显示同名歌歌词（宁可同名也不开天窗）"
    ov._on_fetched((ov._req_id, [[1.0, "对版歌词"]], {}, None, [], True))
    assert ov.singer_mismatch is False, "对版结果应清除标志"
    ov._on_fetched((ov._req_id, [], {}, None, [], False))
    assert ov.singer_mismatch is False, "空结果不该报错配（没词可标）"

    # ---- 2) fetch_lyrics 严格模式：绕缓存 + 丢弃错配 ----
    t_c, a_c = L.clean_query_text("smoke-strict"), L.clean_query_text("smoke-artist")
    key = ("%s|%s" % (t_c, a_c)).lower().strip()
    cp = L._cache_path(key)
    seeded = {"v": 4, "cover": None, "lines": [[0.0, "缓存里的错配歌词"]],
              "trans": [], "sk": False, "words": {}}
    with open(cp, "w", encoding="utf-8") as f:
        _json.dump(seeded, f, ensure_ascii=False)
    real_gather = LF._gather_sources
    try:
        # 2a) 非严格：命中缓存，且 sk=False 原样透出（界面据此标注）
        LF._gather_sources = lambda *a, **k: ([], {}, [], None, "", {}, True, False, [])
        cl, _cw, _cv, _ct, sk, _nd, _rm, _cd = L.fetch_lyrics("smoke-strict", "smoke-artist")
        assert cl == [[0.0, "缓存里的错配歌词"]], cl
        assert sk is False, "缓存里 sk=False 应透出为 singer_ok=False"
        # 2b) 严格：绕过缓存（否则读到的还是这份错的）+ 错配结果直接丢弃
        LF._gather_sources = lambda *a, **k: (
            [[0.0, "同名歌歌词"]], {}, [], None, "qq", {}, False, False, [])
        dl, _dw, _dv, _dt, dsk, _nd, _rm, _cd = L.fetch_lyrics("smoke-strict", "smoke-artist",
                                                strict_artist=True)
        assert dl == [], "严格模式应丢弃错配结果: %r" % (dl,)
        assert dsk is False, dsk
        # 2c) 严格 + 歌手对版：正常放行
        LF._gather_sources = lambda *a, **k: (
            [[0.0, "正确歌手的歌词"]], {}, [], None, "qq", {}, True, False, [])
        gl, _gw, _gv, _gt, gsk, _nd, _rm, _cd = L.fetch_lyrics("smoke-strict", "smoke-artist",
                                                strict_artist=True)
        assert gl == [[0.0, "正确歌手的歌词"]] and gsk is True, (gl, gsk)
    finally:
        LF._gather_sources = real_gather
        if _os.path.exists(cp):
            _os.remove(cp)

    # ---- 3) _refresh_lyrics(strict_artist=True)：删缓存 + 严格参数传播 ----
    ov2 = _mk_overlay()
    ov2._apply_media({"title": "smoke-strict2", "artist": "smoke-artist2",
                      "cover": None})
    ov2._on_fetched((ov2._req_id, [[1.0, "错配词"]], {}, None, [], False))
    assert ov2.singer_mismatch is True
    key2 = ("%s|%s" % (L.clean_query_text("smoke-strict2"),
                       L.clean_query_text("smoke-artist2"))).lower().strip()
    cp2 = L._cache_path(key2)
    with open(cp2, "w", encoding="utf-8") as f:
        _json.dump(seeded, f, ensure_ascii=False)
    captured = []
    saved_fetch = ov2._start_fetch

    def _cap(info, strict_artist=False):
        captured.append(strict_artist)

    ov2._start_fetch = _cap
    try:
        ov2._refresh_lyrics(strict_artist=True)
    finally:
        if "_start_fetch" in ov2.__dict__:
            del ov2.__dict__["_start_fetch"]
    assert captured == [True], "严格参数没传到 _start_fetch: %r" % (captured,)
    assert not _os.path.exists(cp2), "强制重取没有删掉旧缓存（重试只会拿到同一份错的）"
    assert ov2.singer_mismatch is False, "重取时应先清掉错配标志"
    assert saved_fetch is not None

    # ---- 4) 设置面板提示条随 refresh() 显隐 ----
    ov3 = _mk_overlay()
    ov3._open_panel()
    p = _settings_panel(ov3)
    assert p is not None and hasattr(p, "mismatch_bar")
    p.show()
    try:
        ov3.singer_mismatch = True
        p.refresh()
        assert p.mismatch_bar.isVisible(), "错配时提示条应显示"
        assert p.mismatch_bar.isVisibleTo(p), "提示条应为面板可见子控件"
        ov3.singer_mismatch = False
        p.refresh()
        assert not p.mismatch_bar.isVisible(), "对版后提示条应隐藏"
    finally:
        p.close()


check("mismatch ui flow", mismatch_ui_flow)


def async_fetch_ordering():
    """歌词上屏不得被封面下载阻塞；封面走 cover_ready 补发，且只发一次"""
    import time as _t
    PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
           b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
           b"\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
           b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    fails = []

    def ck(cond, why):
        if not cond:
            fails.append(why)

    real_http, real_fetch = LF.http_get, L.fetch_lyrics
    # 封面磁盘缓存必须隔离：真实 CACHE_DIR 里残留的 cover-*.bytes 会让
    # fetch_cover_image 直接命中缓存、根本不发请求，断言「只请求一次」就
    # 变成「一次都没请求」。这是测试隔离问题，不是产品回归。
    real_cover_dir = LF.COVER_CACHE_DIR
    real_mem_cache = dict(LF._COVER_MEMORY_CACHE)
    cover_tmp = tempfile.mkdtemp(prefix="ds_cover_cache_")
    LF.COVER_CACHE_DIR = cover_tmp
    LF._COVER_MEMORY_CACHE.clear()
    calls = []

    def fake_http(url, headers=None, timeout=8.0):
        # 只拦封面；update_check 的定时器也会打 http_get，不能算进来
        if "example.invalid" not in str(url):
            return real_http(url, headers=headers, timeout=timeout)
        calls.append(str(url))
        _t.sleep(0.6)                        # 模拟慢封面
        return PNG

    def fake_fetch(title, artist, prefer_netease=False, duration=0.0,
                   strict_artist=False, prefer_src="", prefer_cand=None):
        # 2026-11-14 起返回 7 元组（新增 network_down / roma）；
        # v3.0 起返回 8 元组（新增候选表）
        return ([[1.0, "第一条"]], {0: [[1.0, 0.5, "第一条"]]},
                "https://example.invalid/cover.jpg", [], True, False, [], [])

    def run():
        calls[:] = []
        LF.http_get = fake_http
        _oly.fetch_lyrics = fake_fetch
        ov = _mk_overlay()
        stamps = {}
        orig = ov._on_fetched

        def wrapped(payload):
            stamps["t"] = _t.perf_counter()
            orig(payload)

        ov.fetched.disconnect()
        ov.fetched.connect(wrapped)

        # 计时前必须先清空事件队列：前面几十个用例各自留下了仍在跑的
        # LyricOverlay（每个都有 33ms 重绘定时器），主线程积压会让 emit
        # 排队几百毫秒甚至 2s+。这时量到的是「前面用例的排队延迟」，
        # 不是「歌词在等封面」，断言就变成了随机失败（实测 1/8 概率）。
        # 真实验场景是干净启动，所以这里只保留被测路径自身的延迟。
        drain_deadline = _t.perf_counter() + 3.0
        while _t.perf_counter() < drain_deadline:
            a = _t.perf_counter()
            QApplication.processEvents()
            if _t.perf_counter() - a < 0.005:
                break
            _t.sleep(0.001)

        t0 = _t.perf_counter()
        ov._apply_media({"title": "晴天", "artist": "周杰伦", "cover": None})
        deadline = _t.perf_counter() + 10
        while "t" not in stamps and _t.perf_counter() < deadline:
            QApplication.processEvents()
            _t.sleep(0.002)
        ck("t" in stamps, "歌词信号始终没来")
        t_lyrics = (stamps["t"] - t0) if "t" in stamps else 99
        # 跑完封面
        d2 = _t.perf_counter() + 10
        while _t.perf_counter() < d2 and (not calls or ov.cover_pix is None):
            QApplication.processEvents()
            _t.sleep(0.002)
        t_cover = _t.perf_counter() - t0
        return t_lyrics, t_cover, ov

    try:
        t_lyrics, t_cover, ov = run()
        ck(len(calls) == 1, "封面应只请求一次，实际 %d 次" % len(calls))
        ck(t_lyrics < 0.25,
           "歌词上屏被封面拖住了：%.0f ms（封面 600ms）" % (t_lyrics * 1000))
        ck(ov.cover_pix is not None and not ov.cover_pix.isNull(),
           "封面补发通道没把封面装上")
        ck(len(ov.lines) == 1, "封面补发不该动歌词: %r" % (ov.lines,))

        # --- 过期封面必须丢弃：期间用户已切歌
        t0 = _t.perf_counter()
        ov2 = _mk_overlay()
        LF.http_get = fake_http
        _oly.fetch_lyrics = fake_fetch
        ov2._apply_media({"title": "晴天", "artist": "周杰伦", "cover": None})
        stale_id = ov2._req_id
        ov2._apply_media(None)               # 立刻停止
        ov2._on_cover_ready((stale_id, PNG))  # 旧封面这时才到
        ck(ov2.cover_pix is None, "停止后过期封面仍被采纳")

        # --- 已有封面时不得覆盖
        ov3 = _mk_overlay()
        ov3.cover_pix = QPixmap(8, 8)
        before = ov3.cover_pix.width()
        ov3._apply_media({"title": "晴天", "artist": "周杰伦", "cover": None})
        rid = ov3._req_id
        ov3.cover_pix = QPixmap(8, 8)
        before = ov3.cover_pix.width()
        ov3._on_cover_ready((rid, PNG))
        ck(ov3.cover_pix.width() == before,
           "已有封面被补发通道覆盖了")

        # --- SMTC 已带封面时不得重复下载
        #     _apply_media 收到 cover 字节就会填好 cover_pix；此时 worker
        #     再去 http_get 就是白下一张几百 KB 的图，补发通道还会丢弃它。
        calls[:] = []
        ov4 = _mk_overlay()
        png_q = QPixmap()
        png_q.loadFromData(PNG)
        from PySide6.QtCore import QBuffer
        buf = QBuffer()
        buf.open(QBuffer.ReadWrite)
        png_q.save(buf, "PNG")
        LF.http_get = fake_http
        _oly.fetch_lyrics = fake_fetch
        ov4._apply_media({"title": "晴天", "artist": "周杰伦",
                          "cover": bytes(buf.data())})
        d3 = _t.perf_counter() + 3
        while _t.perf_counter() < d3 and not calls:
            QApplication.processEvents()
            _t.sleep(0.005)
        ck(not calls,
           "SMTC 已带封面却仍下载了封面（%d 次，白流 bandwidth）" % len(calls))

    finally:
        LF.http_get, L.fetch_lyrics = real_http, real_fetch
        LF.COVER_CACHE_DIR = real_cover_dir
        LF._COVER_MEMORY_CACHE.clear()
        LF._COVER_MEMORY_CACHE.update(real_mem_cache)
        shutil.rmtree(cover_tmp, ignore_errors=True)

    for w in fails:
        check("async fetch ordering", lambda w=w: (_ for _ in ()).throw(AssertionError(w)))
    return True


check("async fetch ordering", async_fetch_ordering)

def config_atomic_write():
    """配置写入必须原子；半截配置要能抢救，不能静默全丢"""
    import json as _json
    import shutil as _sh
    import tempfile as _tf
    fails = []

    def ck(cond, why):
        if not cond:
            fails.append(why)

    real = APP_CONFIG.CONFIG_PATH
    d = _tf.mkdtemp(prefix="ds_cfg_")
    p = os.path.join(d, "config.json")
    APP_CONFIG.CONFIG_PATH = p
    try:
        cfg = {"font_scale": 1.35, "color_theme": "aurora", "hotkeys": True,
               "opacity": 0.78, "pos_x": 1840, "pos_y": 320,
               "update_url": "https://example.com/update.json"}
        L.save_config(cfg)
        got = L.load_config()
        ck(got.get("font_scale") == 1.35, "正常写入读不回: %r" % (got,))
        ck(got.get("color_theme") == "aurora", "正常写入丢键: %r" % (got,))
        # 原子替换不该留临时文件
        ck(not os.path.exists(p + ".tmp"),
           "os.replace 没清掉临时文件: " + str(os.listdir(d)))
        names = os.listdir(d)
        ck(names == ["config.json"], "目录里有意料之外的残留: %r" % (names,))

        # --- 半截配置：模拟写入中途进程被杀留下的现场
        text = _json.dumps(cfg, ensure_ascii=False, indent=2)
        for frac, min_keys in ((0.40, 2), (0.70, 5), (0.95, 5)):
            with open(p, "w", encoding="utf-8") as f:
                f.write(text[:int(len(text) * frac)])
            salv = L.load_config()
            ck(len(salv) >= min_keys,
               "截断 %d%% 只救回 %d 个键（应 >=%d）：%r"
               % (int(frac * 100), len(salv), min_keys, salv))
            ck(isinstance(salv, dict), "截断 %d%% 返回的不是 dict" % int(frac * 100))
        # 抢救出的键必须类型正确（不能把数字读成字符串这类）
        ck(isinstance(salv.get("font_scale"), float),
           "font_scale 类型被读错: %r" % (type(salv.get("font_scale")),))
        ck(salv.get("hotkeys") is True, "hotkeys 布尔值读错: %r" % (salv.get("hotkeys"),))
        # 损坏现场要留档
        ck(os.path.exists(p + ".corrupt"), "损坏配置没留 .corrupt 供排查")

        # --- 键名引号被截断的极端形态（旧实现的假引号坑）
        with open(p, "w", encoding="utf-8") as f:
            f.write(text[:int(len(text) * 0.15)])
        s15 = L.load_config()
        ck(isinstance(s15, dict), "键名中途截断返回的不是 dict: %r" % (s15,))

        # --- 写一半失败时原配置必须完好（M7 判别锚点）
        #     json.dump 遇到不可序列化对象会在已写出一半时抛 TypeError。
        #     原子写：异常发生在临时文件上，CONFIG_PATH 一字未动。
        #     直接截断写：原文件已被 destroy 成半截 JSON，配置全丢。
        good = {"font_scale": 1.35, "color_theme": "aurora", "hotkeys": True}
        L.save_config(good)
        baseline = L.load_config()
        ck(baseline.get("font_scale") == 1.35, "前置写入失败: %r" % (baseline,))
        broken = {"a": 1, "b": 2, "bad": object(), "c": 4}
        try:
            L.save_config(broken)
        except Exception:
            pass                      # save_config 内部已兜住，这里只是防御
        after = L.load_config()
        ck(after.get("font_scale") == 1.35,
           "写一半失败把原配置毁了：%r" % (after,))
        ck(after.get("color_theme") == "aurora",
           "写一半失败丢了 color_theme：%r" % (after,))
        # 半截残留若存在（原文件路径），也不该是损坏的主配置
        raw = ""
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                raw = f.read()
        try:
            json.loads(raw) if raw else None
            intact = True
        except Exception:
            intact = False
        ck(intact or after.get("font_scale") == 1.35,
           "主配置损坏且无法抢救：%r" % (raw[:80],))

        # --- 文件不存在时返回空 dict（不是 rescue 路径）
        os.remove(p)
        for extra in (".corrupt", ".tmp"):
            q = p + extra
            if os.path.exists(q):
                os.remove(q)
        ck(L.load_config() == {}, "无配置文件时不该返回非空")

    finally:
        APP_CONFIG.CONFIG_PATH = real
        _sh.rmtree(d, ignore_errors=True)
    for w in fails:
        check("config atomic write",
              lambda w=w: (_ for _ in ()).throw(AssertionError(w)))
    return True


check("config atomic write", config_atomic_write)


def _fake_http_factory(by_prefix):
    """字体下载安全测试的假 urlopen 工厂。

    返回 (fake_urlopen, noop)。by_prefix 形如 {url_prefix: bytes}，
    匹配的 URL 前缀返回预设字节；其余抛 RuntimeError 模拟下载失败。
    兼容 urllib 传入的 Request 对象与裸 URL 两种形态。
    """
    class _R:
        headers = {}
        def __init__(self, data):
            from io import BytesIO
            self._b = BytesIO(data)
        def read(self, n=-1):
            return self._b.read(n if n and n > 0 else -1)
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
    def _fake(req, timeout=90):
        url = req.full_url if hasattr(req, "full_url") else req
        for pref, data in by_prefix.items():
            if url.startswith(pref):
                return _R(data)
        raise RuntimeError("no fake for " + str(url))
    return _fake, (lambda: None)


import zipfile as _zip

def font_download_security():
    """字体下载安全加固：来源白名单 / 路径穿越 / 非字体不喂 Qt"""
    import tempfile as _tf
    from PySide6.QtCore import QObject as _QObject
    fails = []

    def ck(cond, why):
        if not cond:
            fails.append(why)

    real = F.urllib.request.urlopen

    def run(entry, by_prefix, udir):
        fh, _ = _fake_http_factory(by_prefix)
        F.urllib.request.urlopen = fh
        prev = F.USER_FONT_DIR
        F.USER_FONT_DIR = udir
        try:
            return L.download_font(entry)
        finally:
            F.urllib.request.urlopen = real
            F.USER_FONT_DIR = prev

    # 1) 白名单判定
    ck(L._font_url_allowed("https://cdn.jsdelivr.net/gh/x/y.ttf"),
       "jsdelivr 应放行")
    ck(L._font_url_allowed("https://github.com/x/releases/download/v/A.ttf"),
       "github release 应放行")
    ck(L._font_url_allowed("https://ghproxy.net/https://github.com/x/y.ttf"),
       "代理透传 github 应放行")
    ck(L._font_url_allowed("https://registry.npmmirror.com/@fontpkg/x/-/x.tgz"),
       "阿里 npm 镜像应放行（字体 npm 包备用源）")
    ck(not L._font_url_allowed("http://cdn.jsdelivr.net/gh/x/y.ttf"),
       "裸 http 应拒绝")
    ck(not L._font_url_allowed("https://evil.example.com/x.ttf"),
       "任意外站应拒绝")
    ck(not L._font_url_allowed("https://ghproxy.net/https://evil.example.com/x.ttf"),
       "代理嵌套非白名单应拒绝")

    # 2) 来源不在白名单 → 抛错、不落盘
    d = _tf.mkdtemp(prefix="ds_fsec_")
    with open(os.path.join(d, "keep.txt"), "w") as f:
        f.write("x")
    try:
        entry = {"id": "noto", "name": "测试", "files": [
            ("font.ttf", ["https://evil.example.com/font.ttf"])]}
        try:
            run(entry, {"https://evil.example.com/font.ttf": b"BYTES"}, d)
            ck(False, "外站来源竟然下载成功")
        except RuntimeError as ex:
            ck("不在白名单" in str(ex), "外站来源应被拒绝: " + str(ex))
        ck(not os.path.exists(os.path.join(d, "font.ttf")),
           "拒绝来源不应落盘文件")
    finally:
        import shutil as _sh
        _sh.rmtree(d, ignore_errors=True)

    # 3) 路径穿越 + 非字体不喂 Qt（防段错误）
    #    用「父目录 / work 子目录」嵌套，让 ../evil.ttf 解析到测试自管的父目录，
    #    整体 rmtree 清理，避免污染共享的 %TEMP% 导致后续基线误报。
    parent = _tf.mkdtemp(prefix="ds_fsec2_")
    d = os.path.join(parent, "work")
    os.makedirs(d)
    import io as _io
    buf = _io.BytesIO()
    with _zip.ZipFile(buf, "w") as z:
        z.writestr("../evil.ttf", b"X" * 1024)
        # Valid TrueType magic so the extraction path is exercised. The bytes
        # after the header are not a real font, so Qt loading is stubbed below.
        z.writestr("good.ttf", b"\x00\x01\x00\x00" + b"G" * 2044)
    buf.seek(0)
    real_load = L.load_font_file
    L.load_font_file = lambda _p: []
    try:
        entry = {"id": "noto", "name": "z", "zip": True, "files": [
            ("bundle.zip", ["https://github.com/x/bundle.zip"])]}
        fams = run(entry, {"https://github.com/x/bundle.zip": buf.getvalue()}, d)
        evil = os.path.normpath(os.path.join(d, "..", "evil.ttf"))  # = parent/evil.ttf
        ck(not os.path.exists(evil), "路径穿越文件不应被写出: " + evil)
        ck(os.path.exists(os.path.join(d, "good.ttf")),
           "合法文件名应被解压到 fonts 目录")
        ck(isinstance(fams, list) and not fams,
           "非字体被 magic 校验拦截，返回空而非崩溃")
    finally:
        L.load_font_file = real_load
        import shutil as _sh
        _sh.rmtree(parent, ignore_errors=True)

    # 4) magic 校验是真正的闸：非字体文件（坏文件 / 用户手放）绝不能交给 Qt 字体
    #    解析器——否则会在 C++ 层直接段错误（segfault，Python try 抓不到），整个程序
    #    一启动就崩。用间谍确认 addApplicationFont 对非字体文件根本不被调用。
    import PySide6.QtGui as _QtGui
    _calls = []
    _real_add = _QtGui.QFontDatabase.addApplicationFont
    def _spy(p):
        _calls.append(p)
        return -1                      # 假装加载失败，但不应被调用到
    _QtGui.QFontDatabase.addApplicationFont = _spy
    try:
        d3 = _tf.mkdtemp(prefix="ds_fsec3_")
        bad = os.path.join(d3, "bad.ttf")
        with open(bad, "wb") as f:
            f.write(b"NOT-A-FONT" * 100)
        L.load_font_file(bad)
        ck(not _calls,
           "非字体文件被 magic 拦截，不应调用 addApplicationFont（防段错误）")
    finally:
        _QtGui.QFontDatabase.addApplicationFont = _real_add
        import shutil as _sh
        _sh.rmtree(d3, ignore_errors=True)

    # 5) 钉死的 sha256 不符 → 拒绝、绝不加载来历不明文件
    d4 = _tf.mkdtemp(prefix="ds_fsec4_")
    F.urllib.request.urlopen = _fake_http_factory({
        "https://cdn.jsdelivr.net/gh/x/A.ttf": b"TAMPERED-CONTENT",
    })[0]
    prev4 = F.USER_FONT_DIR
    F.USER_FONT_DIR = d4
    try:
        entry = {"id": "noto", "name": "测试", "sha256": "0" * 64,
                 "files": [("A.ttf", ["https://cdn.jsdelivr.net/gh/x/A.ttf"])]}
        try:
            L.download_font(entry)
            ck(False, "哈希不符竟然通过")
        except RuntimeError as ex:
            ck("sha256" in str(ex), "哈希不符应被拒绝: " + str(ex))
    finally:
        F.urllib.request.urlopen = real
        F.USER_FONT_DIR = prev4
        import shutil as _sh
        _sh.rmtree(d4, ignore_errors=True)

    for w in fails:
        check("font download security",
              lambda w=w: (_ for _ in ()).throw(AssertionError(w)))
    return True


check("font download security", font_download_security)



print("[27] 省电：隐藏即停帧、静止不空转重绘")

def idle_power():
    from PySide6.QtCore import QVariantAnimation
    ov.show()
    ov.song = {"title": "t", "artist": "a", "source": "qq", "cover": None}
    ov.lines = [[i * 3.0, "第%d句" % i] for i in range(20)]
    ov.words = {}
    ov.status = "PLAYING"

    # 播放：必须持续重绘（帧率可配 karaoke_fps，断言用的是活动帧率而非硬编码 33）
    assert ov._needs_repaint() is True
    ov._on_frame()
    assert ov._timer.interval() == ov._frame_ms, ov._timer.interval()

    # 暂停且无动画：不该再重绘，定时器降到巡检频率
    ov.status = "PAUSED"
    ov._line_anim.stop()
    ov._size_anim.stop()
    ov._pause_anim.stop()
    ov._ctrl_anim.stop()
    assert ov._needs_repaint() is False
    for _ in range(3):
        ov._on_frame()
    assert ov._timer.interval() == 250, ov._timer.interval()
    assert ov._last_frame_pos == ov._lyric_pos()

    # 等待态：卡片完全静态（10.1.2.10 静态语义），不该重绘，巡检降到 500ms
    ov.song = None
    ov._line_anim.stop()
    ov._size_anim.stop()
    ov._pause_anim.stop()
    ov._ctrl_anim.stop()
    assert ov._needs_repaint() is False
    for _ in range(3):
        ov._on_frame()
    assert ov._timer.interval() == 500, ov._timer.interval()

    # 隐藏：定时器整条停掉；重新可见要能自己恢复
    ov.hide()
    assert ov._timer.isActive() is False, "隐藏后帧定时器还在跑"
    ov.show()
    assert ov._timer.isActive() is True, "重新显示后帧定时器没恢复"
check("idle power", idle_power)


print("[28] UI 美化：柔和描边 / 下拉箭头 / 圆角裁图 / 分段轨道对比度")
def ui_polish():
    from PySide6.QtGui import QPainter, QFont, QFontMetrics

    # ---- 描边层数可配：默认单层（省 strokePath），halo_layers=2 回双层 ----
    ov.cfg["halo_layers"] = 1
    L._HALO_PENS_CACHE.clear()
    pens = L.LyricOverlay._halo_pens(ov, 3.4)
    assert len(pens) == 1, "默认应为单层描边，实际 %d" % len(pens)
    ov.cfg["halo_layers"] = 2
    L._HALO_PENS_CACHE.clear()
    pens = L.LyricOverlay._halo_pens(ov, 3.4)
    assert len(pens) == 2, "halo_layers=2 应为双层，实际 %d" % len(pens)
    outer, inner = pens
    assert outer.width() > inner.width(), (outer.width(), inner.width())
    assert outer.color().alpha() < inner.color().alpha(), \
        "外圈必须比内圈淡（外圈负责柔和过渡，内圈负责边缘清晰度）"
    ov.cfg.pop("halo_layers", None)
    L._HALO_PENS_CACHE.clear()
    assert L.LyricOverlay._halo_pens(ov, 0) == (), "halo_w<=0 时不应产生描边"

    # ---- 描边真的铺到了字外：同一个字，带描边的墨迹必须更多 ----
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(26)
    fm = QFontMetrics(f)

    def ink(with_halo):
        pm = QPixmap(120, 48)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        ov._draw_plain(p, "国", 12, 36, f, fm, 3.4, 255, halo_on=with_halo)
        p.end()
        img = pm.toImage()
        n = 0
        for y in range(0, img.height(), 2):
            for x in range(0, img.width(), 2):
                if img.pixelColor(x, y).alpha() > 8:
                    n += 1
        return n

    a, b = ink(True), ink(False)
    assert a > b, "柔和描边没铺到字外（带描边 %d vs 纯填充 %d）" % (a, b)

    # ---- 圆角裁图：四角必须透明，中心必须保留 ----
    src = QPixmap(40, 40)
    src.fill(QColor(255, 0, 0))
    rp = L.round_pixmap(src, 12)
    ri = rp.toImage()
    assert ri.pixelColor(0, 0).alpha() == 0, "圆角外应透明（QLabel 的 border-radius 不裁子图）"
    assert ri.pixelColor(20, 20).alpha() > 200, "中心不该被裁掉"

    # ---- 下拉箭头：必须落到一张真实存在的图，且不能再出现 CSS 三角写法 ----
    url = L.combo_arrow_url()
    assert url, "下拉箭头图未生成"
    assert os.path.exists(url.replace("/", os.sep)), "箭头图路径不存在：%s" % url

    # ---- 分段选择器轨道必须明显比卡片底更深，否则控件会「飘」在卡片上 ----
    # 注意用 grab() 而不是 render()：本环境下 QWidget.render(pixmap) 画不出任何东西
    # （全透明），grab() 才真的走一遍 paintEvent。早先测试 [16] 里的 render() 就是空转。
    seg = L.Segmented([("a", "甲"), ("b", "乙")], "a", h=30)
    from ui_theme import THEMES as _THEMES
    dark = _THEMES["ink"]["dark"]
    seg.set_theme(dark)                          # 轨道色现在来自主题令牌
    seg.resize(200, 30)
    simg = seg.grab().toImage()

    def lum(c):
        return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()

    track = simg.pixelColor(180, 15)               # 右半段未选中，露出的应是轨道
    pill = simg.pixelColor(60, 15)                 # 左半段是选中滑块（主色）
    card_deep = QColor(dark.surface_raised)         # 卡片底（暗色 raised 面）
    assert track.alpha() == 255, "轨道没画出来（采样全透明说明 grab 失败）"
    assert lum(track) < lum(card_deep) - 4, \
        "分段轨道不够深，会糊在卡片里（轨道 %.1f vs 卡片 %.1f）" % (lum(track), lum(card_deep))
    assert lum(pill) > lum(card_deep) + 20, "选中滑块没画出来（采样 %.1f）" % lum(pill)

    # ---- 面板：屏保按钮已从「通栏高饱和主色」降级为描边式，箭头也不再是方块 ----
    ov._open_panel()
    p = _settings_panel(ov)
    sv = [b for b in p.findChildren(L.QPushButton) if b.objectName() == "saver"]
    assert len(sv) == 1, "屏保按钮应恰好一个，实际 %d 个（%s）" \
        % (len(sv), [b.objectName() for b in p.findChildren(L.QPushButton)])
    assert sv[0].text() == "立即进入屏保"
    qss = p.styleSheet()
    assert "QPushButton#saver" in qss
    assert "border-left: 4px solid transparent" not in qss, \
        "Qt 的 QSS 不支持 CSS 三角写法（会渲染成方块），不该再出现"
    assert "image: url(" in qss, "下拉箭头应引用真实图片"
check("ui polish", ui_polish)


print("[28b] 浅色对比度门禁：歌词 / 译文 / 强调色 / 迷你按钮 / 分段轨道")
def light_contrast_gate():
    """把「浅色可读」变成可断言的数字。

    这些坑都是同一类：深色写死的透明度/颜色被浅色外观原样继承。
    2.0.13 曾经出现迷你模式按钮 1.10:1、非当前歌词 1.49:1、译文 1.05:1、
    封面强调色 2.59:1 —— 肉眼能发现，但拦不住下一次回归。
    """
    import ui_theme as T
    import lyrics_view as V

    def _lum(c):
        r, g, b = T.rgb_of(c)
        return 0.299 * r + 0.587 * g + 0.114 * b

    light = T.THEMES["ink"]["light"]
    canvas = V.LyricsCanvas(lambda s: s)
    canvas.set_theme(light)
    # 「正在播放」舞台固定为 QQ 音乐式深色封面背景，歌词对比度以舞台底色计算。
    bg = canvas._bg

    # ---- 非当前歌词行：大字号 >= 3:1（远到第 5 行也不能掉下去）----
    for dist in range(1, 6):
        ink = canvas._lyric_ink(255).red()
        ratio = T.contrast_ratio(
            T.blend(QColor(ink, canvas._lyric_ink(255).green(),
                           canvas._lyric_ink(255).blue()), bg,
                       canvas._dim_alpha(dist) / 255.0), bg)
        assert ratio >= 3.0, \
            "舞台第 %d 行歌词只有 %.2f:1（应 >= 3:1）" % (dist, ratio)

    # ---- 当前行「未唱部分」也要看得见 ----
    ghost = T.blend(canvas._text, bg, canvas._ghost_ink().alpha() / 255.0)
    assert T.contrast_ratio(ghost, bg) >= 3.0, "当前行未唱部分 < 3:1"

    # ---- 译文（13px 小字）：>= 4.5:1 ----
    tr = canvas._trans_ink(150)
    ratio = T.contrast_ratio(
        T.blend(canvas._text2, bg, tr.alpha() / 255.0), bg)
    assert ratio >= 4.5, "舞台译文只有 %.2f:1（应 >= 4.5:1）" % ratio

    # ---- 封面取色的强调色：任意浅色封面都要压到 4.5:1 ----
    for hexc in ("#EF704D", "#F7A8B8", "#F2C14E", "#C9E4DE", "#FFFFFF"):
        out = T.readable_on(hexc, bg, 4.5)
        ratio = T.contrast_ratio(out, bg)
        assert ratio >= 4.45, "封面色 %s 压暗后只有 %.2f:1" % (hexc, ratio)

    # ---- 凹槽必须比卡片更深：深浅两套外观都要成立 ----
    for theme in (T.THEMES["ink"]["dark"], T.THEMES["ink"]["light"],
                  T.THEMES["celadon"]["dark"], T.THEMES["celadon"]["light"]):
        assert _lum(theme.surface_sunken) < _lum(theme.surface_raised) - 4, \
            "%s/%s 的凹槽不比卡片深（分段控件会浮在卡片上）" % (
                theme.id, theme.appearance)

    # ---- 迷你模式按钮必须拿到主题，且文字可读 ----
    bar = V.TitleBar(lambda s: s)
    bar.set_theme(light)
    mini = bar.quick_buttons["mini"]
    assert mini._theme is light, "标题栏没把主题传给迷你模式按钮"
    pal = mini._palette()
    assert T.contrast_ratio(pal["text"], light.surface_raised) >= 4.5, \
        "迷你按钮文字 %.2f:1（应 >= 4.5:1）" % T.contrast_ratio(
            pal["text"], light.surface_raised)

    # ---- 分段控件：选中文字压在选中底上，未选文字压在轨道上 ----
    for theme in (light, T.THEMES["ink"]["dark"]):
        seg = V.ui_glass.GlassButton("甲", variant=V.ui_glass.SEGMENT)
        seg.set_theme(theme)
        pal = seg._palette()
        seg.setChecked(True)
        assert T.contrast_ratio(pal["text"], pal["surface"]) >= 4.5, \
            "%s 选中段文字对比不足" % theme.appearance
        assert T.contrast_ratio(pal["text_muted"], pal["track"]) >= 3.0, \
            "%s 未选段文字对比不足" % theme.appearance
check("light contrast gate", light_contrast_gate)

print("[28c] 标题栏左上角：永远显示应用身份（图标 + 应用名），页面名只是 crumb")
def titlebar_identity():
    import lyrics_view as V
    bar = V.TitleBar(lambda s: s)
    # 应用名常驻标题栏左上角，不随页面切换而变
    assert bar.app_name.text() == "桌面歌词", bar.app_name.text()
    # 应用图标用真实 icon.png，不是随手画的字形
    pm = bar.app_icon.pixmap()
    assert not pm.isNull(), "标题栏没有应用图标"
    assert pm.width() >= 16, pm.width()
    # 侧栏不再重复一份品牌块（否则 40px 内出现两次应用名）
    sb = V.Sidebar(lambda s: s)
    labels = [w for w in sb.findChildren(QWidget)
              if isinstance(w, QLabel) and w.objectName() == "brandname"]
    assert not labels, "侧栏还有重复的品牌名"
    # 页面名仍然保留为一条 crumb（辅助信息，不抢左上角）
    assert bar.page_label.objectName() == "pagecrumb"
    assert bar.page_label.text() == "正在播放"
check("titlebar app identity", titlebar_identity)


print("[29] 菜单 / 弹层皮肤：右键菜单、托盘菜单、下拉弹层、对话框都不能漏成原生白底")
def popup_skin():
    from PySide6.QtWidgets import QMenu, QComboBox, QMessageBox

    DARK = L.ui_theme.MENU_BG
    theme = ov._current_theme()
    # 菜单/弹层现在跟随主题（浅色外观下就该是浅底），所以判据改成
    # 「底色等于当前主题的 raised 面」，而不是写死某个深色十六进制。
    SKIN = theme.surface_raised if theme is not None else DARK

    def is_skinned(m):
        """同一个判据在断言和变异自检里复用，避免"检测逻辑本身失效"。"""
        return SKIN in (m.styleSheet() or "")

    # ---- 右键菜单必须套深色皮肤 ----
    # 历史 bug：_show_menu 里漏了 setStyleSheet，于是弹出的是系统原生白底菜单，
    # 和整套深色 UI 直接打架。拆出 _build_context_menu 就是为了这里能拿到对象断言。
    menu = ov._build_context_menu()
    assert menu.styleSheet(), "右键菜单没套任何样式表，会退化成系统原生白底菜单"
    assert is_skinned(menu), "右键菜单底色不是统一深色（%r）" % menu.styleSheet()[:40]
    mq = menu.styleSheet()
    assert "font-family" in mq, \
        "菜单缺 font-family：菜单是顶层弹出窗口，不继承面板 QSS，中文会渲染成方框"
    assert "border-radius: 10px" in mq, "菜单圆角丢了"
    # 子菜单会继承父菜单的样式表，仍要存在
    subs = [a.menu() for a in menu.actions() if a.menu() is not None]
    assert subs, "右键菜单应当有子菜单（样式 / 显示模式 / 悬浮窗 / 摆放位置）"
    texts = [a.text() for a in menu.actions()]
    assert "退出" in texts, "右键菜单缺「退出」项：%s" % texts

    # ---- 子菜单箭头 / 勾选标记必须落到真实图片 ----
    # Qt 的 QSS 画不出 CSS 三角（会渲染成小方块），只能换 PNG。
    for kind in ("menu_arrow", "menu_check"):
        u = L.ui_icon_url(kind)
        assert u, "%s 图标未生成" % kind
        assert os.path.exists(u.replace("/", os.sep)), "%s 路径不存在：%s" % (kind, u)

    # ---- 托盘菜单同样要套皮肤（托盘不一定建起来，在则校验）----
    tray_menu = getattr(ov, "_tray_menu", None)
    if tray_menu is not None:
        assert is_skinned(tray_menu), "托盘菜单没套皮肤"

    # ---- 设置面板里的下拉框：弹层容器必须去掉白边 ----
    # QComboBox 的下拉是个 Qt 私有 QFrame 子类 QComboBoxPrivateContainer，
    # 深色 view 外面包着一圈白边；只有类名选择器能命中它（.QFrame 匹配不到）。
    ov._open_panel()
    combos = _settings_panel(ov).findChildren(QComboBox)
    assert combos, "设置面板里应当有下拉框"
    for cb in combos:
        L.fix_combo_popup(cb)
        view = cb.view()
        pop = view.window() if view is not None else None
        if pop is not None and pop is not cb:
            css = pop.styleSheet()
            assert "QComboBoxPrivateContainer" in css, \
                "下拉弹层白边只能用类名选择器去掉（.QFrame 命中不了这个私有子类）"
            assert "border: none" in css, "下拉弹层仍留着白边"

    # ---- 对话框不能再用 QMessageBox.about/warning 的原生白底 ----
    box = L.build_message_box(None, "关于 桌面歌词", "桌面歌词 v%s" % L.APP_VERSION,
                              "测试信息", accent=ov.accent1)
    assert isinstance(box, QMessageBox)
    bq = box.styleSheet()
    assert DARK in bq, "对话框没套深色皮肤（原生 QMessageBox.about 是白底）"
    assert "QMessageBox QPushButton" in bq, "对话框按钮没跟着皮肤走"
    box.deleteLater()

    # ---- 变异自检：判据必须真能分辨「套了皮」和「没套皮」 ----
    assert is_skinned(menu) is True
    bare = QMenu(ov)
    bare.addAction("x")
    assert is_skinned(bare) is False, "空菜单竟被判为已套皮肤——上面的断言本身失效"
    bare.deleteLater()
    menu.deleteLater()
check("popup skin", popup_skin)

print("[30] UI 质感：卡拉OK柔性波前 / 质感令牌一致 / 无占位符残留")
def ui_texture():
    from PySide6.QtGui import QFont, QFontMetrics, QPainter, QIcon

    # ---- karaoke_color：端点、夹取、单调 ----
    ac = QColor("#ff5c8a")
    c0 = L.karaoke_color(ac, 0.0, 108)
    c1 = L.karaoke_color(ac, 1.0, 108)
    assert (c0.red(), c0.green(), c0.blue()) == (255, 255, 255), "t=0 应是白（未唱）"
    assert c0.alpha() == 108, c0.alpha()
    assert (c1.red(), c1.green(), c1.blue()) == (ac.red(), ac.green(), ac.blue()), \
        "t=1 应是封面主色"
    assert c1.alpha() == 252, c1.alpha()
    assert L.karaoke_color(ac, -5, 108).alpha() == 108, "t<0 必须夹到 0"
    assert L.karaoke_color(ac, 9, 108).alpha() == 252, "t>1 必须夹到 1"
    alphas = [L.karaoke_color(ac, t / 10.0, 108).alpha() for t in range(11)]
    assert alphas == sorted(alphas), "透明度必须随 t 单调递增：%s" % alphas

    # ---- 柔性波前：正在唱的那个字必须真的画出横向渐变 ----
    # 判据用「字内左半 / 右半的墨色是否不同」——关掉 soft edge 时整字平色，两侧应几乎一样；
    # 打开时沿字宽铺渐变，靠近"已唱"的一侧必须明显更偏主色。
    ov.set_style_mode("native")
    ov.song = {"title": "t", "artist": "a", "source": "qq", "cover": None}
    ov.cover_pix = None
    ov.accent1, ov.accent2 = ac, QColor("#ffa24a")
    ov.bg_color = L.pill_bg_color(ac)
    ov.offset = 0.0
    TEXT = "唱过一段未唱的字"
    ov.lines = [[0.0, TEXT], [8.0, "下一句"]]
    ov.words = {0: [[float(i), 1.0, ch] for i, ch in enumerate(TEXT)]}
    ov.trans, ov._trans_map = [], {}
    ov.duration = 60.0
    ov._current_text, ov._next_text = TEXT, "下一句"
    ov.cur_idx, ov.status = 0, "PLAYING"
    ov._line_t = 1.0
    ov.glow = ov.show_trans = ov.show_time = ov.show_cover = False
    ov._current_pos = lambda: 4.5              # 下标 4 的字正好唱到一半

    f = ov._font_cur(ov._px(30))
    fm = QFontMetrics(f)
    x0 = 10.0
    cs = fm.horizontalAdvance(TEXT[:4])        # 前 4 字占宽 → 活动字起点
    cw = fm.horizontalAdvance(TEXT[4])

    def green_profile(soft):
        """返回活动字左 25% / 右 25% 两处的代表墨色绿通道值。

        主色 #ff5c8a 的绿通道(92)远低于未唱的白(255)，所以"越偏主色 → 绿通道越小"。
        """
        _geo.KARAOKE_SOFT_EDGE = soft
        pm = QPixmap(700, 70)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        ov._draw_karaoke(p, TEXT, x0, 50, f, fm, 0, 0.0, halo_on=False)
        p.end()
        img = pm.toImage()

        def sample(frac):
            x = int(x0 + cs + cw * frac)
            best, bg = None, 999
            for y in range(img.height()):
                c = img.pixelColor(x, y)
                if c.alpha() > 40 and c.green() < bg:   # 取该列最"实"的像素
                    bg, best = c.green(), c
            return best.green() if best is not None else None

        return sample(0.18), sample(0.82)

    gl_s, gr_s = green_profile(True)
    gl_f, gr_f = green_profile(False)
    _geo.KARAOKE_SOFT_EDGE = True

    assert gl_s is not None and gr_s is not None, "活动字没画出来（取样全空）"
    assert gl_s < gr_s - 15, \
        "柔性波前没生效：活动字左右两侧应明显不同（左 %s vs 右 %s）" % (gl_s, gr_s)
    assert abs(gl_f - gr_f) <= 6, \
        "关掉 soft edge 后整字应是平色（左 %s vs 右 %s）——这条正是上一条的对照" % (gl_f, gr_f)

    # ---- 质感令牌：面板 QSS 必须真的引用了令牌，且不能有占位符残留 ----
    ov._open_panel()
    qss = _settings_panel(ov).styleSheet()
    theme = ov._current_theme()
    assert ("border-radius: %dpx" % L.UI_R_CARD) in qss, "卡片圆角没走 UI_R_CARD 令牌"
    # 凹槽已从写死的 UI_GROOVE 换成主题令牌：断言凹槽色确实来自当前主题，
    # 而不是又退回某个硬编码十六进制。
    assert theme.surface_sunken in qss, \
        "凹槽底色没走主题 surface_sunken（当前主题 %s）" % theme.id
    for ph in ("__A__", "__AL__", "__R_CARD__", "__R_CTRL__", "__R_ICON__",
               "__HI__", "__LO__", "__MID__", "__ARROW__", "__CARD_TOP__",
               "__CARD_BODY__", "__CARD_BOT__", "__CTRL_TOP__", "__CTRL_BOT__",
               "__GROOVE__"):
        assert ph not in qss, "面板 QSS 残留占位符 %s —— 面板会整块掉样式" % ph

    # ---- 菜单项图标：选中态必须换深色（否则浅灰图标压在主色高亮上会糊） ----
    ic = L.make_menu_icon("gear")
    nrm = ic.pixmap(32, 32, QIcon.Mode.Normal)
    sel = ic.pixmap(32, 32, QIcon.Mode.Selected)
    assert not nrm.isNull() and not sel.isNull(), "菜单图标没生成"

    def mean_lum(pm):
        img = pm.toImage()
        tot = cnt = 0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() > 40:
                    tot += 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
                    cnt += 1
        return (tot / cnt) if cnt else 0.0

    assert mean_lum(sel) < mean_lum(nrm) - 40, \
        "菜单图标的 Selected 态必须是深色（普通 %0.f / 选中 %0.f）" % (mean_lum(nrm), mean_lum(sel))

    del ov._current_pos
check("ui texture", ui_texture)


# ---------------------------------------------------------------------------
print("[31] 配置沙箱：巡检临时改写配置后必须可靠还原")
# ---------------------------------------------------------------------------


def cfg_sandbox():
    """`_cfg_sandbox` 的隔离自测（全部在临时目录里跑，不碰真实配置）。

    这一组守的是「巡检脚本把用户配置搞坏 / 搞丢」这一类事故，具体包括：
    备份路径必须按脚本名区分（旧版三个脚本共用一条路径，并行时互相删备份）、
    往返还原要一字不差、备份被删时不许崩（旧版正是在这里 FileNotFoundError，
    真实断言全过却以退出码 1 收场）、原本没有配置时不许留下临时桩、
    残留锁按 pid 存活立刻抢占（而不是白等整个 timeout）、读不出 pid 时退回 mtime 判定、
    真有人在跑则等满超时而不是硬闯。
    """
    import _cfg_sandbox as cs
    tmp = tempfile.mkdtemp(prefix="cfgbox_")
    saved_paths = (cs.CFG, cs.LOCK, cs.LEGACY_BAK)
    saved_state = dict(cs._state)
    cs.CFG = os.path.join(tmp, "config.json")
    cs.LOCK = cs.CFG + ".sandbox.lock"
    cs.LEGACY_BAK = cs.CFG + ".prevbak"
    real = '{"style": "glass", "font_scale": 1.25}'

    def read(p):
        with open(p, encoding="utf-8") as f:
            return f.read()

    def write(p, s):
        with open(p, "w", encoding="utf-8") as f:
            f.write(s)

    try:
        # ① 备份路径要带脚本名（旧版共用同一路径 → 并行互相删备份）
        assert os.path.basename(cs.bak_path()).startswith("config.json.prevbak."), cs.bak_path()
        assert cs.bak_path() != cs.LEGACY_BAK

        # ② 有配置：临时桩必须真生效，还原必须一字不差，收尾不留痕
        write(cs.CFG, real)
        cs.begin(hotkeys=False, idle_saver=False)
        assert json.loads(read(cs.CFG)) == {"hotkeys": False, "idle_saver": False}
        assert read(cs.bak_path()) == real, "备份里必须是原配置"
        assert os.path.exists(cs.LOCK), "沙箱应当持锁"
        cs.restore()
        assert read(cs.CFG) == real, "还原后必须与原配置一字不差"
        assert not os.path.exists(cs.bak_path()), "备份文件应当被清掉"
        assert not os.path.exists(cs.LOCK), "锁应当被放掉"

        # ③ 备份被别处删掉时，还原不许抛（旧版就是在这里崩的）
        write(cs.CFG, real)
        cs.begin(hotkeys=False)
        os.remove(cs.bak_path())
        cs.restore()                                  # 不抛即通过

        # ④ 原本没有配置 → 退出后不能留下临时桩冒充用户配置
        os.remove(cs.CFG)
        cs.begin(idle_saver=False)
        assert os.path.exists(cs.CFG), "沙箱生效期间应当有临时配置"
        cs.restore()
        assert not os.path.exists(cs.CFG), "原本无配置时不该留下临时桩"

        # ⑤ 残留锁：持有进程已死 → 必须**立刻**抢占
        #    （只看 mtime 会让上次崩溃留下的锁把下一次运行白等整个 timeout）
        write(cs.LOCK, "999999")                   # 这个 pid 必然不存在
        t0 = time.time()
        assert cs._acquire_lock(timeout=5.0) is True, "持有者已消失的锁应当被抢占"
        assert time.time() - t0 < 1.0, "pid 已死就该立刻抢，不该等 mtime 变陈旧"
        cs._release_lock()

        # ⑥ pid 读不出来时退回 mtime 判定：够旧的锁也该抢
        write(cs.LOCK, "not-a-pid")
        os.utime(cs.LOCK, (time.time() - cs.LOCK_STALE - 5,) * 2)
        assert cs._acquire_lock(timeout=0.1) is True, "读不出 pid 时应当按 mtime 抢陈旧锁"
        cs._release_lock()

        # ⑦ 真有人在跑（pid 活着）：应当等满超时，而不是硬闯
        write(cs.LOCK, str(os.getpid()))           # 自己 = 活着的持有者
        t0 = time.time()
        got = cs._acquire_lock(timeout=0.6)
        waited = time.time() - t0
        assert got is False, "活锁不该被抢"
        assert waited >= 0.5, "应当等满超时（实等 %.2fs）" % waited
        cs._release_lock()

        # ⑧ 上下文管理器同样要还原
        write(cs.CFG, real)
        with cs.sandbox(glow=False):
            assert json.loads(read(cs.CFG)) == {"glow": False}
        assert read(cs.CFG) == real
    finally:
        cs.CFG, cs.LOCK, cs.LEGACY_BAK = saved_paths
        cs._state.clear()
        cs._state.update(saved_state)      # 交还真实沙箱的状态，别让收尾还原变空操作
        shutil.rmtree(tmp, ignore_errors=True)


check("cfg sandbox", cfg_sandbox)


# ---------------------------------------------------------------------------
print("[32] 悬停控制条避让 / 首句入场落点 / 换歌清残句")
# ---------------------------------------------------------------------------


def _jump_size_anim():
    """把尺寸动画直接跳到终点：离屏环境没有事件循环，不跳的话窗口尺寸不动"""
    ov._size_anim.setCurrentTime(ov._size_anim.duration())


def hover_avoid():
    """悬停控制条必须完全落到内容区之外。

    旧版胶囊锚死窗口右下角、悬停不让布局让位，实测 5 种样式里 3 种会把
    下一句歌词盖住，进度条和时间文本也必然被压。现在悬停时窗口底部为
    胶囊预留一行，绘制与测试都从 `_content_rect()` 取同一几何。
    """
    fake_song()
    ov._ctrl_t = 0.0
    for style in L.STYLE_NAMES:
        ov.set_style_mode(style)
        ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
        ov._hovered = False
        ov._relayout()
        _jump_size_anim()
        h0 = ov.height()
        m = ov._margin()

        ov._hovered = True                       # 进入悬停：窗口为胶囊让位
        ov._relayout()
        _jump_size_anim()
        h1 = ov.height()
        assert h1 >= h0 + ov.CTRL_H, (style, h0, h1)
        card, cr = ov._content_rect(), ov._ctrl_rect()
        assert not card.intersects(cr), (style, card, cr)
        assert cr.bottom() <= ov.height() - m + 0.5, (style, cr.bottom(), ov.height() - m)

        ov._on_ctrl_anim(0.0)                    # 离开悬停：胶囊淡出后收回预留行
        _jump_size_anim()
        assert abs(ov.height() - h0) <= 2, (style, h0, ov.height())

    # 探针自检：完整复现旧版行为 —— 预留行归零 + 胶囊锚回窗口底边（现在锚的
    # 是内容区下缘，光归零预留行已经压不到内容了），上面的断言必须真的会失败
    ov.set_style_mode("glass")
    ov._relayout()
    _jump_size_anim()
    ov._hovered = True
    ov._ctrl_reserve = lambda: 0
    orig_rect = L.LyricOverlay._ctrl_rect
    L.LyricOverlay._ctrl_rect = lambda self: QRectF(
        self.width() - self._margin() - self.CTRL_N * self.CTRL_CELL - 8,
        self.height() - self._margin() - self.CTRL_H,
        self.CTRL_N * self.CTRL_CELL + 8, self.CTRL_H)
    try:
        _jump_size_anim()
        assert ov._content_rect().intersects(ov._ctrl_rect()), "变异未被触发：避让断言是恒真的"
    finally:
        del ov._ctrl_reserve
        L.LyricOverlay._ctrl_rect = orig_rect
    ov._hovered = False
check("hover 控制条不压内容", hover_avoid)


def ctrl_capsule_dark():
    """控制条胶囊必须是深色玻璃，不能被上游漏下的白色画刷整块填白。

    根因：_draw_progress 画完白色滑块后没有复位画刷，而 _paint_controls 用
    drawPath(bg) 画 1px 边框 —— drawPath 会顺带用「当前画刷」填充路径，于是
    整条胶囊被涂成 #ffffff，在浅色壁纸上糊成一坨（就是「菜单显示异常、可读性
    差」那张截图）。修复：进度条用 save/restore 兜底 + _stroke() 统一在描边
    前强制 NoBrush。
    """

    def sample(style):
        fake_song()
        ov.set_style_mode(style)
        ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
        ov.status = "PLAYING"
        ov._hovered = True
        ov._ctrl_t = 1.0
        ov._relayout()
        _jump_size_anim()
        img = ov.grab().toImage()
        sx = img.width() / max(1, ov.width())
        r = ov._ctrl_rect()
        # 取胶囊内靠上的一条水平带（避开图标），命中顶部内高光也不影响"深色"判断
        y = int((r.top() + r.height() * 0.30) * sx)
        xs = [int(x * sx) for x in range(int(r.left() + r.height() / 2),
                                         max(int(r.left() + r.height() / 2) + 1,
                                             int(r.right() - r.height() / 2)), 3)]
        px = [img.pixelColor(x, y) for x in xs if 0 <= x < img.width()]
        px = [c for c in px if c.alpha() > 0]
        assert px, (style, "采样点全透明：胶囊根本没画出来")
        px.sort(key=lambda c: c.red() + c.green() + c.blue())
        return px[len(px) // 2]                                  # 中位色，抗单点噪声

    for style in L.STYLE_NAMES:
        c = sample(style)
        assert c.alpha() > 150, (style, "胶囊透明度异常", c.alpha())
        assert max(c.red(), c.green(), c.blue()) < 90, \
            (style, "控制条被填成亮色块（画刷泄漏）", c.red(), c.green(), c.blue())

    # 变异自检：把 _stroke 换回"不复位画刷 + 当前画刷是白"的旧行为，上面的
    # 深色断言必须真的翻车 —— 否则恒真断言和通过断言长得一模一样
    orig = L.LyricOverlay._stroke
    L.LyricOverlay._stroke = lambda self, p, path, pen: (
        p.setBrush(QColor(255, 255, 255)), p.setPen(pen), p.drawPath(path))
    try:
        c = sample("glass")
        still_dark = c.alpha() > 150 and max(c.red(), c.green(), c.blue()) < 90
        assert not still_dark, "变异未被触发：胶囊颜色断言是恒真的"
    finally:
        L.LyricOverlay._stroke = orig
    ov._hovered = False
check("控制条是深色玻璃（非白块）", ctrl_capsule_dark)


def hover_no_squish():
    """加高动画期间内容区不许被压扁（卡片主题上是一次可见塌陷）。

    `_content_rect` 原本是「当前窗口高 − 边距 − 预留行」：悬停刚触发时窗口还是
    旧高度、预留行却已经生效 → 内容区先被切掉一整行（48px），再随 300ms 加高
    动画弹回来。iOS 这种整块实心卡片的主题上就是一次明显塌陷，胶囊跟着卡片
    下缘上下滑、还被窗口边切掉一截。现在内容尺寸只由 _relayout 决定。
    """
    fake_song()
    ov.set_style_mode("ios")
    ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
    ov.status = "PLAYING"
    ov._hovered = False
    ov._relayout()
    _jump_size_anim()
    card0 = QRectF(ov._content_rect())
    assert card0.height() > 0, "内容区高度不应为 0（_layout_size 没生效？）"

    ov._hovered = True
    ov._relayout()
    dur = ov._size_anim.duration()
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        ov._size_anim.setCurrentTime(dur * frac)
        card = ov._content_rect()
        assert abs(card.height() - card0.height()) < 0.5, \
            (frac, card0.height(), card.height(), "加高动画期间内容区不许塌陷")
        assert abs(card.width() - card0.width()) < 0.5, (frac, card0.width(), card.width())
    _jump_size_anim()

    # 变异自检：换回「按当前窗口高反推」的旧公式，上面必须翻车
    orig = L.LyricOverlay._content_rect

    def old_rect(self):
        mm = self._margin()
        return QRectF(mm, mm, self.width() - 2 * mm,
                      self.height() - 2 * mm - self._ctrl_reserve())

    L.LyricOverlay._content_rect = old_rect
    try:
        ov._hovered = False
        ov._relayout()
        _jump_size_anim()
        base = QRectF(ov._content_rect())
        ov._hovered = True
        ov._relayout()
        ov._size_anim.setCurrentTime(0)
        squashed = abs(ov._content_rect().height() - base.height()) > 0.5
        assert squashed, "变异未被触发：塌陷断言是恒真的"
    finally:
        L.LyricOverlay._content_rect = orig
    ov._hovered = False
    ov._relayout()
    _jump_size_anim()
check("加高动画不压内容（无塌陷）", hover_no_squish)


def hover_no_flap():
    """悬停加高/收回全程，胶囊与内容在屏幕上的位置必须钉死不动。

    旧版胶囊锚窗口底边：悬停加高的 300ms 动画里胶囊跟着底边下滑 48px，鼠标
    指着的点变成透明像素 —— 本窗口是逐像素命中的分层窗口（alpha=0 处直接
    穿透），OS 立刻判定「离开」→ 收回预留行 → 光标又指回胶囊 → 再进入 …
    无限循环，表现就是用户报的「悬停时乱跳」。另：鼠标从内容移向胶囊要跨过
    中间的透明间隙，OS 也会发 leave —— 淡出改由帧循环轮询全局光标触发。
    """
    fake_song()
    ov.set_style_mode("glass")
    ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
    ov.status = "PLAYING"
    ov._hovered = False
    ov._ctrl_t = 1.0                       # 不参与几何，只是让两次取样可比
    ov._relayout()
    _jump_size_anim()
    cr0 = QRectF(ov._ctrl_rect())
    card0 = QRectF(ov._content_rect())
    pos0 = QPoint(ov.pos())

    ov._hovered = True                     # 进入悬停：窗口加高，胶囊不许挪
    ov._relayout()
    _jump_size_anim()
    assert ov.pos() == pos0, (ov.pos(), pos0, "free 摆放不该因悬停挪窗")
    card1 = ov._content_rect()
    assert card1.topLeft() == card0.topLeft(), (card0, card1, "内容区不该被悬停挪动")
    cr1 = ov._ctrl_rect()
    assert cr1.topLeft() == cr0.topLeft(), (cr0.topLeft(), cr1.topLeft(),
                                            "胶囊不该跟着窗口底边滑走")

    # 淡出走轮询：光标还在窗口矩形内（哪怕 OS 因透明像素已报 leave）不收条，
    # 真出了矩形才收。光标打桩在 _cursor_global，不碰真实鼠标。
    real_cursor = ov._cursor_global
    inside = ov.mapToGlobal(QPoint(int(ov.width() / 2), int(ov.height() / 2)))
    outside = inside + QPoint(100000, 100000)
    try:
        ov._hovered = True
        ov._animate_ctrl(1.0)
        ov._cursor_global = lambda: inside
        ov._on_frame()
        assert float(ov._ctrl_anim.endValue()) == 1.0, "光标还在悬浮层内不许触发淡出"

        ov._cursor_global = lambda: outside
        ov._on_frame()
        assert (ov._ctrl_anim.state() == QVariantAnimation.Running
                and float(ov._ctrl_anim.endValue()) == 0.0), "光标真出了窗口矩形才收条"
        ov._on_ctrl_anim(0.0)              # 淡出播完：收回预留行
        assert not ov._hovered, "淡出结束后必须收回预留行"
    finally:
        ov._cursor_global = real_cursor
    ov._hovered = False
    ov._ctrl_t = 0.0

    # 变异自检：把胶囊换回「锚窗口底边」的旧行为，上面的“不挪动”断言必须翻车
    orig_rect = L.LyricOverlay._ctrl_rect

    def old_rect(self):
        w = self.CTRL_N * self.CTRL_CELL + 8
        m = self._margin()
        return QRectF(self.width() - m - w, self.height() - m - self.CTRL_H, w,
                      self.CTRL_H)

    L.LyricOverlay._ctrl_rect = old_rect
    try:
        ov._hovered = False
        ov._relayout()
        _jump_size_anim()
        a = ov._ctrl_rect().topLeft()
        ov._hovered = True
        ov._relayout()
        _jump_size_anim()
        b = ov._ctrl_rect().topLeft()
        assert a != b, "变异未被触发：胶囊锚点断言是恒真的"
    finally:
        L.LyricOverlay._ctrl_rect = orig_rect
    ov._hovered = False
    ov._relayout()
    _jump_size_anim()
check("悬停加高不挪胶囊 / 光标轮询防抖", hover_no_flap)


def first_line_slot():
    """前奏期第一句直接占当前行（未唱态：逐字进度按 pos 实时算，此刻全暗、
    无填色），下一行挂第二句；唱到时逐字自然点亮，不再有"当前行显示歌名/
    纯音乐占位、第一句缩在下一行小字里"的状态 —— 用户会当成"第一行歌词不
    显示"（纯音乐占位更是误导，明明有歌词）。"""
    fake_song()
    # 前面的用例动过「歌词偏移」滑块；这个用例按绝对时间断言行号，
    # 必须把偏移归零，否则 9.0s 会被偏移拉回第一句（真正的用例泄漏）。
    saved_offset = ov.offset
    ov.offset = 0.0
    ov.lines = [[5.0, "第一句歌词"], [8.0, "第二句歌词"]]
    ov.words = {}
    ov.trans = []
    ov._trans_map = {}
    ov._reset_line_state()
    ov._line_t = 1.0
    ov.anim_style = "slide"
    ov.status = "PLAYING"

    karaoke_texts, plain_texts = [], []
    ov._draw_karaoke = lambda p, text, *a, **k: karaoke_texts.append(text)
    ov._draw_plain = lambda p, text, *a, **k: plain_texts.append(text)
    try:
        # 前奏（pos=0）：第一句已在当前行，下一行是第二句
        ov.anchor_pos = 0.0
        ov.anchor_ts = time.monotonic()
        ov._on_frame()
        assert (ov.cur_idx, ov._current_text, ov._next_text) == (0, "第一句歌词", "第二句歌词"), \
            (ov.cur_idx, ov._current_text, ov._next_text)
        karaoke_texts.clear()
        plain_texts.clear()
        _render()
        assert karaoke_texts == ["第一句歌词"], \
            (karaoke_texts, plain_texts, "前奏期当前行必须是第一句（未唱态走卡拉OK渲染）")
        assert not any("纯音乐" in t or "第一句歌词" in t for t in plain_texts), \
            (plain_texts, "第一句不许再缩在下一行小字里，占位文案也不许出现")

        # 唱到第一句：状态不切换（行已就位，不重播入场动画），卡拉OK照常走
        ov.anchor_pos = 6.0
        ov.anchor_ts = time.monotonic()
        ov._line_anim.stop()               # 把前奏开始时播的入场动画停下来
        ov._line_t = 1.0
        ov._on_frame()
        assert ov._current_text == "第一句歌词", ov._current_text
        assert ov._line_anim.state() != QVariantAnimation.Running, \
            "第一句已在位，唱到时不该重播入场动画"
        n = len(karaoke_texts)
        _render()
        assert len(karaoke_texts) > n, "有歌词的当前行必须走卡拉OK"

        # 第一句不能被跳过：9s 时当前行应是第二句（文本变了 → 入场动画照播）
        ov.anchor_pos = 9.0
        ov.anchor_ts = time.monotonic()
        ov._on_frame()
        assert ov._current_text == "第二句歌词", (
            ov._current_text, "pos=%.2f" % ov._lyric_pos(),
            "offset=%r" % ov.offset, "idx=%r" % ov.cur_idx,
            "lines=%r" % (ov.lines,), "status=%r" % ov.status)
        assert ov._line_anim.state() == QVariantAnimation.Running, "切行必须带入场动画"

        # 变异自检：把前奏回退换回旧行为（当前行空、第一句压在下一行），上面的
        # "当前行=第一句"断言必须翻车
        orig = L.LyricOverlay._prelude_texts
        L.LyricOverlay._prelude_texts = lambda self: ("", self.lines[0][1])
        try:
            ov._reset_line_state()
            ov.anchor_pos = 0.0
            ov.anchor_ts = time.monotonic()
            ov._on_frame()
            still = ov._current_text == "第一句歌词"
            assert not still, "变异未被触发：前奏断言是恒真的"
        finally:
            L.LyricOverlay._prelude_texts = orig
    finally:
        del ov._draw_karaoke
        del ov._draw_plain
        ov.offset = saved_offset
    ov._reset_line_state()
check("首句入场落点", first_line_slot)


def no_lyric_hint_scope():
    """「♫ 纯音乐或暂无歌词」只许在真没歌词时出现。

    有歌词但还没唱到时当前行是第一句（未唱态），不该看到占位文案 ——
    那会让人以为歌词丢了（用户反馈截图里前奏期显示"纯音乐或暂无歌词"
    就是这个坑）。"""
    fake_song()
    ov.set_style_mode("glass")
    ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
    ov.status = "PLAYING"

    plain_texts = []
    ov._draw_plain = lambda p, text, *a, **k: plain_texts.append(text)
    try:
        # 真没歌词：显示占位
        ov.lines = []
        ov._reset_line_state()
        ov._relayout()
        plain_texts.clear()
        _render()
        assert any("纯音乐" in t for t in plain_texts), \
            (plain_texts, "真没歌词时必须有纯音乐占位")

        # 有歌词、前奏期：不许出现占位
        ov.lines = [[30.0, "前奏很长的一句"], [40.0, "第二句"]]
        ov._reset_line_state()
        ov.anchor_pos = 10.0
        ov.anchor_ts = time.monotonic()
        ov._on_frame()
        ov._relayout()
        _jump_size_anim()
        plain_texts.clear()
        _render()
        assert not any("纯音乐" in t for t in plain_texts), \
            (plain_texts, "有歌词但还没唱到时不许显示纯音乐占位")
        assert any("前奏很长的一句" in t for t in plain_texts) or ov._current_text == "前奏很长的一句", \
            (plain_texts, ov._current_text, "前奏期第一句必须可见")
    finally:
        del ov._draw_plain
    ov._reset_line_state()
check("纯音乐占位只在真没歌词时出现", no_lyric_hint_scope)


def song_switch_clears():
    """换歌 / 重取歌词后、新内容到达前，上一首的残句必须清掉。

    旧版只归零 cur_idx 不清 _current_text/_next_text，新歌歌词没到时
    （lines == []，主循环整段跳过），上一首最后一句会画在新歌歌名位置上。
    """
    fake_song()
    assert ov._current_text
    ov._apply_media(None)                    # 播放器停播：整行状态一起清
    assert (ov.cur_idx, ov._current_text, ov._next_text) == (-1, "", ""), \
        (ov.cur_idx, ov._current_text, ov._next_text)

    fake_song()
    ov._req_id += 1
    ov._on_fetched((ov._req_id, [], {}, None, []))   # 新歌词到达（空 = 纯音乐）
    assert (ov.cur_idx, ov._current_text, ov._next_text) == (-1, "", ""), \
        (ov.cur_idx, ov._current_text, ov._next_text)
check("换歌清残句", song_switch_clears)


def clamp_to_screen():
    """窗口必须整个落在所在屏幕的工作区里（自由摆放贴边 / 悬停加高都一样）。

    用户实测两个症状同根因：自由摆放的窗口停在屏幕边缘外 → 卡片被屏幕裁掉
    一块；悬停为控制条加高的 48px 朝屏幕外侧长 → 控制条整行落到屏幕外"出
    不来"。现在任何尺寸变化 / 拖拽 / 显示 / 恢复配置都会把窗口夹回工作区。
    """
    fake_song()
    ov.set_style_mode("glass")
    ov.glow = ov.show_trans = ov.show_time = ov.show_cover = True
    ov.status = "PLAYING"
    ov._hovered = False
    ov.pos_preset = L.POS_FREE
    ov._relayout()
    _jump_size_anim()
    avail = ov.screen().availableGeometry()

    # ① 单元：夹屏函数本身要把屏外窗口拉回工作区
    ov.move(avail.right() + 120, avail.bottom() + 80)
    ov._clamp_into_screen()
    g = ov.frameGeometry()
    assert (g.left() >= avail.left() and g.top() >= avail.top()
            and g.right() <= avail.right() and g.bottom() <= avail.bottom()), (g, avail)

    # ② 集成：贴着工作区底缘时悬停加高，控制条不许落到屏幕外
    ov.move(avail.left() + 60, avail.bottom() - ov.height() + 1)
    ov._hovered = True
    ov._relayout()
    _jump_size_anim()
    g = ov.frameGeometry()
    assert g.bottom() <= avail.bottom(), (g.bottom(), avail.bottom(), "悬停加高后窗口底越过工作区")
    cap_bottom = g.top() + int(ov._ctrl_rect().bottom())
    assert cap_bottom <= avail.bottom(), (cap_bottom, avail.bottom(), "控制条落到屏幕外")

    # ③ 离开悬停、收回预留行之后窗口仍要完整在工作区内
    ov._on_ctrl_anim(0.0)
    _jump_size_anim()
    g = ov.frameGeometry()
    assert g.bottom() <= avail.bottom() and g.top() >= avail.top(), (g, avail)

    # 变异自检：禁用夹屏，②的悬停加高必须把窗口顶出工作区
    orig = L.LyricOverlay._clamp_into_screen
    L.LyricOverlay._clamp_into_screen = lambda self: None
    try:
        ov.move(avail.left() + 60, avail.bottom() - ov.height() + 1)
        ov._hovered = True
        ov._relayout()
        _jump_size_anim()
        assert ov.frameGeometry().bottom() > avail.bottom(), \
            "变异未被触发：夹屏断言是恒真的"
    finally:
        L.LyricOverlay._clamp_into_screen = orig
        ov._hovered = False
        ov._relayout()
        _jump_size_anim()
check("窗口夹回屏幕工作区", clamp_to_screen)


print("[33] 悬停淡入启动脉冲不复位悬停态（控制条只展开一半）")
def ctrl_fadein_pulse():
    """QVariantAnimation 在 setEndValue()（state 还是 Stopped）就会同步发一次
    valueChanged(起始值)。从 ctrl_t=0 淡入时这个值是 0.0，旧 _on_ctrl_anim 把
    它误判成「淡出结束」→ 复位 _hovered → _relayout 收回 48px 预留行 → 窗口
    塌回矮高度、胶囊却淡到全不透明，36px 高的胶囊被裁得只剩几像素 —— 用户看到
    的「控制条只展开一半」，且随歌词长度变化（换行触发 _relayout 重启加高动画）
    时机一变就随机复现。修复：_animate_ctrl 装弹期间抑制该脉冲。"""
    fake_song()
    ov.set_style_mode("glass")
    ov.status = "PLAYING"

    def jump_ctrl():
        ov._ctrl_anim.setCurrentTime(ov._ctrl_anim.duration())

    ov._hovered = False
    ov._ctrl_t = 0.0
    ov._relayout()
    _jump_size_anim()
    base_h = ov.height()

    # 走 enterEvent 的真实路径：enter → 加高动画 Running → 150ms 后淡入
    ov._hovered = True
    ov._relayout()
    assert ov._size_anim.state() == QPropertyAnimation.Running
    _jump_size_anim()
    hover_h = ov.height()
    assert hover_h - base_h == ov._ctrl_reserve(), (base_h, hover_h)
    ov._show_ctrl_if_hover()               # singleShot(150) 到期后的真实调用
    jump_ctrl()                            # 淡入播完（真实 tick 也会发 1.0）
    assert ov._hovered is True, "淡入的启动脉冲不许复位悬停态"
    assert abs(float(ov._ctrl_t) - 1.0) < 1e-6, ov._ctrl_t
    assert ov.height() == hover_h, (ov.height(), hover_h, "淡入期间窗口不许塌回")
    cr = QRectF(ov._ctrl_rect())
    assert cr.bottom() <= ov.height() and cr.top() >= 0, \
        (cr, ov.height(), "胶囊必须完整落在窗口内")

    # 正常淡出仍然要收回预留行（抑制脉冲不能把真淡出也拦了）
    ov._animate_ctrl(0.0)
    jump_ctrl()
    assert not ov._hovered, "淡出结束后必须收回预留行"
    ov._relayout()
    _jump_size_anim()
    assert ov.height() == base_h, (ov.height(), base_h)

    # 变异自检：换回「装弹不设抑制标志」的旧 _animate_ctrl，上面的悬停态
    # 断言必须翻车（证明测试真的逮得住这个时序 bug）
    orig_anim = L.LyricOverlay._animate_ctrl

    def old_animate(self, target):
        self._ctrl_anim.stop()
        self._ctrl_anim.setStartValue(self._ctrl_t)
        self._ctrl_anim.setEndValue(target)
        self._ctrl_anim.start()

    L.LyricOverlay._animate_ctrl = old_animate
    try:
        ov._hovered = False
        ov._ctrl_t = 0.0
        ov._relayout()
        _jump_size_anim()
        ov._hovered = True
        ov._relayout()
        _jump_size_anim()
        ov._show_ctrl_if_hover()           # 旧代码：启动脉冲 0.0 → 复位悬停
        assert not ov._hovered, "变异未被触发：启动脉冲断言是恒真的"
    finally:
        L.LyricOverlay._animate_ctrl = orig_anim
        ov._hovered = False
        ov._ctrl_t = 0.0
        ov._relayout()
        _jump_size_anim()
check("悬停淡入启动脉冲不复位悬停态", ctrl_fadein_pulse)


print("[34] 窄窗悬停：胶囊两端都不得被窗口裁掉")
def ctrl_narrow_window():
    """胶囊宽 212 固定不随字号缩放，而原生浮字「短歌词 + font_scale 0.7」的
    窗口最小宽只有约 202px（ios 约 207px）—— _ctrl_rect 右锚定
    `width - m - 212` 会算出负的左边，胶囊左端（上一首按钮整格）被窗口裁掉。
    修复：悬停时窗口宽度保底 `_ctrl_min_window_w()`（300ms 动画顺带加宽），
    `_ctrl_rect` 再把矩形夹回窗口内兜底；收回悬停后窗口缩回原尺寸。"""
    fake_song()
    ov.set_style_mode("native")
    ov.font_scale = 0.7
    ov.lines = [[0.0, "一百遍"], [3.0, "又一百遍"]]
    ov.words = {}
    ov.trans = []
    ov._trans_map = {}
    ov.show_trans = ov.show_time = ov.show_cover = False
    ov._reset_line_state()
    ov._line_t = 1.0
    ov._current_text = "一百遍"
    ov._next_text = "又一百遍"
    ov.status = "PLAYING"
    ov._hovered = False
    ov._ctrl_t = 0.0
    ov._relayout()
    _jump_size_anim()
    base_w = ov.width()
    assert base_w < ov._ctrl_min_window_w(), \
        (base_w, "前提：原生短句窗口确实装不下胶囊")

    ov._hovered = True
    ov._relayout()
    _jump_size_anim()
    w = ov.width()
    assert w >= ov._ctrl_min_window_w(), (w, "悬停时窗口必须装得下整条胶囊")
    r = QRectF(ov._ctrl_rect())
    assert r.left() >= 0 and r.right() <= w, (r, w, "胶囊两端都不许出窗")

    # 收回悬停：窗口缩回窄尺寸。202px 的窗口物理上装不下 212px 的胶囊，
    # 但此刻胶囊透明度为 0 且不参与命中（_ctrl_t<0.5 直接 -1），露头无害；
    # 这里只断言夹回兜底把左端拉回了窗内
    ov._hovered = False
    ov._relayout()
    _jump_size_anim()
    assert ov.width() == base_w, (ov.width(), base_w)
    r2 = QRectF(ov._ctrl_rect())
    assert r2.left() >= 0, (r2, "夹回兜底：左端不得为负")

    # 变异自检：去掉宽度保底，右侧出窗断言必须翻车
    orig = L.LyricOverlay._ctrl_min_window_w
    L.LyricOverlay._ctrl_min_window_w = lambda self: 0
    try:
        ov._hovered = True
        ov._relayout()
        _jump_size_anim()
        r3 = QRectF(ov._ctrl_rect())
        assert r3.right() > ov.width() or r3.left() < 0, \
            "变异未被触发：胶囊出窗断言是恒真的"
    finally:
        L.LyricOverlay._ctrl_min_window_w = orig
        ov._hovered = False
        ov._relayout()
        _jump_size_anim()
check("窄窗悬停胶囊不出窗", ctrl_narrow_window)


print("[35] 配色主题：固定色板换肤 / 封面取色回落 / 色板点击 / 托盘勾选")
def color_theme20():
    """v2.0 配色主题全链路：
    · apply_color_theme 切 fixed 并持久化，主副色与色板定义一致；
    · set_color_mode("auto") 回落封面取色（无封面 → 默认蓝紫），配置同步；
    · 非法主题 id 不生效；托盘勾选态与 color_mode/color_theme 严格一致；
    · ThemeSwatches 点击发射 changed、auto 模式点任意色板即切 fixed、
      fixed 模式点已选色板不重复发射。"""
    # 1) 固定主题：颜色与持久化
    ov.apply_color_theme("rose")
    assert ov.color_mode == "fixed" and ov.color_theme == "rose", \
        (ov.color_mode, ov.color_theme)
    t = L.COLOR_THEME_MAP["rose"]
    assert ov.accent1.name().upper() == QColor(t[2]).name().upper(), ov.accent1.name()
    assert ov.accent2.name().upper() == QColor(t[3]).name().upper(), ov.accent2.name()
    assert ov.bg_color == L.pill_bg_color(ov.accent1)
    assert ov.cfg.get("color_mode") == "fixed" and ov.cfg.get("color_theme") == "rose"

    # 2) 换主题 + 非法 id 不生效
    ov.apply_color_theme("amber")
    assert ov.accent1.name().upper() == \
        QColor(L.COLOR_THEME_MAP["amber"][2]).name().upper()
    ov.apply_color_theme("nope")
    assert ov.color_theme == "amber", ov.color_theme

    # 3) auto 回落（此刻无封面 → 默认蓝紫）
    ov.cover_pix = None
    ov.set_color_mode("auto")
    assert ov.color_mode == "auto"
    assert ov.accent1.name().upper() == L.DEFAULT_ACCENT1.name().upper(), \
        ov.accent1.name()
    assert ov.cfg.get("color_mode") == "auto"

    # 4) 托盘勾选态与配色状态严格一致
    assert ov._color_auto_action.isChecked()
    assert not any(a.isChecked() for a in ov._color_actions.values())
    ov.apply_color_theme("mint")
    assert not ov._color_auto_action.isChecked()
    checked = [k for k, a in ov._color_actions.items() if a.isChecked()]
    assert checked == ["mint"], checked

    # 5) 色板点击：真实 QMouseEvent 走 mousePress/Release 全流程
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent as _QME

    def _click_chip(sw, tid):
        i = [k for k, *_r in L.COLOR_THEMES].index(tid)
        row, col = divmod(i, sw.COLS)
        pos = QPointF(col * (sw.CHIP_W + sw.GAP) + sw.CHIP_W / 2,
                      row * (sw.CHIP_H + sw.GAP) + sw.CHIP_H / 2)
        sw.mousePressEvent(_QME(QEvent.MouseButtonPress, pos,
                                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        sw.mouseReleaseEvent(_QME(QEvent.MouseButtonRelease, pos,
                                  Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))

    got = []
    sw = L.ThemeSwatches("mint")
    sw.changed.connect(got.append)
    sw.set_mode("auto")
    _click_chip(sw, "sakura")
    assert got == ["sakura"], got            # auto 模式点色板 → 发射（由面板切 fixed）
    sw.set_mode("fixed")
    sw.set_selection("sakura")
    got.clear()
    _click_chip(sw, "sakura")
    assert got == [], got                    # fixed 模式点已选色板 → 不重复发射
    _click_chip(sw, "amber")
    assert got == ["amber"], got
    # 空白缝隙点击不误触
    got.clear()
    sw.mouseReleaseEvent(_QME(QEvent.MouseButtonRelease,
                              QPointF(sw.CHIP_W + 1, 1),
                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    assert got == [], got

    # 6) 收尾还原 auto（后续测试不依赖配色状态，但别把 fixed 留进配置）
    ov.cover_pix = None
    ov.set_color_mode("auto")
check("配色主题 v2.0", color_theme20)


print("[36] 原生守护进程接入：_app_command / --supervise 转发 / 保活回落")
def watchdog_integration():
    """v2.0.1 保活守护进程 C 重构后的接入逻辑：
    · 打包产物（mock sys.frozen）下 _app_command(supervise=True) 返回原生
      watchdog.exe 命令行（带 --watch-pid），不再拉「第二份完整应用」；
    · watchdog 不存在时回落 Python 版命令行（老产物升级兼容）；
    · 源码运行永远走 Python 版命令行（带 --supervise 标记）；
    · 仓库里必须带着 tools/watchdog.exe 与其源码（发布物要随包）。"""
    import types
    real_frozen = getattr(sys, "frozen", None)
    real_exe = sys.executable
    real_file = sys.modules["lyrics_overlay"].__file__ if "lyrics_overlay" in sys.modules else __file__
    try:
        # —— 源码运行：永远 Python 版 ——
        sys.frozen = False
        cmd = L._app_command(supervise=True, watch_pid=123)
        assert cmd[-4:] == ["--supervise", "--watch-pid", "123"] or \
               cmd[-3:] == ["--supervise", "--watch-pid", "123"], cmd
        assert "watchdog.exe" not in " ".join(cmd), cmd

        # —— mock 冻结 + watchdog 就位：应返回 watchdog 命令行 ——
        fake_dir = tempfile.mkdtemp(prefix="wd_mock_")
        fake_wd = os.path.join(fake_dir, "watchdog.exe")
        fake_app = os.path.join(fake_dir, "Desktop-sing.exe")
        open(fake_wd, "wb").close()
        open(fake_app, "wb").close()
        try:
            sys.frozen = True
            sys.executable = fake_app
            cmd = L._app_command(supervise=True, watch_pid=456)
            assert cmd == [fake_wd, "--watch-pid", "456"], cmd
            # 开机自启场景（不盯现有进程）：裸 watchdog 命令行
            cmd2 = L._app_command(supervise=True)
            assert cmd2 == [fake_wd], cmd2
            # 运行命令（非 supervise）不受影响：仍是主程序自身
            cmd3 = L._app_command(supervise=False)
            assert cmd3 == [fake_app], cmd3

            # —— watchdog 缺席：回落 Python 版（老产物升级兼容）——
            os.remove(fake_wd)
            cmd4 = L._app_command(supervise=True, watch_pid=456)
            assert "watchdog.exe" not in " ".join(cmd4), cmd4
            assert cmd4[0] == fake_app and cmd4[1] == "--supervise", cmd4
        finally:
            shutil.rmtree(fake_dir, ignore_errors=True)
    finally:
        if real_frozen is None:
            try:
                del sys.frozen
            except AttributeError:
                pass
        else:
            sys.frozen = real_frozen
        sys.executable = real_exe
        sys.modules["lyrics_overlay"].__file__ = real_file

    # —— 仓库完整性：源码与产物都要在 ——
    root = os.path.dirname(os.path.abspath(__file__))
    assert os.path.isfile(os.path.join(root, "tools", "watchdog.c")), \
        "tools/watchdog.c 源码缺失"
    assert os.path.isfile(os.path.join(root, "tools", "watchdog.exe")), \
        "tools/watchdog.exe 产物缺失（发版要随包分发）"
    # —— 单实例信标：命名互斥锁（v2.0.1 替代 QLocalServer，QtNetwork 已退役）——
    pre = L._instance_alive()
    if pre:                     # 本机正跑着真实实例：只能验证探测到，不能动它
        L._close_handle(pre)
        print("  --  跳过互斥锁创建/释放断言：检测到真实实例在运行")
    else:
        h = L._acquire_instance_mutex()
        assert h, "CreateMutexW 应成功"
        p1 = L._instance_alive()          # 探测句柄必须成对关闭，泄漏会让对象存活
        assert p1 != 0, "持有互斥锁后应探测到实例存在"
        L._close_handle(h)
        L._close_handle(p1)
        p2 = L._instance_alive()
        assert p2 == 0, "释放后不应再探测到实例"
        L._close_handle(p2)
check("原生守护进程接入", watchdog_integration)


def video_site_filter():
    """浏览器里的抖音/B 站等视频页不得进入听歌统计；真实歌曲照常记录。"""
    import listening_store
    blocked = [
        {"title": "抖音精选电脑版 - 抖音旗下优质视频平台", "artist": "",
         "source": "chrome.exe"},
        {"title": "鬼畜循环", "artist": "",
         "source": "MicrosoftEdge_8wekyb3d8bbwe!"},
        {"title": "某视频 - 哔哩哔哩", "artist": "", "source": "firefox.exe"},
    ]
    for info in blocked:
        assert listening_store.is_video_site_media(info), \
            "视频网站媒体应被拦截: %r" % (info,)
    # 界面层（媒体监听）必须用同一口径拦截：统计里过滤了、舞台上却还显示
    # 「抖音精选电脑版」是 2026-11-30 的实际缺陷。
    import media.watcher as W
    for info in blocked:
        assert W._is_ignored_media(info["title"], info["artist"],
                                   info["source"]), \
            "视频网页不得进入歌词界面: %r" % (info,)
    allowed = [
        {"title": "最后一页 (Live)", "artist": "王赫野/姚晓棠",
         "source": "QQMusic.exe"},
        {"title": "Song", "artist": "Artist", "source": "chrome.exe"},
    ]
    for info in allowed:
        assert not listening_store.is_video_site_media(info), \
            "真实歌曲不应被拦截: %r" % (info,)
        assert not W._is_ignored_media(info["title"], info["artist"],
                                       info["source"]), \
            "真实歌曲不得进入歌词界面的黑名单: %r" % (info,)
    tmp = tempfile.mkdtemp(prefix="desktop-sing-smoke-listen-")
    try:
        store = listening_store.ListeningStore(
            os.path.join(tmp, "listening.json"))
        tracker = listening_store.ListeningTracker(store)
        tracker.on_media(blocked[0])
        tracker._seconds = 120.0
        tracker.flush(final=True)
        assert not store.data["sessions"], "视频网站媒体不应写入听歌统计"
        tracker.on_media(allowed[0])
        tracker._seconds = 120.0
        tracker.flush(final=True)
        rows = [r for r in store.data["sessions"]
                if r.get("t") == "最后一页 (Live)"]
        assert len(rows) == 1, "真实歌曲应写入听歌统计"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def demo_data_purged():
    """预设演示数据不得出现在听歌统计里。"""
    import listening_store
    tmp = tempfile.mkdtemp(prefix="desktop-sing-smoke-demo-")
    try:
        path = os.path.join(tmp, "listening.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"v": 1, "sessions": [
                {"d": "2026-01-01", "k": "夜航西飞\x1f演示歌手",
                 "t": "夜航西飞", "a": "演示歌手", "s": 8760.0, "n": 72,
                 "h": 19, "last": time.time()},
                {"d": "2026-01-02", "k": "抖音精选\x1f",
                 "t": "抖音精选电脑版 - 抖音旗下优质视频平台", "a": "",
                 "s": 476.0, "n": 5, "h": 19, "last": time.time()},
                {"d": "2026-01-03", "k": "江南\x1f林俊杰", "t": "江南",
                 "a": "林俊杰", "s": 269.0, "n": 1, "h": 19, "last": time.time()},
            ]}, f, ensure_ascii=False)
        store = listening_store.ListeningStore(path)
        titles = [r.get("t") for r in store.data["sessions"]]
        assert "夜航西飞" not in titles, "预设演示数据应被清除"
        assert not any("抖音" in (t or "") for t in titles), \
            "视频网站条目应被清除"
        assert "江南" in titles, "真实歌曲应保留"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


check("视频网站不进听歌统计", video_site_filter)
check("预设演示数据自动清除", demo_data_purged)

print("[18] 换歌风暴：快速连续换歌不抓词，停稳后只抓最后一首")
def media_storm_coalesce():
    calls = []
    orig = ov._start_fetch
    orig_lt = ov.listen_tracker.on_media
    ov._start_fetch = lambda info, **k: calls.append(dict(info))
    ov.listen_tracker.on_media = lambda info: None   # 别把测试歌写进真实听歌统计
    try:
        ov._media_storm["ts"] = 0.0
        for i in range(5):
            ov._apply_media({"title": "风暴%d" % i, "artist": "测试",
                             "duration": 100.0, "source": "test"})
        # 第一拍（间隔 >2s）照常抓；随后 4 拍判定为风暴，全部不抓
        assert len(calls) == 1 and calls[0]["title"] == "风暴0", calls
        ov._flush_storm()
        assert len(calls) == 2 and calls[-1]["title"] == "风暴4", calls
        # 风暴结束后的一次普通换歌（间隔 >2s）仍要立刻抓
        calls.clear()
        ov._media_storm["ts"] = 0.0
        ov._apply_media({"title": "正常换歌", "artist": "测试",
                         "duration": 200.0, "source": "test"})
        assert len(calls) == 1 and calls[0]["title"] == "正常换歌", calls
        # 空标题/空歌手：直接跳过，不建抓取槽、不新开线程
        ov._start_fetch = orig
        ov._fetch_slots.clear()
        ov._start_fetch({"title": "", "artist": "", "duration": 0})
        assert not ov._fetch_slots, ov._fetch_slots
    finally:
        ov._start_fetch = orig
        ov.listen_tracker.on_media = orig_lt
        ov._media_storm["ts"] = 0.0
        ov._media_storm["pending"] = None
        ov._storm_timer.stop()
check("media storm coalesce", media_storm_coalesce)


# ---- 收尾：注销热键、还原配置 ----
ov.hotkeys.unregister()
ov._save_position()
_cfg_sandbox.restore()
print("[cfg] 测试配置已还原")

print("\n==== 结果: %s ===="
      % ("全部通过" if not fails else "失败 %d 项: %s" % (len(fails), fails)))
sys.exit(1 if fails else 0)
