"""QQ 音乐进度条点击跳转。

背景
----
QQ 音乐的 SMTC ``try_change_playback_position_async`` 返回 ``True`` 却完全
不动（实测目标 96.9s、实际停在 87.8s），UIA 里也没有 Slider/RangeValue 可写。
剩下唯一可行的路子：找到进度条在屏幕上的矩形，按比例点一下 —— 这意味着
必须先把 QQ 的窗口摆到屏幕上。

窗口处理（踩过的坑）
--------------------
第一版直接取「该进程最宽的窗口」，结果 QQ 最小化到托盘时读到的是
``(-31992, -31081, ...)`` 这种离屏坐标，点了个寂寞。现在的顺序是：

1. 枚举该进程**所有**顶层窗口（含隐藏/最小化），按面积挑主窗；
2. 最小化就 ``SW_RESTORE``，隐藏就 ``SW_SHOW``；
3. ``SetForegroundWindow`` 后**回读确认**真的到了前台，没到就放弃；
4. 点完把用户原来的前台窗口还回去，不把人家的焦点抢走。

安全性（每一条都是为了防止误触）
--------------------------------
1. 只认「扁平长条」：高度 ≤ 6px、宽度 ≥ 窗口宽的 40%，且位置在窗口底部
   40% 以内。播放键、音量键都远高于 6px，不会被误判。
2. 点击点必须落在进度条矩形内（纵向取中线）。
3. 点完把鼠标指针放回原位。
4. 结果用 QQ 自己界面上的时间标签回验；SMTC 的位置对 QQ 不可信。
"""
import ctypes
import ctypes.wintypes as wt
import os
import re
import time

BAR_CONTROL_TYPE = 50033     # UIA ToolBar
BAR_MAX_HEIGHT = 6
BAR_MIN_RATIO = 0.40         # 进度条至少要占窗口宽度的 40%
BAR_BOTTOM_RATIO = 0.40      # 只能在窗口底部 40% 里找
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
PROC_NAMES = ("qqmusic.exe",)
_u = ctypes.windll.user32


def is_progress_bar(control_type, width, height, win_width=0, y=0, win_top=0,
                    win_height=0) -> bool:
    """这根扁长条是不是进度条。几何参数给了就一并校验位置。"""
    if control_type != BAR_CONTROL_TYPE:
        return False
    if not (0 < height <= BAR_MAX_HEIGHT):
        return False
    if width < 300:
        return False
    if win_width and width < win_width * BAR_MIN_RATIO:
        return False
    if win_height and (y - win_top) < win_height * (1.0 - BAR_BOTTOM_RATIO):
        return False
    return True


def click_point(rect, ratio):
    """进度条矩形 -> 点击坐标（纵向取中线）。"""
    left, top, width, height = rect
    r = max(0.0, min(1.0, float(ratio)))
    return (int(round(left + width * r)),
            int(round(top + max(1.0, float(height)) / 2.0)))


def parse_time(name):
    """'03:07' -> 187；不是时间返回 None。"""
    m = TIME_RE.match((name or "").strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def verdict(after, target, tol=3.0) -> bool:
    """回验：界面时间是否落到了目标附近。"""
    if after is None or target is None:
        return False
    return abs(float(after) - float(target)) <= tol


# --------------------------------------------------------------------------
# 以下需要真实桌面：窗口操作、UIA 查询、鼠标事件
# --------------------------------------------------------------------------

def _qq_pid():
    """按进程名找 QQ 音乐；找不到返回 0。"""
    try:
        import subprocess
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
            timeout=4.0, creationflags=0x08000000).stdout.decode("gbk", "ignore")
    except Exception:
        return 0
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() in PROC_NAMES:
            try:
                return int(parts[1])
            except ValueError:
                continue
    return 0


def _rect(hwnd):
    r = wt.RECT()
    _u.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def _main_hwnd(pid):
    """该进程的主窗口：所有顶层窗里面积最大的那个（含最小化/隐藏）。"""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(h, _lp):
        pid_buf = wt.DWORD()
        _u.GetWindowThreadProcessId(h, ctypes.byref(pid_buf))
        if pid_buf.value == pid:
            cls = ctypes.create_unicode_buffer(128)
            _u.GetClassNameW(h, cls, 128)
            # 跳过输入法、托盘等辅助窗
            if cls.value.startswith(("IME", "MSCTFIME")):
                return True
            left, top, width, height = _rect(h)
            if width > 200 and height > 120:
                found.append((width * height, h))
        return True

    _u.EnumWindows(cb, 0)
    if not found:
        return 0
    found.sort(reverse=True)
    return found[0][1]


