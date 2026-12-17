# -*- coding: utf-8 -*-
"""i18n 翻译表守门：三语表键集对齐、无串台、源码无重复键。

2026-12-17 代码规范巡检时发现 i18n.py 的 `.update({...})` 里有三类真实问题：
1. 同一字典字面量里重复写了同一个键（F601）——后一条静默覆盖前一条；
2. zh-TW / en 表里混进了 7 条日文译文（疑似自动翻译串表写错位置）；
3. zh-TW 缺 5 条听歌报告/屏保文案、ja 缺 1 条，回退成简体中文。

这些问题在界面上只在切到对应语言、走到对应弹窗时才看得见，单测锁住防止再犯。
"""
import ast
import re
from pathlib import Path

import i18n

ROOT = Path(__file__).resolve().parent.parent
KANA = re.compile(r"[\u3040-\u30ff]")      # 平假名 + 片假名
CJK = re.compile(r"[\u4e00-\u9fff]")
# 语言下拉里的「自动跟随系统 · Auto」刻意保留中英双语（语言自称不翻译）
EN_ALLOW_CJK = {"自动跟随系统 · Auto"}
LANGS = ("zh-TW", "en", "ja")


def test_language_tables_have_the_same_keys():
    tables = i18n._I18N_TABLES
    base = set(tables["en"])
    for lang in LANGS:
        missing = base - set(tables[lang])
        extra = set(tables[lang]) - base
        assert not missing and not extra, (lang, sorted(missing), sorted(extra))
        assert len(tables[lang]) == len(base), (lang, len(tables[lang]), len(base))


def test_no_japanese_in_traditional_chinese_or_english_tables():
    t = i18n._I18N_TABLES
    for lang in ("zh-TW", "en"):
        leaked = {k: v for k, v in t[lang].items() if KANA.search(v)}
        assert not leaked, (lang, leaked)


def test_traditional_chinese_values_are_not_blank():
    for k, v in i18n._I18N_TABLES["zh-TW"].items():
        assert v.strip() and CJK.search(v), (k, v)


def test_english_table_has_no_cjk_except_bilingual_label():
    t = i18n._I18N_TABLES["en"]
    leaked = {k: v for k, v in t.items() if CJK.search(v) and k not in EN_ALLOW_CJK}
    assert not leaked, leaked


def test_i18n_source_has_no_duplicate_dict_keys():
    """源码级检查：i18n.py 里任何字典字面量都不许出现重复的字符串键（F601 同类守门）。"""
    src = (ROOT / "i18n.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    dups = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen = set()
        for key in node.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value in seen:
                    dups.append((node.lineno, key.lineno, key.value))
                seen.add(key.value)
    assert not dups, dups
