# -*- coding: utf-8 -*-
"""Windows 进程侧杂活：单实例信标、唤醒/接管哨兵、保活守护、自启与锁屏空闲检测。

从 ``lyrics_overlay.py`` 头部抽出（v2.1.4 结构重构第三刀）。这里没有任何 Qt
UI 代码，只跟 Win32 / 注册表 / 哨兵文件打交道，所以可以被入口、设置页和守护
进程三处同时使用，而不会把窗口类拖进依赖图。

``APP_VERSION`` 由入口在 import 之后注入（见 ``lyrics_overlay`` 模块尾部），
避免本模块反向 import 入口造成环。
"""

from __future__ import annotations

import codecs
import ctypes
import os
import sys
import time
import traceback

from app.config import load_config
from app.env import APP_NAME, CFG_DIR, log

# 入口文件名：打包后走 sys.executable，源码运行时用来拼重启命令行。
ENTRY_SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "lyrics_overlay.py")

# 由入口注入（写唤醒/接管哨兵时带上版本号）
APP_VERSION = ""

def ensure_idna_codec() -> bool:
    """保证 idna 编码可用。

    socket.gethostbyname / getaddrinfo 内部会做 host.encode('idna')，一旦这个 codec
    找不到，所有联网请求都会在解析域名那一步就 LookupError 掉。PyInstaller 打包的
    程序里 encodings.idna 偶尔没被带进来（它在 base_library.zip 里，依赖的
    stringprep 却只进了 PYZ），这里在启动早期于主线程预热一次；真缺失时注册一个
    ASCII 直通版兜底——歌词接口全是纯 ASCII 域名，够用。
    """
    try:
        codecs.lookup("idna")
        return True
    except Exception:
        pass
    try:
        import encodings.idna  # noqa: F401
        codecs.lookup("idna")
        return True
    except Exception:
        pass
    try:
        def _idna_search(encoding):
            if encoding.replace("-", "_").lower() != "idna":
                return None
            def _encode(text, errors="strict"):
                return text.encode("ascii", errors), len(text)
            def _decode(data, errors="strict"):
                return data.decode("ascii", errors), len(data)
            return codecs.CodecInfo(name="idna", encode=_encode, decode=_decode)
        codecs.register(_idna_search)
        codecs.lookup("idna")
        log("idna 编码缺失，已注册 ASCII 兜底实现（联网不受影响）")
        return True
    except Exception as e:
        log("idna 编码兜底失败: %r" % (e,))
        return False


def is_msix_packaged() -> bool:
    """检测当前进程是否运行在 MSIX 包里（即 Microsoft Store 版）。

    非打包环境下 GetCurrentPackageFullName 返回 15700（ERROR_NOT_FOUND）；
    打包环境返回 122（ERROR_INSUFFICIENT_BUFFER，缓冲区给小了但包名存在）。
    """
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None)
        return rc != 15700
    except Exception:
        return False


STORE_MODE = is_msix_packaged()


LANZOU_MIRRORS = {
    "1.0.0": {
        "setup": "https://wwbgk.lanzouu.com/iTgxJ48z9kjg",
        "portable": "https://wwbgk.lanzouu.com/ih2SA48z8rmf",
    },
}


def lanzou_mirror(ver: str) -> dict:
    """取某版本的蓝奏云镜像；未收录返回空字典（调用方据此回落 GitHub 直链）。"""
    m = LANZOU_MIRRORS.get(str(ver or "").strip().lstrip("vV"))
    return m if isinstance(m, dict) else {}


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                # 走守护进程启动，开机后崩溃也能自动拉回；--startup 保证
                # 登录启动只显示迷你歌词条，不抢占桌面。
                parts = _startup_command()
                cmd = " ".join(('"%s"' % p) if " " in p else p for p in parts)
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        log("autostart failed:\n" + traceback.format_exc())
        return False


SUPERVISE_FLAG = "--supervise"
WATCH_PID_FLAG = "--watch-pid"
SELFTEST_FLAG = "--selftest"
SUPERVISED_ENV = "DESKTOP_LYRICS_SUPERVISED"
SUPERVISOR_PID = os.path.join(CFG_DIR, "supervisor.pid")
STOP_SENTINEL = os.path.join(CFG_DIR, "keepalive.off")   # 存在 = 不要保活
RESTART_SIG = os.path.join(CFG_DIR, "restart.sig")       # 新版接管请求：旧实例见之即退
WAKE_SIG = os.path.join(CFG_DIR, "wake.sig")             # 同版本再启动：请现有实例把主窗口叫起来