def _foreground():
    return _u.GetForegroundWindow()


def _ensure_visible_and_focused(hwnd) -> bool:
    """把窗口摆到屏幕上并置前；成功后回读确认。"""
    if _u.IsIconic(wt.HWND(hwnd)):
        _u.ShowWindow(wt.HWND(hwnd), 9)          # SW_RESTORE
    elif not _u.IsWindowVisible(wt.HWND(hwnd)):
        _u.ShowWindow(wt.HWND(hwnd), 5)          # SW_SHOW
    time.sleep(0.15)
    if _foreground() == hwnd:
        return True
    # 强行置前：先挂到前台线程，再 SetForegroundWindow
    fg = _foreground()
    tid_fg = _u.GetWindowThreadProcessId(wt.HWND(fg), None)
    tid_me = _u.GetWindowThreadProcessId(wt.HWND(hwnd), None)
    attached = False
    if tid_fg and tid_me and tid_fg != tid_me:
        attached = bool(_u.AttachThreadInput(tid_me, tid_fg, True))
    try:
        _u.BringWindowToTop(wt.HWND(hwnd))
        _u.SetForegroundWindow(wt.HWND(hwnd))
        time.sleep(0.18)
    finally:
        if attached:
            _u.AttachThreadInput(tid_me, tid_fg, False)
    return _foreground() == hwnd


def main_hwnd_by_uia(pid):
    """认出真正的界面窗口，返回 hwnd（0 表示没找到）。

    不能按面积挑：QQ 有个 TipWindow 外壳（1280x745，里面只有 1 个 UIA 元素），
    真正的界面是另一个顶层窗。最小化时后者矩形是 (0,0,0,0)、元素坐标是
    (-21328,-20643)，只有 hwnd 还是有效的 —— 所以先用「元素最多的那个窗口」
    把它认出来，再拿去还原。
    """
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as UIA
    uia = comtypes.client.CreateObject(UIA.CUIAutomation,
                                       interface=UIA.IUIAutomation)
    root = uia.GetRootElement()
    cond = uia.CreatePropertyCondition(UIA.UIA_ProcessIdPropertyId, int(pid))
    wins = root.FindAll(UIA.TreeScope_Children, cond)
    best = (0, 0)
    for i in range(wins.Length):
        e = wins.GetElement(i)
        try:
            n = e.FindAll(UIA.TreeScope_Descendants,
                          uia.CreateTrueCondition()).Length
            hwnd = int(e.CurrentNativeWindowHandle)
        except Exception:
            continue
        if n > best[0] and hwnd:
            best = (n, hwnd)
    return best[1]


def _scan_element(uia, UIA, win, wrect):
    """在一个窗口元素里找进度条和时间标签。

    不用窗口矩形做过滤：实测 QQ 的子元素坐标会超出 ``GetWindowRect`` 报的
    矩形（时间标签在 y=981，而窗口底边报 929）。可靠的锚点是**时间标签** ——
    进度条就在它上方约 50~60px，且比周围任何细条都宽。
    """
    cands = []
    pairs = []
    els = win.FindAll(UIA.TreeScope_Descendants, uia.CreateTrueCondition())
    for i in range(els.Length):
        e = els.GetElement(i)
        try:
            bb = e.CurrentBoundingRectangle
            width, height = bb.right - bb.left, bb.bottom - bb.top
            if 0 < height <= BAR_MAX_HEIGHT and width >= 300:
                cands.append((bb.left, bb.top, width, height))
                continue
            sec = parse_time(e.CurrentName)
            if sec is not None:
                pairs.append((bb.top, bb.left, sec))
        except Exception:
            continue

    cur = total = None
    row_y = None
    if pairs:
        pairs.sort()
        row_y = pairs[-1][0]
        row = sorted([p for p in pairs if abs(p[0] - row_y) <= 4],
                     key=lambda p: p[1])
        if len(row) >= 2:
            cur, total = row[0][2], row[-1][2]
        else:
            cur = row[0][2]

    bar = None
    if row_y is not None:
        # 标签上方 10~80px 内、最宽的那条
        above = [c for c in cands if 10 <= row_y - (c[1] + c[3]) <= 80]
        if above:
            bar = max(above, key=lambda c: c[2])
    if bar is None and cands:
        bar = max(cands, key=lambda c: c[2])
    return bar, cur, total


