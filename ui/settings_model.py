# -*- coding: utf-8 -*-
"""设置行模型：数据驱动设置面板的最小契约。

新增设置项只向 ``SettingsGroup.rows`` 追加一条 ``SettingsRow``，由
``SettingsPanel.build_from()`` 统一渲染，不改布局代码。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

ControlKind = Literal["switch", "segmented", "slider", "combo", "swatch", "button"]


@dataclass
class SettingsRow:
    """一条设置项。

    ``control``：控件类型；``getter/setter``：读写当前值；
    ``constraint``：前置条件，返回 False 时该行不出现（不留假开关）。
    """

    key: str
    control: ControlKind
    label: str
    hint: str = ""
    constraint: Callable[[], bool] | None = None
    getter: Callable[[], object] | None = None
    setter: Callable[[object], None] | None = None
    options: tuple = ()
    minimum: float = 0
    maximum: float = 100
    step: float = 1


@dataclass
class SettingsGroup:
    """一个设置分组（卡片标题 + 行列表）。"""

    key: str
    title: str
    rows: list = field(default_factory=list)

DEFAULT_GROUP_ORDER = (
    ("appearance", "外观"),
    ("playback", "播放"),
    ("lyrics", "歌词"),
    ("data", "数据与缓存"),
    ("about", "关于"),
)


def default_groups() -> list[SettingsGroup]:
    """设置页五大业务分组的规范顺序（渐进迁移与验收使用）。"""
    return [SettingsGroup(key=key, title=title)
            for key, title in DEFAULT_GROUP_ORDER]
