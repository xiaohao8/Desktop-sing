# -*- coding: utf-8 -*-
"""回归：制作名单行判定必须线性（防正则灾难回溯冻死整个进程）。

2026-12-16 真机事故：网易云《富士山下》的 YRC 末尾有一串英文名单行
（「Recorded at aroom studio & seewisehk,」「Strings Arranged &
Conducted by 陈珀」…），旧 `_CREDIT_PAT` 第三段是嵌套量词，单次 search
实测 44.7s / 5.6s，worker 霸占 GIL → 主线程 47~50s 停帧、界面假死。
这里锁死：这些行必须在毫秒级判完，且原有短行判定语义不变。
"""
import re
import time

import pytest

from lyrics import fetch as F


# 真机抓到的原文（网易云 65766《富士山下》YRC 尾部名单行）
_REAL_LINES = [
    "Produced by 梁荣骏",
    "Production Coordination: Stanley Leung",
    "Keyboards & Programming: 陈珀 / C.Y.Kong （江志仁）",
    "Drums: Davy Chan （陈匡荣）",
    "Bass: 细威",
    "Guitar: Joey Tang （邓建明）",
    "Percussion: Davy Chan & Kevin （Hardpack）",
    "Strings Arranged & Conducted by 陈珀",
    "Recorded at aroom studio & seewisehk,",
    "Engineered by Davy Chan, Rob Porter & C.Y.Kong",
    "Vocals Recorded at Avon Studios,",
    "Engineered by Anthony Leung",
    "Mixed by Simon Li at nOiz",
    "OP: Forward Music Publishing Co Ltd / Universal Music Publishing Ltd",
    "SP: Fujipacific Music （S.E. Asia） Ltd",
]


def test_real_credit_lines_are_fast():
    t0 = time.perf_counter()
    for s in _REAL_LINES:
        F.is_info_line(s)
    dt = time.perf_counter() - t0
    assert dt < 0.5, "名单行判定耗时 %.3fs（疑似又引入回溯正则）" % dt


def test_worst_case_backtracking_shape_is_fast():
    # 旧的爆炸形状：英文角色词开头 + 一长串「词 词 词」+ 逗号结尾（无冒号）
    bad = "Recorded " + " ".join("word%d" % i for i in range(40)) + ","
    t0 = time.perf_counter()
    assert F._credit_line_like(bad) is False
    assert time.perf_counter() - t0 < 0.1


@pytest.mark.parametrize("line,expected", [
    ("作词：李荣浩", True),
    ("作词: 李荣浩", True),
    ("作词", True),
    ("作曲 Arrangement：xx", True),
    ("配唱制作人：张三", True),
    ("人声编辑Vocal Editing: xx", True),
    ("OP: Forward Music / Universal", True),
    ("鼓", True),
    ("鼓起勇气", False),
    ("女声：Sugar", False),
    ("纯音乐请欣赏", False),
    ("Recorded at aroom studio & seewisehk,", False),
    ("Strings Arranged & Conducted by 陈珀", False),
])
def test_semantics_kept(line, expected):
    assert F._credit_line_like(line) is expected
    assert bool(F._CREDIT_PAT.search(line)) is expected


def test_placeholder_parse_yrc_api():
    # 占位：确保 fetch 模块可导入且 parse_yrc 存在（真机 YRC 样本不入库）
    assert callable(F.parse_yrc)


def test_equivalent_to_old_regex_on_fast_samples():
    # 只在「旧正则会秒回」的样本上对照，避免测试本身卡死
    old = re.compile(
        r"^\s*(?:" + F._CREDIT_ROLE + r")(?:" + F._CREDIT_SUFFIX
        + r")*(?:\s*[A-Za-z.&'\-() /|]+)*\s*[:：]"
          r"|^\s*(?:" + F._CREDIT_ROLE + r")(?:" + F._CREDIT_SUFFIX
        + r")*\s*$", re.I)
    samples = [
        "作词：李荣浩", "作词: 李荣浩", "作词", "作曲 Arrangement：xx",
        "配唱制作人：张三", "人声编辑Vocal Editing: xx", "童声child's voice: Y",
        "鼓", "鼓起勇气", "女声：Sugar", "词曲鸣谢：X", "监制 王力宏",
        "录音棚：映月", "乐器：钢琴", "混音师 混音师 混音师", "编曲 张三",
        "OP: xx", "Lyricist: 张三", "Produced by 梁荣骏", "吉他 贝斯 鼓",
    ]
    for s in samples:
        assert bool(old.search(s)) == F._credit_line_like(s), s


def test_random_credit_shapes_fuzz_never_blows_up():
    """4000 条随机「角色词 + 英文词 + 空格/标点」行，整体 < 0.5s（防回溯复发）。"""
    import random
    rnd = random.Random(7)
    roles = ["Recorded", "Strings", "Mixed", "Produced", "Written",
             "Engineered", "编曲", "制作人", "混音师", "指导老师", "合声",
             "鼓", "钢琴", "Lyricist", "Mastered", "Vocals", "特别鸣谢"]
    words = ["by", "at", "the", "studio", "a", "&", "Co", "Ltd", "/", "word",
             "x", "（x）", "。", "，", "老师", "指导", "录音", "公司", "人", "师", ""]
    punct = [" ", ",", ":", "：", " - ", "/", "&", ".", ")", "(", "!", "?"]
    t0 = time.perf_counter()
    worst = 0.0
    for _ in range(4000):
        parts = []
        for _k in range(rnd.randint(1, 25)):
            r = rnd.random()
            if r < 0.25:
                parts.append(rnd.choice(roles))
            elif r < 0.8:
                parts.append(rnd.choice(words))
            else:
                parts.append(rnd.choice(punct))
        s = "".join(parts).strip()
        t1 = time.perf_counter()
        F.is_info_line(s)
        worst = max(worst, time.perf_counter() - t1)
    assert time.perf_counter() - t0 < 0.5, "fuzz 耗时异常：最慢一条 %.4fs" % worst