def scan(pid, want_window=False):
    """返回 (进度条矩形, 当前秒, 总长秒[, 窗口hwnd, 窗口矩形])。"""
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as UIA

    empty = (None, None, None, 0, None) if want_window else (None, None, None)
    hwnd = main_hwnd_by_uia(pid)
    if not hwnd or _u.IsIconic(wt.HWND(hwnd)):
        return empty                     # 最小化时元素坐标是离屏的，没法用
    uia = comtypes.client.CreateObject(UIA.CUIAutomation,
                                       interface=UIA.IUIAutomation)
    try:
        el = uia.ElementFromHandle(wt.HWND(hwnd))
    except Exception:
        return empty
    rect = _rect(hwnd)
    if rect[2] < 100 or rect[3] < 100:
        return empty
    bar, cur, total = _scan_element(uia, UIA, el, rect)
    if not want_window:
        return bar, cur, total
    return bar, cur, total, hwnd, rect


def click_at(x, y):
    """真实鼠标点击一次，结束后还原指针。"""
    old = wt.POINT()
    _u.GetCursorPos(ctypes.byref(old))
    try:
        _u.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        _u.mouse_event(0x0002, 0, 0, 0, 0)      # LEFTDOWN
        time.sleep(0.03)
        _u.mouse_event(0x0004, 0, 0, 0, 0)      # LEFTUP
        time.sleep(0.05)
    finally:
        _u.SetCursorPos(old.x, old.y)


WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
GWL_EXSTYLE = -20


def _ex_style(hwnd):
    return _u.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE)


def _begin_pass_through(hwnd):
    """把歌词窗临时设成鼠标穿透，返回原样式（0 表示没动）。

    为什么必须这么做：桌面歌词是**置顶**的，默认盖在 QQ 播放条正上方。
    实测点击 (867,641) 命中的是我们自己的窗口（pid 就是本进程），于是
    所有点击都被自己吃掉，QQ 那边一点反应都没有。
    """
    if not hwnd:
        return 0
    try:
        old = _ex_style(hwnd)
        _u.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE,
                          old | WS_EX_TRANSPARENT | WS_EX_LAYERED)
        return old
    except Exception:
        return 0


def _end_pass_through(hwnd, old):
    if not hwnd or not old:
        return
    try:
        _u.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, old)
    except Exception:
        pass


def click_seek(ratio, duration=0.0, timeout=4.0, overlay_hwnd=0):
    """按比例点击 QQ 进度条。返回 {ok, reason, before, after, bar}。"""
    pid = _qq_pid()
    if not pid:
        return {"ok": False, "reason": "no-qq"}

    prev_fg = _foreground()
    hwnd = main_hwnd_by_uia(pid)
    if not hwnd:
        return {"ok": False, "reason": "no-window"}
    # 默认**不抢焦点**：实测抢过去也点不中（QQ 的 UIA 坐标与真实位置对不上），
    # 白白把用户的窗口换掉几秒。只有 QQ 已经在前台时才动手。
    if _foreground() != hwnd:
        return {"ok": False, "reason": "not-foreground"}
    got = scan(pid, True)
    bar, cur, total, hwnd, _wrect = got
    if not bar:
        return {"ok": False, "reason": "no-bar"}

    try:
        if hwnd and _foreground() != hwnd:
            if not _ensure_visible_and_focused(hwnd):
                return {"ok": False, "reason": "cannot-focus"}
            time.sleep(0.15)
            bar, cur, total, hwnd, _wrect = scan(pid, True)
            if not bar:
                return {"ok": False, "reason": "no-bar"}
        span = float(total or duration or 0.0)
        if span <= 0:
            return {"ok": False, "reason": "no-duration"}
        target = max(0.0, min(span, span * float(ratio)))
        x, y = click_point(bar, ratio)
        # 歌词窗盖在播放条上方，不临时穿透的话点击全被自己吃掉
        old_style = _begin_pass_through(overlay_hwnd)
        try:
            time.sleep(0.06)
            click_at(x, y)
            deadline = time.monotonic() + float(timeout)
            after = None
            while time.monotonic() < deadline:
                time.sleep(0.25)
                _b, after, _t, _h, _r = scan(pid, True)
                if verdict(after, target):
                    break
        finally:
            _end_pass_through(overlay_hwnd, old_style)
        ok = verdict(after, target)
        return {"ok": ok, "reason": "" if ok else "no-effect",
                "before": cur, "after": after, "target": target, "bar": bar}
    finally:
        # 把焦点还给用户原来的窗口，别把人家的前台抢走
        if prev_fg and prev_fg != hwnd:
            try:
                _u.SetForegroundWindow(wt.HWND(prev_fg))
            except Exception:
                pass