def _request_wake() -> bool:
    """写「唤醒窗口」哨兵。同版本第二次启动时用，避免把正在跑的实例重启掉。"""
    try:
        with open(WAKE_SIG, "w", encoding="utf-8") as f:
            f.write("ver=%s\npid=%d\nts=%d" % (APP_VERSION, os.getpid(), int(time.time())))
        return True
    except OSError:
        return False


def _clear_wake() -> None:
    try:
        os.remove(WAKE_SIG)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259      # STILL_ACTIVE
    except Exception:
        return False


def supervisor_alive() -> bool:
    try:
        with open(SUPERVISOR_PID, encoding="utf-8") as f:
            return _pid_alive(int(f.read().strip()))
    except Exception:
        return False


def _watchdog_exe() -> str:
    """C 版守护进程的路径（打包后与主程序同目录）。不存在返回空串。

    v2.0.1 起 Python 版守护进程（--supervise 再跑一份完整应用，~55MB 常驻）
    由约 10KB 的原生 watchdog.exe 替代（常驻内存 ~1-2MB）；源码运行仍走
    Python 版，打包产物优先用原生版。
    """
    if not getattr(sys, "frozen", False):
        return ""
    p = os.path.join(os.path.dirname(sys.executable), "watchdog.exe")
    return p if os.path.isfile(p) else ""


def _app_command(supervise: bool = False, watch_pid: int = 0) -> list:
    """当前程序的重启命令行（兼容源码运行 / 打包 exe）

    打包产物优先返回原生 watchdog 的命令行（协议见 tools/watchdog.c），
    老版本升级过来时 watchdog 可能还没就位，此时回落 Python 版自守护。
    """
    wd = _watchdog_exe() if supervise else ""
    if wd:
        if watch_pid:
            return [wd, WATCH_PID_FLAG, str(int(watch_pid))]
        return [wd]
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        cmd = [exe, ENTRY_SCRIPT]
    if supervise:
        cmd.append(SUPERVISE_FLAG)
        if watch_pid:
            cmd += [WATCH_PID_FLAG, str(int(watch_pid))]
    return cmd


def _startup_command() -> list:
    """Command used by HKCU Run so logon starts in lightweight mini mode."""
    return _app_command(supervise=bool(load_config().get("keepalive", True))) + [
        "--startup"]


def spawn_supervisor():
    """拉起守护进程来监护「当前这个进程」

    关键点：守护进程不会另起一个主程序（那会被单实例守卫挡下），而是先把自己挂到
    当前 PID 上 —— 当前进程一挂，它才开始接管拉起。所以「保活」对运行中的实例同样有效。

    商店版（MSIX）例外：MSIX 应用执行「包内 exe」会被系统拒绝
    （CreateProcess 返回 ERROR_ACCESS_DENIED，且不留任何日志），守护进程根本起不来。
    而且商店应用的生命周期由系统托管，保活本身也不是商店场景需要的能力 ——
    所以直接跳过，不做无谓的尝试。
    """
    if STORE_MODE:
        return
    if os.environ.get(SUPERVISED_ENV):
        return
    if supervisor_alive():
        # 升级接管场景：旧守护进程正带着停机哨兵退出，等它退完再拉自己的，
        # 否则新实例跳过拉起、旧守护进程随后收工，新实例就失去保活了
        if os.path.exists(STOP_SENTINEL):
            deadline = time.time() + 6.0
            while time.time() < deadline and supervisor_alive():
                time.sleep(0.25)
            if supervisor_alive():
                log("旧守护进程未退出，本次不重复拉起")
                return
        else:
            return
    try:
        if os.path.exists(STOP_SENTINEL):
            os.remove(STOP_SENTINEL)
    except OSError:
        pass
    import subprocess
    cmd = _app_command(supervise=True, watch_pid=os.getpid())
    flags = 0x00000008 | 0x08000000   # DETACHED_PROCESS | CREATE_NO_WINDOW
    try:
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
        log("已拉起保活守护进程（监护 pid=%d）" % os.getpid())
    except Exception:
        log("拉起守护进程失败:\n" + traceback.format_exc())


