# -*- coding: utf-8 -*-
"""ProfilePage 离屏构建测试：本机档案可渲染且不含账号/会员属性。"""
from PySide6.QtWidgets import QApplication, QLabel

import ui_theme
from ui.profile_page import ProfilePage


class _Tracker:
    store = None


class _Overlay:
    cfg = {"profile_nickname": ""}
    listen_tracker = _Tracker()


def _page():
    app = QApplication.instance() or QApplication([])
    page = ProfilePage(_Overlay(), lambda s: s)
    page.set_theme(ui_theme.THEMES["aurora"]["dark"])
    page.refresh()
    return app, page


def test_profile_page_builds_with_empty_state():
    _app, page = _page()
    assert page.title.text() == "我的"
    assert page.empty.isHidden() is False
    assert page.wall.isHidden() is True
    assert len(page.wall._items) == 0


def test_profile_page_has_no_account_or_vip_language():
    _app, page = _page()
    texts = [label.text() for label in page.findChildren(QLabel)]
    joined = "\n".join(texts)
    for forbidden in ("VIP", "会员", "已购", "账号", "退出登录"):
        assert forbidden not in joined, (forbidden, joined)


def test_profile_page_summary_values_are_rendered():
    _app, page = _page()
    page.refresh()
    assert "0" in page.month.value.text()
    assert "分钟" in page.month.value.text()
    assert page.device.text().startswith("设备")
