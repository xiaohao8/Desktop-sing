# -*- coding: utf-8 -*-
"""PRISM 资产审计器：本地扫描 UI 代码中的 Token 违约写法。

规则集与 ``UI/src/pages/Audit.tsx`` 的 10 条规则一一对应：
hex / rgb-hsl / 散落时长 / 裸缓动 / 固定圆角 / 硬编码间距 / ``!important`` /
inline style / 字号 / 魔法 z-index。

计分：错误 8 分、警告 4 分、提示 1 分；``>=90 PASS / >=60 REVIEW / else BLOCK``。
扫描只在本进程内读文件，零外发网络请求。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Iterable, Literal

SCAN_EXTENSIONS = (
    ".py", ".css", ".qss", ".tsx", ".ts", ".js", ".jsx", ".html", ".qml",
)

# 唯一的令牌定义处/治理工具自身允许出现原始值
TOKEN_FILES = {
    "ui_theme.py",
    "prism-tokens.css",
    "prism-tokens.json",
    "prism_audit.py",
}

SEVERITY_PENALTY = {"error": 8, "warn": 4, "info": 1}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule_id: str
    severity: str
    hit: str
    advice: str


@dataclass(frozen=True)
class AuditReport:
    score: int
    verdict: Literal["PASS", "REVIEW", "BLOCK"]
    findings: list


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    severity: str
    pattern: re.Pattern
    advice: str


RULES: tuple[Rule, ...] = (
    Rule("hex-color", "硬编码 HEX 颜色", "error",
         re.compile(r"#[0-9a-fA-F]{3,8}\b"),
         "改用主题语义令牌（theme.accent_fill 等），颜色只能出现在令牌定义处"),
    Rule("rgb-hsl", "硬编码 RGB/HSL 颜色", "warn",
         re.compile(r"\b(?:rgb|rgba|hsl|hsla)\s*\("),
         "改用主题语义令牌或 readable_on()/blend() 派生"),
    Rule("scattered-duration", "散落动效时长", "warn",
         re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*(?:ms|s)\b"),
         "动效时长统一读 MotionPolicy.duration(theme, key)"),
    Rule("bare-easing", "裸缓动曲线", "info",
         re.compile(r"\b(?:ease-in-out|ease-in|ease-out|linear)\b|cubic-bezier\s*\("),
         "缓动统一读 MotionPolicy.easing(theme, kind)"),
    Rule("fixed-radius", "固定圆角", "warn",
         re.compile(r"border-radius\s*:\s*\d+(?:\.\d+)?px|setRadius\s*\(\s*\d+"),
         "圆角改读 theme.r_control / r_row / r_card"),
    Rule("hardcoded-spacing", "硬编码间距", "info",
         re.compile(r"(?:padding|margin|spacing|setSpacing|setContentsMargins)\s*[\(:=]\s*-?\d+"),
         "间距改读 theme.s1…s6"),
    Rule("important", "!important 绕过", "error",
         re.compile(r"!important"),
         "删除 !important，通过令牌与选择器优先级解决"),
    Rule("inline-style", "内联样式", "warn",
         re.compile(r"style\s*=\s*[\"'][^\"']{1,}[\"']"),
         "移到样式表并消费语义令牌"),
    Rule("font-size", "硬编码字号", "warn",
         re.compile(r"font-size\s*:\s*\d+(?:\.\d+)?px|setPointSize\s*\(\s*\d+"),
         "字号改读 theme.fs_display…fs_caption 刻度"),
    Rule("magic-zindex", "魔法 z-index", "warn",
         re.compile(r"z-index\s*:\s*\d{3,}|setZValue\s*\(\s*[1-9]\d{2,}"),
         "层级集中到语义常量，禁止散落魔法数字"),
)


def _iter_files(paths: Iterable[str]) -> Iterable[str]:
    for path in paths:
        if os.path.isfile(path):
            if path.lower().endswith(SCAN_EXTENSIONS):
                yield path
            continue
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in {
                ".git", "__pycache__", "node_modules", "dist", "build",
                ".buildenv", ".buildenv312", ".pytest_tmp",
            }]
            for name in files:
                if name.lower().endswith(SCAN_EXTENSIONS):
                    yield os.path.join(root, name)


class Auditor:
    """扫描源码并生成准入结论。"""

    def __init__(self, rules: tuple[Rule, ...] = RULES) -> None:
        self._rules = rules

    def scan(
        self,
        paths: list,
        rules_on: dict | None = None,
        skip_token_files: bool = True,
    ) -> AuditReport:
        rules_on = rules_on or {}
        enabled = tuple(
            rule for rule in self._rules
            if rules_on.get(rule.id, True)
        )
        findings: list[Finding] = []
        for file_path in _iter_files(paths):
            if skip_token_files and os.path.basename(file_path) in TOKEN_FILES:
                continue
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
                    lines = handle.readlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, start=1):
                for rule in enabled:
                    match = rule.pattern.search(line)
                    if not match:
                        continue
                    findings.append(Finding(
                        path=file_path,
                        line=lineno,
                        rule_id=rule.id,
                        severity=rule.severity,
                        hit=match.group(0)[:120],
                        advice=rule.advice,
                    ))
        penalty = sum(SEVERITY_PENALTY.get(f.severity, 0) for f in findings)
        score = max(0, 100 - penalty)
        if score >= 90:
            verdict = "PASS"
        elif score >= 60:
            verdict = "REVIEW"
        else:
            verdict = "BLOCK"
        return AuditReport(score=score, verdict=verdict, findings=findings)

    @staticmethod
    def report_markdown(report: AuditReport) -> str:
        lines = [
            "# PRISM 资产审计报告",
            "",
            "- 得分：**%d / 100**" % report.score,
            "- 结论：**%s**" % report.verdict,
            "- 命中：%d 条" % len(report.findings),
            "",
        ]
        if not report.findings:
            lines.append("未发现 Token 违约写法。")
            return "\n".join(lines) + "\n"
        lines.extend([
            "| 文件 | 行号 | 规则 | 级别 | 命中 | 整改建议 |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for finding in report.findings:
            lines.append(
                "| %s | %d | %s | %s | `%s` | %s |" % (
                    os.path.basename(finding.path),
                    finding.line,
                    finding.rule_id,
                    finding.severity,
                    finding.hit.replace("|", "\\|"),
                    finding.advice,
                )
            )
        return "\n".join(lines) + "\n"