def stop_supervisor():
    """写停机哨兵；守护进程下一轮巡检即自行退出"""
    try:
        with open(STOP_SENTINEL, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def run_supervisor(watch_pid: int = 0):
    """守护进程主循环

    watch_pid > 0：先盯着这个已有进程（保活运行中的实例），它退出后再进入拉起循环。
    watch_pid = 0：直接进入拉起循环（开机自启场景，由守护进程负责把主程序带起来）。
    """
    import subprocess
    try:
        with open(SUPERVISOR_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    try:
        if os.path.exists(STOP_SENTINEL):
            os.remove(STOP_SENTINEL)
    except OSError:
        pass
    env = dict(os.environ)
    env[SUPERVISED_ENV] = "1"
    cmd = _app_command(supervise=False)
    if "--startup" in sys.argv:
        cmd.append("--startup")
    backoff = 3
    restarts = 0
    log("守护进程启动 pid=%d watch=%d" % (os.getpid(), watch_pid))
    # 第一阶段：监护已运行的实例
    while watch_pid and _pid_alive(watch_pid):
        if os.path.exists(STOP_SENTINEL):
            log("收到停机哨兵（监护阶段），守护进程退出")
            _cleanup_pid_file()
            return 0
        time.sleep(1.5)
    if watch_pid:
        log("被监护进程 %d 已退出，转入接管模式" % watch_pid)
    while True:
        if os.path.exists(STOP_SENTINEL):
            log("收到停机哨兵，守护进程退出")
            break
        try:
            proc = subprocess.Popen(cmd, env=env, close_fds=True)
        except Exception:
            log("守护进程拉起主程序失败:\n" + traceback.format_exc())
            break
        code = proc.wait()
        if code == 0 or os.path.exists(STOP_SENTINEL):
            log("主程序正常退出，守护进程收工")
            break
        restarts += 1
        log("主程序异常退出（code=%s），%.0fs 后第 %d 次重启" % (code, backoff, restarts))
        time.sleep(backoff)
        backoff = min(60, backoff * 2)      # 退避，避免崩溃风暴
    _cleanup_pid_file()
    return 0


def _cleanup_pid_file():
    try:
        os.remove(SUPERVISOR_PID)
    except OSError:
        pass


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """系统空闲秒数（无键鼠输入），失败返回 0"""
    try:
        li = _LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(li)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        # dwTime 是 32 位毫秒计数，这里同样用 GetTickCount() 保证位宽一致；
        # 差值按 2^32 取模，跨越 49.7 天翻转也不会算成负数
        ctypes.windll.kernel32.GetTickCount.restype = ctypes.c_uint32
        ticks = int(ctypes.windll.kernel32.GetTickCount())
        return max(0.0, ((ticks - int(li.dwTime)) & 0xFFFFFFFF) / 1000.0)
    except Exception:
        return 0.0


DESKTOP_READOBJECTS = 0x0001
DESKTOP_SWITCHDESKTOP = 0x0100


def session_locked() -> bool:
    """工作站是否已锁屏：锁屏后拿不到 input desktop"""
    try:
        h = ctypes.windll.user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not h:
            return True
        ctypes.windll.user32.CloseDesktop(h)
        return False
    except Exception:
        return False


# ---- 单实例信标：命名互斥锁 ---------------------------------------------------
# 旧实现用 QLocalServer/QLocalSocket 做存活探测与驻留信标，为此拖进整个
# QtNetwork（Qt6Network.dll + QtNetwork.pyd ≈ 2.4MB 磁盘 + 常驻内存）。
# 换成 Win32 命名互斥锁：三个语义一一对应，功能不变、依赖归零。
#   · 驻留信标   CreateMutexW（句柄持有到进程退出）
#   · 存活探测   OpenMutexW（命中 = 已有实例）
#   · 接管轮询   循环 OpenMutexW 直到打不开（旧实例退出时系统自动释放，
#                崩溃也不会留幽灵信标——比 QLocalServer 还要干净）
INSTANCE_MUTEX = "Local\\Desktop-sing.Instance"
_SYNCHRONIZE = 0x00100000


def _instance_alive() -> int:
    """已有实例的信标句柄（0 = 无）。调用方用完必须 CloseHandle。"""
    h = ctypes.windll.kernel32.OpenMutexW(_SYNCHRONIZE, False, INSTANCE_MUTEX)
    return int(h) if h else 0


def _acquire_instance_mutex() -> int:
    """创建本实例的驻留信标（进程存活期间持有，退出自动释放）"""
    return int(ctypes.windll.kernel32.CreateMutexW(None, False, INSTANCE_MUTEX) or 0)


def _close_handle(h: int):
    if h:
        ctypes.windll.kernel32.CloseHandle(h)


def _request_takeover(timeout: float = 8.0) -> bool:
    """写接管哨兵请求旧实例退出，并轮询等它真的关掉（升级替换时使用）

    旧实例在主循环里发现 restart.sig 就正常退出（含停机哨兵，守护进程不会复活它）。
    返回 True = 旧实例已让位，可以继续启动。
    """
    try:
        with open(RESTART_SIG, "w", encoding="utf-8") as f:
            f.write("ver=%s\npid=%d\nts=%d" % (APP_VERSION, os.getpid(), int(time.time())))
    except OSError:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.25)
        h = _instance_alive()
        _close_handle(h)
        if not h:
            try:
                if os.path.exists(RESTART_SIG):
                    os.remove(RESTART_SIG)
            except OSError:
                pass
            return True
    return False
