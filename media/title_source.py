# -*- coding: utf-8 -*-
r"""SMTC 之外的退路：用窗口标题认曲、用墙钟累计进度。

为什么需要它
------------
网易云音乐（实测 3.1.23 微软商店版）把 SMTC 放在服务端 A/B 实验
``PH-PC-SMTC`` 里。未命中灰度的客户端**根本不注册媒体会话**：播放中
连续 20 秒轮询 ``GetSessions()`` 恒为 0，而它自己的 ``cloudmusic.elog``
里一行 SMTC 记录都没有 —— 说明 SMTCWrapper 从未初始化。设置页里也找不到
开关，因为那个开关对未命中的构建根本不显示。

社区通行的修法（BetterNCM + InfLink-rs 注入 ``msimg32.dll``）在商店版上也
走不通：客户端装在 ``C:\Program Files\WindowsApps\`` 下，实测普通用户只有
``ReadAndExecute``，写入被拒绝。

于是「只信 SMTC」在这台机器上等于「网易云完全没有歌词」。

本模块只提供两件事
------------------
* **曲目**：播放器主窗口标题。实测网易云为「曲名 - 歌手」，且随切歌更新
  （``出现又离开 (Live) - 梁博`` → ``再见太难 - 利得希``）。
* **进度**：从观察到切歌的那一刻起，**只累计该进程 WASAPI 处于 ACTIVE 的
  墙钟时间**。暂停期间不前进 —— 播放/暂停态只能靠音频会话判断，标题不变。

诚实的能力边界（都是刻意取舍，不是遗漏）
----------------------------------------
* **拖动进度条感知不到**，会持续偏差；靠既有的「歌词偏移」菜单校准。
* 应用启动时歌已经放到一半，起点只能按 0 算，**下一次切歌自动归正**。
* 拿不到总时长，``duration`` 固定 0.0（下游按「未知」处理，界面不显示时长）。

因此 **SMTC 有可用会话时必须优先走 SMTC**，这里只作退路。
"""
import ctypes
import re
import time
from ctypes import wintypes

from app.env import log


# 进程名（小写、无 .exe）→ 标题里曲名与歌手的排列顺序。
# 只收录「确定是音乐播放器」的进程：浏览器也会挂标题，但网页视频不该进歌词舞台。
# QQ 音乐 / 酷狗等一旦正常上报 SMTC 就不会走到这里，列进来只是多一层保险。
_TITLE_ORDER = {
    "cloudmusic": "title_first",
    "qqmusic": "title_first",
    "kugou": "title_first",
    "kuwo": "title_first",
}

# 标题里带这些词，说明是应用名/附属窗口，不是「曲名 - 歌手」
_JUNK_MARKS = (
    "网易云音乐", "云音乐", "qq音乐", "酷狗", "酷我",
    "netease", "cloudmusic", "桌面歌词", "迷你播放器",
)

# 分隔符要求两侧都有空白：避免把 "Loves Me Not-Taylor" 这类切错
_SEP_RE = re.compile(r"\s+[-\u2013\u2014]\s+")

SCAN_INTERVAL = 2.0     # 秒：标题轮询节奏（进度不依赖它，靠墙钟连续推进）
GONE_AFTER = 8.0        # 秒：连续读不到合格标题就认为这个源消失了

_user32 = None
_kernel32 = None
_proc_name_cache = {}   # pid -> (进程名小写, 过期时间)


def _win_apis():
    global _user32, _kernel32
    if _user32 is None:
        _user32 = ctypes.windll.user32
        _kernel32 = ctypes.windll.kernel32
    return _user32, _kernel32


