# -*- coding: utf-8 -*-
"""PRISM 资产审计器与字体合规扫描的单元测试。"""
import os

from prism_audit import Auditor, RULES
from font_compliance import FontCompliance


def test_auditor_flags_dirty_code(tmp_path):
    bad = tmp_path / "bad_widget.py"
    bad.write_text(
        "\n".join([
            "COLOR = \"#ff0000\"",
            "STYLE = \"border-radius: 12px; font-size: 15px\"",
            "WIDGET.setStyleSheet(\"background: rgb(0, 0, 0) !important\")",
            "TIMER = 220ms",
            "",
        ]),
        encoding="utf-8",
    )
    report = Auditor().scan([str(bad)])
    rule_ids = {finding.rule_id for finding in report.findings}
    assert "hex-color" in rule_ids
    assert "rgb-hsl" in rule_ids
    assert "fixed-radius" in rule_ids
    assert "font-size" in rule_ids
    assert "important" in rule_ids
    assert report.score < 100
    assert report.verdict in {"REVIEW", "BLOCK"}
    markdown = Auditor.report_markdown(report)
    assert "bad_widget.py" in markdown
    assert "行号" in markdown
    assert "整改建议" in markdown


def test_auditor_clean_code_passes(tmp_path):
    clean = tmp_path / "clean_widget.py"
    clean.write_text(
        "def paint(widget, theme):\n"
        "    widget.setStyleSheet(theme.surface)\n"
        "    widget.update()\n",
        encoding="utf-8",
    )
    report = Auditor().scan([str(clean)])
    assert report.findings == []
    assert report.score == 100
    assert report.verdict == "PASS"


def test_auditor_rules_can_be_toggled(tmp_path):
    bad = tmp_path / "toggle.py"
    bad.write_text("COLOR = \"#ff0000\"\n", encoding="utf-8")
    report = Auditor().scan([str(bad)], rules_on={"hex-color": False})
    assert all(f.rule_id != "hex-color" for f in report.findings)
    assert report.score == 100


def test_rule_set_has_ten_rules():
    assert len(RULES) == 10


def test_font_compliance_blocks_prohibited_fonts(tmp_path):
    (tmp_path / "msyh.ttc").write_bytes(b"fake")
    (tmp_path / "MiSans-Bold.ttf").write_bytes(b"fake")
    (tmp_path / "NotoSansSC-VF.ttf").write_bytes(b"fake")
    hits = FontCompliance.scan_package(str(tmp_path))
    assert len(hits) == 2
    assert FontCompliance.verdict(str(tmp_path)) == "BLOCK"


def test_font_compliance_passes_clean_dir(tmp_path):
    (tmp_path / "DingTalkJinBuTi-Regular.ttf").write_bytes(b"fake")
    assert FontCompliance.scan_package(str(tmp_path)) == []
    assert FontCompliance.verdict(str(tmp_path)) == "PASS"
