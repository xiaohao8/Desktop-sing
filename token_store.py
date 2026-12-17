# -*- coding: utf-8 -*-
"""PRISM 令牌内核：加载 ``prism-tokens.json`` 并编译为现有 ``Theme``。

三层模型：primitive（原始色）→ semantic（语义角色）→ component（组件级）。
component 只能引用 semantic/shape/rhythm/motion/typography，禁止跨层直取。
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
import json
import os
from typing import Any

import ui_theme as T

DEFAULT_TOKEN_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "assets", "prism", "prism-tokens.json"
)

_ALLOWED_LAYERS = {"semantic", "shape", "rhythm", "motion", "typography"}


class TokenMissingError(ValueError):
    """令牌缺失或跨层引用非法时抛出。"""


@dataclass(frozen=True)
class TokenSet:
    version: str
    base_hue: int
    primitive: dict
    semantic: dict
    themes: dict
    shape: dict
    rhythm: dict
    motion: dict
    typography: dict
    component: dict
    contrast: dict


class TokenStore:
    """令牌唯一入口：解析、校验、编译。"""

    REQUIRED_TOP = (
        "version", "primitive", "semantic", "themes",
        "shape", "rhythm", "motion", "typography", "component",
    )

    def __init__(self, token: TokenSet) -> None:
        self.token = token

    @classmethod
    def load(cls, json_path: str = DEFAULT_TOKEN_PATH) -> "TokenStore":
        try:
            with open(json_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise TokenMissingError("无法读取令牌契约: %s" % json_path) from exc
        missing = [key for key in cls.REQUIRED_TOP if key not in data]
        if missing:
            raise TokenMissingError("令牌契约缺少字段: %s" % ", ".join(missing))
        token = TokenSet(
            version=str(data["version"]),
            base_hue=int(data.get("base_hue", 74)),
            primitive=dict(data["primitive"]),
            semantic=dict(data["semantic"]),
            themes=dict(data["themes"]),
            shape=dict(data["shape"]),
            rhythm=dict(data["rhythm"]),
            motion=dict(data["motion"]),
            typography=dict(data["typography"]),
            component=dict(data["component"]),
            contrast=dict(data.get("contrast", {})),
        )
        cls._validate(token)
        return cls(token)

    @staticmethod
    def _validate(token: TokenSet) -> None:
        for appearance in ("dark", "light"):
            if appearance not in token.semantic:
                raise TokenMissingError("semantic 缺少外观: %s" % appearance)
        for theme_id in T.RELEASED_THEME_IDS:
            theme_entry = token.themes.get(theme_id)
            if not isinstance(theme_entry, dict):
                raise TokenMissingError("themes 缺少主题: %s" % theme_id)
            for appearance in ("dark", "light"):
                if appearance not in theme_entry:
                    raise TokenMissingError("主题 %s 缺少外观 %s" % (theme_id, appearance))
        for name, spec in token.component.items():
            if not isinstance(spec, dict):
                raise TokenMissingError("component %s 结构非法" % name)
            for key, ref in spec.items():
                if not isinstance(ref, str) or ":" not in ref:
                    raise TokenMissingError("component %s.%s 未引用上层令牌" % (name, key))
                layer, token_name = ref.split(":", 1)
                if layer not in _ALLOWED_LAYERS:
                    raise TokenMissingError(
                        "component %s.%s 跨层直取/未知层: %s" % (name, key, layer)
                    )
                if not TokenStore._has_token(token, layer, token_name):
                    raise TokenMissingError(
                        "component %s.%s 引用了不存在的令牌 %s:%s"
                        % (name, key, layer, token_name)
                    )

    @staticmethod
    def _has_token(token: TokenSet, layer: str, name: str) -> bool:
        if layer == "semantic":
            return all(name in token.semantic[a] for a in ("dark", "light"))
        if layer == "primitive":
            return name in token.primitive or any(
                isinstance(group, dict) and name in group
                for group in token.primitive.values()
            )
        table = {
            "shape": token.shape,
            "rhythm": token.rhythm,
            "motion": token.motion,
            "typography": token.typography,
        }[layer]
        return name in table

    def to_theme(self, token: TokenSet, theme_id: str, appearance: str) -> T.Theme:
        """把 TokenSet 编译为现有 ``Theme`` dataclass（只覆盖主题色，其余保持）。"""
        if theme_id not in T.THEMES:
            raise TokenMissingError("未知主题: %s" % theme_id)
        if appearance not in ("dark", "light"):
            raise TokenMissingError("未知外观: %s" % appearance)
        base = T.THEMES[theme_id][appearance]
        theme_fields = {field.name for field in fields(T.Theme)}
        overrides: dict[str, Any] = {}
        for key, value in token.themes[theme_id][appearance].items():
            if key in theme_fields:
                overrides[key] = value
        theme = replace(base, **overrides)
        missing = [
            field.name for field in fields(T.Theme)
            if getattr(theme, field.name, None) in (None, "")
        ]
        if missing:
            raise TokenMissingError("Theme 缺少字段: %s" % ", ".join(missing))
        return theme

    def compile_all(self, token: TokenSet | None = None) -> dict:
        """编译 3 主题 × 2 深浅，返回 ``{theme_id: {appearance: Theme}}``。"""
        token = token or self.token
        return {
            theme_id: {
                appearance: self.to_theme(token, theme_id, appearance)
                for appearance in ("dark", "light")
            }
            for theme_id in T.RELEASED_THEME_IDS
        }
