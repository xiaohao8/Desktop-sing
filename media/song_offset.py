"""单曲歌词偏移记忆。

为什么需要
----------
不同播放器、不同曲目源的歌词起点会差零点几秒到几秒（前奏多一拍、现场版
剪辑不同）。全局偏移只能一整首一整首地手动调，换首歌又得重来。这里按
「歌名 + 歌手 + 时长」把用户调好的偏移记下来，下次播同一首自动套用。

设计取舍
--------
* 键里带时长：同名不同版本（录音室 / 现场 / 翻唱）时长基本不同，能区分开；
  只写歌名+歌手会把两个版本混成一个。
* 存 ``json`` 而不是塞进 config：条目会随听歌慢慢变多，混进主配置会让
  ``config.json`` 越来越难读。
* 绝对值超过 30 秒的条目直接丢弃 —— 那不是「偏移」，是歌词匹配错了，
  套用只会让画面更错。
* 写入走临时文件 + 替换，避免断电/崩溃时留下半个 JSON 把整张表读废。
"""
import json
import os
import tempfile

MAX_OFFSET = 30.0        # 超过这个值就不是偏移问题了
MIN_KEEP = 0.05          # 小于这个值等于没调，不记


def store_path() -> str:
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "Desktop-sing")
    return os.path.join(base, "song_offsets.json")


def key_for(song, duration) -> str:
    """曲目身份：歌名 | 歌手 | 整秒时长 [ | #平台: songId ]。

    有平台 songId 时加进键里（EasyDesktopLyrics 式）——同名不同版本光靠
    时长偶尔分不开，songId 才是「就是这一版」的硬标识。没 id（如 QQ）就退回
    原三元组，行为不变。
    """
    song = song or {}
    title = (song.get("title") or "").strip()
    artist = (song.get("artist") or "").strip()
    try:
        secs = int(round(float(duration or 0.0)))
    except (TypeError, ValueError):
        secs = 0
    if not title:
        return ""
    base = "%s|%s|%d" % (title, artist, secs)
    for k in ("netease_id", "song_id", "id"):
        v = song.get(k)
        if v:
            return "%s|#%s:%s" % (base, k, v)
    return base


def _load() -> dict:
    path = store_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> bool:
    path = store_path()
    tmp = ""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        # 写失败时把半成品临时文件收掉，否则会在配置目录里越积越多
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def get(song, duration) -> float:
    """取这首歌记住的偏移；没有则 0.0。"""
    key = key_for(song, duration)
    if not key:
        return 0.0
    try:
        val = float(_load().get(key, 0.0))
    except (TypeError, ValueError):
        return 0.0
    return val if abs(val) <= MAX_OFFSET else 0.0


def put(song, duration, value) -> bool:
    """记住这首歌的偏移；太小的值视为清除。返回是否写入成功。"""
    key = key_for(song, duration)
    if not key:
        return False
    try:
        val = float(value)
    except (TypeError, ValueError):
        return False
    data = _load()
    if abs(val) < MIN_KEEP or abs(val) > MAX_OFFSET:
        if key not in data:
            return True                      # 本来就没有，不必写盘
        data.pop(key, None)
    else:
        data[key] = round(val, 2)
    return _save(data)


def clear(song, duration) -> bool:
    return put(song, duration, 0.0)
