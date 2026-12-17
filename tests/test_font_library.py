# -*- coding: utf-8 -*-
"""字体库白名单与合规扫描测试。"""
import pytest

import fonts
from font_compliance import FontCompliance


def test_font_library_is_whitelisted():
    assert fonts.allowed_font_ids() == ("noto", "dingtalk")
    assert {entry["id"] for entry in fonts.FONT_LIBRARY} == {"noto", "dingtalk"}


def test_font_fallbacks_exclude_prohibited_fonts():
    banned = ("microsoft yahei", "microsoftyahei", "segoe ui", "segoeui",
              "misans", "mi sans", "微软雅黑")
    for family in fonts.FONT_FALLBACKS:
        lowered = family.lower()
        assert not any(name in lowered for name in banned), family


def test_download_font_rejects_non_whitelisted():
    with pytest.raises(ValueError):
        fonts.download_font("misans")
    with pytest.raises(ValueError):
        fonts.download_font("unknown")


def test_compliance_scan_blocks_store_package(tmp_path):
    (tmp_path / "fonts").mkdir()
    (tmp_path / "fonts" / "msyh.ttc").write_bytes(b"fake")
    hits = FontCompliance.scan_package(str(tmp_path))
    assert hits and FontCompliance.verdict(str(tmp_path)) == "BLOCK"
