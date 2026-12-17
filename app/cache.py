# -*- coding: utf-8 -*-
"""歌词/封面缓存容量与淘汰。"""
import os

from app.env import CACHE_DIR, log

CACHE_MAX_FILES = 3000          # 最多保留多少个歌词文件（约 15~25 MB）
CACHE_MAX_BYTES = 40 * 1024 * 1024   # 硬上限 40 MB，先到者为准


def cache_size() -> tuple:
    """返回 (文件数, 总字节数)；目录不存在时返回 (0, 0)"""
    n, total = 0, 0
    try:
        for name in os.listdir(CACHE_DIR):
            if not (name.endswith(".json") or name.startswith("cover-")):
                continue
            try:
                total += os.path.getsize(os.path.join(CACHE_DIR, name))
                n += 1
            except OSError:
                pass
    except OSError:
        pass
    return n, total


def prune_cache(force: bool = False):
    """按「最久未访问」淘汰缓存。

    force=False：只在超过上限时才动手（每次写入缓存后调用，开销可忽略）。
    force=True ：清空整个缓存（设置面板的「清理缓存」按钮用）。
    """
    failed = 0
    try:
        if force:
            # 分多轮：有些文件第一次删不掉（正被占用），过一会儿可能就松了
            for _round in range(3):
                names = [n for n in os.listdir(CACHE_DIR)
                         if n.endswith(".json") or n.startswith("cover-")]
                if not names:
                    break
                stuck = 0
                for name in names:
                    p = os.path.join(CACHE_DIR, name)
                    try:
                        os.remove(p)
                    except OSError:
                        stuck += 1
                        # 只读属性是 Windows 上最常见的「删不掉」原因，先清再试
                        try:
                            os.chmod(p, 0o666)
                            os.remove(p)
                        except OSError:
                            pass
                        else:
                            stuck -= 1      # 重试删掉了就不算残留
                # 上一轮删不掉的，这一轮可能已经松手：以「最后一轮还剩几个」
                # 为准，而不是把中间某一轮的失败数一直带到返回值里。
                failed = stuck
                if not stuck:
                    break
            return failed
        entries = []
        for name in os.listdir(CACHE_DIR):
            if not (name.endswith(".json") or name.startswith("cover-")):
                continue
            p = os.path.join(CACHE_DIR, name)
            try:
                st = os.stat(p)
                entries.append((st.st_atime, st.st_size, p))
            except OSError:
                pass
        n, total = len(entries), sum(e[1] for e in entries)
        if n <= CACHE_MAX_FILES and total <= CACHE_MAX_BYTES:
            return
        entries.sort()                      # 最久未访问的排前面
        while entries and (n > CACHE_MAX_FILES or total > CACHE_MAX_BYTES):
            _at, sz, p = entries.pop(0)
            try:
                os.remove(p)
                n -= 1
                total -= sz
            except OSError:
                failed += 1
        log("cache pruned -> %d files / %.1f MB%s"
            % (n, total / 1048576.0,
               (" / %d 个删不掉" % failed) if failed else ""))
    except OSError:
        pass
    return failed
