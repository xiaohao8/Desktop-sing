# -*- coding: utf-8 -*-
"""设置面板缓存按钮的文案边界。

按钮上的数字是用户判断「缓存是不是坏了」的唯一依据：
  · 0 个文件 → 暂无缓存（不是「清理缓存（0 首 / 0 KB）」）；
  · 有文件但不足 0.1MB → 显示 KB，绝不能出现「6 首 / 0.0 MB」；
  · 超过 0.1MB → 一位小数的 MB。
"""
import ui.panels.settings as S


def _text(monkeypatch, n, total):
    monkeypatch.setattr(S, "cache_size", lambda: (n, total))
    return S.SettingsPanel._cache_btn_text(None)


def test_empty_cache(monkeypatch):
    assert _text(monkeypatch, 0, 0) == S._tr("暂无缓存")


def test_tiny_cache_uses_kb_not_zero_mb(monkeypatch):
    got = _text(monkeypatch, 6, 6 * 1024)
    assert "0.0 MB" not in got
    assert "KB" in got


def test_megabyte_cache(monkeypatch):
    got = _text(monkeypatch, 100, 5 * 1024 * 1024)
    assert "5.0 MB" in got
