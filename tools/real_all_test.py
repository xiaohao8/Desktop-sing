# -*- coding: utf-8 -*-
"""一键跑全部真机验证（真实窗口 / 真实前台全屏 / 真实 SMTC+elog+热键）。

用法：
    python tools\\real_all_test.py
输出：
    outputs/_real_all/<timestamp>/report.json（含每个子测试的退出码与报告路径）
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = [
    ("UI 全流程", "tools/real_ui_test.py", "outputs/_real_test"),
    ("全屏自动隐藏", "tools/real_fullscreen_test.py", "outputs/_real_full_test"),
    ("媒体/elog/热键", "tools/real_media_test.py", "outputs/_real_media_test"),
]


def latest_report(folder):
    base = os.path.join(ROOT, folder)
    if not os.path.isdir(base):
        return ""
    stamps = sorted(d for d in os.listdir(base) if d[:8].isdigit())
    if not stamps:
        return ""
    path = os.path.join(base, stamps[-1], "report.json")
    return path if os.path.exists(path) else ""


def main():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(ROOT, "outputs", "_real_all", stamp)
    os.makedirs(outdir, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = (os.path.join(ROOT, ".buildenv312", "Lib", "site-packages")
                         + os.pathsep + ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("QT_QPA_PLATFORM", None)

    results = []
    for name, script, report_dir in TESTS:
        started = time.monotonic()
        p = subprocess.run([sys.executable, script], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        tail = "\n".join((p.stdout or "").strip().splitlines()[-4:])
        results.append({
            "name": name,
            "script": script,
            "exit": p.returncode,
            "seconds": round(time.monotonic() - started, 1),
            "report": latest_report(report_dir),
            "tail": tail,
        })
        print(("PASS " if p.returncode == 0 else "FAIL ") + name
              + "  %.1fs" % results[-1]["seconds"])
        if p.returncode != 0:
            print(tail)
            if p.stderr:
                print(p.stderr.strip().splitlines()[-1])

    ok = all(r["exit"] == 0 for r in results)
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"ok": ok, "results": results}, f, ensure_ascii=False, indent=2)
    print("REPORT", os.path.join(outdir, "report.json"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
