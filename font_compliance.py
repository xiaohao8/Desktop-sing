# -*- coding: utf-8 -*-
"""构建期字体合规扫描：安装包/字体目录不得含受限字体。

受限字体：微软雅黑（Microsoft YaHei）、Segoe UI、MiSans（含粗体）。
这些字体不可随安装包分发（微软商店上架合规要求）。
"""
from __future__ import annotations

import os
from typing import Iterable

FONT_EXTENSIONS = (".ttf", ".otf", ".ttc", ".woff", ".woff2")

# (展示名, 文件名/族名匹配片段，全部小写)
PROHIBITED_FONTS = (
    ("微软雅黑 Microsoft YaHei", ("msyh", "microsoftyahei", "microsoft yahei", "微软雅黑")),
    ("Segoe UI", ("segoeui", "segoe ui", "segoeui")),
    ("MiSans", ("misans", "mi sans", "misansgb")),
)


class FontCompliance:
    """扫描目录中的字体文件，命中受限字体即判 BLOCK。"""

    @staticmethod
    def _iter_font_files(dir_path: str) -> Iterable[str]:
        if os.path.isfile(dir_path):
            yield dir_path
            return
        for root, _dirs, files in os.walk(dir_path):
            for name in files:
                if name.lower().endswith(FONT_EXTENSIONS):
                    yield os.path.join(root, name)

    @classmethod
    def scan_package(cls, dir_path: str) -> list[str]:
        """返回命中的受限字体列表；空列表代表合规。

        返回值形如 ``"fonts/msyh.ttc（微软雅黑 Microsoft YaHei）"``。
        """
        if not os.path.exists(dir_path):
            return []
        hits: list[str] = []
        for path in cls._iter_font_files(dir_path):
            lowered = os.path.basename(path).lower()
            for display, needles in PROHIBITED_FONTS:
                if any(needle in lowered for needle in needles):
                    hits.append("%s（%s）" % (path, display))
                    break
        return hits

    @classmethod
    def verdict(cls, dir_path: str) -> str:
        """返回 PASS / BLOCK。"""
        return "BLOCK" if cls.scan_package(dir_path) else "PASS"
