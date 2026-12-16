# -*- coding: utf-8 -*-
"""运行环境路径与日志。

从 lyrics_overlay 抽出，供 fonts / lyrics / media 等子模块复用，
避免子模块为了一个路径或 log() 反向 import 上帝文件。
"""
import os
import queue
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(APP_DIR)
APP_NAME = "Desktop-sing"
_BOOT_TS = time.time()
CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CACHE_DIR = os.path.join(CFG_DIR, "cache")
CONFIG_PATH = os.path.join(CFG_DIR, "config.json")
os.makedirs(CACHE_DIR, exist_ok=True)

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

_log_lock = threading.Lock()          # 只给写盘线程用
_log_q: "queue.Queue[str]" = queue.Queue(maxsize=4000)
_log_writer = None
_log_writer_guard = threading.Lock()
_log_dropped = 0


# 主线程「正在干什么」：卡死时 stall.log 里带上这一项，比线程栈更直观。
# 用单元素列表而不是模块级变量重绑定，读写都不需要锁。
UI_PHASE = ["idle"]


def set_phase(name: str):
    UI_PHASE[0] = name


def log_path() -> str:
    """日志文件路径。`DS_LOG_FILE` 可覆盖（自检 / 冒烟测试不污染用户日志）。

    2026-12-02：`--selftest` 与 smoke 测试原来和生产实例共用
    `%APPDATA%\\Desktop-sing\\desktop-lyrics.log`，用户的日志被「测试歌曲 -
    测试歌手」「字体镜像失败 t.ttf」这类自检噪声灌到 7MB / 七万多行，真出问题
    时翻不到自己的记录。
    """
    return os.environ.get("DS_LOG_FILE") or os.path.join(
        CFG_DIR, "desktop-lyrics.log")


LOG_LIMIT_BYTES = 8 * 1024 * 1024   # 单份日志上限；超了滚成 .1（只留一份旧的）


def _rotate_if_needed(path: str, limit: int = LOG_LIMIT_BYTES):
    """日志超过上限就滚一份：`x.log` → `x.log.1`（覆盖旧的 .1）。

    以前是无限追加，用户的日志一路涨到 7.3MB / 七万多行，真出问题时既翻不到
    自己的记录、又因为和自检共用文件而全是噪声。自检/冒烟已改走临时文件
    （`DS_LOG_FILE`），这里再加一道大小上限兜底。
    """
    try:
        if os.path.getsize(path) < max(1, int(limit)):
            return False
        os.replace(path, path + ".1")
        return True
    except OSError:
        return False


def _ensure_writer():
    """懒启动写盘线程：日志 IO 永远不在调用方线程上做。"""
    global _log_writer
    if _log_writer is not None:
        return _log_writer
    with _log_writer_guard:
        if _log_writer is None:
            t = threading.Thread(target=_writer_loop, name="log-writer",
                                 daemon=True)
            t.start()
            _log_writer = t
            try:
                import atexit
                atexit.register(lambda: flush_log(0.6))
            except Exception:
                pass
    return _log_writer


def _writer_loop():
    while True:
        line = _log_q.get()
        if line is None:
            return
        batch = [line]
        try:
            while len(batch) < 400:
                batch.append(_log_q.get_nowait())
        except queue.Empty:
            pass
        path = log_path()
        with _log_lock:
            _rotate_if_needed(path)
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("".join(batch))
            except OSError:
                pass


def flush_log(timeout: float = 2.0) -> bool:
    """等队列排空（测试 / 退出前用）。返回 True 表示确实写完了。"""
    if _log_writer is None:
        return True
    end = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < end:
        if _log_q.empty():
            time.sleep(0.02)          # 让写盘线程把最后一批落下去
            return True
        time.sleep(0.02)
    return False


def log(msg: str):
    """记一条日志。

    ⚠️ 2026-12-14 23:08 真机：主线程卡死 51s 期间 `log()` 全部阻塞——单把全局锁
    包着 open/write，只要有一条线程在写盘时被 AV/索引服务卡住，**所有**线程
    （含 UI 线程）就一起排队，界面表现成「假死」。现在改成入队即返回，真正的
    IO 交给 log-writer 线程；队列满了宁可丢日志，也不许拖住调用方。
    """
    global _log_dropped
    line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        _ensure_writer()
        _log_q.put_nowait(line)
    except queue.Full:
        _log_dropped += 1
    except Exception:
        # 连线程都起不来（极端情况）：退回同步写，至少不丢这一条
        try:
            path = log_path()
            _rotate_if_needed(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def to_thread(fn, *args):
    """把阻塞函数丢到线程池，返回 awaitable。

    `asyncio.to_thread` 是 **3.9+** 才有的。2026-12-02 实操踩到：用旧
    `.buildenv`（python 3.8.6）打出来的包里，`_fetch_cover_url` 每次调用都抛
    `AttributeError: module 'asyncio' has no attribute 'to_thread'`——封面抓取
    静默失效，日志里只剩一条 traceback。这里按可用性退化到 run_in_executor，
    语义一致（不搬运 contextvars，本地取封面/点进度条用不到）。
    """
    import asyncio
    import functools

    fast = getattr(asyncio, "to_thread", None)
    if fast is not None:
        return fast(fn, *args)
    loop = asyncio.get_event_loop()
    return loop.run_in_executor(None, functools.partial(fn, *args))
