# -*- coding: utf-8 -*-
"""PRISM TokenStore 单元测试：加载、三层校验、编译与换肤性能。"""
import json
import os
import time

import pytest

import ui_theme as T
from token_store import DEFAULT_TOKEN_PATH, TokenMissingError, TokenStore

REQUIRED_THEME_FIELDS = (
    "bg", "surface", "text", "text_muted", "border",
    "accent_fill", "accent_text", "r_control", "r_row", "r_card",
    "m_fast", "m_base", "m_slow", "easing",
)


def _load_raw():
    with open(DEFAULT_TOKEN_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


def test_token_file_exists_and_loads():
    assert os.path.exists(DEFAULT_TOKEN_PATH)
    store = TokenStore.load()
    assert store.token.version == "1.0.0"
    assert {"dark", "light"} <= set(store.token.semantic)


def test_compile_three_themes_two_appearances():
    store = TokenStore.load()
    compiled = store.compile_all()
    assert set(compiled) == set(T.RELEASED_THEME_IDS)
    for theme_id, variants in compiled.items():
        assert set(variants) == {"dark", "light"}
        for appearance, theme in variants.items():
            assert isinstance(theme, T.Theme)
            for field in REQUIRED_THEME_FIELDS:
                value = getattr(theme, field)
                assert value not in (None, ""), (theme_id, appearance, field)
            assert theme.id == theme_id
            assert theme.appearance == appearance


def test_compiled_theme_matches_released_theme():
    """本期 PRISM 令牌覆盖值应与既有已发布主题一致，防止换肤漂移。"""
    store = TokenStore.load()
    compiled = store.compile_all()
    for theme_id, variants in compiled.items():
        for appearance, theme in variants.items():
            assert theme == T.THEMES[theme_id][appearance]


def test_missing_semantic_raises(tmp_path):
    raw = _load_raw()
    raw["semantic"].pop("light")
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(TokenMissingError):
        TokenStore.load(str(path))


def test_component_cross_layer_reference_rejected(tmp_path):
    raw = _load_raw()
    raw["component"]["button-primary"]["background"] = "primitive:neutral:ink_950"
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(TokenMissingError):
        TokenStore.load(str(path))


def test_component_unknown_token_rejected(tmp_path):
    raw = _load_raw()
    raw["component"]["toast"]["background"] = "semantic:not-a-token"
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(TokenMissingError):
        TokenStore.load(str(path))


def test_qss_build_is_fast_enough():
    """换肤（重建 QSS）需 ≤300ms；缓存命中应远低于阈值。"""
    theme = T.THEMES["ink"]["dark"]
    start = time.perf_counter()
    for _ in range(20):
        T.build_qss(theme, "main")
    elapsed_ms = (time.perf_counter() - start) * 1000 / 20
    assert elapsed_ms <= 300, elapsed_ms
