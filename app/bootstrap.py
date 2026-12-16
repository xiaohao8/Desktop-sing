# -*- coding: utf-8 -*-
"""GUI startup orchestration."""
from __future__ import annotations

import ctypes
import os
import platform
import sys
import traceback
import urllib.request

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .context import AppContext
from .runtime import ApplicationRuntime

_instance_guard = None


def _network_preflight(runtime):
    idna_ok = runtime.ensure_idna_codec()
    proxy_hint = ""
    if runtime._system_proxy_set():
        try:
            proxies = urllib.request.getproxies()
            proxy_hint = "，检测到系统代理 %s" % (
                proxies.get("https") or proxies.get("http") or "")
        except Exception:
            proxy_hint = "，检测到系统代理"
    runtime.log("联网准备：idna=%s，出口=直连优先%s"
                % ("可用" if idna_ok else "缺失", proxy_hint))


def _settle_memory():
    try:
        import gc

        gc.collect()
        gc.freeze()
    except Exception:
        pass
    try:
        # 伪句柄 -1 必须按 HANDLE（64 位）取回：ctypes 默认 restype=c_int 会把它
        # 截成 0xFFFFFFFF，SetProcessWorkingSetSize 拿到无效句柄直接失败。
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE,
                                                   ctypes.c_size_t,
                                                   ctypes.c_size_t]
        psapi.SetProcessWorkingSetSize.restype = wintypes.BOOL
        psapi.SetProcessWorkingSetSize(k32.GetCurrentProcess(),
                                       ctypes.c_size_t(-1).value,
                                       ctypes.c_size_t(-1).value)
    except Exception:
        pass


def build_runtime(argv=None, watcher_factory=None) -> ApplicationRuntime:
    import lyrics_overlay as runtime

    context = AppContext.from_runtime(runtime, list(argv if argv is not None else sys.argv))
    return ApplicationRuntime(context, watcher_factory=watcher_factory)


def run(argv=None) -> int:
    global _instance_guard
    import lyrics_overlay as runtime

    args = list(argv if argv is not None else sys.argv)
    app = QApplication(args)
    app.setApplicationName("桌面歌词")
    app.setApplicationVersion(runtime.APP_VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(runtime.make_app_icon())

    probe = runtime._instance_alive()
    if probe:
        runtime._close_handle(probe)
        # 同版本再启动（点桌面/任务栏图标）：先请现有实例把主窗口叫起来。
        # 旧实例 400ms 轮询 WAKE_SIG，读到同版本就删掉哨兵并显示窗口。
        try:
            # 新进程是用户刚点起来的、有前台权限：把「可设前台」放给旧实例，
            # 否则旧实例 raise_/SetForegroundWindow 会被前台锁挡掉，窗口弹在别人后面。
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:
            pass
        if runtime._request_wake():
            import time

            deadline = time.time() + 3.0
            while time.time() < deadline and os.path.exists(runtime.WAKE_SIG):
                time.sleep(0.05)
            if not os.path.exists(runtime.WAKE_SIG):
                runtime.log("已有同版本实例在运行，已唤醒它的主窗口，本次启动退出")
                return 0
        runtime._clear_wake()
        if runtime._request_takeover():
            runtime.log("旧实例已让位，v%s 接管启动" % runtime.APP_VERSION)
        else:
            # 不弹模态框：二次启动只是「点了一下图标」，弹一个要用户手动关闭的
            # 对话框会留下一个 80MB 的幽灵进程（实测 2026-12-14 12:05 真机：
            # 日志已写「本次启动退出」，进程却挂着窗口等点击）。直接记日志退出，
            # 旧实例还在跑，用户点托盘就能用。
            runtime.log("已有实例在运行且未响应接管请求，本次启动退出（不弹窗）")
            return 0

    _instance_guard = runtime._acquire_instance_mutex()
    runtime._instance_guard = _instance_guard

    runtime._load_fonts()
    if os.environ.get("DS_PAINT_STATS"):
        try:
            from ui import paint_stats
            paint_stats.install(runtime.log)
        except Exception:
            runtime.log("绘制统计启用失败:\n" + __import__("traceback").format_exc())
    _network_preflight(runtime)
    runtime.log("桌面歌词 v%s 启动（python %s）"
                % (runtime.APP_VERSION, platform.python_version()))

    application = build_runtime(args)
    application.start()
    QTimer.singleShot(3000, _settle_memory)
    return int(app.exec())


def write_fatal() -> None:
    import lyrics_overlay as runtime

    try:
        with open(os.path.join(runtime.CFG_DIR, "fatal.txt"), "w",
                  encoding="utf-8") as handle:
            handle.write(traceback.format_exc())
    except OSError:
        pass
    runtime.log("fatal:\n" + traceback.format_exc())
