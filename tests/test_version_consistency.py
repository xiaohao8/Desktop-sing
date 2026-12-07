# -*- coding: utf-8 -*-
"""版本号三处对齐：APP_VERSION / update.json / pyproject.toml。

发版最容易漏的一步是「代码里的版本没动、更新清单动了」，于是检查更新会把
老用户导到一个不存在的下载地址。这条用例只做一件事：三处不一致就红。
"""
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _app_version() -> str:
    text = (ROOT / "lyrics_overlay.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    assert m, "lyrics_overlay.py 里找不到 APP_VERSION"
    return m.group(1)


def test_app_version_matches_update_json():
    version = _app_version()
    manifest = json.loads((ROOT / "update.json").read_text(encoding="utf-8"))
    assert manifest["version"] == version, (
        "update.json 版本 %s 与 APP_VERSION %s 不一致" % (manifest["version"], version))


def test_app_version_matches_pyproject():
    version = _app_version()
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert meta["project"]["version"] == version, (
        "pyproject 版本 %s 与 APP_VERSION %s 不一致" % (meta["project"]["version"], version))


def test_update_url_points_at_that_version():
    version = _app_version()
    manifest = json.loads((ROOT / "update.json").read_text(encoding="utf-8"))
    url = manifest.get("url") or ""
    assert "v%s/" % version in url, (
        "update.json 的下载地址没有指向 v%s：%s" % (version, url))
