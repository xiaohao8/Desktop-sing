# -*- coding: utf-8 -*-
"""运行环境路径与日志。

从 lyrics_overlay 抽出，供 fonts / lyrics / media 等子模块复用，
避免子模块为了一个路径或 log() 反向 import 上帝文件。
"""
import os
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

_log_lock = threading.Lock()


def log(msg: str):
    with _log_lock:
        try:
            with open(os.path.join(CFG_DIR, "desktop-lyrics.log"), "a",
                      encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass
