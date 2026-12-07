# -*- coding: utf-8 -*-
"""按组运行 smoke_test.py（前缀子集），不修改 smoke_test.py 一行。

为什么不是「拆文件」
--------------------
smoke_test.py 是 4,500 行线性脚本：36 组共用 `app` / `ov` / `panel` 这些模块级对象，
组与组之间还有隐藏依赖（前面构造的 overlay 后面继续用）。硬拆成「每组一个函数」会
把 600 多个 `ov.` 引用变成闭包变量，风险远大于收益。所以这里采用**前缀执行**：
跑到你要的那一组为止，后面的组直接不跑。

对 UI 迭代来说这就是要的效果 —— 渲染相关的组是 [1]–[14b]，同步/选源那 20 多组
（带 sleep 与 600 拍压力测试）是耗时大头，`--until 14b` 直接省掉它们。

用法
----
    python tools/smoke_run.py --list            # 列 36 组（编号 / 标题 / 起始行）
    python tools/smoke_run.py --until 14b       # 跑到 [14b] 结束
    python tools/smoke_run.py                   # 等价于 python smoke_test.py
    python tools/smoke_run.py --until 9b -v     # 先看这组之前都发生了什么

退出码：走到哪组算到哪组的通过情况 —— 只要出现 FAIL 就是 1。
配置文件由 _cfg_sandbox 的 atexit 兜底还原，提前退出不会把临时桩留在用户配置上。
"""
import argparse
import builtins
import io
import os
import re
import runpy
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "smoke_test.py")
HEADER = re.compile(r'^print\("\[([0-9A-Za-z_.]+)\]\s*(.*?)"\)\s*$')


def sections():
    """从源码里抓出分组表：[(tag, title, lineno)]，按出现顺序去重。"""
    out = []
    seen = set()
    with io.open(TARGET, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            m = HEADER.match(line.strip())
            if not m or m.group(1) == "cfg":       # [cfg] 是收尾日志，不是一组
                continue
            tag = m.group(1)
            if tag in seen:
                continue
            seen.add(tag)
            out.append((tag, m.group(2), lineno))
    return out


class _Stop(Exception):
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="按组运行 smoke_test.py 的前缀子集")
    parser.add_argument("--list", action="store_true", help="列出全部分组")
    parser.add_argument("--until", metavar="TAG", help="跑到该组结束就停（如 14b / 16e）")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="不抑制前面的输出（默认只显示目标组及其后）")
    args = parser.parse_args()

    groups = sections()
    if args.list:
        for tag, title, lineno in groups:
            print("%-5s L%-5d %s" % (tag, lineno, title))
        return 0

    if not args.until:
        # 全量：直接交给原脚本，行为与 `python smoke_test.py` 完全一致
        sys.argv = [TARGET]
        runpy.run_path(TARGET, run_name="__main__")
        return 0

    tags = [g[0] for g in groups]
    if args.until not in tags:
        print("没有这一组：%s\n可用：%s" % (args.until, ", ".join(tags)))
        return 2

    start_at = tags.index(args.until)
    # 停在「目标组的下一组」的头一行：只认这一个 tag，组内的零散 [xx] 打印不会误触。
    stop_tag = tags[start_at + 1] if start_at + 1 < len(tags) else None
    captured = []
    real_print = builtins.print
    current = {"tag": None}

    def _print(*a, **k):
        text = a[0] if a and isinstance(a[0], str) else ""
        m = re.match(r"^\[([0-9A-Za-z_.]+)\]", text)
        if m:
            tag = m.group(1)
            if stop_tag and tag == stop_tag:
                raise _Stop()
            current["tag"] = tag
        captured.append(text)
        if args.verbose or tag_index(current["tag"]) >= start_at:
            real_print(*a, **k)

    def tag_index(tag):
        return tags.index(tag) if tag in tags else -1

    argv_backup = sys.argv
    sys.argv = [TARGET]
    status = 0
    try:
        builtins.print = _print
        runpy.run_path(TARGET, run_name="__main__")
    except _Stop:
        pass
    except SystemExit as exc:                     # 原脚本自己的 sys.exit
        status = exc.code or 0
    finally:
        builtins.print = real_print
        sys.argv = argv_backup

    failed = [ln for ln in captured if ln.startswith("  FAIL-")]
    if failed:
        print("\n==== [%s 之前] 失败 %d 项 ====" % (args.until, len(failed)))
        for name in failed:
            print("  " + name.replace("  FAIL-", "").strip())
        return 1
    print("\n==== 运行到 [%s] 为止：全部通过 ====" % args.until)
    return status


if __name__ == "__main__":
    sys.exit(main())
