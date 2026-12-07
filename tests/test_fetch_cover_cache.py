# -*- coding: utf-8 -*-
"""封面内存缓存必须有上限，且磁盘命中也要走淘汰。

真实症状：听一下午、来回切十几首老歌，封面字节一直堆在 `_COVER_MEMORY_CACHE`
里 —— 旧实现只有「现场下载」分支判断上限，磁盘命中分支是无条件写入。
"""
import lyrics.fetch as F

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _setup(tmp_path, monkeypatch, cap=3):
    monkeypatch.setattr(F, "COVER_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(F, "_COVER_MEMORY_CACHE", {})
    monkeypatch.setattr(F, "_COVER_DOWNLOAD_LOCKS", {})
    monkeypatch.setattr(F, "_COVER_MEMORY_MAX", cap)
    monkeypatch.setattr(F, "http_get", lambda url, timeout=5.0: PNG)


def test_downloads_are_capped(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    for i in range(6):
        assert F.fetch_cover_image("http://x/%d.jpg" % i) == PNG
    assert len(F._COVER_MEMORY_CACHE) == 3


def test_disk_hits_are_capped_too(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    urls = ["http://x/disk-%d.jpg" % i for i in range(6)]
    for u in urls:                          # 先落盘
        F.fetch_cover_image(u)
    monkeypatch.setattr(F, "_COVER_MEMORY_CACHE", {})   # 模拟重启后内存为空
    for u in urls:                          # 全部走磁盘命中
        assert F.fetch_cover_image(u) == PNG
    assert len(F._COVER_MEMORY_CACHE) == 3


def test_hit_promotes_entry_so_oldest_is_evicted(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, cap=2)
    F.fetch_cover_image("http://x/a.jpg")
    F.fetch_cover_image("http://x/b.jpg")
    F.fetch_cover_image("http://x/a.jpg")   # 命中 A，A 应变成最新
    F.fetch_cover_image("http://x/c.jpg")   # 淘汰的应是 B
    assert set(F._COVER_MEMORY_CACHE) == {"http://x/a.jpg", "http://x/c.jpg"}
