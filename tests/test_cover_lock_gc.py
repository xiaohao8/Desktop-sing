# -*- coding: utf-8 -*-
"""封面下载锁按 URL 共享，但不随 URL 数量永久累积。"""
import gc

import lyrics.fetch as F


def test_same_url_shares_one_lock():
    a = F._cover_download_lock("https://example.com/a.jpg")
    b = F._cover_download_lock("https://example.com/a.jpg")
    assert a is b
    assert len(F._COVER_DOWNLOAD_LOCKS) == 1


def test_different_urls_get_different_locks():
    a = F._cover_download_lock("https://example.com/a.jpg")
    b = F._cover_download_lock("https://example.com/b.jpg")
    assert a is not b
    assert len(F._COVER_DOWNLOAD_LOCKS) == 2


def test_lock_is_collected_when_no_one_holds_it():
    url = "https://example.com/gc.jpg"
    lock = F._cover_download_lock(url)
    assert url in F._COVER_DOWNLOAD_LOCKS
    del lock
    gc.collect()
    assert url not in F._COVER_DOWNLOAD_LOCKS
