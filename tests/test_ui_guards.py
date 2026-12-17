# -*- coding: utf-8 -*-
"""UI 架构守卫：hex 禁令、渲染分工、视图禁网络、行数预算。

守卫采用「基线只减不增」策略：重构期间旧违规记录在
tools/ui_guard_baseline.json，任何新增违规立即失败；每完成一步搬迁，
重新生成基线即可收紧。
"""
import json
import os

import pytest

import audit_ui_structure as audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_PATH = os.path.join(ROOT, "tools", "ui_guard_baseline.json")


@pytest.fixture(scope="session")
def baseline():
    with open(BASELINE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data["rows"] = {row["file"]: row for row in data["rows"]}
    return data


@pytest.fixture(scope="session")
def rows():
    return {row["file"]: row for row in
            (audit.inspect(path) for path in audit.source_files())}


def _count(row, key):
    return len(row[key])


def test_all_source_files_parse(rows):
    assert rows, "未扫描到任何源码文件"


def test_no_new_hex_literals(baseline, rows):
    offenders = []
    for name, base in baseline["rows"].items():
        row = rows.get(name)
        if row is None:
            continue
        current = _count(row, "hex_literals")
        allowed = _count(base, "hex_literals")
        if current > allowed:
            offenders.append((name, current, allowed))
    assert not offenders, "新增散落 hex 颜色（应改用 ui_theme 语义令牌）: %r" % (
        offenders,)


def test_no_new_qcolor_literals(baseline, rows):
    offenders = []
    for name, base in baseline["rows"].items():
        row = rows.get(name)
        if row is None:
            continue
        current = _count(row, "qcolor_literals")
        allowed = _count(base, "qcolor_literals")
        if current > allowed:
            offenders.append((name, current, allowed))
    assert not offenders, "新增现配 QColor（应从 theme 令牌取色）: %r" % (
        offenders,)


def test_no_new_network_imports_in_ui(baseline, rows):
    """视图层禁网络：lyrics_view / lyrics_overlay 的网络 import 只减不增。"""
    ui_files = ("lyrics_view.py", "lyrics_overlay.py")
    offenders = []
    for name in ui_files:
        row = rows.get(name)
        base = baseline["rows"].get(name)
        if row is None or base is None:
            continue
        current = _count(row, "network_imports")
        allowed = _count(base, "network_imports")
        if current > allowed:
            offenders.append((name, current, allowed))
    assert not offenders, "视图层新增网络 import: %r" % (offenders,)


def test_lyrics_view_has_zero_network_imports(rows):
    """阶段 2 已完成：lyrics_view 不再直接持有任何网络 import。"""
    row = rows.get("lyrics_view.py")
    assert row is not None
    assert not row["network_imports"], row["network_imports"]


def test_no_new_oversize_files(baseline, rows):
    allowed = set(baseline["totals"].get("oversize") or [])
    current = {name for name, row in rows.items() if row["oversize"]}
    assert current <= allowed, "文件行数超出 %d 行预算: %r" % (
        audit.LINE_BUDGET, sorted(current - allowed))