def _proc_name(pid: int) -> str:
    """PID → 小写进程名（不含 .exe）；带 10 秒缓存，避免每拍都开进程句柄。"""
    if not pid:
        return ""
    now = time.monotonic()
    hit = _proc_name_cache.get(pid)
    if hit and hit[1] > now:
        return hit[0]
    name = ""
    try:
        _, k32 = _win_apis()
        h = k32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.c_ulong(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    base = buf.value.rsplit("\\", 1)[-1].lower()
                    name = base[:-4] if base.endswith(".exe") else base
            finally:
                k32.CloseHandle(h)
    except Exception:
        name = ""
    _proc_name_cache[pid] = (name, now + 10.0)
    return name


_WM_GETTEXT = 0x000D
_WM_GETTEXTLENGTH = 0x000E
_SMTO_ABORTIFHUNG = 0x0002
_TEXT_BUDGET_MS = 150


def _window_text(hwnd) -> str:
    """带超时地取窗口标题。

    ⚠️ 不能用 GetWindowTextW：它对**不属于本进程**的窗口会同步发 WM_GETTEXT，
    目标线程一旦挂起就会把调用线程一起拖住 —— 本函数跑在 SMTC 采集线程上，
    被拖住等于歌词彻底失联（2026-11-13 商店版事故的同型风险）。
    SendMessageTimeout + ABORTIFHUNG 保证最多等 150ms。
    """
    u32, _ = _win_apis()
    try:
        res = ctypes.c_size_t(0)
        if not u32.SendMessageTimeoutW(
                hwnd, _WM_GETTEXTLENGTH, 0, 0, _SMTO_ABORTIFHUNG,
                _TEXT_BUDGET_MS, ctypes.byref(res)):
            return ""
        n = int(res.value)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        if not u32.SendMessageTimeoutW(
                hwnd, _WM_GETTEXT, n + 1, ctypes.byref(buf), _SMTO_ABORTIFHUNG,
                _TEXT_BUDGET_MS, ctypes.byref(res)):
            return ""
        return buf.value or ""
    except Exception:
        return ""


def _top_level_titles():
    """列出白名单音乐进程的顶层窗口标题。

    先按 PID 过滤、再读文本：跨进程取标题是有代价的，绝不能为每个窗口都做。
    纯 user32/kernel32，不碰 COM。
    """
    u32, _ = _win_apis()
    out = []
    Proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lParam):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = _proc_name(pid.value)
        if name not in _TITLE_ORDER:
            return True
        out.append((pid.value, name, _window_text(hwnd)))
        return True

    u32.EnumWindows(Proc(cb), 0)
    return out


def parse_media_title(raw: str, order: str = "title_first"):
    """``'出现又离开 (Live) - 梁博'`` → ``(曲名, 歌手)``；不合格式返回 None。

    要求：有空白分隔的连字符、两侧都非空、且不是应用名/附属窗口标题。
    """
    text = (raw or "").strip()
    if not text or _SEP_RE.search(text) is None:
        return None
    parts = [p.strip() for p in _SEP_RE.split(text, maxsplit=1)]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    joined = (parts[0] + " " + parts[1]).lower()
    if any(mark in joined for mark in _JUNK_MARKS):
        return None
    if order == "artist_first":
        return parts[1], parts[0]
    return parts[0], parts[1]


