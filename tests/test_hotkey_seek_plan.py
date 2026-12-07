# -*- coding: utf-8 -*-
"""热键相对 seek 的纯逻辑：组合键解析 + 逼近计划。

这条路只在前台窗口发按键，风险面小但一旦算错会连发上百次：
  · 增量小于半步长不动作（避免来回抖）；
  · 次数必须封顶；
  · 步长非法/方向不明一律不动。
"""
from media.hotkey_seek import MAX_PRESSES, parse_combo, plan


def test_parse_combo_with_modifier():
    mods, vk = parse_combo("ctrl+right")
    assert mods == {"ctrl"} and vk == 0x27


def test_parse_combo_is_case_insensitive_and_trims():
    mods, vk = parse_combo("  Shift + Left ")
    assert mods == {"shift"} and vk == 0x25


def test_parse_combo_rejects_unknown_or_modifier_only():
    assert parse_combo("ctrl+hyper") == (None, None)
    assert parse_combo("ctrl+shift") == (None, None)
    assert parse_combo("") == (None, None)


def test_plan_forward_backward_and_deadzone():
    assert plan(10, 20, 5) == ("forward", 2)
    assert plan(20, 10, 5) == ("backward", 2)
    assert plan(10, 12, 5) == ("none", 0)       # 2s < 半步长 2.5s


def test_plan_caps_presses_and_rejects_bad_step():
    assert plan(0, 3600, 1) == ("forward", MAX_PRESSES)
    assert plan(0, 30, 0) == ("none", 0)
    assert plan("x", 30, 5) == ("none", 0)
