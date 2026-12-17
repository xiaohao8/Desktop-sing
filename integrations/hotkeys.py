# -*- coding: utf-8 -*-
"""系统集成：全局媒体键注入与全局快捷键注册。

从 lyrics_overlay 抽出：不依赖 UI 类，只依赖 Qt 信号与 Win32。
"""
import ctypes
import threading
import traceback

from PySide6.QtCore import QObject, Signal

from app.env import log


# 播放控制：注入系统媒体键（等价于按下键盘的 播放/暂停、上一首、下一首键，
# QQ音乐 / 网易云 / Spotify / 浏览器 等接入系统媒体栏的播放器都会响应）
_MEDIA_KEY = {"toggle": 0xB3, "next": 0xB0, "prev": 0xB1}


def send_media_command(cmd: str):
    vk = _MEDIA_KEY.get(cmd)
    if not vk:
        return
    try:
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
    except Exception:
        log("media key failed: " + cmd)


# ======================================================================
# 全局快捷键：RegisterHotKey + 独立消息循环线程
#   优点：无需窗口焦点、不依赖 Qt 原生事件过滤器（跨 PySide6 版本更稳）
#   同一组热键被别的程序占用时自动跳过，不影响其它功能
# ======================================================================

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008
MOD_NOREPEAT = 0x4000

# (动作, 说明, 组合键显示, 修饰键, 虚拟键码)
HOTKEY_DEFS = [
    # 注意：Ctrl+Alt+方向键常被 Intel 显卡驱动「屏幕旋转」占用，这里改用 , / . 更稳
    ("toggle", "播放 / 暂停",    "Ctrl+Alt+P", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x50),
    ("prev",   "上一首",         "Ctrl+Alt+,", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xBC),
    ("next",   "下一首",         "Ctrl+Alt+.", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xBE),
    ("early",  "歌词提前 0.5 秒", "Ctrl+Alt+[", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xDB),
    ("late",   "歌词延后 0.5 秒", "Ctrl+Alt+]", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0xDD),
    ("show",   "显示 / 隐藏",    "Ctrl+Alt+L", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4C),
    ("panel",  "打开设置面板",    "Ctrl+Alt+S", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x53),
    ("player", "打开播放器",      "Ctrl+Alt+O", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4F),
    ("style",  "切换悬浮样式",    "Ctrl+Alt+T", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x54),
    ("mode",   "切换显示模式",    "Ctrl+Alt+D", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x44),
    ("lock",   "锁定 / 解锁位置", "Ctrl+Alt+G", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x47),
    ("saver",  "氛围屏保",        "Ctrl+Alt+B", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x42),
]


class GlobalHotkeys(QObject):
    """全局热键管理器：后台线程注册并监听 WM_HOTKEY，命中后发信号（跨线程自动排队到主线程）"""

    triggered = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ids = {}          # hotkey id -> 动作（供外部查看已生效的组合）
        self._failed = []       # 被其它程序占用的组合
        self._tid = 0
        self._running = False
        self._thread = None

    def register(self) -> bool:
        """启动热键线程并注册；重复调用安全"""
        if self._running:
            return True
        try:
            _ = ctypes.windll.user32        # 探测 Win32 API 是否可加载
        except Exception:
            return False
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _loop(self):
        # ⚠️ 必须写成 `from ctypes import wintypes` 这种显式导入：
        # 旧版用 `ctypes.wintypes.MSG()` 是**属性访问**，PyInstaller 静态分析只认
        # import 语句，于是冻结包里根本没有 ctypes.wintypes —— 本线程建 MSG 时抛
        # AttributeError 立即退出，线程级热键被系统释放，打包版全局快捷键全废
        # （2026-11-14 真机实测定位；build_exe.py 同时加了 --hidden-import 双保险）。
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        self._tid = k32.GetCurrentThreadId()
        ids, failed = {}, []
        for idx, (act, _desc, combo, mods, vk) in enumerate(HOTKEY_DEFS):
            hid = 0xB000 + idx
            try:
                if u32.RegisterHotKey(None, hid, mods, vk):
                    ids[hid] = act
                else:
                    failed.append(combo)
            except Exception:
                failed.append(combo)
        self._ids, self._failed = ids, failed
        if failed:
            log("hotkey 被占用，已跳过: " + ", ".join(failed))
        try:
            msg = wintypes.MSG()
            while True:
                r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r in (0, -1):
                    break
                if msg.message == WM_HOTKEY:
                    act = ids.get(int(msg.wParam))
                    if act:
                        self.triggered.emit(act)
        except Exception:
            # 消息循环起不来 = 热键实际已失效（线程一退出系统就释放它们）。
            # 必须清空 _ids，否则 _report_hotkeys 会照旧弹「已启用 N 项」= 假报成功。
            log("hotkey 消息循环异常退出，热键已失效: "
                + traceback.format_exc().strip().splitlines()[-1])
            self._ids, self._failed = {}, [d[2] for d in HOTKEY_DEFS]
        finally:
            for hid in list(ids):
                try:
                    u32.UnregisterHotKey(None, hid)
                except Exception:
                    pass

    def unregister(self):
        """同步注销：等热键线程退出，避免随后立刻 re-register 时相互抢占"""
        self._running = False
        if self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._tid = 0
        self._thread = None
        self._ids = {}
        self._failed = []
