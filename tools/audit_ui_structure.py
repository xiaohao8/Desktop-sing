# -*- coding: utf-8 -*-
"""UI 结构审计：AST 实测文件规模、散落颜色、网络依赖与行数预算。

输出人类可读报告；``--json`` 可导出机器可读清单，供 tests/test_ui_guards.py
读取为基线（只允许减少、不允许新增违规）。

用法：
    .buildenv312\\Scripts\\python.exe tools\\audit_ui_structure.py
    .buildenv312\\Scripts\\python.exe tools\\audit_ui_structure.py --json tools\\ui_guard_baseline.json
"""
import argparse
import ast
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN_DIRS = ("", "app", "ui", "media", "lyrics", "playlists", "integrations")
SKIP_DIRS = {"build", "dist", "tools", "tests", "__pycache__", "site", "preview",
             "installer", "store", "fonts", "outputs"}
HEX_ALLOWED = {"ui_theme.py", "ui_glass.py", "ui/tints.py"}
# 皮肤色定义层：ui/tints.py 本身就是「固定颜色的唯一去处」，
# 它的 QColor 调用不算散落字面量；其余文件一个都不许有。
COLOR_MODULES = {"ui/tints.py"}
LINE_BUDGET = 5000
# 已登记的超预算文件：门面/聚合模块，拆分进行中；上限写死防止继续长。
# v2.1.4 结构重构后入口已从 5,999 行降到 1,8xx 行（绘制/设置/歌词/会话四块
# 各成 Mixin），这条特例不再需要——全库统一守 5,000 行。
OVERSIZE_ALLOWED = {}

HEX_RE = re.compile(r"#[0-9A-Fa-f]{6,8}(?![0-9A-Fa-f])")
NETWORK_MODULES = {"http.client", "urllib", "urllib.request", "urllib.parse",
                   "requests", "http"}


def source_files():
    seen = []
    for rel in SCAN_DIRS:
        folder = os.path.join(ROOT, rel) if rel else ROOT
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if not name.endswith(".py") or not os.path.isfile(path):
                continue
            if rel == "" and (name.startswith("_") or name == "smoke_test.py"):
                continue
            if name in ("build_exe.py", "pkg_portable.py", "sign_release.py",
                        "preview_render.py", "sync_site.py", "check_ver.py"):
                continue
            seen.append(path)
    return seen


def call_name(node):
    func = node.func if isinstance(node, ast.Call) else None
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def is_color_literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(HEX_RE.fullmatch(node.value.strip()))
    return False


def qcolor_is_literal(call):
    for arg in list(call.args) + [kw.value for kw in call.keywords]:
        if is_color_literal(arg):
            return True
        if isinstance(arg, ast.Constant) and isinstance(arg.value, (int, float)):
            return True
    return False


def inspect(path):
    rel = os.path.relpath(path, ROOT).replace("\\", "/")
    with io.open(path, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    info = {
        "file": rel,
        "lines": src.count("\n") + 1,
        "classes": sum(isinstance(n, ast.ClassDef) for n in tree.body),
        "functions": sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         for n in tree.body),
        "hex_literals": [],
        "qcolor_literals": [],
        "network_imports": [],
        "oversize": False,
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if rel not in HEX_ALLOWED:
                for match in HEX_RE.findall(node.value):
                    info["hex_literals"].append(
                        {"line": node.lineno, "value": match})
        if isinstance(node, ast.Call) and call_name(node) == "QColor":
            if rel not in COLOR_MODULES and qcolor_is_literal(node):
                info["qcolor_literals"].append({"line": node.lineno})
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in NETWORK_MODULES:
                    info["network_imports"].append(
                        {"line": node.lineno, "module": alias.name})
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module in NETWORK_MODULES or module.split(".")[0] in ("urllib", "requests"):
                info["network_imports"].append(
                    {"line": node.lineno, "module": module})
    info["oversize"] = info["lines"] > OVERSIZE_ALLOWED.get(rel, LINE_BUDGET)
    return info


def summarize(rows):
    totals = {}
    for key in ("lines", "classes", "functions", "hex_literals",
                "qcolor_literals", "network_imports"):
        totals[key] = sum(len(r[key]) if isinstance(r[key], list) else r[key]
                          for r in rows)
    totals["files"] = len(rows)
    totals["oversize"] = [r["file"] for r in rows if r["oversize"]]
    return totals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    rows = [inspect(path) for path in source_files()]
    totals = summarize(rows)

    print("=" * 96)
    print("UI STRUCTURE AUDIT")
    print("=" * 96)
    print("%-44s %7s %6s %6s %6s %6s %6s" % (
        "file", "lines", "class", "func", "hex", "QClr", "net"))
    for row in sorted(rows, key=lambda r: -r["lines"]):
        print("%-44s %7d %6d %6d %6d %6d %6d" % (
            row["file"], row["lines"], row["classes"], row["functions"],
            len(row["hex_literals"]), len(row["qcolor_literals"]),
            len(row["network_imports"])))
    print("-" * 96)
    print("files=%d lines=%d hex=%d QColor=%d network=%d oversize=%s" % (
        totals["files"], totals["lines"], totals["hex_literals"],
        totals["qcolor_literals"], totals["network_imports"],
        totals["oversize"] or "none"))

    for row in rows:
        if row["hex_literals"]:
            print("\n[hex] %s: %s" % (
                row["file"], ", ".join("%s@L%d" % (h["value"], h["line"])
                                       for h in row["hex_literals"][:20])))
        if row["network_imports"]:
            print("\n[net] %s: %s" % (
                row["file"], ", ".join("%s@L%d" % (n["module"], n["line"])
                                       for n in row["network_imports"])))

    if args.json:
        data = {"line_budget": LINE_BUDGET, "rows": rows, "totals": totals}
        with io.open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print("\njson ->", args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
