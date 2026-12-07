# -*- coding: utf-8 -*-
"""真机验证媒体链路：SMTC 采集线程、真实 elog 读取、全局热键注册与触发。

用法：
    python tools\\real_media_test.py
输出：
    outputs/_real_media_test/<timestamp>/report.json
"""
import ctypes
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["APPDATA"] = os.path.join(ROOT, "outputs", "_real_media_test", "appdata")
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

import media.netease_log as NL  # noqa: E402
import media.watcher as W  # noqa: E402
from integrations.hotkeys import GlobalHotkeys, WM_HOTKEY  # noqa: E402


def pump(app, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main():
    app = QApplication([])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_real_media_test", stamp)
    os.makedirs(outdir, exist_ok=True)
    report = {"checks": []}

    def check(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        print(("PASS " if ok else "FAIL ") + name + ((" -> " + str(detail)) if detail else ""))

    # ---- 1. SMTC 采集线程真实跑起来，心跳在推进 ----
    watcher = W.MediaWatcher()
    media, ticks = [], []
    watcher.mediaChanged.connect(lambda m: media.append(m))
    watcher.ticked.connect(lambda p, d, s: ticks.append((p, d, s)))
    t0 = time.monotonic()
    watcher.start()
    pump(app, 3500)
    age = time.monotonic() - watcher._poll_alive_ts
    check("SMTC 采集线程心跳在推进", age < 3.0, "age=%.2fs revive=%d"
          % (age, watcher._revive_count))
    check("采集线程未触发看门狗", watcher._revive_count == 0)
    check("窗口内收到进度，或本机确实无媒体会话", len(ticks) >= 1 or not watcher._had_session,
          "ticks=%d media=%d had_session=%s elapsed=%.1fs"
          % (len(ticks), len(media), watcher._had_session, time.monotonic() - t0))
    if ticks:
        p, d, s = ticks[-1]
        check("进度字段合法", 0.0 <= p <= max(d, 0.0) + 1.0 and d >= 0.0,
              "pos=%.1f dur=%.1f status=%s" % (p, d, s))
    report["media_snapshot"] = media[-1] if media else None
    report["tick_sample"] = ticks[-1] if ticks else None

    # ---- 2. 真实网易云 elog：读得到、健康状态可解释 ----
    src = NL.NeteaseLogSource()
    t1 = time.monotonic()
    snap1 = src.poll()
    elapsed = (time.monotonic() - t1) * 1000.0
    health = src.health
    report["elog_health"] = health
    report["elog_snapshot"] = snap1
    check("elog 轮询不抛异常", True, "state=%s %.1fms" % (health.get("state"), elapsed))
    check("elog 健康状态合法",
          health.get("state") in ("ok", "idle", "missing", "error", "unavailable",
                                  "stale"),
          health.get("state"))
    check("elog 单次轮询 < 50ms", elapsed < 50.0, "%.1fms" % elapsed)
    if health.get("state") == "ok":
        check("elog 有真实曲目快照",
              bool(snap1 and snap1.get("title")), snap1.get("title") if snap1 else None)
    else:
        check("elog 无数据时明确报状态（不是假成功）", True, health.get("state"))

    # ---- 3. 全局热键：真实注册 + 真实 WM_HOTKEY 投递 ----
    hk = GlobalHotkeys()
    fired = []
    hk.triggered.connect(fired.append)
    ok = hk.register()
    pump(app, 1200)
    check("全局热键线程已启动", ok and hk._running)
    check("至少注册成功一组热键", len(hk._ids) > 0,
          "ok=%d failed=%d" % (len(hk._ids), len(hk._failed)))
    if hk._ids and hk._tid:
        hid, act = next(iter(hk._ids.items()))
        posted = ctypes.windll.user32.PostThreadMessageW(
            hk._tid, WM_HOTKEY, hid, 0)
        pump(app, 800)
        check("WM_HOTKEY 能触发动作信号", posted and fired == [act],
              "posted=%s fired=%s act=%s" % (posted, fired, act))
    hk.unregister()
    check("热键注销后线程停止", hk._running is False)

    report["ok"] = all(c["ok"] for c in report["checks"])
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("REPORT", os.path.join(outdir, "report.json"))
    app.quit()
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
