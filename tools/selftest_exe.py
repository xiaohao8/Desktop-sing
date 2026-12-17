# -*- coding: utf-8 -*-
r"""打包产物自检门禁：跑 dist 里的 exe --selftest，按日志里的 PASS 判定。

为什么不能只看退出码：selftest 会拉起 WASAPI 音频探针线程（自带 COM 公寓），
判完结果后按设计 os._exit 硬退出，偶尔终止瞬间会被系统报成
0xC0000005 / 0xC0000409（-1073741819 / -1073740791）。而这些码出现时
自检日志里的 PASS 行早已落盘（沙箱外重跑仍然是 0）。所以门禁以
「日志里最后一条 [selftest] 是 PASS」为准，退出码仅用于打印。

用法：
    python tools/selftest_exe.py                # 跑 dist\\Desktop-sing-v<ver>.exe
    python tools/selftest_exe.py --repeat 5     # 连跑 5 次
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_VER_RE = re.compile(r'^APP_VERSION\s*=\s*"([^"]+)"', re.M)

# 已知的「日志已 PASS、只在进程终止瞬间炸」的退出码
BENIGN_RC = {0, -1073741819, -1073740791}


def _version() -> str:
    with open(os.path.join(ROOT, "app", "env.py"), encoding="utf-8") as f:
        m = _VER_RE.search(f.read()) or _VER_RE.search(open(
            os.path.join(ROOT, "lyrics_overlay.py"), encoding="utf-8").read())
    return m.group(1) if m else ""


def _selftest_log() -> str:
    return os.path.join(tempfile.gettempdir(), "desktop-lyrics-selftest.log")


def run_once(exe: str) -> tuple[bool, int, str]:
    log_path = _selftest_log()
    before = os.path.getsize(log_path) if os.path.exists(log_path) else 0
    proc = subprocess.run([exe, "--selftest"], capture_output=True, timeout=180)
    rc = proc.returncode & 0xFFFFFFFF
    if rc >= 0x80000000:          # Windows 退出码是无符号 32 位，转成看得懂的负数
        rc -= 0x100000000
    line = ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            f.seek(before)
            for raw in f:
                if "[selftest]" in raw and ("PASS" in raw or "FAIL" in raw):
                    line = raw.strip()
    except OSError:
        pass
    ok = "PASS" in line
    return ok, rc, line


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--exe", default="")
    args = ap.parse_args(argv)
    exe = args.exe or os.path.join(ROOT, "dist", "Desktop-sing-v%s.exe" % _version())
    if not os.path.exists(exe):
        print("找不到产物:", exe)
        return 2
    bad = 0
    for i in range(1, max(1, args.repeat) + 1):
        ok, rc, line = run_once(exe)
        tag = "PASS" if ok else "FAIL"
        note = "" if rc in BENIGN_RC else "  <- 非预期退出码"
        print("[%d/%d] %s rc=%d%s %s" % (i, args.repeat, tag, rc, note, line[-160:]))
        if not ok:
            bad += 1
    print("结果: %d/%d 通过" % (args.repeat - bad, args.repeat))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
