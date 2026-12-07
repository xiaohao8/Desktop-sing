# -*- coding: utf-8 -*-
"""缓存清理的返回值语义。

设置面板按 `prune_cache(force=True)` 的返回值说「还有 N 个文件删不掉」。
以前每个文件只要第一次 os.remove 失败就先记一笔「残留」，哪怕紧接着
它就被 chmod + 重试删掉了 —— 用户会看到「已清理，0 个文件删不掉」这种
自相矛盾的提示。这里把「重试成功 = 不算残留」和「按上限淘汰」都钉住。
"""
import os

import app.cache as C


def _touch(path, size=8):
    with open(path, "wb") as f:
        f.write(b"x" * size)


def test_force_clear_reports_zero_when_retry_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path))
    _touch(tmp_path / "a.json")
    _touch(tmp_path / "cover-1")

    real_remove = os.remove
    first = {}

    def flaky(p):
        if p not in first:
            first[p] = True
            raise OSError(13, "busy")
        return real_remove(p)

    monkeypatch.setattr(os, "remove", flaky)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)
    assert C.prune_cache(force=True) == 0
    assert os.listdir(tmp_path) == []


def test_force_clear_counts_files_that_stay(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path))
    _touch(tmp_path / "a.json")
    _touch(tmp_path / "cover-1")
    def denied(_p):
        raise OSError(13, "denied")

    monkeypatch.setattr(os, "remove", denied)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)
    assert C.prune_cache(force=True) == 2
    assert len(os.listdir(tmp_path)) == 2


def test_soft_prune_keeps_newest_under_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(C, "CACHE_MAX_FILES", 1)
    monkeypatch.setattr(C, "CACHE_MAX_BYTES", 10 ** 9)
    for i, name in enumerate(("old.json", "mid.json", "new.json")):
        p = tmp_path / name
        _touch(p, 4)
        os.utime(p, (1000 + i, 1000 + i))
    C.prune_cache()
    assert [n for n in os.listdir(tmp_path)] == ["new.json"]


def test_soft_prune_noop_when_under_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path))
    _touch(tmp_path / "a.json")
    C.prune_cache()
    assert os.listdir(tmp_path) == ["a.json"]