class TitleProgressSource:
    """把「窗口标题 + WASAPI 活跃时长」折算成 SMTC 同形态的曲目/进度。"""

    def __init__(self, audio_probe):
        self._audio = audio_probe
        self._proc = ""
        self._title = ""
        self._artist = ""
        self._base_pos = 0.0      # 上一个同步点的位置（秒）
        self._base_mono = 0.0     # 该同步点的 monotonic 时刻
        self._playing = False
        self._next_scan = 0.0
        self._last_seen = 0.0
        # 枚举窗口偶尔会被系统卡住（2026-12-14：48 秒）。慢一次就退避一段，
        # 别让它每拍都去撞同一堵墙。
        self._scan_penalty = 0.0
        self._slow_log_t = 0.0

    # ---------- 内部 ----------
    def _playing_proc(self, name):
        """这个进程此刻是否真的在出声（按进程会话电平，探针拿不准时 False）。"""
        try:
            return bool(self._audio.is_active(name + ".exe"))
        except Exception:
            return False

    def _scan(self):
        """挑一个「曲目 + 谁在出声」的组合。

        以前的实现按 EnumWindows 顺序返回**第一个**合格标题：QQ 音乐最小化挂着
        《你的温度》、网易云在放时，仍会选中 QQ 并把界面锁在那首歌上（实测
        2026-12-13：pause 的 QQ 会话曾被设备电平误判成在播）。现在先收集全部
        候选，优先挑真的在出声的那个；都拿不准时保持当前进程，避免一秒一换。
        """
        cands = []
        for _pid, name, title in _top_level_titles():
            order = _TITLE_ORDER.get(name)
            if not order:
                continue
            parsed = parse_media_title(title, order)
            if parsed:
                cands.append((name, parsed[0], parsed[1],
                              self._playing_proc(name)))
        if not cands:
            return None
        playing_any = any(c[3] for c in cands)
        # 当前进程仍合格、且不是「它在静音、别人在放」→ 保持，别来回换
        for c in cands:
            if c[0] == self._proc and (c[3] or not playing_any):
                return c[0], c[1], c[2]
        for c in cands:
            if c[3]:
                return c[0], c[1], c[2]
        for c in cands:
            if c[0] == self._proc:
                return c[0], c[1], c[2]
        return cands[0][0], cands[0][1], cands[0][2]

    def _rebase(self, now):
        """把当前推算位置固化为新的同步点。"""
        self._base_pos = self.position(now)
        self._base_mono = now

    # ---------- 对外 ----------
    @property
    def engaged(self) -> bool:
        """当前是否正由本源供数（SMTC 恢复时据此复位）。"""
        return bool(self._proc)

    def reset(self):
        """SMTC 恢复供数时调用：兜底源的全部状态作废。"""
        self._proc = self._title = self._artist = ""
        self._base_pos = 0.0
        self._base_mono = 0.0
        self._playing = False
        self._last_seen = 0.0

    def position(self, now=None) -> float:
        now = time.monotonic() if now is None else now
        if not self._playing:
            return self._base_pos
        return self._base_pos + max(0.0, now - self._base_mono)

    def poll(self):
        """返回 ``{title, artist, proc, pos, duration, status}``，没有可用曲目时 None。"""
        now = time.monotonic()
        if now >= self._next_scan:
            self._next_scan = now + SCAN_INTERVAL
            t0 = time.monotonic()
            found = self._scan()
            cost = time.monotonic() - t0
            if cost > 1.2:
                # 指数退避 1→2→4→8 秒；正常一次扫描只有毫秒级
                self._scan_penalty = min(
                    8.0, max(1.0, self._scan_penalty * 2.0))
                self._next_scan = time.monotonic() + self._scan_penalty
                if time.time() - self._slow_log_t > 30.0:
                    self._slow_log_t = time.time()
                    log("标题源扫描异常缓慢：%.1fs（退避 %.0fs）"
                        % (cost, self._scan_penalty))
            else:
                self._scan_penalty = 0.0
            if found:
                proc, title, artist = found
                if proc != self._proc or (title, artist) != (self._title, self._artist):
                    # 这里刻意不打日志：采集侧现在会**常驻轮询**本源来比较「谁在播」，
                    # 被轮询 ≠ 被采用。真正切换成这个源时，_emit_external 会记一条。
                    self._proc, self._title, self._artist = proc, title, artist
                    self._base_pos = 0.0
                    self._base_mono = now
                    self._playing = False
                self._last_seen = now

        if not self._proc or (now - self._last_seen) > GONE_AFTER:
            return None

        # 播放态只认 WASAPI：标题不会告诉我们用户是按了暂停还是卡在上一句
        try:
            playing = bool(self._audio.is_active(self._proc + ".exe"))
        except Exception:
            playing = False
        if playing != self._playing:
            self._rebase(now)
            self._playing = playing
            # 同样不打日志：本源的「起点按 0 算」这个前提，只在它真的被采用时
            # 才有解释价值，由 _emit_external 在切换时提示一次。

        return {
            "title": self._title,
            "artist": self._artist,
            "proc": self._proc,
            "pos": self.position(now),
            "duration": 0.0,
            "status": "PLAYING" if self._playing else "PAUSED",
        }
