"""记住「这首歌用哪个歌词源」。

自动匹配偶尔会把同名不同版本（试听版 / 现场版 / 别人翻唱）顶上来，
时长校验只能挡住明显截断的那些，挡不住「长度差不多但就是对不上」。
剩下的判断只能交给耳朵 —— 用户按一次「换一个歌词源」，选定后记住，
下次播这首直接用这个源，不再每次赌一次。
"""
import json
import os
import tempfile

ORDER = ("qq", "netease", "kugou", "lrclib")
LABEL = {"qq": "歌词源 A", "netease": "歌词源 B", "kugou": "歌词源 C",
         "lrclib": "LRCLIB"}


def store_path() -> str:
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "Desktop-sing")
    return os.path.join(base, "lyrics_choice.json")


def _key(song, duration) -> str:
    song = song or {}
    title = (song.get("title") or "").strip()
    if not title:
        return ""
    try:
        secs = int(round(float(duration or 0.0)))
    except (TypeError, ValueError):
        secs = 0
    return "%s|%s|%d" % (title, (song.get("artist") or "").strip(), secs)


def _load() -> dict:
    try:
        with open(store_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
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
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def get(song, duration) -> str:
    """这首歌指定的源；没指定返回空串（= 自动匹配）。"""
    key = _key(song, duration)
    if not key:
        return ""
    v = _load().get(key) or ""
    if isinstance(v, dict):            # 候选级 pin 也带源信息
        v = v.get("src") or ""
    return v if v in ORDER else ""


def get_cand(song, duration):
    """返回候选级 pin ``{"src":..., "fp":[n, first, last]}``；没有则 None。"""
    key = _key(song, duration)
    if not key:
        return None
    v = _load().get(key)
    if isinstance(v, dict) and v.get("src") in ORDER and v.get("fp"):
        return {"src": v["src"], "fp": list(v["fp"])}
    return None


def put_cand(song, duration, cand) -> bool:
    """记下用户选定的候选；传 None 清除（恢复自动匹配）。"""
    key = _key(song, duration)
    if not key:
        return False
    data = _load()
    if not cand:
        data.pop(key, None)
    else:
        src = cand.get("src")
        if src not in ORDER or not cand.get("fp"):
            return False
        data[key] = {"src": src, "fp": list(cand["fp"])}
    return _save(data)


def put(song, duration, src) -> bool:
    """指定源；传空串表示恢复自动匹配。"""
    key = _key(song, duration)
    if not key:
        return False
    data = _load()
    if src:
        if src not in ORDER:
            return False
        data[key] = src
    else:
        data.pop(key, None)
    return _save(data)


def next_after(song, duration) -> str:
    """轮换到下一个源：自动 -> qq -> netease -> kugou -> lrclib -> 自动。"""
    cur = get(song, duration)
    if not cur:
        return ORDER[0]
    idx = ORDER.index(cur)
    return "" if idx + 1 >= len(ORDER) else ORDER[idx + 1]


def label(src) -> str:
    return LABEL.get(src, "自动匹配")
